"""The third source mode: text -> candidate review -> explicit generation."""

from datetime import date
from html import escape
import importlib
from pathlib import Path

import streamlit as st

from app.services import news_material_review as review

if getattr(review, "_source_mtime", None) != Path(review.__file__).stat().st_mtime_ns:
    # Search has its own preserved registry; generation's queue is never reloaded.
    importlib.reload(review)


def restore():
    if st.session_state.get("news_manual_restored"):
        return
    st.session_state["news_manual_restored"] = True
    identity = st.query_params.get("news_review")
    if not identity:
        return
    owner = st.session_state.get("news_employee_id", "")
    if not owner:
        return
    record = review.get_review(identity, owner)
    if record:
        st.session_state["news_manual_review_id"] = identity
        st.session_state["news_manual_script"] = record.get("input_script", record.get("source_script", record["script"]))
        st.session_state["news_manual_clues"] = record.get("clues", "")
        st.session_state["news_manual_video_links"] = "\n".join(record.get("source_video_urls", []))
        st.session_state["news_manual_event_date"] = date.fromisoformat(record["event_date"]) if record["event_date"] else None
        st.session_state["news_import_mode"] = "script"


def is_searching():
    identity = st.session_state.get("news_manual_review_id")
    owner = st.session_state.get("news_employee_id", "")
    return bool(identity and owner and review.searching(identity, owner))


def render_input(disabled=False):
    script = st.text_area("事件提示或已有文案", height=150, max_chars=2000,
                          placeholder="例如：拉廊府山洪，祖母与3名儿童遇险，查找事故经过及官方救援进展。也可粘贴完整资料；只提供视频时可留空。",
                          key="news_manual_script", disabled=disabled).strip()
    _render_video_links(disabled)
    st.caption("系统查资料、核对前因后果并整理90秒内口播。自动优先选视频，排除广告和不适合剪辑的画面。")
    with st.expander("补充查找线索"):
        st.text_area("补充文字线索（可选）", height=110, max_chars=1000, key="news_manual_clues", disabled=disabled,
                     placeholder="例如：涉事人姓名、地点、事件关键词、已知背景、想查清的后续，或参考报道链接。")
        st.caption("线索帮助定位报道，未经来源核实的内容不会补写成事实。视频帖子描述按发布者说法核对。")
        st.date_input("事件日期（可选）", value=None, key="news_manual_event_date", disabled=disabled,
                      help="填写事件日期可减少旧闻混入；这不是自动添加到口播里的报道日期。")
    return script


def _render_video_links(disabled=False):
    st.html('<style>.st-key-news_manual_video_links textarea{color:#30263c!important;'
            '-webkit-text-fill-color:#30263c!important;opacity:1!important}'
            '.st-key-news_manual_video_links textarea::placeholder{color:#8a8590!important;'
            '-webkit-text-fill-color:#8a8590!important;opacity:1!important}</style>')
    if not disabled:
        st.text_area("视频链接（可选）", height=85, max_chars=1500, key="news_manual_video_links",
                     placeholder="粘贴X、Facebook、TikTok具体视频帖子链接，每行一条，最多3条。")
        return
    # Keep the user's input separate from whichever source the editor is
    # currently fetching; replacing the widget must not erase that input.
    original = st.session_state.get("news_manual_video_links", "")
    st.session_state["news_manual_video_links"] = original
    identity = st.session_state.get("news_manual_review_id")
    owner = st.session_state.get("news_employee_id", "")

    @st.fragment(run_every=1)
    def current_source():
        record = review.get_review(identity, owner) if identity and owner else None
        value = (record or {}).get("current_source_url") or original
        st.html('<div class="news-current-source"><div class="news-current-source-label">当前提取链接</div>'
                '<div role="textbox" aria-label="当前提取链接" aria-readonly="true" class="news-current-source-value">'
                + escape(value or "正在查找相关新闻与视频链接…") + '</div></div><style>'
                '.news-current-source-label{color:#41384b;font-size:14px;margin-bottom:8px}'
                '.news-current-source-value{min-height:85px;box-sizing:border-box;padding:14px;'
                'border:1px solid #dedbd7;border-radius:6px;background:#f6f5f7;color:#30263c;'
                '-webkit-text-fill-color:#30263c;opacity:1;white-space:pre-wrap;overflow-wrap:anywhere;'
                'font-size:15px;line-height:1.5}</style>')
    current_source()


def _render_search_status(identity, owner):
    @st.fragment(run_every=1)
    def status():
        record = review.get_review(identity, owner)
        from app.ui import news
        task_id = (record or {}).get("generation_task_id")
        if task_id:
            st.session_state["news_manual_followed_task"] = task_id
            st.session_state["news_task_id"] = task_id
            if st.query_params.get("news_task") != task_id:
                st.query_params["news_task"] = task_id
            if not news._busy(task_id):
                st.rerun(scope="app")
            news._render_busy_lock(True)
            news._render_result(task_id, inline=True)
            return
        if not record or not review.searching(identity, owner):
            st.rerun(scope="app")
        percent = min(100, max(0, record.get("percent", 0)))
        news._render_generation_progress(int(percent * .45) if record.get("auto_requested") else percent,
                                         "生成进度" if record.get("auto_requested") else "素材查找进度")
        st.caption(record["phase"])
        if st.button("取消查找", key="news_manual_cancel_search"):
            review.cancel_search(identity, owner)
            st.rerun(scope="app")
        if record.get("logs"):
            with st.expander("素材查找日志"):
                st.code("\n".join(record["logs"][-15:]), language=None)
    status()


def render_actions(script, duration, selected_voice, voice_ready, settings_factory, generating=False):
    owner = st.session_state.get("news_employee_id", "")
    identity = st.session_state.get("news_manual_review_id")
    record = review.get_review(identity, owner) if identity and owner else None
    if record and st.query_params.get("news_review") != identity:
        st.query_params["news_review"] = identity
    task_id = record.get("generation_task_id") if record else None
    if task_id and st.session_state.get("news_manual_followed_task") != task_id:
        st.session_state["news_manual_followed_task"] = task_id
        st.session_state["news_task_id"] = task_id
        st.query_params["news_task"] = task_id
        st.rerun(scope="app")
    running = bool(record and review.searching(identity, owner))
    clues = st.session_state.get("news_manual_clues", "").strip()
    video_links = st.session_state.get("news_manual_video_links", "")
    event_date = st.session_state.get("news_manual_event_date")
    source_changed = False
    if record:
        try:
            links = review.source_video_urls(video_links)
            source_changed = record.get("input_digest", record["digest"]) != review.script_digest(review.input_text(script, links))
            source_changed = source_changed or record.get("clues", "") != clues or record.get("source_video_urls", []) != links
        except ValueError:
            source_changed = True
        source_changed = source_changed or record["event_date"] != (str(event_date) if event_date else "")
    researched = bool(record and record.get("research_version") == review.CASE_REVIEW_VERSION)
    draft_key = "news_manual_draft_" + str(identity)
    draft = st.session_state.get(draft_key, record["script"]) if researched else script
    try:
        changed = source_changed or bool(record and record["digest"] != review.script_digest(draft))
    except ValueError:
        changed = True
    candidates = record.get("candidates", []) if researched and not changed else []
    modes = review.editing_modes(candidates)
    edit_mode = None
    if "视频剪辑" in modes:
        key = "news_manual_edit_mode"
        if st.session_state.get(key) not in modes:
            st.session_state[key] = "混合剪辑" if "混合剪辑" in modes else modes[0]
        edit_mode = st.radio("剪辑方式", modes, horizontal=True, key=key, disabled=generating or running)
    elif modes:
        edit_mode = "图文剪辑"
        st.caption("图文剪辑 · 没有适合的视频，已自动使用审核通过的图片。")
    generate = st.button("一键生成", key="news_manual_generate", type="primary", use_container_width=True,
                         disabled=generating or running or not voice_ready)
    if generate:
        try:
            request = {"owner": owner, "settings": settings_factory(duration, selected_voice), "edit_mode": edit_mode}
            if record and researched and not changed and record["status"] == "ready":
                review.submit_automatic_generation(record, request)
            else:
                reuse_draft = researched and not source_changed
                identity = review.start_search(draft if reuse_draft else script, owner, event_date,
                                               research=not reuse_draft, previous_review=identity if reuse_draft else None,
                                               clues=clues, video_links=video_links, generation_request=request)
                st.session_state["news_manual_review_id"] = identity
                st.query_params["news_review"] = identity
            st.rerun(scope="app")
        except (ValueError, OSError) as exc:
            st.error(str(exc))
    if running:
        _render_search_status(identity, owner)
        return
    if not record:
        return
    if record["status"] in {"failed", "cancelled"}:
        st.info(record["phase"])
    if changed:
        st.caption("输入已修改，点一键生成时会按新内容重新核对。")
    if not researched:
        return
    with st.expander("口播与资料详情"):
        st.text_area("口播文案（可选修改）", value=record["script"], height=180, max_chars=2000,
                     key=draft_key, disabled=generating)
        st.caption(f"共{len(draft)}字 · 90秒以内；资料不足时保持简短，不凑时长。")
        for source in record.get("background_sources", []):
            st.write(source["title"] + " · " + (source.get("date") or "发布日期未核实"))
            st.link_button("查看来源", source["url"], disabled=generating)
        for unknown in record.get("unknowns", []):
            st.caption("未采用：" + unknown)
        if record.get("source_video_failures"):
            st.caption(f"{len(record['source_video_failures'])}条所提供的视频链接无法公开读取，未采用其中内容。")
        st.caption(f"排除广告、无关或不适合剪辑的素材 {record.get('excluded', 0)} 条；无法读取或日期不符 {record.get('unreadable', 0)} 条。")
        approved = [row for row in record.get("candidates", []) if row["review"] == "same_event"]
        st.caption(f"系统选材：{sum(row['kind']=='video' for row in approved)}条视频、{sum(row['kind']=='image' for row in approved)}张图片。制作前会再次终审。")
        for row in approved[:4]:
            with st.container(border=True):
                picture, details = st.columns([1, 2])
                picture.image(row["poster"], use_container_width=True)
                details.write(row["title"])
                details.caption(row["platform"] + " · " + row["reason"])
                details.link_button("原始来源", row["source_url"], disabled=generating)
