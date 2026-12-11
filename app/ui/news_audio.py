"""Voice choices, local provider settings and explicit, cached auditions."""

from hashlib import sha256
import math
import importlib
from pathlib import Path
import re

import streamlit as st

from app.config import config
from app.services import doubao_tts, news, voice, news_audio_mix
from app.services.doubao_news_voices import VIETNAMESE_PREVIEW_TEXT, qualified_voice as doubao_voice
from app.utils import utils
from app.ui import news_voice_catalog as _voice_catalog

# Keep existing web sessions in sync without restarting active render workers.
importlib.reload(_voice_catalog)
from app.ui.news_voice_catalog import (
    DEFAULT_NEWS_VOICE, ELEVENLABS_NEWS_VOICES, NEWS_VOICE_CANDIDATES, NEWS_VOICE_DEFAULTS_VERSION,
    elevenlabs_voice, qualified_voice,
)

VOICES = {
    "沉稳男声 · 云健": "zh-CN-YunjianNeural-Male",
    "新闻男声 · 云扬": "zh-CN-YunyangNeural-Male",
    "清晰女声 · 晓晓": "zh-CN-XiaoxiaoNeural-Female",
    "华语女声 · 晓臻（台湾口音）": "zh-TW-HsiaoChenNeural-Female",
    "华语男声 · 云哲（台湾口音）": "zh-TW-YunJheNeural-Male",
    "MiniMax · 新闻主播": "minimax:Chinese (Mandarin)_News_Anchor",
    "MiniMax · 男声播音员": "minimax:Chinese (Mandarin)_Male_Announcer",
    "MiniMax · 沉稳精英": "minimax:Chinese (Mandarin)_Reliable_Executive",
    "MiniMax · 成熟女声": "minimax:Chinese (Mandarin)_Mature_Woman",
    "MiniMax · 睿智女声": "minimax:Chinese (Mandarin)_Wise_Women",
}
VOICES.update(
    {
        f"MiniMax · {item['number']}号 {item['name']}": qualified_voice(item)
        for item in NEWS_VOICE_CANDIDATES
    }
)
VOICES.update({f"ElevenLabs · {item['code']} {item['name']}": elevenlabs_voice(item)
               for item in ELEVENLABS_NEWS_VOICES})
PUBLIC_PROVIDERS = {"MiniMax": "minimax", "ElevenLabs": "elevenlabs"}
if doubao_tts.is_enabled():
    PUBLIC_PROVIDERS["豆包"] = "doubao"
OFFICIAL_VOICE_DEMOS = {
    "minimax:Chinese (Mandarin)_Reliable_Executive": "https://filecdn.minimax.chat/public/89956d48-f0d7-49c7-98a0-4dfb1aee0dbe.mp3",
    "minimax:Chinese (Mandarin)_Mature_Woman": "https://filecdn.minimax.chat/public/63e8ebff-5a36-488d-b6e2-87f6a1094f2a.mp3",
}
SERVICES = {
    "免费标准音色": "edge",
    "MiniMax 高清配音（付费）": "minimax",
    "ElevenLabs 专业配音（付费）": "elevenlabs",
}
if "豆包" in PUBLIC_PROVIDERS:
    SERVICES["豆包"] = "doubao"
VOICE_PREVIEW_TEXT = (
    "泰国气象厅将南部强降雨预报影响期，延长至10月27日。"
    "气象厅提醒，民众应防范突发洪水和山体滑坡。泰国中文社10月22日报道。"
)
DEFAULT_NEWS_VOICE_RATE = 1.05
DEFAULT_NEWS_VOICE_VOLUME_PERCENT = 150
NEWS_AUDIO_DEFAULTS_VERSION = 1


def voice_identity(selection):
    return VOICES.get(selection, selection)


def voice_rate(selection=None):
    value = st.session_state.get(
        "news_voice_rate",
        config.snapshot_config_with_pending(config.ui).get("news_voice_rate", DEFAULT_NEWS_VOICE_RATE),
    )
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return DEFAULT_NEWS_VOICE_RATE
    return min(1.5, max(0.8, rate)) if math.isfinite(rate) else DEFAULT_NEWS_VOICE_RATE


def voice_volume():
    value = st.session_state.get(
        "news_voice_volume_percent",
        config.snapshot_config_with_pending(config.ui).get(
            "news_voice_volume_percent", DEFAULT_NEWS_VOICE_VOLUME_PERCENT
        ),
    )
    try:
        percent = float(value)
    except (TypeError, ValueError):
        percent = DEFAULT_NEWS_VOICE_VOLUME_PERCENT
    if not math.isfinite(percent):
        percent = DEFAULT_NEWS_VOICE_VOLUME_PERCENT
    return min(400, max(50, percent)) / 100


def _provider(identity):
    return (
        identity.split(":", 1)[0]
        if (identity or "").startswith(("minimax:", "elevenlabs:", "doubao:"))
        else "edge"
    )


def _persist(section, values):
    current = config.snapshot_config_with_pending(section)
    changed = {key: value for key, value in values.items() if current.get(key) != value}
    if changed:
        config.update_config_values_nonblocking(section, changed)
        config.try_save_config()


def save_news_preference(key, config_key=None):
    _persist(config.ui, {config_key or key: st.session_state[key]})


def _apply_voice_default():
    """Migrate once; subsequent manual choices and fresh sessions keep their choice."""
    preferences = config.snapshot_config_with_pending(config.ui)
    needs_migration = preferences.get("news_voice_defaults_version") != NEWS_VOICE_DEFAULTS_VERSION
    saved = DEFAULT_NEWS_VOICE if needs_migration else voice_identity(
        preferences.get("news_voice_name") or DEFAULT_NEWS_VOICE
    )
    if _provider(saved) == "doubao" and "豆包" not in SERVICES:
        saved = DEFAULT_NEWS_VOICE
    if needs_migration:
        _persist(config.ui, {"news_voice_name": saved,
                            "news_voice_defaults_version": NEWS_VOICE_DEFAULTS_VERSION})
    if st.session_state.get("news_voice_defaults_version") != NEWS_VOICE_DEFAULTS_VERSION:
        st.session_state["news_voice"] = saved
        st.session_state["news_tts_service"] = next(
            label for label, provider in SERVICES.items() if provider == _provider(saved)
        )
        st.session_state.pop("news_preview_voice_name", None)
        st.session_state["news_voice_defaults_version"] = NEWS_VOICE_DEFAULTS_VERSION


def _voice_label(candidate):
    code = candidate.get("code") or f"{candidate['number']}号"
    return f"{code} · {candidate['name']}"


def _ordered_candidates():
    return sorted(NEWS_VOICE_CANDIDATES, key=lambda item: (
        qualified_voice(item) != DEFAULT_NEWS_VOICE,
        not item.get("shortlisted", False), item["number"],
    ))


def _elevenlabs_label(item):
    return f"{item['code']} · {item['name']}"


def _provider_choices(provider):
    if provider == "doubao":
        return {doubao_voice(item): _voice_label(item) for item in doubao_tts.news_voices()}
    if provider == "elevenlabs":
        return {elevenlabs_voice(item): _elevenlabs_label(item) for item in ELEVENLABS_NEWS_VOICES}
    return {qualified_voice(item): _voice_label(item) for item in _ordered_candidates()}


def _provider_ready(provider):
    if provider == "doubao":
        return doubao_tts.is_enabled()
    if provider == "minimax":
        return bool(voice.get_minimax_tts_api_key())
    if provider == "elevenlabs":
        return bool(voice.get_elevenlabs_api_key())
    return True


def render_voice_speed(disabled=False):
    # Apply the requested new defaults once, including already-open pages.
    # Later manual speed changes retain the existing saved-preference behavior.
    preferences = config.snapshot_config_with_pending(config.ui)
    if preferences.get("news_audio_defaults_version") != NEWS_AUDIO_DEFAULTS_VERSION:
        _persist(config.ui, {"news_voice_rate": DEFAULT_NEWS_VOICE_RATE,
                            "news_audio_defaults_version": NEWS_AUDIO_DEFAULTS_VERSION})
    if st.session_state.get("news_audio_defaults_version") != NEWS_AUDIO_DEFAULTS_VERSION:
        st.session_state.pop("news_voice_rate", None)
        st.session_state["news_audio_defaults_version"] = NEWS_AUDIO_DEFAULTS_VERSION
    if "news_voice_rate" not in st.session_state:
        st.session_state["news_voice_rate"] = voice_rate()
    return st.slider(
        "口播倍速",
        min_value=0.8,
        max_value=1.5,
        step=0.05,
        format="%.2f倍",
        key="news_voice_rate",
        on_change=save_news_preference,
        args=("news_voice_rate",),
        disabled=disabled,
        help="调好后自动保存。试听和正式配音使用此语速，字幕自动跟随配音。",
    )


def render_voice_volume(disabled=False):
    if "news_voice_volume_percent" not in st.session_state:
        st.session_state["news_voice_volume_percent"] = int(round(voice_volume() * 100))
    percent = st.slider(
        "口播音量", min_value=50, max_value=400, step=5, format="%d%%",
        key="news_voice_volume_percent", disabled=disabled,
        on_change=save_news_preference, args=("news_voice_volume_percent",),
        help="100%为原始音量。调好后自动保存，试听当前声音和新生成视频使用此音量。",
    )
    return percent / 100


def _key_input(label, section, widget_key, disabled):
    effective = str(section.get("api_key", "") or "").strip()
    if not st.session_state.get(widget_key) and effective:
        st.session_state[widget_key] = effective
    entered = st.text_input(
        label, type="password", key=widget_key, disabled=disabled
    ).strip()
    if entered and entered != effective:
        _persist(section, {"api_key": entered})
    return bool(entered or effective)


def voice_preview_text(selection):
    parts = voice_identity(selection).split(":", 2)
    if parts[0] == "doubao" and len(parts) > 1 and doubao_tts.is_vietnamese_clone(parts[1]):
        return VIETNAMESE_PREVIEW_TEXT
    return VOICE_PREVIEW_TEXT


def voice_preview_path(selection, rate=None):
    name = voice_identity(selection)
    provider = _provider(name)
    settings = (
        config.minimax_tts
        if provider == "minimax"
        else config.elevenlabs
        if provider == "elevenlabs"
        else {}
    )
    model = str(settings.get("model_id", ""))
    identity = sha256(
        f"{name}|{voice_rate(name) if rate is None else rate}|{model}|{voice_preview_text(name)}".encode()
    ).hexdigest()
    return (
        Path(utils.storage_dir("news_voice_previews", create=True)) / f"{identity}.mp3"
    )


def _fix_news_voice(identity):
    allowed = {qualified_voice(item) for item in NEWS_VOICE_CANDIDATES}
    allowed |= {elevenlabs_voice(item) for item in ELEVENLABS_NEWS_VOICES}
    if identity not in allowed:
        raise ValueError("音色不在候选列表中。")
    st.session_state["news_voice"] = identity
    st.session_state["news_tts_service"] = next(
        label for label, provider in SERVICES.items() if provider == _provider(identity))
    st.session_state["news_public_provider"] = next(
        label for label, provider in PUBLIC_PROVIDERS.items() if provider == _provider(identity))
    st.session_state["news_preview_voice_name"] = identity
    _persist(config.ui, {"news_voice_name": identity})


def render_voice_gallery(disabled=False):
    _apply_voice_default()
    selected = voice_identity(
        st.session_state.get("news_voice") or config.ui.get("news_voice_name", "")
    )
    current = next(
        (item for item in NEWS_VOICE_CANDIDATES if qualified_voice(item) == selected),
        None,
    )
    if current:
        st.success(f"当前固定：{_voice_label(current)}")
    st.caption(
        f"同一段新闻稿，{voice_rate():g}倍速，不加音乐。播放不会更换默认声音，点“固定使用”后才保存。"
    )
    st.caption("这里为原始音量示例；调整音量后，可点“试听当前声音”检查效果。")
    genders = ("女声", "男声", "ElevenLabs")
    tabs = st.tabs([f"MiniMax {gender} · {sum(item['gender'] == gender for item in NEWS_VOICE_CANDIDATES)}个"
                    for gender in genders[:2]] + [f"ElevenLabs · {len(ELEVENLABS_NEWS_VOICES)}个"])
    for tab, gender in zip(tabs, genders):
        with tab:
            if gender == "ElevenLabs":
                ready = _provider_ready("elevenlabs")
                candidates = list(ELEVENLABS_NEWS_VOICES)
                st.caption("ElevenLabs 付费音色（v3），需付费套餐；在总后台填写 ElevenLabs Key 后可生成试听。")
            else:
                ready = _provider_ready("minimax")
                candidates = [
                    item for item in _ordered_candidates() if item["gender"] == gender
                ]
            columns = st.columns(2)
            for index, item in enumerate(candidates):
                with columns[index % 2]:
                    with st.container(border=True):
                        identity = (elevenlabs_voice(item) if gender == "ElevenLabs"
                                    else qualified_voice(item))
                        label = _elevenlabs_label(item) if gender == "ElevenLabs" else _voice_label(item)
                        st.markdown(f"**{label}**" + (f"（{item['gender']}）" if gender == "ElevenLabs" else ""))
                        st.caption(item["description"])
                        if item.get("designed") and not item.get("activated"):
                            st.caption("设计音色首次正式合成另收3美元/款；已保存的试听可直接播放。")
                        preview = voice_preview_path(identity)
                        if preview.is_file():
                            st.audio(str(preview), format="audio/mpeg")
                        elif st.button(
                            f"生成{voice_rate():g}倍速试听",
                            key=f"news_gallery_preview_{gender}_{item['number']}",
                            disabled=disabled or not ready,
                        ):
                            with st.spinner("正在生成试听…"):
                                with config.try_runtime_config_lock() as acquired:
                                    try:
                                        cues = (
                                            voice.tts(
                                                VOICE_PREVIEW_TEXT,
                                                identity,
                                                voice_rate(identity),
                                                str(preview),
                                            )
                                            if acquired
                                            else None
                                        )
                                    except voice.SpeechSynthesisError as exc:
                                        st.error(str(exc))
                                        cues = None
                                if cues and preview.is_file():
                                    st.audio(str(preview), format="audio/mpeg")
                                else:
                                    st.error("试听暂未生成，请稍后重试。")
                        st.button(
                            f"固定使用{item.get('code') or str(item['number']) + '号'}",
                            key=f"news_fix_voice_{gender}_{item['number']}",
                            on_click=_fix_news_voice,
                            args=(identity,),
                            disabled=disabled,
                            type="primary" if identity == selected else "secondary",
                        )


def _render_preview(selection, disabled, ready):
    preview_path = voice_preview_path(selection)
    if st.button(
        "试听当前声音", disabled=disabled or not ready, key="news_preview_voice"
    ):
        try:
            if not preview_path.is_file():
                with st.spinner("正在生成约15秒的声音试听…"):
                    with config.try_runtime_config_lock() as acquired:
                        if not acquired:
                            raise news.NewsImportError(
                                "系统正在处理其他任务，请稍后试听。"
                            )
                        cues = voice.tts(
                            voice_preview_text(selection),
                            voice_identity(selection),
                            voice_rate(selection),
                            str(preview_path),
                        )
                    if not cues or not preview_path.is_file():
                        raise news.NewsImportError(
                            "试听生成失败，请检查配音服务的Key、余额和连接。"
                        )
            st.session_state["news_preview_voice_name"] = voice_identity(selection)
        except (news.NewsImportError, voice.SpeechSynthesisError, OSError) as exc:
            st.error(str(exc))
    if (
        st.session_state.get("news_preview_voice_name") == voice_identity(selection)
        and preview_path.is_file()
    ):
        try:
            playback = news_audio_mix.prepare_preview_volume(preview_path, voice_volume())
            st.caption(f"当前口播音量 {voice_volume():.0%}，不含背景音乐")
            st.audio(str(playback), format="audio/mpeg")
        except (OSError, ValueError) as exc:
            st.error(str(exc))


def _change_public_voice_provider():
    provider = PUBLIC_PROVIDERS[st.session_state["news_public_provider"]]
    saved = voice_identity(config.snapshot_config_with_pending(config.ui).get("news_voice_name") or "")
    choices = _provider_choices(provider)
    selection = saved if _provider(saved) == provider else next(iter(choices))
    st.session_state["news_voice"] = selection
    save_news_preference("news_voice", "news_voice_name")


def _render_public_voice_controls(disabled=False):
    saved = voice_identity(
        st.session_state.get("news_voice")
        or config.snapshot_config_with_pending(config.ui).get("news_voice_name", DEFAULT_NEWS_VOICE)
    )
    if st.session_state.get("news_public_provider") not in PUBLIC_PROVIDERS:
        st.session_state["news_public_provider"] = (
            next((label for label, provider in PUBLIC_PROVIDERS.items() if provider == _provider(saved)), "MiniMax")
        )
    provider = PUBLIC_PROVIDERS[st.radio(
        "配音服务", list(PUBLIC_PROVIDERS), horizontal=True, key="news_public_provider",
        on_change=_change_public_voice_provider,
        disabled=disabled,
    )]
    choices = _provider_choices(provider)
    if _provider(saved) != provider:
        saved = next(iter(choices))
    if saved not in choices:
        choices[saved] = next(
            (label for label, identity in VOICES.items() if identity == saved), saved
        )
    if st.session_state.get("news_voice") not in choices:
        st.session_state["news_voice"] = saved
    selection = st.selectbox(
        "新闻播报声音",
        list(choices),
        format_func=choices.get,
        key="news_voice",
        on_change=save_news_preference,
        args=("news_voice", "news_voice_name"),
        disabled=disabled,
    )
    candidate = next((item for item in NEWS_VOICE_CANDIDATES if qualified_voice(item) == selection), None)
    if candidate and candidate.get("designed") and not candidate.get("activated"):
        st.caption("此为设计音色，首次正式合成另收3美元/款，之后按口播字数计费。")
    provider = _provider(selection)
    ready = _provider_ready(provider)
    if not ready:
        st.info("配音服务尚未配置，请联系管理员。")
    _render_preview(selection, disabled, ready)
    return selection, ready


def render_voice_controls(disabled=False, show_provider_settings=True):
    _apply_voice_default()
    if not show_provider_settings:
        return _render_public_voice_controls(disabled)
    saved = voice_identity(
        st.session_state.get("news_voice")
        or config.snapshot_config_with_pending(config.ui).get("news_voice_name", DEFAULT_NEWS_VOICE)
    )
    if "news_tts_service" not in st.session_state:
        provider = _provider(saved)
        st.session_state["news_tts_service"] = next(
            label for label, value in SERVICES.items() if value == provider
        )
    service_label = st.selectbox(
        "配音服务", list(SERVICES), key="news_tts_service", disabled=disabled
    )
    provider = SERVICES[service_label]
    choices = {
        identity: label
        for label, identity in VOICES.items()
        if _provider(identity) == provider
    }
    ready = True
    if provider == "minimax":
        choices = {
            qualified_voice(item): _voice_label(item)
            for item in _ordered_candidates()
        }
        if saved.startswith("minimax:") and saved not in choices:
            choices[saved] = next(
                (label for label, name in VOICES.items() if name == saved), saved
            )
        ready = _key_input(
            "MiniMax API Key（仅保存在本机）",
            config.minimax_tts,
            "news_minimax_key",
            disabled,
        )
        endpoint = voice.get_minimax_tts_endpoint()
        regions = {
            "国际区": voice.MINIMAX_TTS_GLOBAL_URL,
            "中国区": voice.MINIMAX_TTS_CN_URL,
        }
        region = st.selectbox(
            "Key所属区域",
            list(regions),
            index=1 if "minimaxi.com" in endpoint else 0,
            key="news_minimax_region",
            disabled=disabled,
        )
        model_labels = {
            "speech-2.8-hd": "高清音质 · Speech 2.8 HD",
            "speech-2.8-turbo": "快速音质 · Speech 2.8 Turbo",
        }
        saved_model = config.minimax_tts.get("model_id", "speech-2.8-hd")
        if saved_model not in model_labels:
            model_labels[saved_model] = saved_model
        model = st.selectbox(
            "配音音质",
            list(model_labels),
            index=list(model_labels).index(saved_model),
            format_func=model_labels.get,
            key="news_minimax_model",
            disabled=disabled,
        )
        _persist(config.minimax_tts, {"base_url": regions[region], "model_id": model})
        st.link_button("MiniMax官方音色体验", "https://www.minimax.io/audio")
    elif provider == "elevenlabs":
        ready = _key_input(
            "ElevenLabs API Key（仅保存在本机）",
            config.elevenlabs,
            "news_elevenlabs_key",
            disabled,
        )
        labels = {
            "eleven_v3": "表现力 · Eleven v3",
            "eleven_v4": "最新 · Eleven v4",
            "eleven_multilingual_v2": "多语言稳定版",
            "eleven_flash_v2_5": "快速版 · Flash 2.5",
        }
        model = st.selectbox(
            "配音音质",
            list(labels),
            index=list(labels).index(config.elevenlabs.get("model_id"))
            if config.elevenlabs.get("model_id") in labels
            else list(labels).index("eleven_v4"),
            format_func=labels.get,
            key="news_elevenlabs_model",
            disabled=disabled,
        )
        _persist(config.elevenlabs, {"model_id": model})
        st.link_button(
            "试听官方中文音色库",
            "https://elevenlabs.io/text-to-speech/mandarin-chinese",
        )
        if st.button("读取我的收藏音色", disabled=disabled or not ready):
            with st.spinner("正在读取音色…"):
                st.session_state["news_elevenlabs_voices"] = (
                    voice.get_elevenlabs_voices(voice.get_elevenlabs_api_key())
                )
        choices = _provider_choices("elevenlabs")
        choices.update({
            identity: identity.split(":", 2)[-1]
            for identity in st.session_state.get("news_elevenlabs_voices", [])
        })
        manual = st.text_input(
            "也可直接填写Voice ID",
            value=str(config.elevenlabs.get("news_voice_id", "")),
            key="news_elevenlabs_voice_id",
            disabled=disabled,
        ).strip()
        if manual and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", manual):
            choices[f"elevenlabs:{manual}:自定义音色"] = "自定义音色"
            _persist(config.elevenlabs, {"news_voice_id": manual})
        if saved.startswith("elevenlabs:"):
            choices.setdefault(saved, saved.split(":", 2)[-1])
        st.caption("在官方音色库试听并收藏后，点击读取收藏音色。")
    if provider == "doubao":
        choices = _provider_choices(provider)
        ready = _provider_ready(provider)
    if provider != "edge":
        st.caption("付费试听由所选服务计费；重复播放已生成的试听不会再次合成。")
        if not ready:
            st.info("请在这里填写这家语音服务的Key。Moonshot文案Key不能用于付费配音。")
    if voice_identity(st.session_state.get("news_voice", "")) not in choices:
        st.session_state["news_voice"] = (
            saved if saved in choices else next(iter(choices), None)
        )
    elif st.session_state.get("news_voice") in VOICES:
        st.session_state["news_voice"] = voice_identity(st.session_state["news_voice"])
    selection = st.selectbox(
        "新闻播报声音",
        list(choices),
        format_func=choices.get,
        key="news_voice",
        on_change=save_news_preference,
        args=("news_voice", "news_voice_name"),
        disabled=disabled,
    )
    ready = ready and bool(selection)
    if selection:
        if selection in OFFICIAL_VOICE_DEMOS:
            st.caption(
                f"官方音色原速示例；成片会使用你的新闻稿，按{voice_rate(selection):g}倍速播报。"
            )
            st.audio(OFFICIAL_VOICE_DEMOS[selection], format="audio/mpeg")
        _render_preview(selection, disabled, ready)
    return selection, ready
