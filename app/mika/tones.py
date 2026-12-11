"""口播风格：同时决定文案怎么写、语气怎么念。和「声音」（谁来念）分开。

客户只能选编号，不能自己写系统指令。delivery 对应自用版 voice.py 里已有的两种念法，
rate 是语速倍数，交给配音那一步用。
"""

COMMON = ("只用客户给的内容和素材里看得到的信息，不补价格、面积、数据、承诺和评价；缺关键信息就留空让客户补。"
          "不写“最好”“第一”“稳赚”这类绝对化或保证收益的话。一句只讲一件事，写成念出来顺口的口语。")

# 编号: (名称, 一句说明, 分组, 语速 1-5, 劲头 1-5, 念法, 语速倍数, 写法, 示范句)
TONES = {
    "news": ("新闻播报", "稳、清楚，一句一个事实", "news", 2, 2, "steady", 1.0,
             "按新闻播报写：第一句交代最重要的事实，随后依次讲时间、地点、人物、经过和目前情况。用陈述句，不用感叹号和反问，不加评价。",
             "今天下午，曼谷一处商场发生火情。"),
    "hype": ("激情解说", "快、有劲，越说越上头", "news", 5, 5, "energetic", 1.12,
             "按短视频激情解说写：开头一句直接抛出最抓人的那个事实，句子短、节奏快，可以用感叹和短促的反问推进，但每一句都要有内容里的事实撑着，不喊空话。",
             "就在今天下午！曼谷这家商场，出事了！"),
    "story": ("事件叙事", "讲故事，先留个悬念", "news", 3, 3, "energetic", 1.0,
              "按讲故事写：开头用内容里最让人想知道结果的一点留悬念，然后按先后顺序讲经过，结尾必须把悬念交代清楚，不留空悬念，不用“万万没想到”这类套话。",
              "谁也没想到，一个普通的下午会变成这样。"),
    "chat": ("聊天唠嗑", "像朋友说话，口语多", "life", 3, 2, "steady", 1.0,
             "按朋友聊天写：用“我”“你”，多用口语词和短句，像当面跟熟人讲一件事；可以有一两句自己的感受，但不替别人下结论。",
             "跟你们说个事啊，今天曼谷那个商场……"),
    "sell": ("带货种草", "热情，卖点说三遍", "marketing", 4, 5, "energetic", 1.08,
             "按带货种草写：开头点出最大的一个卖点，中间把内容里给的卖点一个个讲清楚并换说法重复最重要的那个，结尾给一个明确的行动（私信、到店、点链接）。价格和优惠只用客户给的原话。",
             "姐妹们，这个价真的只有今天！"),
    "tour": ("探店带看", "有现场感，边走边说", "marketing", 3, 4, "energetic", 1.0,
             "按探店或带看写：跟着画面的顺序走，一段画面一句话，用“来”“往这边看”“进门就是”这类带路的话；只描述素材里拍到的东西。",
             "来，跟我进门，先看这个客厅。"),
    "explain": ("知识科普", "慢一点，把道理讲明白", "life", 2, 2, "steady", 0.94,
                "按知识科普写：先说一个大家常见的疑问或误会，再分两到三点讲清楚，每点先结论后原因，专业词要顺口解释一下，结尾一句话总结。",
                "很多人不知道，买房前要先看这三样。"),
    "warm": ("走心情感", "慢、柔，留停顿", "life", 1, 1, "steady", 0.88,
             "按走心的口吻写：句子短，多留停顿，从一个具体的小细节讲起，情绪收着写，不喊口号、不灌鸡汤，结尾落在一句平实的话上。",
             "有些路，只能一个人慢慢走。"),
}
GROUPS = {"news": "新闻", "marketing": "营销", "life": "生活"}
DEFAULT = "news"


def normalize(value):
    if value is None or value == "":
        return DEFAULT
    if not isinstance(value, str) or value not in TONES:
        raise ValueError("请选择有效的口播风格。")
    return value


def choices():
    return [{"id": key, "label": row[0], "description": row[1], "group": row[2], "group_label": GROUPS[row[2]],
             "speed": row[3], "energy": row[4], "sample": row[8]} for key, row in TONES.items()]


def delivery(value):
    """念法：{"delivery": steady|energetic, "rate": 语速倍数}。"""
    row = TONES[normalize(value)]
    return {"delivery": row[5], "rate": row[6]}


def instruction(value):
    """加进写文案提示词里的一段。"""
    row = TONES[normalize(value)]
    return f"\n口播风格：{row[0]}。{row[7]}{COMMON}\n"


def change(old, new, rewrite):
    """客户换风格时要做什么。rewrite=False 只换念法，文案一个字不动。"""
    old, new = normalize(old), normalize(new)
    return {"tone": new, "rewrite_script": bool(rewrite) and old != new, **delivery(new)}
