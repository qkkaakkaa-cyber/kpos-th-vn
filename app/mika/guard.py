"""生成前先查一遍文案。命中的句子不出片，告诉客户是哪几个字、为什么、怎么改。

这里只是第一道：写死的规则，快、不花钱。画面上的问题（比如别家水印）不在这里查。
后台可以对某一条放行：把 fingerprint(text) 记下来，再查时传进 allowed。
"""

import re
from dataclasses import asdict, dataclass
from hashlib import sha256

RULES = [
    ("promise", "虚假承诺", "不能保证收益或结果。", "改成事实，比如“去年同小区成交价是……”。",
     r"稳赚(?:不赔)?|包赚|保证(?:赚|翻倍|升值|收益|回本|盈利)|(?:零|无|没有)风险|只涨不跌|保本(?:保息)?|躺赚|一年(?:保证)?翻倍|必涨|稳赢"),
    ("absolute", "绝对化用语", "广告里不能用“最”“第一”这类说法。", "换成具体的事实，比如“开了十二年”“周末要排队”。",
     r"全(?:[一-鿿]{1,3})?最[一-鿿]{1,3}|最(?:好吃|低价|便宜|划算|正宗|专业|安全|高端|顶级)|最好(?=的|吃|喝|用|看|玩|之一)"
     r"|没有之一|史上最|销量第一|排名第一|第一品牌|行业第一|全[一-鿿]{1,3}第一|国家级|世界级|顶级|遥遥领先"),
    ("medical", "医疗功效", "不能宣称治病或疗效。", "只说成分、做法和自己的感受，不说能治什么。",
     r"治愈|根治|包治|药到病除|无副作用|没有副作用|立竿见影|抗癌|防癌|[一二三四五六七八九十\d]+天(?:见效|瘦[\d一二三四五六七八九十]+斤)"),
    ("offsite", "站外交易", "不能引导私下转账。", "改成“私信了解”或“到店咨询”。",
     r"私下(?:转账|交易|付款)|(?:微信|支付宝|银行卡)(?:直接)?(?:转账|打款)给我|先(?:转|打)(?:定金|订金|款)"),
    ("illegal", "违法内容", "这类内容不能做。", "请删掉。",
     r"博彩|赌场开户|线上赌|代开发票|办假证|刷单返利|跑分|洗钱"),
]
COMPILED = [(code, label, why, advice, re.compile(pattern)) for code, label, why, advice, pattern in RULES]


@dataclass
class Hit:
    start: int
    end: int
    text: str
    code: str
    label: str
    reason: str
    advice: str


def fingerprint(text):
    return sha256(re.sub(r"\s+", "", text or "").encode()).hexdigest()


def check(text, allowed=()):
    """返回 {"ok": 可不可以生成, "hits": [...], "fingerprint": ...}。"""
    text = text or ""
    mark = fingerprint(text)
    hits = []
    if mark not in set(allowed):
        for code, label, why, advice, pattern in COMPILED:
            for found in pattern.finditer(text):
                hits.append(Hit(found.start(), found.end(), found.group(), code, label, why, advice))
        hits.sort(key=lambda hit: (hit.start, -hit.end))
        kept, edge = [], -1
        for hit in hits:  # 同一段字只报一次
            if hit.start >= edge:
                kept.append(hit)
                edge = hit.end
        hits = kept
    return {"ok": not hits, "hits": [asdict(hit) for hit in hits], "fingerprint": mark}
