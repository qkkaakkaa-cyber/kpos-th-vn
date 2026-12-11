"""Interactive preview of the redesigned KPOS workbench, with a local demo queue."""

from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
import re

import streamlit as st

from app.services import news
from app.ui.news_login import logout

NAV = ("新闻", "公众号剪辑", "智能剪辑", "手动上传", "生成记录", "我的")
FILTERS = ("推荐关注", "24小时热门", "一周热门", "华人", "社会", "深度话题", "最新")
MODES = ("中文社模式", "公众号模式", "外站新闻", "智能剪辑", "手动上传")
ANGLES = ("讲清时间线", "对华人和游客的影响", "各方怎么说", "对比类似事件", "引用官方数字", "接下来会怎样")
PAGE_SIZE = 20
ACTIVE_LIMIT = 5

# Editorial placeholders for layout and interaction review.
EXAMPLES = (
    ("泰国惩教署：蓬潘达与丈夫入狱首夜无特殊待遇", "社会", 12, 4, 1),
    ("玛诺车队抵达曼谷总理府，要求柴油每升下调10泰铢", "时政", 14, 5, -1),
    ("素察会见俄籍受害者，称将全面核查自由海滩土地买卖投诉", "社会", 16, 3, 0),
    ("曼谷警方逮捕两名中国籍电诈嫌疑人 一人涉非法入境", "华人", 4, 1, None),
    ("泰国气象厅更新南部强降雨预警至11月13日 北部降温3至5度", "天气", 14, 6, 0),
    ("曼谷警方增关披耶泰路应对总理府集会 封闭路段增至5处", "社会", 11, 3, 2),
    ("泰议长拒收废除6·6法令草案 人民党议员提三项建议", "时政", 9, 2, -2),
    ("泰议员指责泰自豪党阻挠国会委员会紧急审议湄赛河砷污染", "环境", 9, 3, 3),
    ("阿努廷假日召警察总长汇报案件，警方公告总理府周边50米禁集会", "时政", 7, 2, 0),
    ("芭提雅警方追回中国游客失窃名表，两嫌疑人供认取走", "犯罪", 5, 0, None),
    ("警方持搜查令突查农普鲁豪宅，控制8名中国籍和2名缅甸籍人员", "犯罪", 8, 5, -4),
    ("泰国机场更新旅客高峰期出行指引", "交通", 6, 2, 0),
    ("清迈发布冬季空气质量监测通报", "环境", 5, 3, 0),
    ("泰国有关部门说明电子入境表填写方式", "华人", 6, 2, 0),
    ("曼谷公交发布周末线路调整通知", "交通", 4, 2, 0),
    ("社区救援队通报暴雨后的搜救情况", "社会", 8, 4, 0),
    ("商会讨论边境贸易与物流安排", "财经", 6, 3, 0),
    ("清莱公布河流水质监测结果", "环境", 6, 4, 0),
    ("华文学校举办跨文化交流活动", "华人", 3, 5, 0),
    ("地方政府更新市场与街道整修计划", "社会", 5, 2, 0),
    ("旅游部门发布假期海岛出行提示", "交通", 5, 3, 0),
    ("曼谷社区开展公共安全演练", "社会", 4, 4, 0),
    ("泰国华商组织举办青年创业交流会", "华人", 3, 4, 0),
    ("气象部门说明季节性降雨变化", "天气", 4, 3, 0),
)
FOLLOW_UP = ("6分钟前", "2小时前", "3小时前", "48分钟前", "1小时前", "1小时前",
             "2小时前", "3小时前", "4小时前", "5小时前", "5小时前")
SOURCE_HELP = ("「公众号模式」贴 mp.weixin.qq.com 文章链接；「外站新闻」贴泰文、英文等网站链接，"
               "先翻译成中文再写口播；「智能剪辑」写一句事件提示或贴文案，系统查资料、找素材；"
               "「手动上传」用自己的图片和视频。下面的新闻列表只在中文社模式显示。")


def _navigate(screen):
    st.session_state["kpos_preview_screen"] = screen


def _open_studio(article, mode="快讯"):
    st.session_state["kpos_preview_article"] = article
    st.session_state["kpos_preview_style"] = mode
    st.session_state["kpos_preview_angle"] = ""
    _navigate("工作台")


def _jobs():
    return st.session_state.setdefault("kpos_preview_jobs", [])


def _enqueue(title, mode, angle=""):
    jobs = _jobs()
    if len(jobs) >= ACTIVE_LIMIT:
        st.session_state["kpos_preview_notice"] = "进行中已满 5 条，先在生成记录中取消一条排队任务。"
        return
    jobs.append({"title": title, "mode": mode, "angle": angle})
    st.session_state["kpos_preview_notice"] = f"已加入预览队列 · {mode}"


def _add_angle(angle):
    current = st.session_state.get("kpos_preview_angle", "").strip()
    if angle not in current.split("；"):
        st.session_state["kpos_preview_angle"] = "；".join(filter(None, (current, angle)))[:300]


def _enqueue_studio(article):
    mode = st.session_state["kpos_preview_style"]
    angle = st.session_state.get("kpos_preview_angle", "").strip() if mode == "深度解析" else ""
    _enqueue(article["title"], mode, angle)


def _load_articles(lines, mode):
    sources = list(dict.fromkeys(line.strip() for line in lines if line.strip()))
    if not 1 <= len(sources) <= 5:
        st.error("请填写 1 到 5 条链接，每行一条。")
        return []

    def extract(url):
        try:
            url = news.validate_news_source_url(url, source_mode=mode)
            return news.extract_article(url, source_mode=mode), ""
        except (ValueError, OSError, news.NewsImportError):
            return None, url

    with st.spinner("正在读取原文…"), ThreadPoolExecutor(max_workers=3) as workers:
        results = list(workers.map(extract, sources))
    for _, failed in results:
        if failed:
            st.warning(f"未能提取：{failed}")
    return [article for article, _ in results if article]


def _article_actions(article, key):
    count = len(article.get("image_urls", []))
    actions = st.columns(4)
    actions[0].button("快讯", key=f"{key}_brief", disabled=count < 2,
                      on_click=_open_studio, args=(article, "快讯"), width="stretch")
    actions[1].button("深度（可写提示）", key=f"{key}_deep", disabled=count < 2,
                      on_click=_open_studio, args=(article, "深度解析"), width="stretch")
    actions[2].button("图文", key=f"{key}_article", on_click=_open_studio,
                      args=(article, "图文"), width="stretch")
    actions[3].button("打开工作台", key=f"{key}_open", on_click=_open_studio,
                      args=(article,), width="stretch")


def _change_source():
    mode = st.session_state["kpos_preview_source"]
    screen = "公众号剪辑" if mode == "公众号模式" else mode
    if screen in NAV:
        _navigate(screen)
        st.session_state["kpos_preview_source"] = MODES[0]


def _refresh_news():
    active = st.session_state.get("kpos_preview_filter", FILTERS[1])
    st.session_state.pop(f"kpos_preview_page_{FILTERS.index(active)}", None)


def _news_list():
    with st.container(key="kpos_preview_sources"):
        modes, link = st.columns([308, 450], gap=None, vertical_alignment="center")
        mode = modes.segmented_control("剪辑来源", MODES, default=MODES[0], key="kpos_preview_source",
                                       required=True, label_visibility="collapsed", on_change=_change_source,
                                       width="stretch")
        with link, st.form("kpos_preview_link", border=False):
            field, action = st.columns([400, 44], gap=None, vertical_alignment="center")
            placeholder = "粘贴外站新闻链接" if mode == "外站新闻" else "粘贴泰国中文社新闻链接，如 https://thais.com/news-10023/"
            url = field.text_input("新闻链接", placeholder=placeholder, label_visibility="collapsed",
                                   icon=":material/link:")
            submitted = action.form_submit_button("打开", type="primary", width="stretch")
        st.html(f'<p class="kp-source-help">{SOURCE_HELP}</p>')
    if submitted:
        articles = _load_articles([url], "external" if mode == "外站新闻" else "thais")
        if articles:
            _open_studio(articles[0])
            st.rerun()
    if mode == "外站新闻":
        return
    with st.container(key="kpos_preview_categories"):
        tabs, legend = st.columns([4, 2], gap=None, vertical_alignment="center")
        active = tabs.segmented_control("新闻分类", FILTERS, default=FILTERS[1], required=True,
                                        key="kpos_preview_filter", label_visibility="collapsed")
        legend.html('<div class="kp-legend">和上一轮比 · 17:45 更新 · <b class="up">▲上升</b> '
                    '<b class="down">▼下降</b></div>')
    rows = list(enumerate(EXAMPLES))
    if active in ("华人", "社会"):
        rows = [row for row in rows if row[1][1] == active or (active == "华人" and row[0] in (9, 10))]
    elif active == "一周热门":
        rows.sort(key=lambda row: -row[1][2])
    elif active == "推荐关注":
        rows = [row for row in rows if row[1][3] >= 2]
    elif active == "深度话题":
        rows = [row for row in rows if row[1][2] >= 7 and row[1][3] >= 2]
    elif active == "最新":
        rows.reverse()
    last = (len(rows) - 1) // PAGE_SIZE
    page_key = f"kpos_preview_page_{FILTERS.index(active)}"
    page = min(st.session_state.get(page_key, 0), last)
    for rank, (index, (title, section, media, images, movement)) in enumerate(
        rows[page * PAGE_SIZE:(page + 1) * PAGE_SIZE], page * PAGE_SIZE + 1,
    ):
        article = {"title": title, "image_urls": [""] * images, "preview": True}
        with st.container(key=f"kpos_preview_news_row_{index}"):
            visual, headline, graphic, brief, deep = st.columns([98, 370, 54, 85, 85], gap=None,
                                                                vertical_alignment="center")
            if movement is None:
                change, move_class = "新", "new"
            elif movement == 0:
                change, move_class = "–", "same"
            else:
                direction, move_class = ("▲", "up") if movement > 0 else ("▼", "down")
                change = f"{direction}{abs(movement)}"
            tone = (0, 1, 0, 1, 2, 0, 1, 0, 0, 1, 0)[index % 11]
            visual.html(f'<div class="kp-visual"><div class="kp-rank {move_class}"><b>{rank}</b>'
                        f'<small>{change}</small></div><div class="kp-thumb tone-{tone}" '
                        f'aria-label="{images} 张示例原图"><span class="{"few" if images < 2 else ""}">▧ {images}</span></div></div>')
            follow_up = f" · {FOLLOW_UP[index]}跟进" if index < len(FOLLOW_UP) else ""
            is_chinese = section == "华人" or index in (9, 10)
            section_name = "社会" if section == "华人" else section
            warning = {0: "没有原图，点「图文」去一键找图", 1: "原图只有 1 张，不够剪视频"}.get(images)
            tags = '<span class="kp-chinese">华人</span>' if is_chinese else ""
            if warning:
                tags += f'<span class="kp-photo-warning">{warning}</span>'
            with headline, st.container(key=f"kpos_preview_headline_{index}"):
                st.button(title, key=f"kp_open_{index}", type="tertiary", on_click=_open_studio, args=(article,))
                st.html(f'<div class="kp-meta">{tags}<span class="kp-heat" style="--heat:{media * 2}px"></span>'
                        f'<strong>{media}家媒体</strong><span>{escape(section_name)}{follow_up}</span></div>')
            graphic.button("图文", key=f"kp_graphic_{index}", width="stretch", icon=":material/image:",
                           on_click=_open_studio, args=(article, "图文"))
            brief.button("快讯", key=f"kp_brief_{index}", width="stretch", disabled=images < 2,
                         icon=None if images < 2 else ":material/bolt:",
                         on_click=_enqueue, args=(title, "快讯"))
            deep.button("深度", key=f"kp_deep_{index}", width="stretch", type="primary", disabled=images < 2,
                        icon=None if images < 2 else ":material/ondemand_video:",
                        on_click=_open_studio, args=(article, "深度解析"))
    prev, count, following = st.columns([1, 4, 1], vertical_alignment="center")
    prev.button("上一页", key="kp_prev", disabled=page == 0, on_click=st.session_state.update,
                args=({page_key: page - 1},), width="stretch")
    count.caption(f"共 {len(rows)} 条 · 每页 20 条 · 第 {page + 1} / {last + 1} 页")
    following.button("下一页", key="kp_next", disabled=page == last, on_click=st.session_state.update,
                     args=({page_key: page + 1},), width="stretch")


def _wechat():
    st.caption("每行一个公众号文章链接，最多 5 条。")
    with st.form("kpos_preview_wechat", border=False):
        text = st.text_area("公众号文章链接", placeholder="https://mp.weixin.qq.com/s/…")
        if st.form_submit_button("提取文章", type="primary"):
            incoming = _load_articles(text.splitlines(), "wechat")
            previous = st.session_state.get("kpos_preview_wechat_articles", [])
            st.session_state["kpos_preview_wechat_articles"] = list({
                article["url"]: article for article in [*incoming, *previous]
            }.values())[:20]
    for index, article in enumerate(st.session_state.get("kpos_preview_wechat_articles", [])):
        with st.container(border=True):
            st.subheader(article["title"])
            st.caption(f"{article.get('source_name', '')} · {article.get('published_date', '')} · "
                       f"{len(article['text'])} 字 · {len(article['image_urls'])} 张原图")
            _article_actions(article, f"kp_wechat_{index}")


def _studio():
    st.button("返回新闻", type="tertiary", on_click=_navigate, args=("新闻",))
    article = st.session_state["kpos_preview_article"]
    st.subheader(article["title"])
    if article.get("url"):
        st.link_button("打开原文", article["url"])
    mode = st.segmented_control("制作方式", ("快讯", "深度解析", "图文"),
                                key="kpos_preview_style", required=True)
    if mode == "图文":
        if article.get("text"):
            st.text_area("文章正文", value=article["text"], height=260)
        else:
            st.caption("这是一条示例新闻。粘贴真实文章链接可以预览正文。")
        return
    st.caption(f"原图 {len(article.get('image_urls', []))} 张")
    if mode == "深度解析":
        st.text_area("给深度的提示", max_chars=300, key="kpos_preview_angle",
                     placeholder="例如：重点讲对华人和游客的影响，梳理事件时间线。")
        for col, angle in zip(st.columns(3), ANGLES[:3]):
            col.button(angle, on_click=_add_angle, args=(angle,), width="stretch")
        for col, angle in zip(st.columns(3), ANGLES[3:]):
            col.button(angle, on_click=_add_angle, args=(angle,), width="stretch")
        st.caption("提示只指定报道角度，文案要以核实到的资料为准。")
    st.button("加入预览队列", type="primary", disabled=len(article.get("image_urls", [])) < 2,
              on_click=_enqueue_studio, args=(article,))


def _manual(screen):
    is_upload = screen == "手动上传"
    with st.form(f"kpos_preview_{screen}"):
        text = st.text_area("新闻资料或口播文案" if is_upload else "事件提示或口播文案")
        if is_upload:
            files = st.file_uploader("图片或视频", accept_multiple_files=True, type=["png", "jpg", "webp", "mp4", "mov"])
            st.radio("文案处理", ["按模板改写", "原样配音"], horizontal=True)
        else:
            st.text_area("参考视频链接（选填）", placeholder="每行一条，最多 3 条")
            st.text_input("补充线索（选填）")
        if st.form_submit_button("加入预览队列", type="primary"):
            if not text.strip() or (is_upload and not files):
                st.warning("请补齐文案和必填素材。")
            else:
                _enqueue(text.strip().splitlines()[0][:55], screen)
                st.rerun()


def _records():
    jobs = _jobs()
    st.caption(f"进行中 {len(jobs)} 条 · 上限 {ACTIVE_LIMIT} 条")
    if not jobs:
        st.info("队列暂无任务。从新闻列表选择一条快讯，或打开深度工作台。")
    for index, job in enumerate(jobs):
        with st.container(border=True):
            st.markdown(f"**{escape(job['title'])}**")
            st.caption(f"{job['mode']} · " + ("剪辑中（预览）" if index == 0 else f"排第 {index} 位"))
            if job["angle"]:
                st.caption(f"深度提示：{job['angle']}")
            if index == 0:
                st.progress(46)
            elif st.button("取消排队", key=f"kp_cancel_{index}"):
                jobs.pop(index)
                st.rerun()


def render_workbench_preview(user):
    st.html(Path(__file__).with_name("kpos_workbench_preview.css"))
    if notice := st.session_state.pop("kpos_preview_notice", ""):
        st.toast(notice)
    screen = st.session_state.get("kpos_preview_screen", "新闻")
    jobs = _jobs()
    with st.container(key="kpos_preview_shell"):
        sidebar, main = st.columns([1, 5.5], gap=None)
        with sidebar, st.container(key="kpos_preview_sidebar"):
            st.html('<div class="kp-brand"><span>K</span><div><b>KPOS</b><small>中文社传媒 · 剪辑工作台</small></div></div>')
            icons = ("feed", "forum", "edit", "upload", "format_list_bulleted", "person")
            for index, (item, icon) in enumerate(zip(NAV, icons)):
                selected = item == screen or (item == "新闻" and screen == "工作台")
                with st.container(key=f"kp_nav_{index}"):
                    st.button(item, width="stretch", icon=f":material/{icon}:",
                              type="primary" if selected else "tertiary", key=f"kp_nav_action_{index}",
                              on_click=_navigate, args=(item,))
                    if item == "生成记录" and jobs:
                        st.html(f'<span class="kp-job-badge" aria-label="{len(jobs)} 条进行中">{len(jobs)}</span>')
            with st.container(key="kpos_preview_queue"):
                st.caption(f"进行中 {len(jobs)} 条 · 上限 {ACTIVE_LIMIT} 条")
                for index, job in enumerate(jobs):
                    st.caption(f"{'剪辑中' if index == 0 else f'排第 {index} 位'} · {job['title'][:13]}")
                st.caption(f"本地预览 · {re.sub(r'[0-9]{4}$', '••••', user['employee_id'])}")
        with main:
            with st.container(key="kpos_preview_top"):
                if screen == "新闻":
                    title, country, refresh = st.columns([9, 1, 1], gap=None, vertical_alignment="center")
                    title.html('<div class="kp-top-title"><h1>新闻</h1><small>'
                               '点「快讯」「深度」直接生成；点标题进工作台，可以改设置、做图文</small></div>')
                    country.selectbox("工作区", ("泰国中文社",), key="kp_news_workspace", label_visibility="collapsed")
                    refresh.button("刷新", icon=":material/refresh:", key="kp_news_refresh",
                                   on_click=_refresh_news)
                else:
                    st.html(f'<div class="kp-top-title"><h1>{screen}</h1></div>')
            with st.container(key="kpos_preview_content"):
                if screen == "新闻":
                    _news_list()
                elif screen == "公众号剪辑":
                    _wechat()
                elif screen in ("智能剪辑", "手动上传"):
                    _manual(screen)
                elif screen == "生成记录":
                    _records()
                elif screen == "工作台":
                    _studio()
                elif screen == "我的":
                    st.write("预览编辑")
                    st.button("退出预览账号", on_click=logout)
