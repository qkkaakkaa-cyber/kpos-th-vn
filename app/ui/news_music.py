"""Choose automatic topic music or audition and fix a manual soundtrack."""

from pathlib import Path

import streamlit as st

from app.config import config
from app.services import bgm
from app.services.news_music import DEFAULT_NEWS_BGM_PERCENT, MAX_NEWS_BGM_PERCENT, clamp_news_bgm_volume
from app.ui.news_audio import save_news_preference

NEWS_MUSIC = {
    "user-news-krasnoshchok-607255.mp3": {
        "label": "1号 · News Breaking News · Krasnoshchok",
        "author": "Krasnoshchok",
        "source": "",
    },
    "user-news-paulyudin-494566.mp3": {
        "label": "2号 · Breaking News A · PaulYudin",
        "author": "PaulYudin",
        "source": "",
    },
    "user-news-paulyudin-114949.mp3": {
        "label": "3号 · Breaking News B · PaulYudin",
        "author": "PaulYudin",
        "source": "",
    },
    "user-news-alex-morgan-575875.mp3": {
        "label": "4号 · News Intro Headline · Alex Morgan",
        "author": "Alex Morgan",
        "source": "",
    },
    "user-garage-alex-morgan-601099.mp3": {
        "label": "5号 · Garage Music · Alex Morgan",
        "author": "Alex Morgan",
        "source": "",
    },
    "news-daily-report.mp3": {
        "label": "日常新闻 · News Background",
        "author": "SigmaMusicArt",
        "source": "https://pixabay.com/music/corporate-news-news-background-520540/",
    },
    "news-thinking-report.mp3": {
        "label": "时事报道 · Thinking Time Report",
        "author": "Sonican",
        "source": "https://pixabay.com/music/upbeat-broadcast-news-thinking-time-report-291259/",
    },
    "news-tech-flash.mp3": {
        "label": "快讯节奏 · Tech Flash",
        "author": "Sonican",
        "source": "https://pixabay.com/music/upbeat-tech-flash-broadcast-news-loop-308423/",
    },
    "user-douyin-7714104699751064740.mp3": {
        "label": "舍乐 · 赠我一场古时梦",
        "author": "舍乐",
        "source": "https://www.douyin.com/video/7714104699751064740",
        "source_label": "抖音原帖",
    },
    "user-douyin-7713616556810559153.mp3": {
        "label": "夏天✨ · 梅花谣",
        "author": "夏天✨",
        "source": "https://www.douyin.com/video/7713616556810559153",
        "source_label": "抖音原帖",
    },
    "user-bgm-edfd7ef2-01.mp3": {"label": "音乐 1", "author": "用户提供", "source": ""},
    "user-bgm-edfd7ef2-02.mp3": {"label": "音乐 2", "author": "用户提供", "source": ""},
    "user-bgm-edfd7ef2-03.mp3": {"label": "音乐 3", "author": "用户提供", "source": ""},
    "user-bgm-edfd7ef2-04.mp3": {"label": "辞九门回忆 DJ", "author": "用户提供", "source": "", "duration": "2:42"},
    "user-bgm-edfd7ef2-05.mp3": {"label": "辞九门回忆 DJ", "author": "用户提供", "source": "", "duration": "4:14"},
}


def music_choices():
    files = [Path(path).name for path in bgm.list_builtin_bgm_files()]
    choices = {}
    for filename, track in NEWS_MUSIC.items():
        if filename in files:
            choices[filename] = track["label"]
    return choices


def selected_music_file():
    choices = music_choices()
    saved = st.session_state.get("news_bgm_file") or config.snapshot_config_with_pending(config.ui).get("news_bgm_file")
    return saved if saved in choices else next(iter(choices), "")


def automatic_music_enabled():
    return st.session_state.get(
        "news_bgm_auto", config.snapshot_config_with_pending(config.ui).get("news_bgm_auto", True)
    ) is not False


def _fix_music(filename):
    if filename not in music_choices():
        raise ValueError("这首配乐已不在当前配乐列表中。")
    bgm.resolve_builtin_bgm_file(filename)
    st.session_state["news_bgm_file"] = filename
    st.session_state["news_bgm_auto"] = False
    config.update_config_values_nonblocking(
        config.ui, {"news_bgm_file": filename, "news_bgm_auto": False}
    )
    config.try_save_config()


def render_music_volume(disabled=False):
    # Old browser sessions could keep 0-50% even after this slider's range
    # changes. Migrate that value before Streamlit instantiates the widget.
    previous = st.session_state.get(
        "news_bgm", config.snapshot_config_with_pending(config.ui).get("news_bgm_percent", DEFAULT_NEWS_BGM_PERCENT)
    )
    try:
        previous = float(previous)
    except (TypeError, ValueError):
        previous = DEFAULT_NEWS_BGM_PERCENT
    level = round(clamp_news_bgm_volume(previous / 100) * 100)
    if st.session_state.get("news_bgm") != level:
        st.session_state["news_bgm"] = level
    return st.slider(
        "背景音乐音量", 0, MAX_NEWS_BGM_PERCENT, format="%d%%", key="news_bgm",
        on_change=save_news_preference, args=("news_bgm", "news_bgm_percent"),
        disabled=disabled,
    )


def render_music_gallery(disabled=False):
    if "news_bgm_auto" not in st.session_state:
        st.session_state["news_bgm_auto"] = automatic_music_enabled()
    automatic = st.toggle(
        "按主题自动选曲", key="news_bgm_auto",
        on_change=save_news_preference, args=("news_bgm_auto",),
        disabled=disabled,
    )
    if automatic:
        st.caption("根据视频标题和口播内容选择配乐，音量按滑块设置。")
    choices = music_choices()
    if not choices:
        st.info("本机暂时没有可用的背景音乐。")
        return
    saved = selected_music_file()
    if not automatic:
        st.caption(f"当前固定配乐：{choices[saved]}")
    st.caption("这里按原曲音量试听，可能比成片响。试听不会改变选曲；点击“固定使用”后切换为手动配乐。")
    if st.session_state.get("news_music_candidate") not in choices:
        st.session_state["news_music_candidate"] = saved
    audition_labels = dict(choices)
    for filename, label in choices.items():
        if duration := NEWS_MUSIC[filename].get("duration"):
            audition_labels[filename] = f"{label}（{duration}）"
    selected = st.selectbox(
        "试听背景音乐",
        list(choices),
        format_func=audition_labels.get,
        key="news_music_candidate",
        disabled=disabled,
    )
    path = bgm.resolve_builtin_bgm_file(selected)
    st.audio(path, format="audio/wav" if path.endswith(".wav") else "audio/mpeg")
    track = NEWS_MUSIC.get(selected)
    if track:
        source_label = track.get("source_label")
        description = source_label or ("Pixabay新闻配乐" if track["source"] else "你提供的背景音乐")
        st.caption(f"{track['author']} · {description}")
        if track["source"]:
            st.link_button(source_label or "配乐来源与授权", track["source"])
    st.button(
        "固定使用这首配乐",
        key="news_fix_music",
        on_click=_fix_music,
        args=(selected,),
        disabled=disabled,
    )
