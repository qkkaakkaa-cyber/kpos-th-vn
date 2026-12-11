"""Choose a restrained local soundtrack from the final news topic and narration."""

import math
from pathlib import Path
import re
import unicodedata

from app.services import bgm


DEFAULT_NEWS_BGM_PERCENT = 15
MAX_NEWS_BGM_PERCENT = 100
MAX_NEWS_BGM_VOLUME = MAX_NEWS_BGM_PERCENT / 100

# Only the named news collection is selectable. Retired original and unknown
# output*.mp3 tracks must not return through automatic selection or fallbacks.
_TRACKS = frozenset({
    "news-daily-report.mp3",
    "news-thinking-report.mp3",
    "news-tech-flash.mp3",
    "user-news-krasnoshchok-607255.mp3",
    "user-news-paulyudin-494566.mp3",
    "user-news-paulyudin-114949.mp3",
    "user-news-alex-morgan-575875.mp3",
    "user-garage-alex-morgan-601099.mp3",
})
_NEUTRAL_TRACKS = (
    "news-daily-report.mp3", "news-thinking-report.mp3",
)
_BREAKING_TRACKS = (
    "user-news-krasnoshchok-607255.mp3", "user-news-paulyudin-494566.mp3",
    "user-news-paulyudin-114949.mp3", "user-news-alex-morgan-575875.mp3",
)

# Serious content wins over other topics, including technology used in disaster
# response and economic consequences of war. English terms use Latin word
# boundaries so "AI" does not match "Thailand", but still matches "AI技术".
_TOPICS = (
    (
        "serious",
        ("死亡", "遇难", "丧生", "伤亡", "重伤", "受伤", "伤者", "罹难", "悼念", "哀悼", "葬礼",
         "遇害", "谋杀", "被杀", "溺亡", "洪灾", "洪水", "山洪", "暴雨", "强降雨",
         "地震", "海啸", "台风", "山体滑坡", "灾区", "灾害", "救灾",
         "战争", "空袭", "战火", "枪击", "爆炸", "坠机", "重大事故", "火灾",
         "性侵", "强奸", "绑架", "人质", "遇袭", "袭击"),
        ("death", "deaths", "dead", "killed", "fatal", "fatalities", "victims",
         "mourning", "funeral", "murder", "homicide", "war", "airstrike", "shooting",
         "earthquake", "earthquakes", "flood", "floods", "flooding", "tsunami",
         "disaster", "disasters", "plane crash", "injury", "injuries", "injured",
         "sexual assault", "assault", "rape", "kidnap", "kidnapping", "kidnapped",
         "abduction", "hostage", "hostages"),
        ("news-thinking-report.mp3",),
        "涉及灾害、伤亡、暴力或冲突，采用克制配乐。",
    ),
    (
        "breaking",
        ("逮捕", "查获", "抓获", "走私", "诈骗", "涉毒", "毒品", "贩毒",
         "盗窃", "抢劫", "贪污", "贿赂", "洗钱"),
        ("arrest", "arrests", "arrested", "seizure", "fraud", "scam", "scams",
         "trafficking", "drugs", "robbery", "theft", "corruption", "bribery",
         "money laundering"),
        _BREAKING_TRACKS,
        "涉及犯罪调查或治安案件，采用新闻报道配乐。",
    ),
    (
        "technology",
        ("人工智能", "科技", "机器人", "芯片", "半导体", "航天", "卫星", "太空",
         "量子", "数字技术", "软件", "智能手机", "自动驾驶", "数据中心", "电动汽车"),
        ("ai", "artificial intelligence", "technology", "robot", "robotics", "chip",
         "semiconductor", "spacecraft", "satellite", "software", "quantum"),
        ("news-tech-flash.mp3",),
        "科技与创新主题，采用轻快的科技新闻配乐。",
    ),
    (
        "economy",
        ("经济", "财政", "央行", "利率", "通胀", "股市", "股票", "汇率", "贸易",
         "投资", "税收", "消费税", "预算", "补贴", "政策", "议会", "内阁", "法案",
         "选举", "外交", "议长", "总理"),
        ("economy", "economic", "finance", "financial", "inflation", "interest rate",
         "trade", "investment", "tax", "budget", "policy", "parliament", "election"),
        ("news-thinking-report.mp3",),
        "经济、政策或时政主题，采用平稳的报道配乐。",
    ),
    (
        "lifestyle",
        ("旅游", "游客", "旅行", "文化", "美食", "节庆", "节日", "艺术", "音乐节",
         "展览", "生活", "运动", "体育", "足球", "庆典", "花展", "公园"),
        ("tourism", "tourist", "travel", "culture", "cultural", "festival", "food",
         "lifestyle", "art", "exhibition", "sport", "sports", "football", "celebration"),
        ("user-garage-alex-morgan-601099.mp3", "news-daily-report.mp3"),
        "旅游、文化或生活主题，采用较轻松的配乐。",
    ),
    (
        "breaking",
        ("突发", "紧急", "快讯", "通报", "预警", "警方"),
        ("breaking", "urgent", "alert", "police"),
        _BREAKING_TRACKS,
        "突发通报或社会新闻，采用新闻节奏配乐。",
    ),
)


def clamp_news_bgm_volume(value):
    """Apply the news soundtrack ceiling, including stale or malformed settings."""
    if isinstance(value, bool):
        return 0.0
    try:
        volume = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(volume):
        return 0.0
    return max(0.0, min(MAX_NEWS_BGM_VOLUME, volume))


def _available_track_names(files):
    directory = Path(bgm.utils.song_dir()).resolve()
    names = set()
    for value in files:
        if not isinstance(value, (str, Path)):
            continue
        candidate = Path(value)
        if candidate.name not in _TRACKS:
            continue
        if str(candidate) != candidate.name:
            # The normal BGM service returns absolute paths. Only accept those
            # that still resolve inside the builtin music directory.
            try:
                if candidate.resolve().parent != directory or not candidate.is_file():
                    continue
            except (OSError, RuntimeError):
                continue
        names.add(candidate.name)
    return names


def _matches_topic(text, chinese_terms, english_terms):
    if any(term in text for term in chinese_terms):
        return True
    return any(
        re.search(r"(?<![a-z0-9_])" + re.escape(term) + r"(?![a-z0-9_])", text)
        for term in english_terms
    )


def select_news_music(subject, script="", *, available_files=None):
    """Select from known available tracks; never guess the mood of unknown music."""
    text = unicodedata.normalize(
        "NFKC", f"{str(subject or '')[:1000]}\n{str(script or '')[:16000]}"
    ).lower()
    files = bgm.list_builtin_bgm_files() if available_files is None else available_files
    available = _available_track_names(files)
    category, candidates, reason = (
        "general", _NEUTRAL_TRACKS, "日常新闻采用平稳配乐。"
    )
    for name, chinese, english, tracks, explanation in _TOPICS:
        if _matches_topic(text, chinese, english):
            category, candidates, reason = name, tracks, explanation
            break
    # Never fall back to an energetic track for serious or unclassified news.
    fallbacks = () if category == "serious" else _NEUTRAL_TRACKS
    filename = next((name for name in (*candidates, *fallbacks) if name in available), "")
    if not filename:
        return {
            "file": "", "category": category,
            "reason": "没有适合当前主题的可用配乐，本片仅保留口播。",
        }
    if filename not in candidates:
        reason += "主题配乐不可用，改用平稳的备用配乐。"
    return {
        "file": filename,
        "category": category, "reason": reason,
    }
