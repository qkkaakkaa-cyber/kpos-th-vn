"""ElevenLabs Voice Library voices chosen for Mandarin news narration.

Library voices must be in the account's voice collection before the API can
use them; ``owner`` (the library's public owner id) lets the first synthesis
add a voice automatically. These voices require a paid ElevenLabs plan.
"""

NEWS_MODEL = "eleven_v4"

ELEVENLABS_NEWS_VOICES = (
    {"number": 1, "code": "E1", "name": "Jason Chen · 深沉磁性", "gender": "男声",
     "description": "北京普通话，深沉平稳；v3 试听效果认可", "voice_id": "DowyQ68vDpgFYdWVGjc3",
     "owner": ""},
    {"number": 10, "code": "E10", "name": "Yun · 普通话播报主播", "gender": "女声",
     "description": "专业播音员，二十年播报经验", "voice_id": "4AfodMgwXps9oZFhHzoj",
     "owner": "124da371b8bd533d5848b3061cfcfcf69d83208413b10cfb3cf3377ef71314be"},
    {"number": 13, "code": "E13", "name": "Adrian · 磁性男中音", "gender": "男声",
     "description": "低沉有磁性，语气平稳", "voice_id": "i2gDhHnLj4CvKBpf3gPR",
     "owner": "14242edcc087ff15806a84df8dc2a191b6843243e3e6c9337ae4df244152d365"},
    {"number": 14, "code": "E14", "name": "Anson · 年轻男中音", "gender": "男声",
     "description": "年轻清亮，声音通透", "voice_id": "xh2OInDk4GEYuYRtHx4M",
     "owner": "deccc7c443081d6ae6bef2cdda3258f2937f5e769778fdc4256fb68be8783723"},
    {"number": 17, "code": "E17", "name": "Shasha · 清晰大方", "gender": "女声",
     "description": "咬字清晰，做过新闻播报", "voice_id": "8uceOSflAGVvQuMt4HPh",
     "owner": "1e34bbf401beda95647818ae64974dc9257a21f0bd593c0c869f054872aea982"},
    {"number": 20, "code": "E20", "name": "Linda · 干练清晰", "gender": "女声",
     "description": "干练沉着，适合商务和叙述", "voice_id": "t5SIDRTVMdbNUqrSAycs",
     "owner": "2cb0a2107fde10d5573e1a44344a172ad90968a01d65cd14eeb293907964cb6d"},
    {"number": 21, "code": "E21", "name": "Pangge 胖哥 · 纪录片旁白", "gender": "男声",
     "description": "厚实稳重，纪录片旁白感", "voice_id": "hFamrilbAE6WDMtWgKvu",
     "owner": "ed03a3b4fe5cc749962096c746306193fddbeef286163ac3717bf3a8854f2311"},
    {"number": 22, "code": "E22", "name": "DJ Allen · 电台主持", "gender": "男声",
     "description": "专业电台主持，节奏感强", "voice_id": "lcRaSg5QsH61bfHjo8qM",
     "owner": "ed03a3b4fe5cc749962096c746306193fddbeef286163ac3717bf3a8854f2311"},
    {"number": 23, "code": "E23", "name": "Arthur · 清楚有表现力", "gender": "男声",
     "description": "吐字清楚，表达自然", "voice_id": "xQsp9uyB3OResmXFYuFx",
     "owner": "63d2922605db2bfb04f15808540e9bc0a1564a43e41fb5d86e8c0f8ab0aa6613"},
    {"number": 50, "code": "E50", "name": "Hsin-Yi · 干练自信", "gender": "女声",
     "description": "年轻干练，语气自信，略带台湾腔；v4 试听认可", "voice_id": "sZB4Q3GDBENMlfIYbV8M",
     "owner": "64cbc624eb5aab4e95a968e1f41d75402277cca6e549036ed17e56ea33bbbc9e"},
)

LIBRARY_OWNERS = {item["voice_id"]: (item["owner"], item["name"])
                  for item in ELEVENLABS_NEWS_VOICES if item.get("owner")}


def qualified_voice(item):
    return f"elevenlabs:{item['voice_id']}:{item['name']}"
