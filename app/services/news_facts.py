"""Focused guards for contradictory duration arithmetic and pending schedules.

These checks complement source-by-source editorial review; they do not claim
to establish every fact with regular expressions. In particular, a debate day
is not necessarily a continuous 24-hour period, so a conflicting conversion
is rejected rather than silently replaced with a calculated number of hours.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from app.services.news_country import NEWS_TIMEZONE
from app.services.news_script_styles import gregorian_years


FACTUAL_REQUIREMENT = (
    "\n逐句核对时间、数字、归因和确定程度。由3天改为4天不能又写增加48小时；"
    "辩论日、工作日并非连续24小时，不自行换算为小时。原文的天数与小时说法矛盾时，"
    "只保留有依据的天数变化，删除不必要的小时断言，不替原文补算一个新数字。"
    "政府提出、某人称的日程方案不等于各方正式敲定的日程。原文说尚未列入议程、"
    "日期须三方协商时，具体日期必须保留政府方案或提出者归因，并明确正式日期仍待协商；"
    "不能另起一句写政府已安排、已确定日期或某日将举行，造成已成定局的印象。"
    "提议、意愿、条件性同意和仍待协商均须保留，不把愿意调整写成各方已采纳。"
    "不同会议、辩论、活动及不同报道时点的日期不得互相替代；有明确后续确认时才按后续状态表述。"
    "案件的入境、立案、抓捕和通报是不同动作。跨年的关键节点逐项写明公历年份和月日，"
    "例如“2025年11月11日入境泰国”，不能省成年内的“11月11日”。抓捕用行动日期，不用报道或通报日期。"
    "压缩口播时，仍要说清谁、何时何地、为何被处理。各地警方的处理原因和其他在查指控分别写清归因。"
)

_TRADITIONAL = str.maketrans({
    "從": "从", "辯": "辩", "論": "论", "時": "时", "間": "间", "長": "长",
    "議": "议", "協": "协", "確": "确", "還": "还", "須": "须", "將": "将",
    "擬": "拟", "於": "于", "會": "会", "開": "开", "後": "后", "為": "为",
    "黨": "党", "對": "对", "動": "动", "應": "应", "稱": "称", "總": "总",
    "兩": "两", "減": "减", "調": "调", "實": "实", "願": "愿", "劃": "划",
    "計": "计", "畫": "画", "決": "决", "內": "内", "閣": "阁", "場": "场",
    "約": "约", "經": "经", "據": "据", "數": "数", "單": "单", "團": "团",
})
_NUM = r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千]+)"
_CHANGE = re.compile(
    rf"(?:从|由)?\s*(?P<before>{_NUM})\s*(?:天|日)\s*"
    rf"(?:约?\s*{_NUM}(?:\s*(?:至|到)\s*{_NUM})?\s*小时\s*)?"
    rf"(?:增加|延长|延伸|调整|改|增|缩短|压缩|减少|缩减|缩|减|降)(?:为|成|到|至)\s*"
    rf"(?P<after>{_NUM})\s*(?:天|日)"
)
_BARE_CHANGE = re.compile(
    rf"(?:从|由)\s*(?P<before>{_NUM})\s*天\s*(?:到|至)\s*(?P<after>{_NUM})\s*天"
)
_ADDED_HOURS = re.compile(
    rf"(?:增加|增多|延长|多了|多出|加长)(?:了|约|大约|近|将近|合计|共|为|时间|了约)*"
    rf"\s*(?P<hours>{_NUM})\s*(?:个)?小时"
)
_EVENTS = (
    ("debate", r"三方党鞭会议|党鞭会议|不信任动议|不信任案|辩论|质询|党鞭"),
    ("hearing", r"公开听证(?:会)?|听证(?:会)?|聽證(?:會)?"),
    ("comment_period", r"(?:书面|公众)意见|意见征询|征询意见|公众征询"),
    ("tariff_collection", r"(?:征收|加征|开征|生效|实施)(?:日期|日程|时间)|"
                          r"(?:关税|税率)[^，,。！？;；\n]{0,24}(?:开征|加征|生效|实施)|"
                          r"(?:最终|正式|实际|开始)(?:征收|开征)|(?:征收|加征)[^，,。！？;；\n]{0,16}关税"),
    ("meeting", r"会议|峰会|会谈|议程会议|开会"),
    ("exhibition", r"展会|展览|博览会"),
    ("holiday", r"假期|休假|假日"),
    ("maintenance", r"维修|检修|停电|停水"),
    ("detention", r"拘留|羁押|拘禁"),
    ("construction", r"施工|工期|工程"),
    ("training", r"培训|课程"),
    ("activity", r"活动|庆典|比赛"),
)
_EVENT_PATTERN = re.compile("|".join(f"(?P<{name}>{pattern})" for name, pattern in _EVENTS))
_PENDING = re.compile(
    r"(?:尚未|仍未|还未|尚无|还没有|并未|未)[^，。！？;；\n]{0,18}"
    r"(?:确定|确认|敲定|商定|定下|列入[^，。！？]{0,8}议程|达成(?:一致|结论|共识|协议))"
    r"|(?:仍|尚|还)?待[^，。！？;；\n]{0,12}(?:协商|商定|确定|确认|敲定|讨论|决定)"
    r"|(?:须|需|需要|有待)[^，。！？;；\n]{0,16}(?:商定|协商|磋商|敲定|确认)"
    r"|(?:日期|日程|时间)(?:仍|尚|还)?(?:未定|待定)"
    r"|(?:仍在|正在|仍须)[^，。！？;；\n]{0,8}(?:协商|磋商|商讨)"
    r"|(?:等待|须待|待)[^，。！？;；\n]{0,20}(?:新日期|正式日期|日期通知)"
    r"|(?:再|重新)[^，。！？;；\n]{0,18}(?:开会|召开|协商)"
    r"[^，。！？;；\n]{0,10}(?:确定|商定)[^，。！？;；\n]{0,4}(?:时间|日期|日程)"
)
_CONFIRMED = re.compile(r"(?:已|已经|现已|最终)(?:正式|一致)?(?:确定|敲定|商定|批准|通过|达成一致)")
_ADOPTED = re.compile(r"(?:已|已经)(?:正式|一致)?(?:采纳|决定|同意|批准|通过)")
_PROPOSAL = re.compile(r"提出|提议|建议|主张|希望|拟|方案|计划|提案|草案|可能|或将|预计|愿意|不排斥|准备|打算")
_ATTRIBUTION = re.compile(r"称|表示|指出|声称|据.{1,12}(?:说|介绍)")
_DATE = re.compile(rf"{_NUM}\s*(?:月|日|号)|本周|下周|本月|下月|明天|后天|今晚")
_SCHEDULE_ASSERTION = re.compile(
    r"(?:已|已经)(?:正式)?(?:安排|敲定|确定|商定|定下)"
    r"|定于|定在|将于|将在|将从|安排在|安排从|正式日程(?:为|是)|日期(?:为|是)"
)
_SCHEDULE_OBJECT = re.compile(r"日期|日程|时间|安排|举行|进行|开始|召开|表决|辩论|听证|截止|征收|开征|加征|生效|实施")
_NONSCHEDULE_OBJECT = re.compile(r"名单|代表人选|参会人员|出席人员|代表团成员|发言人选|证据|身份证明")

_THAI_MONTHS = ("มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม",
                "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม")
_CASE_DATE = re.compile(
    r"(?<!\d)(?:(?P<year>\d{4})\s*年\s*)?(?P<month>\d{1,2})月\s*(?P<day>\d{1,2})(?:日|号)"
    r"|(?<!\d)(?P<thai_day>\d{1,2})\s+(?P<thai_month>" + "|".join(_THAI_MONTHS) +
    r")\s+(?:พ\.?ศ\.?\s*)?(?P<thai_year>\d{4})(?!\d)"
    r"|(?<!\d)(?P<short_day>\d{1,2})(?:日(?!内|后|前|间)|号(?!楼|线|门|房|公寓|路)|(?=被抓|被捕|落网))"
)
_CASE_ACTION = re.compile(unicodedata.normalize("NFKC",
    r"(?P<entry>入境泰国|进入泰国|抵达泰国|入泰国|入泰|赴泰入境|"
    r"เข้ามาพำนักในราชอาณาจักรไทย|เดินทางเข้า(?:มา)?(?:ยัง)?ประเทศไทย|เข้าประเทศไทย)"
    r"|(?P<arrest>被抓获|被抓捕|被抓|被捕|落网|抓获|抓捕|逮捕|ควบคุมตัว|จับกุม(?:ตัว)?)"
    r"|(?P<notice>通报|公布|发布|报道|宣布|披露|เผยแพร่)"
    r"|(?P<other>立案|追逃|许可到期|居留期满|移交|遣返|引渡|แจ้งข้อกล่าวหา)"
))


def _case_dates(text):
    """Read dates attached to a specific action, skipping ambiguous compounds."""
    for sentence in re.split(r"[。！？!?;；\n]", text):
        recent_month = None
        clauses = re.split(r"[，,：:]", sentence)
        for index, clause in enumerate(clauses):
            dates = list(_CASE_DATE.finditer(clause))
            for i, match in enumerate(dates):
                if match["thai_day"]:
                    year = int(match["thai_year"])
                    year = year - 543 if 2500 <= year < 2600 else year
                    month = _THAI_MONTHS.index(match["thai_month"]) + 1
                    day = int(match["thai_day"])
                else:
                    year = int(match["year"]) if match["year"] else None
                    month = int(match["month"]) if match["month"] else recent_month
                    day = int(match["day"] or match["short_day"])
                if month:
                    recent_month = month
                left = dates[i - 1].end() if i else 0
                right = dates[i + 1].start() if i + 1 < len(dates) else len(clause)
                before = list(_CASE_ACTION.finditer(clause, left, match.start()))
                after = _CASE_ACTION.search(clause, match.end(), right)
                # Prefer the action following a date. A notice introducing the
                # sentence does not change the date of the action it describes.
                preceding = before[-1] if before else None
                attached = preceding and re.search(r"(?:于|发生在|时间为|日期为|เมื่อวันที่)\s*$",
                                                   clause[preceding.end():match.start()])
                action = preceding if attached else after or preceding
                if action is None and i == len(dates) - 1 and index + 1 < len(clauses):
                    following = clauses[index + 1]
                    if not _CASE_DATE.search(following):
                        action = _CASE_ACTION.search(following)
                if action and action.lastgroup in {"entry", "arrest"} and 1 <= day <= 31:
                    yield action.lastgroup, year, month, day


def _case_date_issues(script, source, article):
    known = {"entry": set(), "arrest": set()}
    for action, year, month, day in _case_dates(source):
        if month is not None:
            try:
                date(year or 2000, month, day)
            except ValueError:
                continue
            known[action].add((year, month, day))
    try:
        report_year = date.fromisoformat(str(article.get("published_date", ""))[:10]).year
    except ValueError:
        report_year = datetime.now(NEWS_TIMEZONE).year
    labels = {"entry": "入境泰国", "arrest": "抓捕"}
    issues = []
    for action, year, month, day in _case_dates(script):
        candidates = known[action]
        days = {(m, d) for _, m, d in candidates}
        if len(days) != 1:
            continue
        (expected_month, expected_day), = days
        years = {y for y, _, _ in candidates if y is not None}
        expected_year = next(iter(years)) if len(years) == 1 else None
        expected = (f"{expected_year}年" if expected_year else "") + f"{expected_month}月{expected_day}日"
        if day != expected_day or (month is not None and month != expected_month) or (
                year is not None and expected_year is not None and year != expected_year):
            issues.append(f"{labels[action]}日期与来源不符，应为{expected}，不能把报道或通报日期当作事发日期")
        elif year is None and expected_year is not None and expected_year != report_year:
            issues.append(f"{labels[action]}发生在{expected}，跨年必须写明{expected_year}年，不能只写月日")
    return issues


def _normalize(value):
    return unicodedata.normalize("NFKC", str(value or "")).translate(_TRADITIONAL)


def _number(value):
    try:
        return Decimal(value)
    except InvalidOperation:
        digits = {char: number for number, char in enumerate("零一二三四五六七八九")}
        digits.update({"〇": 0, "两": 2})
        if not any(char in value for char in "十百千"):
            return Decimal("".join(str(digits[char]) for char in value))
        total, current = 0, 0
        for char in value:
            if char in digits:
                current = digits[char]
            else:
                total += (current or 1) * {"十": 10, "百": 100, "千": 1000}[char]
                current = 0
        return Decimal(total + current)


def _event(text, position=None, fallback=None):
    matches = list(_EVENT_PATTERN.finditer(text))
    if not matches:
        return fallback
    if position is None:
        return matches[-1].lastgroup
    preceding = [match for match in matches if match.start() <= position]
    return (preceding[-1] if preceding else matches[0]).lastgroup


@dataclass(frozen=True)
class _Change:
    before: Decimal
    after: Decimal
    event: str | None
    conditional: bool


def _changes(text, default_event):
    changes = []
    for sentence in re.split(r"[。！？!?\n;；]", text):
        for pattern in (_CHANGE, _BARE_CHANGE):
            for match in pattern.finditer(sentence):
                prefix = sentence[max(0, match.start() - 45):match.start()]
                changes.append(_Change(
                    _number(match["before"]), _number(match["after"]),
                    _event(sentence, match.start(), default_event),
                    bool(_PROPOSAL.search(prefix) or re.search(r"若|如果|愿|须经|需经", prefix))
                    and not bool(_CONFIRMED.search(prefix) or _ADOPTED.search(prefix)),
                ))
    return list(dict.fromkeys(changes))


def _duration_issues(script, source, default_event):
    issues = []
    changes = _changes(source, default_event)
    previous_event = default_event
    for sentence in re.split(r"[。！？!?\n;；]", script):
        local_changes = _changes(sentence, previous_event)
        for claim in _ADDED_HOURS.finditer(sentence):
            if re.search(r"(?:并非|不是|没有|并未|未|不能|不应|不要|不再|并不)\s*$",
                         sentence[max(0, claim.start() - 8):claim.start()]):
                continue
            event = _event(sentence, claim.start(), previous_event)
            candidates = [change for change in changes if change.event == event]
            if local_changes:
                pairs = {(change.before, change.after) for change in local_changes if change.event == event}
                candidates = [change for change in candidates if (change.before, change.after) in pairs]
            differences = {change.after - change.before for change in candidates}
            if len(differences) == 1:
                difference = next(iter(differences))
                if difference > 0 and _number(claim["hours"]) != difference * 24:
                    issues.append(
                        "天数变化与增加小时数不一致；删除不必要的小时换算，保留来源中的天数方案，"
                        "不要把辩论日或工作日直接当作连续24小时，也不要照搬来源自身矛盾的换算"
                    )
        for change in local_changes:
            related = [item for item in changes if item.event == change.event
                       and item.before == change.before and item.after == change.after]
            if (related and all(item.conditional for item in related)
                    and not change.conditional
                    and (_CONFIRMED.search(sentence) or _ADOPTED.search(sentence))):
                issues.append("来源中的天数调整只是提议、意愿或条件性同意，不能写成各方已经确定或采纳")
        previous_event = _event(sentence, fallback=previous_event)
    return issues


def _pending_events(source, default_event):
    # Later explicit confirmation can supersede earlier pending background.
    # Merely saying that a government has arranged dates is not such a decision.
    states = {}
    previous_event = default_event
    for clause in re.split(r"[，,。！？!?\n;；]", source):
        event = _event(clause, fallback=previous_event)
        if event is None:
            continue
        if _PENDING.search(clause) and not _NONSCHEDULE_OBJECT.search(clause):
            states[event] = True
        elif (_CONFIRMED.search(clause) and _SCHEDULE_OBJECT.search(clause)
              and not _PROPOSAL.search(clause) and not _NONSCHEDULE_OBJECT.search(clause)):
            states[event] = False
        previous_event = event
    return {event for event, pending in states.items() if pending}


def _schedule_issues(script, source, default_event):
    pending = _pending_events(source, default_event)
    if not pending:
        return []
    script_pending = _pending_events(script, default_event)
    previous_event = default_event
    for sentence in re.split(r"[。！？!?\n;；]", script):
        attributed = False
        for clause in re.split(r"[，,]", sentence):
            event = _event(clause, fallback=previous_event)
            attributed = attributed or bool(_ATTRIBUTION.search(clause))
            previous_event = event
            if event not in pending or _PENDING.search(clause):
                continue
            settled = bool(_CONFIRMED.search(clause))
            if _PROPOSAL.search(clause) and not settled:
                continue
            assertion = bool(_SCHEDULE_ASSERTION.search(clause))
            implicit_date = bool(_DATE.search(clause) and re.search(r"举行|召开|辩论|表决", clause))
            if not ((assertion and _SCHEDULE_OBJECT.search(clause)) or implicit_date):
                continue
            if _NONSCHEDULE_OBJECT.search(clause) and not _DATE.search(clause):
                continue
            # An attributed government's own arrangement may be reported as a
            # claim only alongside the unresolved formal schedule. An unrelated
            # "still pending" sentence never excuses an unqualified assertion.
            if attributed and event in script_pending and not settled:
                continue
            if event == "tariff_collection":
                return ["原通知尚未确定开征日期，不能把听证日、征询截止日或拟议日期写成关税生效日"]
            if event != "debate":
                return ["来源中的这项日程尚未确定，请保留拟议安排及其归因"]
            return [
                "来源说正式日期或议程仍待协商，不能把某方安排写成已确定的辩论或表决日程；"
                "具体日期须明确为政府提出的方案或保留提出者归因，并说明正式日期仍待三方协商"
            ]
    return []


_STAY_EXPIRY = re.compile(
    r"(?:(?:可(?:以)?|允许|获准|獲准)\s*(?:在泰国|在泰國|在泰)?\s*(?:居留|停留|逗留)"
    r"|(?:居留|停留|逗留)(?:许可|許可|期限|有效期))\s*(?:有效)?(?:直至|截至|至|到)\s*"
    r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*[日号號])?"
)


def _stay_expiry_issues(script, source):
    dates = set(_STAY_EXPIRY.findall(gregorian_years(source)))
    if len(dates) != 1:
        return []
    (year, month, day), = dates
    for stated_year, stated_month, stated_day in _STAY_EXPIRY.findall(gregorian_years(script)):
        if (int(stated_year), int(stated_month)) != (int(year), int(month)) or (
                stated_day and day and int(stated_day) != int(day)):
            expiry = f"{year}年{int(month)}月" + (f"{int(day)}日" if day else "")
            return [f"原定停留期限与来源不符，应为{expiry}，须与入境、抓捕和撤销许可的日期分开"]
    return []


def factual_wording_issues(script: str, article: dict) -> list[str]:
    """Return explainable issues for known temporal-fact failure modes."""
    title = _normalize(article.get("title", ""))
    source = title + "\n" + _normalize(article.get("text", ""))
    script = _normalize(script)
    event = _event(title)
    return list(dict.fromkeys(
        _duration_issues(script, source, event) + _schedule_issues(script, source, event)
        + _case_date_issues(gregorian_years(script), gregorian_years(source), article)
        + _stay_expiry_issues(script, source)
    ))


def case_date_issues(script: str, article: dict) -> list[str]:
    source = _normalize(article.get("title", "")) + "\n" + _normalize(article.get("text", ""))
    return list(dict.fromkeys(_case_date_issues(gregorian_years(_normalize(script)), gregorian_years(source), article)))
