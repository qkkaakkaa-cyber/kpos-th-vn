"""The newsroom's verified stock and activated custom voices."""

import importlib

from app.services import elevenlabs_news_voices as _elevenlabs

importlib.reload(_elevenlabs)
ELEVENLABS_NEWS_VOICES = _elevenlabs.ELEVENLABS_NEWS_VOICES
elevenlabs_voice = _elevenlabs.qualified_voice

from app.services import doubao_news_voices as _doubao  # noqa: E402

importlib.reload(_doubao)
DOUBAO_NEWS_VOICES = _doubao.DOUBAO_NEWS_VOICES
doubao_voice = _doubao.qualified_voice

DEFAULT_NEWS_VOICE = "minimax:ttv-voice-2026102404315626-4phIVddp"
NEWS_VOICE_DEFAULTS_VERSION = 1

NEWS_VOICE_CANDIDATES = (
    {
        "number": 1,
        "name": "Office Man",
        "gender": "男声",
        "description": "低沉微哑，沉稳自然",
        "voice_id": "Chinese_worker_male",
    },
    {
        "number": 2,
        "name": "Casual Instructor",
        "gender": "男声",
        "description": "清楚流畅，讲述感强",
        "voice_id": "Chinese_casual_instructor_nv1",
    },
    {
        "number": 3,
        "name": "Calm Streamer",
        "gender": "男声",
        "description": "平稳清晰，偏理性讲解",
        "voice_id": "Chinese_calm_streamer_nv1",
    },
    {
        "number": 4,
        "name": "沉稳精英 · Reliable Executive",
        "gender": "男声",
        "description": "之前认可的男声，厚实有共鸣",
        "voice_id": "Chinese (Mandarin)_Reliable_Executive",
    },
    {
        "number": 5,
        "name": "Grounded Grace",
        "gender": "女声",
        "description": "明亮直接，节奏鲜明",
        "voice_id": "moss_audio_aaa1346a-7ce7-11f0-8e61-2e6e3c7ee85d",
    },
    {
        "number": 6,
        "name": "知性沉稳 · Wise Women",
        "gender": "女声",
        "description": "温暖圆润，沉稳知性",
        "voice_id": "Chinese (Mandarin)_Wise_Women",
    },
    {
        "number": 7,
        "name": "HK Flight Attendant",
        "gender": "女声",
        "description": "你指定保留的第三位女声",
        "voice_id": "Chinese (Mandarin)_HK_Flight_Attendant",
    },
    {
        "number": 8,
        "code": "08",
        "name": "新闻播报 · Male Announcer",
        "gender": "男声",
        "description": "已选保留的08新闻播报男声",
        "voice_id": "Chinese (Mandarin)_Male_Announcer",
        "shortlisted": True,
    },
    {
        "number": 14,
        "code": "F4",
        "name": "亲切中年女声",
        "gender": "女声",
        "description": "已选保留的F4，亲切温暖的中年女声",
        "voice_id": "Chinese (Mandarin)_Warm-HeartedAunt",
        "shortlisted": True,
    },
    {
        "number": 15,
        "code": "G1",
        "name": "低沉微沙哑",
        "gender": "女声",
        "description": "中低音、微沙哑的设计方向，已选保留",
        "voice_id": "ttv-voice-2026102403565026-0f9pax38",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
    {
        "number": 16,
        "code": "G2",
        "name": "干练有力度",
        "gender": "女声",
        "description": "干练、有力度的设计方向，已选保留",
        "voice_id": "ttv-voice-2026102403564926-kAH109V3",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
    {
        "number": 17,
        "code": "G3",
        "name": "轻港普感",
        "gender": "女声",
        "description": "成熟温润，带轻微港普感",
        "voice_id": "ttv-voice-2026102403570226-SX9zEvOm",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
    {
        "number": 18,
        "code": "G5",
        "name": "北方叙事女声",
        "gender": "女声",
        "description": "自然讲述，北方普通话质感",
        "voice_id": "ttv-voice-2026102404100726-xrm7Wj0z",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
    {
        "number": 19,
        "code": "G6",
        "name": "温厚低音女声",
        "gender": "女声",
        "description": "温厚低音，成熟稳重",
        "voice_id": "ttv-voice-2026102404101726-0TXZT5tv",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
    {
        "number": 20,
        "code": "G7",
        "name": "清亮颗粒感",
        "gender": "女声",
        "description": "清亮声线，带细腻颗粒感",
        "voice_id": "ttv-voice-2026102404113626-IBngT7H5",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
    {
        "number": 21,
        "code": "S1",
        "name": "干脆快讯",
        "gender": "女声",
        "description": "短视频快讯，咬字干脆、节奏紧凑",
        "voice_id": "ttv-voice-2026102404315626-4phIVddp",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
    {
        "number": 22,
        "code": "S2",
        "name": "微沙哑讲述",
        "gender": "女声",
        "description": "短视频讲述，温暖中低音、轻微沙哑",
        "voice_id": "ttv-voice-2026102404315626-8O0NuE9C",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
    {
        "number": 23,
        "code": "S3",
        "name": "清亮有棱角",
        "gender": "女声",
        "description": "短视频讲述，清亮鲜明、重音利落",
        "voice_id": "ttv-voice-2026102404321426-PEBje7CK",
        "shortlisted": True,
        "designed": True,
        "activated": True,
    },
)


def qualified_voice(candidate):
    return "minimax:" + candidate["voice_id"]
