"""Editorial presets. Editors choose an ID, never arbitrary system instructions."""

from datetime import datetime
from hashlib import sha256
import re

from app.services.news_country import NEWS_TIMEZONE


LOSS_STATUS_RULE = (
    "金额按性质说清楚，例如账户资金流转超过4亿泰铢。省略实际损失还在核实、受害人数和实际损失仍待核实一类的说明。"
    "有具体调查进展时，交代警方正在查哪笔款项或哪条线索。"
)

CHINESE_SUSPECT_NAMES_RULE = (
    "涉华案件中，警方或司法机关已公布的中国大陆、中国台湾嫌疑人完整姓名属于核心事实，"
    "口播和字幕首次提及时逐一保留完整姓名，短稿、压缩和重写时也必须保留。"
    "汉字写法能核实就用核实的汉字。来源只给完整拼音时，逐一写成中文辅助读音（原拼写），"
    "例如李明（Li Ming）：配音只读李明，字幕只显示Li Ming。中文辅助读音不当成核实姓名汉字，"
    "原拼写的大小写和姓名顺序照留。名字出现在名单里也必须逐个配齐，不直接把裸拼音交给配音。"
    "人物有来源已公布并核实的完整姓名，就写完整姓名，不改成某某或仅写姓氏。"
    "只有姓氏且来源明确中国国籍和性别时，写‘中国籍×姓男子’或‘中国籍×姓女子’，例如中国籍刘姓男子、中国籍李姓女子，不写刘某或李某。"
    "国籍或性别未明确时不补写中国籍、男子或女子，保留可核实的称呼；不能凭姓氏推断国籍。"
    "只公布拉丁字母姓氏时，字幕必须保留来源拼写，配音按核实的中文读法读。"
    "例如来源只有Li、并明确中国籍女性，内部稿写中国籍李（Li）姓女子：配音读中国籍李姓女子，字幕显示中国籍Li姓女子。"
    "括号只用于配音与字幕分离，不另念Li，不补造全名；原文Li或li的大小写照留。"
    "只公布部分姓名时照原文，不自行补全。"
)

NEWSROOM_STYLE_GATE = (
    "标准口播必须通过中文社风格终审，不是事实没错就算合格。"
    "按第一次听新闻的观众来写：第一句用最新结果说清谁、在哪、发生了什么；"
    "开头直接说主体和结果，把事发日期放进后面对应的动作里；首次需要说具体日期时写清月和日。"
    "时间与对应动作放在同一句，不单独报一句「时间是某月某日」。用本站新闻口吻直接讲事件，"
    "不念「据原视频配文」「视频里可以看到」等素材说明。需要归因时交代原文明确的说话人或机构，不猜媒体名称。"
    "资料有明确调查线索或事发起因时，紧接着交代为什么展开这次行动，再讲关键经过、人物关系和最新进展。"
    "不能为了保留房间面积、绕行路径、池塘等现场枝节，删掉材料已经写明的调查起点。"
    "不把现场物件按清单逐项罗列，不在人物关系尚未交代前堆细节；有助理解案情的现场细节可以保留。"
    "租赁案里自然称房东、租客；非核心的陌生泰国人名可用已核实身份称呼，不能因此删掉必须保留的涉华完整姓名。"
    "警方下令、实际拘留、扣押物品、追查人员分别说清，不用查扣追缉某人、下令拘留涉案人员等含混压缩搭配。"
    "叙述要有动作衔接和主语，既不念翻译材料，也不写猎奇口吻、网络俚语或没有来源的评论。"
)


NEWSROOM_SPOKEN_STRUCTURE = (
    NEWSROOM_STYLE_GATE
    + "中文社标准口播以一条完整新闻的顺序讲述：先讲已确认的最新结果，再连贯讲清关键经过，最后交代有来源的调查进展。"
    "需要回顾时，用一次清楚的转折进入前情，按时间先后讲，只保留能解释结果的节点。开头交代过的结果不重讲。"
    "入境、抓捕、对外通报和证件有效期各对应自己的动作或状态。尚未完成的遣返等后续手续按来源写成计划或进展。"
    "不要按原文段落逐项摘抄或把长稿压成电报式清单。导语不塞行动代号、完整名单、精确到分钟的时间和多重身份。"
    "把同一行动的人物、地点和时间放在相邻句子里讲完，再换话题；避免先讲司机、转到乘客、又突然回到司机。"
    "同时出现司机、乘客、两名中国籍人员和三名外籍人员时，换主语要重说身份，不能只用他或他们让听众猜。"
    "警方查证、嫌疑人供述和警方正在调查的关联分别归因，不把供述说成警方证实，不把待查关联写成已参与犯罪。"
    "曾经居住的城市、实际过境地点和计划前往的目的地是三项事实，分别用住在、经由入境、准备前往说明，不合并成一条未经证实的路线。"
    "例如原文是曾住在波贝、经尖竹汶边境入境，应分别说清，不能改成从波贝口岸入境；相同的入境经过只讲一次。"
    "时间自然放进动作句，不单独补一句被捕前约六小时；原文已给出两次时间时，不再为凑篇幅重复计算。"
    "用完整的中文短句，不写身负毒品逮捕令、尿检冰毒阳性等压缩搭配；可分别说因毒品案被通缉、毒品检测呈阳性，保留原文支持的准确范围。"
    "姓名保留既定的完整姓名和字幕原拼写规则；配音辅助读音不当作核实的姓名汉字，不重复念中文读音与外文拼写。"
    "上述例子只说明表达规则，不是本条新闻事实，禁止套用例子中的地名、人名、数字或案情。"
)


THAI_SHORT_NARRATION = (
    "\n【泰国中文社短口播】第一句直接讲最值得说的具体事实，政策先讲变化，案件先讲有依据的要点。"
    "时间放在对应的动作句里。句子尽量短，每句讲一件事。先说部分人再说总数时交代关系，保留原文确认的国籍。"
    "例如，关键事实是逾期居留超过两年，就先说「三名中国籍男子涉嫌在泰国逾期居留两年多」，"
    "下一句才交代警方一共查获四名中国籍男子以及另外一人的情况。只学结构，不套用例子的案情。"
    "精确数字能准确概括时可以说得更好懂，保留单位、范围和涉嫌等限定。县级地名首次出现时写来源确认的所属府。"
    "直接写具体机构或人士的说法，避免有报道称、画面显示、画面里、视频中、镜头里和无来源的结尾。"
    "只有能核对的现场动作才按画面顺序写。文章和编辑提供的原稿只讲其资料支持的事实。"
    "标题至多25字，口播单句至多35字，事实少就写短。"
)


SPOKEN_CHINESE_RULES = (
    "整篇要像中文新闻主播自然地讲给人听。用明确的主语和常用动词，按一个动作接一个动作来讲。"
    "用有来源的具体动作交代结果，一次说清。已经说了警方找到学生或把他安全带离，就接着讲经过，不顺手追加确认平安之类的状态句。只有状态本身是独立且重要的新事实，才补充。人物自己在视频里报平安属于经过，和警方找到人的结果各按来源交代。"
    "避免“人是安全的”“人已确认安全”“被安全找到”这类翻译腔。只写资料确认的状态，不能把平安说成没有受伤。"
    "开头说过的结果，后文用新的细节交代经过，不把相同的找人结果完整重讲一遍。"
    "导语先说最新且已确认的结果。下一句只交代一项有用的人物背景，例如在哪读书。姓名、入境日期、警方判断各按需要写在后文，避免塞进介绍人物背景的那一句。例如“一名19岁的中国留学生，在泰国芭堤雅一家酒店被警方找到。他在澳大利亚读书。”"
    "时间直接跟着具体动作，例如“14日上午，他的父母收到一段6秒的视频”；跨日经过避免用“事情发生在11月14日”笼统起头。"
    "入境、收到视频、报案等动作各自用资料对应的日期，不能让一个日期涵盖整段跨日经过。"
    "中文口播统一用公历。泰国资料里的佛历年份换算成公历，例如2492年写1949年、2569年写2026年，正文不念“佛历”或“公历”。"
    "中文标题、封面、字幕和口播里的四位数如果表示年份，数字后必须保留“年”，包括活动名称中的届次年份。"
    + CHINESE_SUSPECT_NAMES_RULE
    + NEWSROOM_SPOKEN_STRUCTURE
    + "APEC在文稿、标题和字幕中保留大写APEC，配音统一读中文‘亚太经合组织’，由配音转换层执行；不要写成AYPEC、AY Pack或中文谐音。"
    + "其他非核心人物可仅用身份称呼。"
    "涉及用时，说清从哪件事算到哪件事，例如“从接到中方求助到找到学生，泰方用了约半小时”。"
    "人物、数字、时间和消息来源有变化时说清楚。只要提到未证实的案情，第一次也要在同一句里写清谁怀疑、怀疑什么。这条适用于标题、导语、口播每段及图卡。可以说“警方初步怀疑他遭电诈团伙诱骗”；原文只写怀疑时，不能先说“他被骗到泰国”再到后文补归因。篇幅紧就把推测整句删掉。解释术语时把一般定义和本案的已知事实分开，不用“这就是某种犯罪”等说法给案情定性。家属怀疑视频旁有人指挥，也只能写成家属怀疑。未公布的进展不写成仍在调查。"
    + LOSS_STATUS_RULE
    + "交稿前按主播的语气默读一遍，检查是否有拗口的译文句式、重复结果、含糊的起算点或没有来源的结论。"
)

_EMPTY_LOSS_STATUS = re.compile(
    r"(?P<before>^|[，,。；;！!？?\n])[ \t]*(?:目前[，,]?[ \t]*)?"
    r"(?:受害(?:者)?人数(?:和|及|以及|、))?(?:(?:实际|具体)?损失(?:金额|数额)?|受害(?:者)?人数)"
    r"(?:(?:还在|仍在|正在|尚在|尚待|仍待|有待|仍需|待|需)(?:进一步)?(?:核实|核查|统计)|尚未公布)"
    r"[ \t]*(?P<after>[，,。；;！!？?\n]|$)"
)


def drop_empty_loss_status(script):
    """Remove stand-alone statements about unknown loss figures from generated copy."""
    def keep_boundary(match):
        before, after = match.group("before", "after")
        if before in {"，", ",", "；", ";"}:
            return after
        return before + ("\n" if after == "\n" and before != "\n" else "")

    while True:
        edited = _EMPTY_LOSS_STATUS.sub(keep_boundary, script)
        if edited == script:
            return edited.strip()
        script = edited


def spoken_date_context():
    today = datetime.now(NEWS_TIMEZONE).date()
    return (
        f"\n本次口播的日期基准为当地时间{today.isoformat()}。以资料确认的事件日期计算，"
        "不要直接沿用旧报道中的“今天”“昨天”，也不要把报道日期当成事发日。"
        "在过去30天内，时间关系清楚时可说“今天上午”“昨天下午”“十天前”“一个月前”；"
        "跨月、跨年或并列多个日期而容易混淆时，把月日说清。"
        "超过30天的具体事件交代明确日期，跨年写清公历年份；资料只给年份时，可用“今年”“去年”，不补造月日。"
        "生效日、截止日、关键案件节点或其他必须明确的时间，照实写具体日期。"
        "时间线和图卡用具体日期，作为证据引用的原文保留原样。\n"
    )


def result_first_lead(script, source, *, max_chars):
    """Move a date-only opener after the lead without using the report date."""
    lead = re.match(r"(?P<date>(?:(?:\d{4}年)?\d{1,2}月)?(?P<day>\d{1,2})日)[，,]\s*"
                    r"(?P<result>[^。！？\n“”]+。)(?P<rest>.*)", script, re.S)
    if not lead:
        return script
    date = lead['date']
    if '月' not in date:
        day = int(lead['day'])
        matches = [(year, int(month)) for year, month, number in
                   re.findall(r'(?<!\d)(?:(\d{4})年\s*)?(\d{1,2})月\s*(\d{1,2})日', gregorian_years(source))
                   if 1 <= int(month) <= 12 and int(number) == day]
        months = {month for _, month in matches}
        years = {year for year, _ in matches if year}
        if len(months) != 1 or len(years) > 1:
            return script
        month, = months
        date = f'{month}月{day}日'
    rest = lead['rest']
    time = re.match(r'(\s*)当天(早上|上午|中午|下午|傍晚|晚上|凌晨)[，,]?\s*', rest)
    if time:
        revised = f"{lead['result']}{time[1]}{date}{time[2]}，{rest[time.end():]}"
    else:
        revised = f"{lead['result']}时间是{date}。{rest}"
    return revised if len(revised) <= max_chars else script


_BUDDHIST_YEAR = re.compile(
    r"(?P<gregorian>(?:公元|公[历曆]|西元)\s*[0-9]{4})(?![0-9])"
    r"|(?:佛[历曆]|泰[历曆]|พ\.?ศ\.?)\s*(?P<marked>[0-9๐-๙]{4})(?![0-9๐-๙])"
    r"|(?<![0-9A-Za-z.约約逾超近])(?P<bare>2[45]\d{2})(?=\s*(?:年(?!\s*(?:前|后|後|来|來|历史|歷史|之久))"
    r"|[至到~～—–-]\s*(?:2[45]\d{2}|(?:19|20)\d{2})\s*年))"
)
_THAI_NUMERALS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
_CHINESE_YEAR_SUFFIX = re.compile(
    r"(?<![0-9A-Za-z_./%％－-])(?P<year>(?:19|20)[0-9]{2})"
    r"(?=[ \t]*(?:[1-9]月|1[0-2]月|绚丽昭披耶|絢麗昭披耶))"
)


def gregorian_years(text):
    """Convert explicitly marked Buddhist years and modern Buddhist years in Chinese date phrases."""
    converted = _BUDDHIST_YEAR.sub(
        lambda match: match["gregorian"] or str(int((match["marked"] or match["bare"]).translate(_THAI_NUMERALS)) - 543), text)
    return _CHINESE_YEAR_SUFFIX.sub(r"\g<year>年", converted)


STYLES = {
    "standard": (
        "标准新闻", "按中文社现有的新闻规范写。", "",
    ),
    "brief": (
        "简洁快讯", "结论先讲，用短句交代最重要的事实。",
        "第一句直接交代最重要的新事实，后面用短句讲清必要的时间、地点、人物和影响；优先删重复和非必要背景。",
    ),
    "explainer": (
        "通俗解说", "用白话解释背景，以及这件事和谁有关。",
        "先说发生了什么，再用口语解释必要背景、专业词和影响。只解释资料能支撑的内容，不用假设、煽情或未经核实的类比。",
    ),
    "timeline": (
        "时间线梳理", "先说最新进展，再按已核实的时间梳理经过。",
        "先点出最新进展，再按已核实的先后顺序串起关键节点。只使用资料明确给出的时间；没有足够节点就按已知经过叙述，不补日期。",
    ),
    "qa": (
        "问答拆解", "用观众最想知道的问题串起报道。",
        "先交代事件，再用两到三个简短问题引出答案。问题围绕资料中能回答的内容，不虚构采访对象、问答对话或引语。",
    ),
    "highlights": (
        "要点速览", "挑出最重要的几件事，逐条讲清。",
        "把已核实的重点分成两到四条，用自然的口播过渡。按重要程度排序，资料不足时减少条数，不重复或凑数。",
    ),
    "factcheck": (
        "事实核查", "分清说法、证据和仍待确认的部分。",
        "仅在资料提供待核实的说法时采用核查结构，先说明证据能确认什么，再交代说法的出处和未确认部分。资料无争议时直接梳理已确认事实，不制造谣言或暗示已独立核实。",
    ),
    "focus": (
        "焦点追踪", "围绕事件最关键的一个问题展开。",
        "选一个资料能支撑的核心问题，先说最新变化，再交代相关背景与实际影响。把未经确认的原因、后续安排和预测分别标明或省略。",
    ),
    "scene": (
        "现场纪实", "从有出处的现场细节切入，交代事件经过。",
        "可用报道明确记录的现场细节开头，再说明时间、地点与经过。资料没有现场细节时直接交代已知事实，不虚构感官描写、目击者或第一人称在场经历。",
    ),
    "story": (
        "事件叙事", "从事件里最让人想知道结果的一点讲起，顺着经过讲到结局。",
        "这是短视频的讲事件口播。开头一两句直接抛出资料里已核实、最让人想知道结果的那个事实或疑问，不寒暄、不铺垫背景；"
        "悬念必须出自资料，随后在正文里交代清楚，不留空悬念，不用“震惊”“万万没想到”“细思极恐”这类套话。"
        "中间按事情发生的先后讲经过：谁、在哪、做了什么、怎么被发现、现在怎样，一句只讲一个动作或一个转折，句子短，用口语。"
        "语气可以紧凑有力，但力度来自事实本身；不加资料以外的细节、心理活动、对话和评价，不渲染血腥和隐私。"
        "案件未宣判前写“涉嫌”“警方称”，不写成定论；身份、国籍只在资料明确时交代，不以国籍给人群下结论。"
        "结尾用一句话交代目前的处理结果或下一步，再接署名。",
    ),
    "responses": (
        "多方回应", "对照不同相关方的公开说法和行动。",
        "先讲已确认的进展，再按资料梳理各方已公开的回应或行动，逐一注明出处。只讲资料中已有的回应，不为凑齐各方虚构立场或制造对立。",
    ),
}


def normalize(value):
    if value is None:
        return "standard"
    if not isinstance(value, str) or value not in STYLES:
        raise ValueError("请选择有效的文案风格。")
    return value


# 口播方式是单独的一项，和文案风格分开选。
DELIVERIES = {
    "steady": ("平稳播报", "沉稳清楚，新闻播报的读法。"),
    "energetic": ("激情解说", "起伏更大、更有劲，适合讲事件的短视频。"),
}
# 旧版 App 不会传口播方式；这时讲事件的稿子默认用激情解说，其余用平稳播报。
DELIVERY = {"story": "energetic"}


def normalize_delivery(value):
    """A chosen delivery id, or "auto" when the client did not choose one."""
    if value is None or value == "" or value == "auto":
        return "auto"
    if not isinstance(value, str) or value not in DELIVERIES:
        raise ValueError("请选择有效的口播风格。")
    return value


def delivery_choices():
    return [{"id": key, "label": row[0], "description": row[1]} for key, row in DELIVERIES.items()]


def delivery(style, chosen=None):
    """How the narration is read: the editor's choice, else what suits the script style."""
    try:
        picked = normalize_delivery(chosen)
    except ValueError:
        picked = "auto"
    if picked != "auto":
        return picked
    try:
        return DELIVERY.get(normalize(style), "steady")
    except ValueError:
        return "steady"


def choices():
    return [{"id": key, "label": row[0], "description": row[1]} for key, row in STYLES.items()]


def instruction(value):
    name, _, note = STYLES[normalize(value)]
    if not note:
        return ""
    return (f"\n文案风格：{name}。{note}"
            "风格只影响表达和事实的组织方式。保留所属中文社的称谓、事实归因、已选时长、字数上限和署名规范。\n")


def deep_context(context, value):
    style = normalize(value)
    return context if style == "standard" else sha256(f"kpos-style-v1|{context}|{style}".encode()).hexdigest()
