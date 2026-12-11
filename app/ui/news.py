"""A short, self-contained news workflow backed by the existing task manager."""

from datetime import date, datetime
import io
from concurrent.futures import ThreadPoolExecutor
import hashlib
from html import escape
import importlib
import json
from pathlib import Path
from uuid import UUID, uuid4
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import streamlit as st

from app.models import const
from app.config import config
from app.models import schema as _schema

if ("news_min_images" not in _schema.VideoParams.model_fields
        or not any(getattr(bound, "le", None) == const.NEWS_UPLOAD_MAX_SECONDS
                   for bound in _schema.VideoParams.model_fields["news_duration_seconds"].metadata)):
    # A long-running app keeps the model definitions it started with; refresh
    # them so new request fields are not silently dropped on submit.
    importlib.reload(_schema)
from app.models.schema import VideoParams
from app.services import news, news_feed, news_jobs, state, webui_task
from app.services.news_country import BRAND, IS_MALAYSIA, NEWS_TIMEZONE, SITE_HOST
from app.services.news_music import clamp_news_bgm_volume
from app.utils import utils
from app.utils.request_logging import sanitize_payload
from app.ui import news_audio as _news_audio, news_music as _news_music

# This workspace is reloaded without restarting Streamlit. Refresh its audio
# controls at the same time so open sessions receive updated defaults too.
importlib.reload(_news_audio)
importlib.reload(_news_music)
from app.ui.news_audio import (
    render_voice_controls,
    render_voice_gallery,
    render_voice_speed,
    render_voice_volume,
    voice_identity,
    voice_rate,
    voice_volume,
)
from app.ui.news_music import (
    automatic_music_enabled,
    render_music_gallery,
    render_music_volume,
    selected_music_file,
)


def _publication_title(subject):
    title = " ".join(str(subject or "").split())
    tag = f"#{BRAND}"
    while title.endswith(tag):
        title = title[:-len(tag)].rstrip()
    return f"{title} {tag}".strip()


def _publication_title_markup(subject, task_id, *, show_title=True):
    control_id = "news-title-" + hashlib.sha256(str(task_id).encode()).hexdigest()[:16]
    template = r'''
      <div id="__CONTROL_ID__" class="news-title-editor">
        <div class="news-title-row">
          <label class="news-title-field" __TITLE_VISIBILITY__>发布标题
            <input aria-label="发布标题" type="text" value="__TITLE__" autocomplete="off">
          </label>
          <button type="button">复制标题</button>
        </div>
        <div class="news-title-status" role="status" aria-live="polite"></div>
      </div>
      <style>
        .news-title-row {display:flex;align-items:flex-end;gap:12px;width:55%;max-width:640px}
        .news-title-field {flex:1;min-width:0;display:flex;flex-direction:column;gap:8px;font-size:14px;color:#493c57}
        .news-title-field input {box-sizing:border-box;width:100%;height:44px;min-width:0;
          padding:10px 12px;border:1px solid #d6cfde;border-radius:6px;background:white;
          color:#30263c;font:inherit;font-size:15px}
        .news-title-field input:focus {outline:2px solid #c9afe0;outline-offset:1px}
        .news-title-row button {height:44px;min-width:128px;flex-shrink:0;padding:8px 16px;
          border:1px solid #713b9e;border-radius:6px;background:linear-gradient(120deg,#623394,#8b4dc4);
          color:white!important;font:inherit;font-size:14px;cursor:pointer}
        .news-title-row button:hover {filter:brightness(1.08)}
        .news-title-row button:disabled {opacity:.55;cursor:default}
        .news-title-status {min-height:18px;margin-top:6px;font-size:13px;color:#65358b}
        @media(max-width:760px) {.news-title-row {width:100%;max-width:none}}
        @media(max-width:480px) {.news-title-row button {min-width:96px;padding:8px 10px}}
      </style>
      <script>
      (()=>{
        const root=document.getElementById('__CONTROL_ID__');
        if(!root) return;
        const input=root.querySelector('input'), button=root.querySelector('button');
        const status=root.querySelector('.news-title-status');
        const editable=__EDITABLE__;
        const storageKey='thais-publication-title:'+root.id;
        if(editable){try {const saved=sessionStorage.getItem(storageKey);if(saved!==null)input.value=saved;}catch(_){}}
        const save=()=>{if(!editable)return;try{sessionStorage.setItem(storageKey,input.value);}catch(_){}};
        const normalize=value=>{
          if(!editable)return value.trim();
          let text=value.replace(/\s+/g,' ').trim();
          const tag=__BRAND_TAG__;
          while(text.endsWith(tag))text=text.slice(0,-tag.length).trim();
          return text?text+' '+tag:'';
        };
        input.addEventListener('input',()=>{
          button.disabled=!normalize(input.value);button.textContent='复制标题';status.textContent='';save();
        });
        button.disabled=!normalize(input.value);
        button.addEventListener('click',async()=>{
          const text=normalize(input.value);
          if(!text)return;
          input.value=text;save();
          try{
            await navigator.clipboard.writeText(text);
            button.textContent='已复制';status.textContent='标题已复制';
            setTimeout(()=>{if(root.isConnected)button.textContent='复制标题';},2000);
          }catch(_){
            if(editable){input.focus();input.select();}
            status.textContent=editable?'标题已选中，请按⌘C或Ctrl+C复制。':'请在发布标题框中选中文字，按⌘C或Ctrl+C复制。';
          }
        });
      })();
      </script>
    '''
    title = _publication_title(subject) if show_title else str(subject or "")
    return (template.replace("__CONTROL_ID__", control_id)
            .replace("__BRAND_TAG__", json.dumps(f"#{BRAND}", ensure_ascii=False))
            .replace("__TITLE_VISIBILITY__", "" if show_title else 'hidden style="display:none"')
            .replace("__EDITABLE__", "true" if show_title else "false")
            .replace("__TITLE__", escape(title, quote=True)))


def _task_state(task_id):
    if not task_id:
        return None
    current = news_jobs.get_status(task_id)
    if current:
        return current
    recovery = Path(utils.task_dir(task_id)) / "recovery-status.json"
    if recovery.is_file():
        try:
            return json.loads(recovery.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass
    return state.state.get_task(task_id)


def _busy(task_id):
    task = _task_state(task_id)
    return bool(task and task.get("state") == const.TASK_STATE_PROCESSING)


def _task_params(task_id):
    try:
        path = Path(utils.task_dir(task_id)) / "script.json"
        return json.loads(path.read_text(encoding="utf-8")).get("params", {})
    except (OSError, ValueError, AttributeError):
        return {}


def _render_generation_progress(percent, label="生成进度"):
    percent = max(0, min(100, int(percent)))
    label = escape(label, quote=True)
    st.html(f'''
      <div class="news-generation-progress" style="--news-progress:{percent}%">
        <div class="news-progress-label">{label}</div>
        <div class="news-progress-meter">
          <span class="news-progress-percent" aria-hidden="true">{percent}%</span>
          <div class="news-progress-track" role="progressbar" aria-label="{label}"
               aria-valuemin="0" aria-valuemax="100" aria-valuenow="{percent}" aria-valuetext="{percent}%">
            <div class="news-progress-fill"></div>
          </div>
        </div>
      </div>
      <style>
        .news-progress-label {{color:#493c57;font-size:14px;margin-bottom:4px}}
        .news-progress-meter {{position:relative;padding-top:27px}}
        .news-progress-percent {{position:absolute;top:0;
          left:clamp(22px,var(--news-progress),calc(100% - 22px));
          transform:translateX(-50%);color:#713b9e;font-size:15px;font-weight:600;
          line-height:22px;white-space:nowrap}}
        .news-progress-track {{height:8px;overflow:hidden;border-radius:4px;background:#ebe5f0}}
        .news-progress-fill {{width:var(--news-progress);height:100%;border-radius:4px;
          background:linear-gradient(120deg,#623394,#8b4dc4)}}
      </style>
    ''')


def _render_busy_lock(busy):
    """Lock links, tabs, previews and expanders as well as Streamlit widgets."""
    marker = '<span class="news-workflow-busy" hidden></span>' if busy else ''
    st.html(marker + '''
      <style>
        body:has(.news-workflow-busy) :is(button,a,input,select,textarea,summary,
          [role="tab"],[role="slider"],audio,video) {
          pointer-events:none!important;filter:grayscale(1);cursor:not-allowed!important;
        }
        body:has(.news-workflow-busy) :is(button,input,select,textarea,summary,[role="tab"]) {
          background:#e9e7eb!important;color:#96929b!important;border-color:#d7d4da!important;
          opacity:.72;
        }
        body:has(.news-workflow-busy) a {color:#96929b!important;opacity:.65}
        body:has(.news-workflow-busy) .st-key-news_stop_generation button {
          pointer-events:auto!important;filter:none;cursor:pointer!important;
          background:#713b9e!important;color:white!important;border-color:#713b9e!important;opacity:1;
        }
        body:has(.news-workflow-busy) .st-key-news_stop_generation button * {color:white!important}
        body:has(.news-workflow-busy) .st-key-news_stop_generation button:disabled {
          background:#e9e7eb!important;color:#96929b!important;cursor:not-allowed!important;
        }
      </style>
      <script>(()=>{
        window.__newsWorkLock?.cleanup();
        if(!document.querySelector('.news-workflow-busy'))return;
        const locked=new Set();
        const apply=()=>{
          document.querySelectorAll('button,a,input,select,textarea,summary,[role="tab"],'+
            '[role="slider"],audio,video').forEach(el=>{
            if(el.closest('.st-key-news_stop_generation')||el.inert)return;
            el.inert=true;locked.add(el);
          });
        };
        const observer=new MutationObserver(apply);
        observer.observe(document.body,{childList:true,subtree:true});apply();
        window.__newsWorkLock={cleanup:()=>{
          observer.disconnect();locked.forEach(el=>{el.inert=false;});locked.clear();
        }};
      })();</script>
    ''', unsafe_allow_javascript=True)


def _render_task_logs(task_id):
    if not news_jobs.task_logs_enabled():
        return
    st.markdown("**任务日志**")
    records = news_jobs.get_logs(task_id)
    st.code("\n".join(str(sanitize_payload(record)) for record in records[-30:]) or "此任务暂无日志记录。", language=None,
            wrap_lines=True, height=220)


def _rerender_upload(task_id, owner):
    folder = Path(utils.task_dir(str(UUID(task_id))))
    try:
        original_owner = (folder / "news-owner").read_text(encoding="utf-8").strip()
        raw = json.loads((folder / "news-job-request.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("找不到原来的素材记录。") from exc
    if not owner or owner != original_owner or not raw.get("news_manual_upload"):
        raise ValueError("只能使用自己提交的手动上传素材。")
    params = VideoParams(**raw)
    if not params.video_materials or any(not Path(item.url).is_file() for item in params.video_materials):
        raise ValueError("原素材已清理，请重新上传。")
    new_id = str(uuid4())
    news_jobs.submit_generation(new_id, params, owner)
    return new_id


def _render_result(task_id, *, inline=False):
    busy = _busy(task_id)
    offset = 45 if _task_params(task_id).get("news_review_id") else 0

    def result():
        task = _task_state(task_id) or {}
        if task.get("state") == const.TASK_STATE_FAILED:
            if busy:
                st.rerun(scope="app")
            if task.get("cancelled"):
                st.info("任务已终止，可以调整设置后重新生成。")
            else:
                st.error(task.get("error") or "生成失败，请稍后重试。")
            if st.button("再次生成", key=f"news_retry_{task_id}", type="primary", use_container_width=True):
                try:
                    from app.services.news_retry import retry_generation

                    next_id = retry_generation(task_id, st.session_state.get("news_employee_id", ""))
                    st.session_state["news_task_id"] = next_id
                    st.query_params["news_task"] = next_id
                    st.rerun()
                except (ValueError, OSError) as exc:
                    st.error(str(exc))
            if task.get("news_steps"):
                _render_steps(task)
            _render_task_logs(task_id)
            return
        output = Path(utils.task_dir(task_id)) / "final-1.mp4"
        complete = task.get("state") == const.TASK_STATE_COMPLETE or (
            not task and output.is_file()
        )
        if complete:
            if busy:
                st.rerun(scope="app")
            _render_generation_progress(100)
            if not output.is_file():
                from app.services.news_local_delivery import retention_info
                expired = retention_info(output.parent).get("server_video_deleted")
                if expired:
                    st.info("服务器成片已按7天保留期清理，请从手机相册查看或分享。任务记录和文案继续保留。")
                else:
                    st.warning("服务器成片文件暂不可用，请联系管理员检查。")
                _render_task_logs(task_id)
                return
            st.success("视频已生成（100%），可以预览或下载。")
            if task.get("news_steps"):
                with st.expander("深度模式制作过程"):
                    _render_steps(task)
            subject = task.get("video_subject") or _task_params(task_id).get(
                "video_subject"
            )
            _render_video_download(task_id, subject, output=output)
            if _task_params(task_id).get("news_manual_upload") and st.button(
                "用原素材重新生成", key=f"news_remake_upload_{task_id}",
            ):
                try:
                    next_id = _rerender_upload(task_id, st.session_state.get("news_employee_id", ""))
                    st.session_state["news_task_id"] = next_id
                    st.query_params["news_task"] = next_id
                    st.rerun()
                except (ValueError, OSError) as exc:
                    st.error(str(exc))
            # Streamlit reads local video bytes when building the player. Defer
            # that I/O until someone actually opens the preview.
            cover = output.with_name("cover.jpg")
            has_cover = cover.is_file()
            if st.toggle("预览视频", key=f"news_preview_{task_id}"):
                st.video(str(output), width=360)
            elif has_cover:
                st.image(str(cover), width=360)
            _render_result_source_audio(task_id)
            if has_cover:
                st.download_button("下载封面", cover.read_bytes, file_name=f"{BRAND}-封面.jpg",
                                   mime="image/jpeg", key=f"news_download_cover_{task_id}", on_click="ignore")
            _render_task_logs(task_id)
            return
        from app.services.news_preparation import overall_progress
        percent = overall_progress(task, max(0, min(99, int(task.get("progress", 0)))))
        percent = offset + int(percent * (100 - offset) / 100)
        deep = bool(task.get("news_steps"))
        if deep:
            percent = _deep_percent(task)
        _render_generation_progress(percent, "深度模式进度" if deep else "生成进度")
        if deep:
            _render_steps(task)
        st.caption(task.get("news_phase") or "正在生成配音、字幕和视频，请保持页面打开。")
        owner = st.session_state.get("news_employee_id", "")
        stopping = bool(task.get("cancel_requested"))
        if st.button("正在终止…" if stopping else "终止生成", key="news_stop_generation",
                     disabled=stopping or not news_jobs.can_cancel(task_id, owner)):
            news_jobs.cancel_generation(task_id, owner)
            st.rerun(scope="app")
        st.caption("生成期间其他操作已锁定；终止后可重新调整。")
        _render_task_logs(task_id)

    if inline:
        result()
    else:
        st.fragment(run_every=2 if busy else None)(result)()


def _video_settings(duration, selected_voice, bgm):
    automatic_music = automatic_music_enabled()
    music = "" if automatic_music else selected_music_file()
    return dict(
        video_source="local",
        video_materials=[],
        video_aspect="9:16",
        video_fit_mode="contain",
        image_motion="static",
        video_concat_mode="sequential",
        video_clip_duration=7,
        voice_name=voice_identity(selected_voice),
        voice_volume=voice_volume(),
        voice_rate=voice_rate(selected_voice),
        news_bgm_auto=automatic_music,
        bgm_type="custom" if automatic_music or music else "",
        bgm_file=music,
        bgm_volume=clamp_news_bgm_volume(bgm / 100),
        subtitle_enabled=True,
        font_name="SourceHanSansSC-Heavy.otf",
        font_size=40,
        subtitle_position="custom",
        custom_position=70,
        stroke_width=3,
        news_duration_seconds=duration,
        news_visual_effects=True,
        n_threads=4,
    )


def _video_params(url, duration, selected_voice, bgm, source_mode="thais"):
    url = news.validate_news_source_url(url, source_mode=source_mode)
    return VideoParams(**_video_settings(duration, selected_voice, bgm),
                       video_subject=url, video_script="", news_source_url=url)


def _render_upload_input(disabled=False):
    """Manual mode: the editor's videos/photos and material or a final script."""
    from app.services.news_uploaded_media import UPLOAD_EXTENSIONS
    rewrite = st.radio(
        "文案处理", ["rewrite", "verbatim"], horizontal=True, key="news_upload_mode", disabled=disabled,
        format_func=lambda mode: {"rewrite": "按模板改写（贴资料或文稿）", "verbatim": "原样配音（文案不改）"}[mode],
    ) == "rewrite"
    if rewrite:
        script = st.text_area("新闻资料或文稿", height=220, max_chars=6000, key="news_upload_material",
                              disabled=disabled,
                              placeholder="粘贴新闻原文、通稿或自己整理的资料，中文、泰文、英文都可以。"
                                          "系统按中文社模板写成口播：外文先翻译，再控制字数、核对事实。").strip()
    else:
        script = st.text_area("口播文案", height=200, max_chars=800, key="news_upload_script", disabled=disabled,
                              placeholder="按这段文字原样配音并生成字幕，系统不改写、不压缩。").strip()
    files = st.file_uploader("新闻视频或图片", type=list(UPLOAD_EXTENSIONS), accept_multiple_files=True,
                             key="news_upload_images", disabled=disabled,
                             help="图片不限张数，每张最多15MB；视频最多8段，每段最多200MB。图片和视频可混用。") or []
    if files:
        st.caption(f"已选择 {len(files)} 个素材。")
    preferences = config.snapshot_config_with_pending(config.ui)
    if not disabled and st.session_state.get('news_source_audio_defaults_version') != 1:
        if preferences.get('news_source_audio_defaults_version') != 1:
            _news_audio._persist(config.ui, {'news_source_audio_percent': 10,
                                            'news_source_audio_defaults_version': 1})
            preferences = config.snapshot_config_with_pending(config.ui)
        st.session_state.pop('news_source_audio_percent', None)
        st.session_state['news_source_audio_defaults_version'] = 1
    if "news_source_audio_percent" not in st.session_state:
        saved = preferences.get("news_source_audio_percent", 10)
        try:
            saved = int(saved)
        except (ValueError, TypeError, OverflowError):
            saved = 10
        st.session_state["news_source_audio_percent"] = min(400, max(0, saved))
    source_volume = st.slider(
        "视频原声音量", min_value=0, max_value=400, step=5, format="%d%%",
        key="news_source_audio_percent", disabled=disabled,
        on_change=_news_audio.save_news_preference, args=("news_source_audio_percent",),
        help="默认10%，100%保留原始音量，0%静音。与口播和背景音乐分别调节；没有音轨的视频保持静音。",
    )
    _render_uploaded_source_audio(files, source_volume / 100, disabled=disabled)
    st.caption("裁掉视频自带的上下黑边，保留中间画面；按口播挑选相关镜头并剪切、排序，素材不够长时循环相关片段补齐，原声同步剪辑和循环，三种音量可分别调节。")
    columns = st.columns([1, 1], vertical_alignment="bottom")
    report_date = columns[0].date_input("报道日期", value=date.today(), key="news_upload_date", disabled=disabled)
    signoff = True
    if not rewrite:
        signoff = columns[1].checkbox(f"结尾加“{BRAND}X月X日报道”", value=True, key="news_upload_signoff",
                                      disabled=disabled)
    with st.expander("自定义标题（一般不用填）"):
        title = st.text_input("视频标题", max_chars=40, key="news_upload_title", disabled=disabled,
                              placeholder="留空时根据口播自动生成标题").strip()
    if rewrite:
        st.caption(f"资料{len(script)}字，在「制作选项」可选最长3分钟，标题自动生成。"
                   "图片里的证件、车牌、未打码人脸请先自行打码。")
    else:
        st.caption(f"文案{len(script)}字，按原文配音，最长3分钟；超时请缩短文案。"
                   "图片里的证件、车牌、未打码人脸请先自行打码。")
    return {"title": title, "script": script, "files": files, "date": report_date, "signoff": signoff,
            "rewrite": rewrite, "source_audio_volume": source_volume / 100}


def _start_upload_generation(upload, duration, selected_voice, bgm):
    from PIL import Image
    from app.services import news_uploaded_media, material_upload

    title, script, files, rewrite = upload["title"], upload["script"], upload["files"], upload["rewrite"]
    problem = ("系统组件需要更新，请重启“自动视频”后再试。" if "news_manual_text" not in VideoParams.model_fields else
               "请粘贴至少40字的新闻资料或文稿。" if rewrite and len(script) < 40 else
               "请填写口播文案。" if not rewrite and len(script) < 10 else
               "请上传至少一个新闻视频或图片。" if not files else
               f"视频最多上传 {news_uploaded_media.MAX_UPLOADED_VIDEOS} 段，图片不限张数。"
               if sum(news_uploaded_media.is_video(file.name) for file in files)
               > news_uploaded_media.MAX_UPLOADED_VIDEOS else "")
    if problem:
        st.error(problem)
        return
    try:
        with st.spinner("正在校验视频和图片并提交任务…"):
            materials = news_uploaded_media.stage_uploads(files)
            report_date = upload["date"].isoformat()
            settings = _video_settings(duration, selected_voice, bgm)
            # The narration (rewrite mode), the headline and the cards are
            # prepared by the background task, like an imported article.
            settings.update(video_materials=materials,
                            news_source_audio_volume=upload.get("source_audio_volume", 0.1),
                            news_manual_upload=True, news_manual_rewrite=rewrite, news_manual_text=script,
                            news_manual_signoff=bool(upload["signoff"]))
            if not rewrite:
                settings["news_duration_seconds"] = None
            params = VideoParams(**settings, video_subject=title, video_script="",
                                 news_published_date=report_date)
            task_id = str(uuid4())
            news_jobs.submit_generation(task_id, params, st.session_state.get("news_employee_id", ""))
    except (news.NewsImportError, ValueError, OSError, Image.DecompressionBombError,
            material_upload.MaterialServiceError) as exc:
        st.error(str(exc) if not isinstance(exc, OSError) else "素材无法读取，请换一个完整的视频或图片文件。")
        return
    st.session_state["news_task_id"] = task_id
    st.query_params["news_task"] = task_id
    st.rerun()


def _web_deep_guidance(focus, link, upload):
    from hashlib import sha256
    from app.services.mobile_api import ApiError, _deep_guidance
    from app.services import news_uploaded_media

    user = {"employee_id": st.session_state.get("news_employee_id", "")}
    try:
        guidance = _deep_guidance({"deep_focus": focus, "deep_video_url": link}, user)
    except ApiError as exc:
        raise ValueError(str(exc)) from exc
    if upload is not None:
        try:
            upload.seek(0)
            item, = news_uploaded_media.stage_uploads([upload])
        except Exception as exc:
            raise ValueError("参考视频无法读取，请换一个完整的视频。") from exc
        filename = str(item["url"])
        if not news_uploaded_media.is_video(filename):
            raise ValueError("参考素材必须是视频。")
        guidance["news_deep_video_file"] = filename
        key = "|".join((user["employee_id"], guidance.get("news_deep_context", ""), filename))
        guidance["news_deep_context"] = sha256(key.encode()).hexdigest()
    return guidance


def _start_generation(url, duration, selected_voice, bgm, source_mode="thais", min_images=1, deep=False, deep_inputs=None):
    try:
        with st.spinner("正在提交新闻视频任务…"):
            guidance = _web_deep_guidance(*deep_inputs) if deep and deep_inputs else None
            params = (_deep_video_params(url, selected_voice, bgm, source_mode, guidance) if deep
                      else _video_params(url, duration, selected_voice, bgm, source_mode))
            params.news_min_images = min_images
            task_id = str(uuid4())
            news_jobs.submit_generation(task_id, params, st.session_state.get("news_employee_id", ""))
        st.session_state["news_task_id"] = task_id
        st.session_state["news_selected_feed_url"] = url
        st.query_params["news_task"] = task_id
        st.rerun()
    except (news.NewsImportError, ValueError, OSError) as exc:
        st.error(str(exc))


@st.cache_resource(ttl=300, max_entries=1, show_spinner=False)
def _load_feeds():
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="news-feeds")
    request = pool.submit(news_feed.load_feeds)
    pool.shutdown(wait=False)
    return request


def _feed_date(value):
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo:
            timestamp = timestamp.astimezone(NEWS_TIMEZONE)
        return timestamp.strftime("%m-%d %H:%M")
    except (TypeError, ValueError):
        return ""


def _render_feed_rows(rows, key, duration, selected_voice, bgm, disabled, *, deep=False):
    if not rows:
        st.caption("暂无新闻。")
    for index, row in enumerate(rows):
        with st.container(border=True, key=f"news_article_card_{key}_{index}"):
            title, action = st.columns([5, 1.3], vertical_alignment="center")
            title.markdown(f"{index + 1}. [{row['title']}]({row['url']})")
            recommendation = " · ".join(filter(None, (row.get("topic"), row.get("reason"))))
            if recommendation:
                title.caption(recommendation)
            metadata = " · ".join(filter(None, (row.get("media"), _feed_date(row["date"]))))
            if metadata:
                title.caption(metadata)
            label = "深度制作" if deep else "剪辑这条" if IS_MALAYSIA else "选择文章"
            if action.button(
                label, key=f"news_clip_{key}_{index}",
                disabled=disabled, use_container_width=True,
            ):
                selected = news.validate_news_source_url(row["url"], source_mode="thais")
                st.session_state["news_selected_feed_url"] = selected
                st.session_state["news_feed_blocked_url"] = selected if row.get("can_clip") is False else ""
                st.session_state["news_selected_feed_deep"] = deep
                st.session_state["news_scroll_to_article"] = True
                st.session_state["news_options_expanded"] = True
                st.session_state.pop("news_task_id", None)
                st.query_params.pop("news_task", None)
                st.rerun(scope="app")


def _render_news_feeds(duration=None, selected_voice=None, bgm=None, disabled=False):
    request = _load_feeds()
    polling = not request.done()

    @st.fragment(run_every=1 if polling else 300)
    def section():
        if _load_feeds() is not request or polling and request.done():
            st.rerun(scope="app")
        _render_feed_content(request, duration, selected_voice, bgm, disabled)

    section()


def _render_feed_content(request, duration, selected_voice, bgm, disabled):
    heading, actions = st.columns([5, 1], vertical_alignment="center")
    heading.markdown("**直接选新闻**")
    if actions.button("手动刷新", key="news_refresh_feeds", disabled=disabled or not request.done(), use_container_width=True):
        _load_feeds.clear()
        st.rerun(scope="app")
    if not request.done():
        st.caption("正在加载新闻列表，您可以先粘贴链接开始制作。")
        return
    try:
        feeds = request.result()
    except Exception:
        st.warning("新闻列表暂时无法加载，可以刷新重试，或直接粘贴文章链接。")
        return
    if IS_MALAYSIA:
        st.caption("来自大马中文社 · 文章需至少两张不同且可用的原图才能剪辑。")
        tabs = st.tabs(["推荐关注", "24小时热门", "一周热门", "最新新闻"])
        hot = feeds.get("hot") or {}
        for tab, key, rows, message in zip(
            tabs, ("recommended", "hot_day", "hot_week", "latest"),
            (feeds.get("recommended"), hot.get("day"), hot.get("week"), feeds.get("latest")),
            (feeds.get("recommended_error"), feeds.get("hot_error"), feeds.get("hot_error"), feeds.get("latest_error")),
        ):
            with tab:
                if message:
                    st.caption(message)
                else:
                    _render_feed_rows(rows or [], key, duration, selected_voice, bgm, disabled)
        return
    updated = ""
    if feeds.get("fetched_at"):
        updated = datetime.fromisoformat(feeds["fetched_at"]).astimezone(ZoneInfo("Asia/Bangkok")).strftime("%H:%M:%S")
    st.caption("每5分钟自动更新 · 手动刷新会立即请求主站" + (f" · 上次刷新 {updated}（泰国时间）" if updated else ""))
    recommended, deep_topics, hot, latest, huaren = st.tabs(["推荐关注", "深度分析", "热门新闻", "最新新闻", "华人板块"])
    with recommended:
        st.caption("面向在泰华人与赴泰游客，侧重签证出入境、航班交通、生活消费、中泰交流和文化趣闻。")
        st.caption("结合实用性、时效、热度和题材多样性推荐；制作前继续核对正文和配图。")
        rows = feeds.get("recommended")
        if rows is None:
            # Cached snapshots from an open session can predate this tab.
            from app.services.news_recommendations import recommend_articles

            rows = recommend_articles(feeds)
        if feeds.get("recommended_error"):
            st.warning(feeds["recommended_error"])
        if rows:
            _render_feed_rows(rows, "recommended", duration, selected_voice, bgm, disabled)
        else:
            st.caption("暂时没有合适的推荐，可先查看最新新闻或直接粘贴文章链接。")
    with deep_topics:
        st.caption("政策解读 · 经济观察 · 社会议题 · 案件追踪 · 热点追踪")
        st.caption("从现有新闻中筛选值得展开的议题，展示建议核对的方向；进入制作后检索资料、核对来源，生成2到3分钟的解读视频。")
        rows = feeds.get("deep_topics")
        if rows is None:
            from app.services.news_deep_topics import recommend_deep_topics

            rows = recommend_deep_topics(feeds)
        if feeds.get("deep_topics_error"):
            st.warning(feeds["deep_topics_error"])
        if rows:
            _render_feed_rows(rows, "deep", duration, selected_voice, bgm, disabled, deep=True)
        else:
            st.caption("暂时没有合适的深度选题。可粘贴文章链接并开启深度模式，不用等待推荐。")
    with hot:
        period = st.radio(
            "热榜范围", ["day", "week"], horizontal=True,
            format_func=lambda value: "24小时" if value == "day" else "一周",
            label_visibility="collapsed", key="news_hot_period", disabled=disabled,
        )
        if feeds.get("hot_error"):
            st.warning(feeds["hot_error"])
        else:
            ranking = feeds.get("hot", {})
            try:
                updated = datetime.fromtimestamp(int(ranking["updated_at"]), ZoneInfo("Asia/Bangkok"))
                st.caption(f"沿用 thais.com 热榜顺序 · 榜单更新 {updated:%m-%d %H:%M}（泰国时间）")
            except (KeyError, ValueError, TypeError):
                st.caption("沿用 thais.com 热榜顺序")
            _render_feed_rows(ranking.get(period, []), f"hot_{period}", duration, selected_voice, bgm, disabled)
    with latest:
        st.caption("最新发布的20条新闻 · 泰国时间")
        if feeds.get("latest_error"):
            st.warning(feeds["latest_error"])
        else:
            _render_feed_rows(feeds.get("latest", []), "latest", duration, selected_voice, bgm, disabled)
    with huaren:
        st.caption("华人板块最新文章 · 泰国时间")
        if feeds.get("huaren_error"):
            st.warning(feeds["huaren_error"])
        else:
            _render_feed_rows(feeds.get("huaren", []), "huaren", duration, selected_voice, bgm, disabled)



def _change_source_mode():
    st.session_state["news_article_url"] = ""
    st.session_state.pop("news_selected_feed_url", None)
    st.session_state.pop("news_feed_blocked_url", None)
    if st.session_state.get("news_import_mode") != "script":
        st.query_params.pop("news_review", None)


@st.fragment
def _render_news_create_card(busy, selected_url, previous_source_mode):
    with st.container(border=True, key="news_create_card"):
        st.markdown("**制作新闻视频**")
        source_mode = st.segmented_control(
            "来源模式", ["thais", "wechat", "external", "upload"], default="thais", required=True,
            format_func=lambda mode: {"thais": "中文社模式", "wechat": "公众号模式", "external": "外站新闻",
                                      "upload": "手动上传"}[mode],
            key="news_import_mode", on_change=_change_source_mode, disabled=busy,
        )
        if source_mode != previous_source_mode:
            st.rerun(scope="app")
        upload = None
        deep_mode = False
        if source_mode == "upload":
            upload = _render_upload_input(disabled=busy)
            url = ""
        else:
            url = st.text_input(
                {"wechat": "公众号文章链接", "external": "外站新闻链接"}.get(source_mode, "新闻文章链接"),
                placeholder={"wechat": "如：https://mp.weixin.qq.com/s/文章链接",
                             "external": "如：https://www.siamfocustime.com/816584/"}.get(
                    source_mode, f"粘贴 {SITE_HOST} 的新闻链接" if IS_MALAYSIA else "如：https://thais.com/news-10023/"),
                key="news_article_url",
                disabled=busy,
            ).strip()
            if source_mode == "external":
                st.caption("支持泰文、英文等其他新闻网站：先把原文翻译成中文，再按固定格式撰写口播并注明来源媒体。")
            deep_mode = st.toggle(
                "深度模式：自动全网查来龙去脉，做2到3分钟的解读视频", key="news_deep_mode", disabled=busy,
                help="系统自动搜索相关报道、核对各方说法、梳理时间线，配上原文图、相关旧报道图和时间线/数字图卡，"
                     "一键生成2到3分钟的口播视频，比快讯多用约4到8分钟。")
        deep_inputs = None
        if deep_mode:
            with st.expander("调查方向和参考视频（选填）", expanded=True):
                focus = st.text_area("调查方向或关键词", max_chars=300, disabled=busy,
                                     placeholder="例如：查这项规定什么时候生效")
                video_link = st.text_input("参考视频链接", placeholder="公开 YouTube 视频链接",
                                           disabled=busy)
                reference = st.file_uploader("或上传参考视频（建议不超过3分钟）",
                                             type=["mp4", "mov", "m4v", "webm"], disabled=busy)
                st.caption("参考视频要通过同一事件的现场画面核对才会采用。")
                deep_inputs = (focus, video_link, reference)
        feed_image_blocked = bool(url and url == st.session_state.get("news_feed_blocked_url"))
        if feed_image_blocked:
            st.warning("文章已选入，但尚未核实到两张不同的可用原图，暂不能直接生成。可选择其他新闻，或切换「手动上传」使用自己的素材。")
        elif url and url == selected_url:
            st.caption("文章已选入，生成期间已锁定设置。" if busy else
                       "文章已选入，可先调整音色、倍速和音乐，再点击“一键生成视频”。")
        with st.expander("制作选项", expanded=st.session_state.get("news_options_expanded", False)):
            level_columns = st.columns([1, 1])
            with level_columns[0]:
                render_voice_speed(disabled=busy)
            with level_columns[1]:
                render_voice_volume(disabled=busy)
            columns = st.columns([1, 1])
            with columns[0]:
                if source_mode == "upload" and upload and not upload["rewrite"]:
                    duration = const.NEWS_UPLOAD_MAX_SECONDS
                    st.caption("原样配音 · 最长3分钟")
                else:
                    duration = render_target_duration(source_mode, disabled=busy)
            with columns[1]:
                bgm = render_music_volume(disabled=busy)
            selected_voice, voice_ready = render_voice_controls(
                disabled=busy, show_provider_settings=False
            )
            with st.expander("试听播报声音"):
                render_voice_gallery(disabled=busy)
            with st.expander("试听背景音乐"):
                render_music_gallery(disabled=busy)
        if not voice_ready:
            st.info("配音服务尚未配置，请联系管理员在总后台设置。")
        if st.button(
            "一键生成深度视频（2到3分钟）" if deep_mode else "一键生成视频",
            key="news_generate_video",
            type="primary",
            use_container_width=True,
            disabled=busy or not voice_ready or feed_image_blocked,
        ):
            if source_mode == "upload":
                _start_upload_generation(upload, duration, selected_voice, bgm)
            elif not url:
                st.error("请先在上方粘贴新闻文章链接。")
            else:
                _start_generation(url, duration, selected_voice, bgm, source_mode, deep=deep_mode, deep_inputs=deep_inputs)
        if st.session_state.pop("news_scroll_to_article", False):
            st.html('''<script>(()=>{
              const input=document.querySelector('input[aria-label="新闻文章链接"]');
              if(input){input.scrollIntoView({block:'center',behavior:'smooth'});input.focus({preventScroll:true});}
            })();</script>''', unsafe_allow_javascript=True)


def render_news_workspace():
    # Expire saved selections from the retired integration before rendering.
    if st.session_state.get("news_import_mode") == "radar":
        st.session_state["news_import_mode"] = "thais"
    for key in list(st.session_state):
        if key.startswith("news_radar"):
            st.session_state.pop(key, None)
    if st.session_state.get("news_import_mode") == "script":
        st.session_state["news_import_mode"] = "upload"
    st.query_params.pop("news_review", None)
    st.subheader("新闻视频制作")
    st.caption("文章链接或事件提示，一键制作新闻视频。")
    selected_url = st.session_state.pop("news_selected_feed_url", None)
    selected_deep = st.session_state.pop("news_selected_feed_deep", None)
    if selected_url:
        st.session_state["news_article_url"] = selected_url
        if selected_deep is not None:
            st.session_state["news_deep_mode"] = bool(selected_deep)
        # 按链接自动切换文章来源模式
        st.session_state["news_import_mode"] = news.news_source_mode(selected_url)
    current = st.session_state.get("news_task_id", "")
    if not current and st.query_params.get("news_task"):
        try:
            candidate = str(UUID(st.query_params["news_task"]))
            task_folder = Path(utils.storage_dir("tasks")) / candidate
            if (task_folder / "script.json").is_file() or state.state.get_task(
                candidate
            ):
                st.session_state["news_task_id"] = current = candidate
        except (ValueError, TypeError, AttributeError):
            pass
    generating = _busy(current)
    busy = generating
    _render_busy_lock(generating)
    if current and "news_article_url" not in st.session_state:
        saved = _task_params(current)
        source = saved.get("news_source_url") or (
            state.state.get_task(current) or {}
        ).get("news_source_url")
        if source:
            st.session_state["news_article_url"] = source
            st.session_state.setdefault("news_import_mode", news.news_source_mode(source))
        saved_voice = config.ui.get("news_voice_name") or saved.get("voice_name")
        if saved_voice and "news_voice" not in st.session_state:
            st.session_state["news_voice"] = saved_voice
    source_mode = st.session_state.get("news_import_mode", "thais")
    _render_news_create_card(busy, selected_url, source_mode)
    if st.session_state.get("news_task_id"):
        with st.container(border=True, key="news_result_card"):
            st.markdown("**成片与进度**")
            _render_result(st.session_state["news_task_id"])
    if source_mode == "thais":
        _render_news_feeds(disabled=busy)
    return True


_STEP_ICONS = {"done": ("✓", "#2e9b5f"), "running": ("●", "#713b9e"),
               "failed": ("✕", "#d0453a"), "pending": ("○", "#b3adb9")}
_STEP_STYLE = (
    "<style>.deep-steps{margin:6px 0 10px;padding:10px 12px;border-radius:8px;background:#f7f4fa}"
    ".deep-step{display:flex;gap:8px;align-items:baseline;padding:3px 0;font-size:14px;line-height:1.45}"
    ".deep-icon{width:16px;flex:none;text-align:center;font-weight:700}"
    ".deep-name{flex:none;min-width:150px}"
    ".deep-detail{color:#7a7380;font-size:13px;overflow-wrap:anywhere}"
    "@media (prefers-color-scheme: dark){.deep-steps{background:#2a2530}.deep-detail{color:#b5adbd}}</style>"
)


def _deep_percent(task):
    """Research is the first 30%, the voice/subtitle/render pipeline the rest."""
    from app.services import news_deep

    steps = news_deep.render_steps(task)
    keys = {key for key, _, _ in news_deep.STEPS}
    research = [step for step in steps if step["key"] in keys]
    if not all(step["state"] == "done" for step in research):
        return int(30 * sum(step["state"] == "done" for step in research) / max(1, len(research)))
    return 30 + int(max(0, min(99, int(task.get("progress", 0)))) * 0.7)


def _render_steps(task):
    from app.services import news_deep

    rows = []
    for step in news_deep.render_steps(task):
        icon, color = _STEP_ICONS.get(step["state"], _STEP_ICONS["pending"])
        weight = "600" if step["state"] == "running" else "400"
        name_color = "#2b2233" if step["state"] != "pending" else "#9d97a3"
        detail = escape(str(step.get("detail") or ""))
        rows.append(
            f'<div class="deep-step"><span class="deep-icon" style="color:{color}">{icon}</span>'
            f'<span class="deep-name" style="color:{name_color};font-weight:{weight}">{escape(step["name"])}</span>'
            f'<span class="deep-detail">{detail}</span></div>')
    st.html('<div class="deep-steps">' + "".join(rows) + "</div>" + _STEP_STYLE)


def _render_video_download(task_id, subject, *, output=None):
    title_key = f"news_publication_title_{task_id}"
    if title_key not in st.session_state:
        st.session_state[title_key] = _publication_title(subject)
    title_column, copy_column = st.columns([3, 1])
    with title_column:
        title = st.text_input("发布标题", key=title_key)
    with copy_column:
        st.html(_publication_title_markup(title, task_id, show_title=False), unsafe_allow_javascript=True)
    if output is not None:
        st.download_button(
            "下载新闻视频", output.read_bytes, file_name=f"{BRAND}-新闻视频.mp4",
            mime="video/mp4", key=f"news_download_video_{task_id}", on_click="ignore",
        )


def render_target_duration(source_mode, disabled=False):
    # Apply the new default once to open pages; preserve later manual choices.
    if not disabled and st.session_state.get("news_duration_defaults_version") != 1:
        st.session_state["news_duration"] = 60
        st.session_state["news_manual_duration"] = 60
        st.session_state["news_duration_defaults_version"] = 1
    options = {"script": [30, 45, 60, 90], "upload": [30, 45, 60, const.NEWS_ARTICLE_MAX_SECONDS, const.NEWS_UPLOAD_MAX_SECONDS]}.get(source_mode, [30, 45, 60, 120])
    # Preserve each duration when switching between article and upload modes.
    if source_mode == "upload" and st.session_state.get("news_upload_duration") not in options:
        st.session_state["news_upload_duration"] = 60
    return st.selectbox(
        "目标时长", options, index=options.index(60),
        format_func=lambda value: {120: "2分钟以内", 180: "3分钟以内"}.get(value, f"{value}秒以内"),
        key={"script": "news_manual_duration", "upload": "news_upload_duration"}.get(source_mode, "news_duration"),
        disabled=disabled,
    )


def _render_uploaded_source_audio(files, volume, disabled=False):
    from app.services import news_source_audio, news_uploaded_media, news_audio_mix
    from app.services.material_upload import MaterialServiceError, MaterialUploadError

    videos = [upload for upload in files if news_uploaded_media.is_video(upload.name)]
    if not videos:
        return
    identities = {
        f"{getattr(upload, 'file_id', id(upload))}|{upload.name}": upload
        for upload in videos
    }
    choices = list(identities)
    selected = (st.selectbox('选择试听视频', choices, format_func=lambda key: identities[key].name,
                            key='news_source_preview_selection', disabled=disabled)
                if len(choices) > 1 else choices[0])
    if st.button('试听视频原声', key='news_preview_uploaded_audio', disabled=disabled):
        st.session_state.pop('news_uploaded_audio_preview', None)
        try:
            with st.spinner('正在提取视频原声…'):
                path = news_source_audio.upload_audio(identities[selected])
            st.session_state['news_uploaded_audio_preview'] = {
                'identity': selected, 'path': str(path) if path else None,
            }
        except (ValueError, OSError, MaterialUploadError, MaterialServiceError) as exc:
            st.error(str(exc))
    preview = st.session_state.get('news_uploaded_audio_preview') or {}
    if preview.get('identity') != selected:
        return
    if preview.get('path') is None:
        st.info('这个视频没有音轨，生成时也不会有视频原声。')
        return
    try:
        playback = news_audio_mix.prepare_preview_volume(preview['path'], volume)
        st.caption(f'视频原声 {volume:.0%}，可拖动进度试听；调整上方原声音量后，试听同步更新。')
        st.audio(str(playback), format='audio/mpeg')
    except (OSError, ValueError) as exc:
        st.error(str(exc))


def _render_result_source_audio(task_id):
    from app.services import news_audio_mix
    from app.services.news_reviewed_visuals import SOURCE_AUDIO_FILENAME

    original = Path(utils.task_dir(task_id)) / SOURCE_AUDIO_FILENAME
    if not original.is_file():
        return
    saved = _task_params(task_id).get('news_source_audio_volume', 1)
    try:
        percent = min(400, max(0, round(float(saved) * 20) * 5))
    except (TypeError, ValueError, OverflowError):
        percent = 100
    with st.expander('试听剪辑后的视频原声'):
        percent = st.slider('原声试听音量', min_value=0, max_value=400, value=percent, step=5,
                            format='%d%%', key=f'news_result_original_volume_{task_id}',
                            help='调节这里的试听音量；制作新视频时，在手动上传里设置视频原声音量。')
        st.caption('仅播放剪辑后的视频原声，不含口播和背景音乐，与成片中的剪切、循环位置同步。')
        try:
            playback = news_audio_mix.prepare_preview_volume(original, percent / 100)
            st.audio(str(playback), format='audio/mpeg' if playback.suffix == '.mp3' else 'audio/wav')
        except (OSError, ValueError) as exc:
            st.error(str(exc))


def _deep_video_params(url, selected_voice, bgm, source_mode, guidance=None):
    from app.models import schema

    if "news_deep_focus" not in schema.VideoParams.model_fields:
        importlib.reload(schema)  # a long-running app may hold the older model
    url = news.validate_news_source_url(url, source_mode=source_mode)
    settings = _video_settings(60, selected_voice, bgm)
    settings["news_duration_seconds"] = None  # deep mode sets its own ~2-minute length
    return schema.VideoParams(**settings, video_subject=url, video_script="", news_source_url=url,
                              news_facebook_search=False, news_deep=True, **(guidance or {}))
