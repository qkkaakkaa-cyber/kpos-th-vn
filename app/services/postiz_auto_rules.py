"""Editorial policy for unattended Thai Facebook posts; no network or publishing."""
from datetime import datetime, timedelta
import re
import unicodedata
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Bangkok')
DAILY_LIMIT = 50
EXPANDED_LIMIT = 30
PRIORITY_RESERVE = 10
CRITICAL_RESERVE = 5
WEATHER_LIMIT = 2
HOT_INTERVAL = 10
FALLBACK_DAYS = 180
KINDS = {'services', 'traffic', 'weather', 'events', 'life', 'society', 'curiosity', 'economy', 'breaking'}
# High-stakes advice and especially sensitive content remain outside unattended posting.
BLOCK = re.compile(r'性侵|强奸|自杀|自尽|失踪儿童|王室|国王|泰王|王后|王太后|政变|外交争议|投资建议|荐股|买入|卖出|治疗方案|偏方|健康税|药品|慢性病|疫苗')
OLD = re.compile(r'旧闻|旧照|昔日|回顾|追忆|全过程|历史事件|往年|网传|传言|未经证实|谣言')
BREAKING = re.compile(r'突发|紧急|枪击|枪战|爆炸|坠机|重大车祸|连环撞|劫持|火灾|起火|洪水|山洪|地震|海啸|坍塌|塌方|滑坡|大面积停电|暂停运营|交通中断|封闭机场|机场关闭|台风|风暴|紧急疏散')
ROUTINE = re.compile(r'计划停电|停电通知|停电公告|停水|道路施工|绕行|临时封路|交通管制|运营调整|气象|天气预报|降雨|降温|气温|天气提醒|出行提醒|机场|地铁|公交|铁路|公共服务|办事|开放时间|假期安排|节庆|展览|文化活动|旅游|景区|社区活动|博物馆|公园|音乐会|赛事')
LOCAL_LIFE = re.compile(r'景点|夜市|市集|古城|海滩|海岛|寺庙|步行街|文化|美食|社会资讯|市民|社区|志愿者|公益|便民|公共设施|环保|环境保护|垃圾分类|教育|学校')
EVERGREEN = re.compile(r'景点|景区|国家公园|博物馆|夜市|市集|古城|海滩|海岛|寺|瀑布|水上市场|步行街|文化遗产|历史建筑')
EVERGREEN_INTRO = re.compile(r'介绍|攻略|指南|游记|探访|探秘|漫游|游览|游玩|文化|历史|特色|风景|风光|景致|地标|传说|盘点|清单|巡礼|打卡')
EVERGREEN_NEWS = re.compile(r'咬伤|受伤|伤亡|死亡|遗体|坠崖|坠落|溺水|溺亡|身亡|丧生|遇难|侵占|非法|违法|违建|纠纷|争议|抗议|袭击|走失|失踪|获救|抓获|查获|查处|回应|通报|称已|依法|警示|安全措施|安全隐患|总理|部长|议员|获奖|获.*奖|入选|百佳|参加|启动|推进|项目|信托|奠基|签约|拟(?:在|建|推|投|于|将)|将建|夜间慢跑|陆军|军方|政治|入侵|法院|法庭|终审|无罪|回扣|诉讼|贿赂')
VOLATILE = re.compile(r'今天|今日|本周|本月|今年|最新|目前|当前|近期|现已|开放|开园|开馆|闭馆|关闭|停业|营业|预约|票价|门票|收费|费用|免费|折扣|优惠|限时|促销|临时|节庆|展览|活动|比赛|赛事|节日|新规|恢复|暂停|游客数量|游客人数|收入|增长|下降|洪水|地震|台风|事故|救援|警方|(?:20\d{2}|25\d{2})年|\d{1,2}月\d{1,2}日|\d+(?:\.\d+)?\s*(?:泰铢|铢|人民币|美元|港币|元|บาท)')
# These signals request an additional automated source check, never human approval.
# Match the source languages as well as the generated Chinese draft, so omitting
# nationality in a summary cannot bypass the check. The newsroom name is not a signal.
CHINA = re.compile(r'中国|中國|中资|中資|中企|华人|華人|华侨|華僑|华裔|華裔|华商|華商|陆客|陸客|台胞|台湾籍|臺灣籍|港籍|香港籍|จีน|\b(?:china|chinese|prc)\b', re.I)
CHINA_PARTICIPANT = re.compile(r'中[国國](?:籍|人|公民|游客|遊客|公司|企[业業])|中[资資]|中企|[华華][人裔商侨僑]|ชาวจีน|บริษัทจีน|\bChinese\s+(?:national|tourist|company|investor)',re.I)
CHINA_FOCUS = re.compile(
    r'中[国國]|中[资資企方]|中泰|泰中|中国驻泰|[华華][人商侨僑裔]|陆客|陸客|'
    r'ทุนจีน|นักลงทุนจีน|ชาวจีน|นักท่องเที่ยวจีน|บริษัทจีน|รัฐบาลจีน|ไทย.?จีน|จีน.?ไทย|'
    r'\b(?:China|Chinese|PRC)\b', re.I)
IMMEDIATE_INCIDENT = re.compile(
    r'枪击|枪战|爆炸|坠机|重大车祸|连环撞|劫持|火灾|起火|蔓延|洪水|山洪|地震|海啸|'
    r'坍塌|塌方|滑坡|大面积停电|机场关闭|交通中断|紧急疏散|紧急撤离|发出海啸警报')
DRILL_OR_PLAN = re.compile(r'消防演练|防灾演练|应急演练|疏散演练|演习|模拟演练|定期检修|计划停运|例行检修')
OFFICIAL = ('tmd.go.th','disaster.go.th','ddpm.go.th','bangkok.go.th','prd.go.th','mea.or.th','mwa.co.th','pwa.co.th','bts.co.th','bem.co.th','airportthai.co.th','railway.co.th','bmta.co.th')
MEDIA = ('khaosod.co.th','matichon.co.th','thairath.co.th','thaipost.net','thaipbs.or.th','thaipbsworld.com','bangkokpost.com','dailynews.co.th','pptvhd36.com','sanook.com','thestandard.co','mcot.net','nationthailand.com','nationtv.tv')
CRIME = re.compile(r'诈骗|涉诈|逮捕|被捕|通缉|嫌疑|涉嫌|指控|被指|涉毒|涉案|撤诉|宣判|贪污|腐败|绑架|赌博|博彩|抓获|抓捕|拘留|查获|洗钱|盗窃|抢劫|枪击|枪战|爆炸袭击')
CURIOSITY = re.compile(r'离奇|奇闻|奇事|罕见|奇特|意外|惊险|反转|热议|刷屏|走红|引发关注|婚礼|献唱|奇葩|猎奇|巨蜥|蟒蛇|眼镜蛇|野象|鳄鱼|猴子|捡到|失而复得|天价|乌龙|冒充|伪装')
UNUSUAL_EVENT = re.compile(r'失而复得|误闯|闯入|逃脱|反转|乌龙|冒充|野象|巨蜥|蟒蛇|眼镜蛇|鳄鱼')
SOCIAL_NEWS = re.compile(r'警方|法院|判决|调查|抓获|查获|逮捕|被捕|诈骗|通缉|涉案|受伤|伤亡|死亡|身亡|失踪|获救|救援|事故|车祸|撞|坠落|坠崖|溺水|纠纷|回应|通报|辞职|政策|出台|签署|经济|劳工|移民')
MAJOR = re.compile(r'重大|大案|跨国|团伙|通缉|洗钱|绑架|枪击|枪战|爆炸|伤亡|死亡|遇难|多名|多人|数十|上百|数百|上千|百万|千万|数亿|[亿億]|合作协议|经贸|大规模|全国|遣返')
PUBLIC_INTEREST = re.compile(r'无证工作|非法务工|非法就业|无工作许可证|执法|搜查|查处|遣返|领事|大使馆|边境|签证|航班|航线|贸易|关税|投资|留学|停产|停工|破产|召回|安全|预警|停课|停电|停水|封路|(?:道路|桥梁|立交桥)封闭|物价|涨价|降价|预算|补贴|新规|立法|法院|选举')
WEATHER = re.compile(r'天气|气象|降雨|暴雨|大雨|阵雨|降温|升温|气温|高温|热浪|酷热|寒潮|冷空气|季风|台风|热带风暴|厄尔尼诺|拉尼娜|旱季火险|ฝน|พายุ|อากาศ|อุณหภูมิ')
DISASTER_IMPACT = re.compile(r'紧急疏散|已疏散|撤离|伤亡|死亡|致死|身亡|受伤|被困|失联|救援|获救|淹没|被淹|成灾|供电中断|交通中断|停课|停运|จมน้ำ|เสียชีวิต|อพยพ')
WEATHER_ALERT = re.compile(r'预警|警报|警戒|暴雨|热浪|台风|风暴|冷空气|强降雨|เตือน|พายุ')
SOFT_TOURISM = re.compile(r'咖啡馆|咖啡店|餐厅|美食|探店|新店|网红店|度假村|民宿|景点|景区|主题公园|国家公园|动物园|植物园|水族馆|乐园|水灯节活动|博物馆|寺庙|古城|夜市|市集|花园|竹林新区|海滩|海岛|旅游推荐')
TOURISM_PROMO = re.compile(r'攻略|旅行指南|旅游指南|景点推荐|景区推荐|打卡|游记|风景|风光|游玩|漫游|探秘|巡礼|景点介绍|文化介绍|旅游介绍|值得一去')


def promotional_tourism(title, summary=''):
    value=title+'\n'+summary
    hard=r'事故|救援|调查|倒闭|破产|食物中毒|食安|罚款|查封|伤亡|死亡|遗体|溺水|溺亡|遇难|坠落|获救|受伤|咬伤|闯入|误入|婚礼|献唱'
    if SOFT_TOURISM.search(title):
        return not bool(BREAKING.search(title) or CRIME.search(title) or re.search(hard,title))
    if BREAKING.search(value) or CRIME.search(value) or re.search(hard,value):return False
    if EVERGREEN_NEWS.search(value):return False
    return bool((TOURISM_PROMO.search(value) and EVERGREEN.search(value)) or evergreen_candidate(title))


def editorial_topic(title,summary='',source_count=0):
    value=title+'\n'+summary
    substantial=bool(MAJOR.search(value)) or any(float(n)>=100 for n in re.findall(r'(\d+(?:\.\d+)?)万',value))
    if china_related(title) or CHINA_PARTICIPANT.search(summary[:220]):
        if substantial:return 'china_major'
        if CRIME.search(value):return 'china_case'
        if SOCIAL_NEWS.search(value) or PUBLIC_INTEREST.search(value):return 'china'
    if BREAKING.search(value):return 'breaking'
    if substantial and (CRIME.search(value) or SOCIAL_NEWS.search(value) or PUBLIC_INTEREST.search(value)):return 'major'
    if CURIOSITY.search(value):return 'curiosity'
    if source_count>=3 or re.search(r'热门|热议|关注',value):return 'hot'
    return 'society'


def topic_for(candidate):
    return candidate.get('editorial_topic') or editorial_topic(candidate.get('title',''),candidate.get('summary',''),candidate.get('independent_sources',0))


def weather_report(title):
    return bool(WEATHER.search(title) and not DISASTER_IMPACT.search(title))


def hot_pickup(candidate):
    """Count independent outlets rather than links or promotional wording."""
    return not weather_report(candidate.get('title','')) and (
        candidate.get('recent_independent_sources',0)>=3 or candidate.get('independent_sources',0)>=4
    )


def priority(candidate,recent_topics=()):
    if weather_report(candidate.get('title','')):return 180
    if candidate.get('kind')=='breaking':return 600
    topic=topic_for(candidate)
    score={'china_major':550,'china_case':540,'china':510,'breaking':460,'major':450,'curiosity':350,'hot':320,'society':200}[topic]
    if hot_pickup(candidate):
        recent=min(15,candidate.get('recent_independent_sources',0)*3)
        coverage=min(10,candidate.get('independent_sources',0))
        return min(590,max(score,410)+55+recent+coverage)
    if topic in {'curiosity','hot','society'} and list(recent_topics[:2]).count(topic)>=2:score-=75
    return score


def key_news(candidate):
    if weather_report(candidate.get('title','')):return False
    return candidate['kind']=='breaking' or topic_for(candidate) in {'china_major','china_case','china','major'}


def _lead(summary):
    paragraphs = (line.strip() for line in str(summary or '').splitlines())
    body = next((line for line in paragraphs if line and not line.startswith(('#', '图源', '来源：'))), '')
    return re.split(r'[。！？!?]', body, maxsplit=1)[0][:220]


def china_focus(title, summary=''):
    return bool(CHINA_FOCUS.search(title) or CHINA_FOCUS.search(_lead(summary)))


def breaking_focus(title, summary=''):
    text = title + '\n' + _lead(summary)
    if OLD.search(text) or DRILL_OR_PLAN.search(text):
        return False
    if IMMEDIATE_INCIDENT.search(title) and not weather_report(title):
        return True
    if not weather_report(title) and BREAKING.search(title) and IMMEDIATE_INCIDENT.search(text):
        return True
    return bool(re.search(r'暴雨(?:红色|橙色)?预警|红色预警|海啸警报|台风警报', title)
                and re.search(r'气象|应急|防灾|官方|即刻|紧急', text))


def worth_publishing(candidate, prepared=None):
    if candidate.get('kind') not in {'routine', 'breaking'}:
        return False
    prepared = prepared or {}
    title = prepared.get('title') or candidate.get('title', '')
    summary = prepared.get('body') or candidate.get('summary', '')
    if promotional_tourism(title, _lead(summary)) or OLD.search(title):
        return False
    if china_focus(title, summary):
        return True
    if breaking_focus(title, summary) and (candidate['kind']=='breaking' or weather_report(title)):
        return True
    return hot_pickup({**candidate, 'title': title})


def interval_minutes(limit):
    return 15 if limit>=EXPANDED_LIMIT else 30


def priority_reserve(limit):
    return PRIORITY_RESERVE if limit>=EXPANDED_LIMIT else 0


def accepts_priority(candidate,remaining,limit):
    reserve=priority_reserve(limit)
    if remaining<=0:return False
    if remaining>reserve or key_news(candidate):return True
    return remaining>CRITICAL_RESERVE and hot_pickup(candidate)


class AutoReject(ValueError):
    pass


def china_related(*texts):
    return any(CHINA.search(unicodedata.normalize('NFKC', str(text or ''))) for text in texts)


def validate_china_check(result, draft, material):
    """Keep the second fact check strict, and retain verbatim evidence for its identity claims."""
    if not isinstance(result, dict):
        raise AutoReject('涉中国人或中资的自动复核未返回有效结果。')
    confidence=result.get('confidence')
    checks=result.get('checks')
    if (result.get('safe') is not True or type(confidence) not in (int, float)
            or not 95<=confidence<=100 or not isinstance(checks,dict)
            or any(checks.get(key) is not True for key in ('identity','company_background','attribution'))):
        raise AutoReject('涉中国人或中资的国籍、身份、企业背景或来源措辞未核实，暂不自动发布。')
    claims=result.get('claims')
    if not isinstance(claims,list) or len(claims)>12:
        raise AutoReject('涉中国人或中资的身份依据不完整。')
    if china_related(draft['title'],draft['body']) and not claims:
        raise AutoReject('稿件涉及中国人或中资，但未提供对应的原文依据。')
    by_id={str(row['id']):row for row in material}
    draft_text=text_key(draft['title']+'\n'+draft['body'])
    for claim in claims:
        if not isinstance(claim,dict):raise AutoReject('涉中国人或中资的身份依据格式不正确。')
        text=str(claim.get('text') or '').strip();quote=str(claim.get('quote') or '').strip()
        source=by_id.get(str(claim.get('source_id')))
        if (not text_key(text) or len(text)>300 or text_key(text) not in draft_text
                or not source or not 12<=len(quote)<=500 or len(text_key(quote))<10
                or text_key(quote) not in text_key(source['text'])):
            raise AutoReject('涉中国人或中资的身份依据无法在来源正文中核对。')
    return {'safe':True,'confidence':confidence,'checks':{key:True for key in ('identity','company_background','attribution')},
            'claims':claims}


def stamp(value, *, zone=ZONE):
    try:
        result = datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return result if result.tzinfo else result.replace(tzinfo=zone)
    except (TypeError,ValueError):
        return None


def host(value):
    try:
        parsed=urlsplit(str(value));domain=(parsed.hostname or '').lower().removeprefix('www.')
        if parsed.scheme not in ('http','https') or parsed.username or parsed.password or parsed.port not in (None,80,443):return ''
        return domain
    except ValueError:return ''


def official(url):
    domain=host(url)
    return bool(domain and (domain.endswith('.go.th') or any(domain==name or domain.endswith('.'+name) for name in OFFICIAL)))


def trusted(url):
    domain=host(url)
    return official(url) or any(domain==name or domain.endswith('.'+name) for name in MEDIA)


def source_group(url):
    domain=host(url)
    aliases={'thaipbsworld.com':'thaipbs.or.th','nationtv.tv':'nationthailand.com'}
    for name in MEDIA:
        if domain==name or domain.endswith('.'+name):return aliases.get(name,name)
    return domain if official(url) else ''


def fresh_sources(rows, now, *, hours=2, require_body=True):
    result=[];seen=set()
    for row in rows:
        at=stamp(row.get('published_at'))
        url=str(row.get('url') or '')
        if (row.get('state') in {'filtered','facebook_lead','facebook_post'} or (require_body and not row.get('body_available'))
                or not trusted(url) or not at or not timedelta(0)<=now-at<=timedelta(hours=hours)):
            continue
        if url in seen:continue
        seen.add(url);result.append(row)
    return result


def corroborated(rows):
    return any(official(row['url']) for row in rows) or len({source_group(row['url']) for row in rows}-{''})>=2


def candidate_kind(title, summary=''):
    value=title+'\n'+summary
    if BLOCK.search(value) or OLD.search(value) or promotional_tourism(title,summary):return None
    if breaking_focus(title, summary):return 'breaking'
    return 'routine' if china_focus(title, summary) or CURIOSITY.search(value) or SOCIAL_NEWS.search(value) or CRIME.search(value) or ROUTINE.search(title) or LOCAL_LIFE.search(title) else None


def evergreen_candidate(title):
    return bool(EVERGREEN.search(title) and EVERGREEN_INTRO.search(title) and not (BLOCK.search(title) or OLD.search(title)
                                               or BREAKING.search(title) or VOLATILE.search(title) or EVERGREEN_NEWS.search(title)))


def source_hours(kind):
    return 2 if kind=='breaking' else 36 if kind=='morning' else FALLBACK_DAYS*24 if kind=='evergreen' else 24


def slot(now,interval=30):
    local=now.astimezone(ZONE)
    for start in range(22*60,6*60-1,-interval):
        if start==8*60:continue
        hour,minute=divmod(start,60)
        at=local.replace(hour=hour,minute=minute,second=0,microsecond=0)
        if timedelta(0)<=local-at<timedelta(minutes=min(20,interval)):return f'{hour:02d}:{minute:02d}'
    return None


def text_key(text):
    return re.sub(r'[^\w\u3400-\u9fff]','',unicodedata.normalize('NFKC',str(text)).lower())


def similar(a,b):
    a,b=text_key(a),text_key(b)
    if not a or not b:return False
    if a==b:return True
    left={a[i:i+2] for i in range(len(a)-1)};right={b[i:i+2] for i in range(len(b)-1)}
    return len(left&right)/max(1,len(left|right))>=0.82


def notice_expired(title, now):
    if not re.search(r'停电|停水|施工|封路|管制|展览|活动|赛事',title):return False
    dates=[]
    for match in re.finditer(r'(?:(20\d{2})年)?(\d{1,2})月(\d{1,2})(?:日)?(?:至|到|[-—–])(?:(\d{1,2})月)?(\d{1,2})日?',title):
        year,month,_,end_month,day=match.groups()
        try:dates.append(datetime(int(year or now.year),int(end_month or month),int(day),tzinfo=ZONE).date())
        except ValueError:pass
    if not dates:
        for match in re.finditer(r'(?:(20\d{2})年)?(\d{1,2})月(\d{1,2})日',title):
            year,month,day=match.groups()
            try:dates.append(datetime(int(year or now.year),int(month),int(day),tzinfo=ZONE).date())
            except ValueError:pass
    return bool(dates and max(dates)<now.astimezone(ZONE).date())


def validate_draft(draft, material, *, breaking, previous='', evergreen=False):
    if evergreen:raise AutoReject('旅游景点及本地生活补位已停用。')
    if not isinstance(draft,dict) or draft.get('suitable') is not True or draft.get('local_relevance') is not True:
        raise AutoReject('内容不符合自动发布类型。')
    confidence=draft.get('confidence')
    if type(confidence) not in (int,float) or confidence<90:raise AutoReject('事实把握不足。')
    title=str(draft.get('title') or '').strip()
    if not 6<=len(title)<=60 or not re.search(r'[\u3400-\u9fff]',title) or BLOCK.search(title) or OLD.search(title):raise AutoReject('标题不符合自动发布规则。')
    if promotional_tourism(title):raise AutoReject('不自动发布旅游景点介绍或攻略。')
    if draft.get('category') not in KINDS:raise AutoReject('内容分类不符合自动发布规则。')
    if previous and draft.get('material_update') is not True:raise AutoReject('同一事件没有实质新进展。')
    by_id={str(row['id']):row for row in material};facts=draft.get('facts')
    if not isinstance(facts,list) or not 2<=len(facts)<=12:raise AutoReject('缺少完整、可核对的事实。')
    paragraphs=[]
    for fact in facts:
        if not isinstance(fact,dict):raise AutoReject('事实格式不正确。')
        text=str(fact.get('text') or '').strip();evidence=fact.get('evidence')
        if not text or not isinstance(evidence,list) or not evidence:raise AutoReject('缺少事实出处。')
        backing=[]
        for item in evidence:
            if not isinstance(item,dict):raise AutoReject('事实证据格式不正确。')
            source=by_id.get(str(item.get('source_id')));quote=str(item.get('quote') or '').strip()
            if not source or not 12<=len(quote)<=500 or len(text_key(quote))<10 or text_key(quote) not in text_key(source['text']):
                raise AutoReject('证据无法在来源正文中核对。')
            backing.append(source)
        if (breaking or CRIME.search(title+'\n'+text)) and not corroborated(backing):raise AutoReject('突发事实未获官方或独立来源确认。')
        paragraphs.append(text)
    body='\n\n'.join(paragraphs)
    if not 80<=len(body)<=3500 or BLOCK.search(body) or re.search(r'https?://|www\.',body+'\n'+title):
        raise AutoReject('正文不符合自动发布规则。')
    if breaking and (draft.get('event_is_current') is not True or OLD.search(body)):
        raise AutoReject('事件时间或新旧状态未核实。')
    if evergreen:
        place=str(draft.get('place') or '').strip()
        source_text='\n'.join(str(row.get('title') or '')+'\n'+row['text'] for row in material)
        if (draft.get('evergreen') is not True or draft.get('category') not in {'tourism','life'}
                or not 2<=len(place)<=40 or text_key(place) not in text_key(source_text)
                or text_key(place) not in text_key(title+'\n'+body)):
            raise AutoReject('补充内容须为有来源依据的具体景点或本地生活介绍。')
        if VOLATILE.search(title+'\n'+body) or BREAKING.search(title+'\n'+body) or EVERGREEN_NEWS.search(title+'\n'+body):
            raise AutoReject('补充介绍含时效信息或当前经营状态，暂不自动发布。')
    if promotional_tourism(title,body):raise AutoReject('不自动发布旅游景点介绍或攻略。')
    numbers=set(re.findall(r'\d+(?:\.\d+)?',body+' '+title))
    evidence_numbers=set(re.findall(r'\d+(?:\.\d+)?',' '.join(row['text']+' '+str(row.get('published_at') or '') for row in material)))
    for number in list(evidence_numbers):
        if number.isdigit() and 2400<=int(number)<=2700:evidence_numbers.add(str(int(number)-543))
    if numbers-evidence_numbers:raise AutoReject('正文含来源材料没有的数字。')
    if previous and similar(previous,title+'\n'+body):raise AutoReject('同一事件内容重复。')
    return {'title':title,'body':body,'category':draft['category'],**({'fallback_topic':place} if evergreen else {})}
