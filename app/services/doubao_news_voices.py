"""Doubao (Volcengine speech synthesis 2.0) voices chosen for short-video news narration.

Picked from the official voice list by name and tag for an energetic, recognisable, not-deep read.
They have not been auditioned here; remove or reorder after listening.
"""

RESOURCE_ID = "seed-tts-2.0"
CLONE_RESOURCE_ID = "seed-icl-2.0"
VIETNAMESE_PREVIEW_TEXT = (
    "Mưa đã tạnh, sao đường vẫn còn kẹt? Đây là bản tin giao thông Bangkok. "
    "Một số tuyến đường chính vẫn còn ngập. Vài tuyến xe buýt phải đổi lộ trình. "
    "Nếu sắp ra ngoài, bạn nên kiểm tra tình hình giao thông trước khi đi."
)

DOUBAO_NEWS_VOICES = (
    {"number": 1, "code": "D1", "name": "解说小明", "gender": "男声",
     "description": "短视频解说，明亮有劲", "voice_id": "zh_male_jieshuoxiaoming_uranus_bigtts"},
    {"number": 2, "code": "D2", "name": "广告解说", "gender": "男声",
     "description": "口播感强，干脆有力", "voice_id": "zh_male_guanggaojieshuo_uranus_bigtts"},
    {"number": 3, "code": "D3", "name": "开朗弟弟", "gender": "男声",
     "description": "年轻明亮，短视频常用", "voice_id": "zh_male_kailangdidi_uranus_bigtts"},
    {"number": 4, "code": "D4", "name": "活力小哥", "gender": "男声",
     "description": "年轻有活力", "voice_id": "zh_male_huolixiaoge_uranus_bigtts"},
    {"number": 5, "code": "D5", "name": "阳光青年", "gender": "男声",
     "description": "阳光清亮", "voice_id": "zh_male_yangguangqingnian_uranus_bigtts"},
    {"number": 6, "code": "D6", "name": "流畅女声", "gender": "女声",
     "description": "视频配音女声，流畅清楚", "voice_id": "zh_female_liuchangnv_uranus_bigtts"},
    {"number": 7, "code": "D7", "name": "开朗姐姐", "gender": "女声",
     "description": "开朗明亮", "voice_id": "zh_female_kailangjiejie_uranus_bigtts"},
)

VOICE_IDS = {item["voice_id"] for item in DOUBAO_NEWS_VOICES}


CLONE_VOICES = (
    ("VN1", "越南专用 · 1827", "vi", "DOUBAO_VIETNAMESE_SPEAKER_ID"),
    ("VN2", "越南专用 · 1691", "vi", "DOUBAO_VIETNAMESE_ALT_SPEAKER_ID"),
    ("CN1", "中文口播 · 4583", "zh-cn", "DOUBAO_CHINESE_CLONE_SPEAKER_ID"),
)


def qualified_voice(item):
    return f"doubao:{item['voice_id']}:{item['name']}"
