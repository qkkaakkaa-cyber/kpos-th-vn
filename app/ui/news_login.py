"""Login gate and administrator controls for the branded news site."""

from contextlib import contextmanager
from datetime import datetime
import json
import re
import sqlite3
from time import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import streamlit as st

from app.services import kpos_workspaces
from app.services.news_auth import LoginError, StaffStore
from app.ui.kpos_login_view import employee_login_panel
from app.ui.staff_code import staff_code_input

SESSION_SECONDS = 12 * 60 * 60
# Browser cookie holding a random login token (never the staff code). A page
# refresh starts a new Streamlit session; this token restores the login.
SESSION_COOKIE = "mk_news_session"
_STAFF_COUNTRIES = {"th": ("泰国", "66"), "vn": ("越南", "84"), "my": ("大马", "60")}


def client_ip():
    address = st.context.ip_address
    if address:
        return address
    # Streamlit returns None for loopback connections; do not invent a public IP.
    host = urlsplit(st.context.url or "").hostname
    if host in {"localhost", "127.0.0.1", "::1"}:
        return "::1" if host == "::1" else "127.0.0.1"
    return "未知"


def _session_cookie():
    try:
        token = st.context.cookies.get(_cookie_name())
    except Exception:
        return None
    return token if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{20,128}", token) else None


def _cookie_name():
    return kpos_workspaces.cookie_name(StaffStore().workspace) if _unified_web() else SESSION_COOKIE


def _unified_web():
    host = st.context.headers.get("Host", "").partition(":")[0].lower()
    if not host:
        host = urlsplit(st.context.url or "").hostname
    return kpos_workspaces.enabled() and kpos_workspaces.is_kpos_host(host)


def current_user(store=None):
    # Retired handoff links never authenticate a user; keep normal login intact.
    for key in list(st.query_params):
        if key.startswith("radar_"):
            st.query_params.pop(key, None)
    employee_id = st.session_state.get("news_employee_id")
    if employee_id and time() < st.session_state.get("news_login_expires", 0):
        token = st.session_state.get("news_session_token")
        user = (store or StaffStore()).resume_session(token)
        return user if user and user["employee_id"] == employee_id else None
    token = _session_cookie()
    if not token or token == st.session_state.get("news_revoked_session"):
        return None
    user = (store or StaffStore()).resume_session(token)
    if not user:
        return None
    expires = datetime.fromisoformat(user.pop("session_expires_at")).timestamp()
    st.session_state["news_employee_id"] = user["employee_id"]
    st.session_state["news_login_expires"] = min(expires, time() + SESSION_SECONDS)
    st.session_state["news_session_token"] = token
    return user


def _start_session(store, user):
    token = store.create_session(user["employee_id"], client_ip(), SESSION_SECONDS)
    st.session_state["news_employee_id"] = user["employee_id"]
    st.session_state["news_login_expires"] = time() + SESSION_SECONDS
    st.session_state["news_session_token"] = token
    st.session_state["news_session_cookie_pending"] = token
    st.session_state.pop("news_clear_session_cookie", None)


def _write_session_cookie(token):
    """Set (token) or delete (empty) the login cookie in this browser."""
    max_age = SESSION_SECONDS if token else 0
    key = "news_session_cookie_set" if token else "news_session_cookie_clear"
    with st.container(key=key):
        st.html(
            "<script>(function(){var secure=location.protocol==='https:'?'; Secure':'';"
            f"document.cookie='{_cookie_name()}={token}; Max-Age={max_age}; Path=/; SameSite=Lax'+secure;"
            "})();</script>",
            unsafe_allow_javascript=True,
        )


def _open_workspace(country, destination, session=None):
    cookies = [f"kpos_country={country}; Path=/; SameSite=Lax"]
    if session:
        name = kpos_workspaces.cookie_name(country)
        cookies.append(f"{name}={session['token']}; Max-Age={session['expires_in']}; Path=/; SameSite=Lax")
    st.html(
        "<script>(()=>{const secure=location.protocol==='https:'?'; Secure':'';"
        f"for(const cookie of {json.dumps(cookies)})document.cookie=cookie+secure;"
        f"location.replace({json.dumps(destination)});"
        "})();</script>",
        unsafe_allow_javascript=True,
    )
    st.stop()


def _sync_session_cookie():
    if st.session_state.get("news_session_cookie_pending"):
        _write_session_cookie(st.session_state["news_session_cookie_pending"])
    elif st.session_state.get("news_clear_session_cookie"):
        _write_session_cookie("")
        if _unified_web():
            names = [kpos_workspaces.cookie_name(peer) for peer in _STAFF_COUNTRIES]
            st.html(
                f"<script>for(const name of {json.dumps(names)})"
                "document.cookie=name+'=; Max-Age=0; Path=/; SameSite=Lax';</script>",
                unsafe_allow_javascript=True,
            )


def logout():
    token = st.session_state.get("news_session_token") or _session_cookie()
    if token:
        try:
            StaffStore().end_session(token)
        except sqlite3.Error:
            pass
    if _unified_web():
        for peer in _STAFF_COUNTRIES:
            if peer == StaffStore().workspace:
                continue
            peer_token = st.context.cookies.get(kpos_workspaces.cookie_name(peer))
            if peer_token:
                try:
                    kpos_workspaces.revoke_session(peer, peer_token, client_ip())
                except ValueError:
                    pass
    st.session_state.clear()
    st.query_params.clear()
    st.session_state["news_clear_session_cookie"] = True
    if token:
        st.session_state["news_revoked_session"] = token


def require_login(admin=False):
    unified = _unified_web()
    if unified:
        st.set_page_config(page_title="KPOS 总后台" if admin else "KPOS 剪辑工作台")
    _app_theme()
    _translation_guard()
    _sync_session_cookie()
    try:
        store = StaffStore()
        if store.is_ip_blocked(client_ip()):
            st.error("该IP已被封禁，请联系管理员。")
            st.stop()
        user = current_user(store=store)
    except sqlite3.Error:
        st.error("登录服务暂时忙，请稍后重试。")
        st.stop()
    if admin and unified and store.workspace != "th":
        _open_workspace("th", "/mika")
    if user and (not admin or user["role"] == "admin"):
        return user
    redesigned = unified and not admin
    panel = employee_login_panel() if redesigned else _classic_login_panel(unified, admin, store)
    with panel:
        password = None
        if admin:
            with st.form("staff_login", clear_on_submit=True):
                employee_id = st.text_input(
                    "管理员账号", max_chars=32, key="news_login_id"
                )
                password = st.text_input(
                    "密码",
                    type="password",
                    max_chars=128,
                    key="news_login_password",
                )
                submitted = st.form_submit_button(
                    "登录", type="primary", use_container_width=True
                )
        else:
            employee_id = staff_code_input(
                feedback=st.session_state.get("news_staff_login_feedback"),
                kpos_layout=redesigned,
            )
            submitted = bool(employee_id)
        if submitted:
            try:
                if not admin and unified:
                    country = kpos_workspaces.employee_country(employee_id)
                    if country and country != store.workspace:
                        session = kpos_workspaces.employee_session(country, employee_id, client_ip(), SESSION_SECONDS)
                        _open_workspace(country, "/", session)
                user = (
                    store.authenticate_admin(employee_id, password, client_ip())
                    if admin
                    else store.authenticate_staff(employee_id, client_ip())
                )
                st.session_state.pop("news_staff_login_feedback", None)
                _start_session(store, user)
                # The cookie is written at the top of the next run.
                st.rerun()
            except (ValueError, sqlite3.Error) as exc:
                message = "登录服务暂时忙，请稍后重试。" if isinstance(exc, sqlite3.Error) else str(exc)
                if admin:
                    st.error(message)
                else:
                    previous = st.session_state.get("news_staff_login_feedback") or {}
                    st.session_state["news_staff_login_feedback"] = {
                        "error": message, "attempt": previous.get("attempt", 0) + 1,
                    }
                    st.rerun()
    st.stop()


@contextmanager
def _classic_login_panel(unified, admin, store):
    columns = st.columns([1, 2, 1])
    with columns[1]:
        with st.container(key="news_login_card", border=True):
            if unified:
                st.title("KPOS 总后台" if admin else "KPOS 剪辑工作台")
                st.caption("泰国、越南工作区" if admin else "按工号前缀进入对应国家的工作区")
            else:
                st.markdown('<h1><a href="https://thais.com/" target="_blank" '
                            'rel="noopener noreferrer" style="color:inherit;text-decoration:none">'
                            '泰国中文社</a></h1>', unsafe_allow_html=True)
                login_label = "总后台登录" if admin else "新闻视频制作系统"
                st.caption(f"{store.country}工作区 · {login_label}" if store.country else login_label)
            yield
            st.caption("仅限总管理员进入。" if admin else "输入7位工号即可登录")


_TRANSLATION_GUARD = """<script>(()=>{
  // Browser machine translation rewrites React's text nodes; the next rerun
  // then fails with "removeChild ... not a child of this node". Keep the page
  // marked as Chinese/no-translate (also for tabs opened before the static
  // index was patched) and tell the user if a translator already ran.
  const html=document.documentElement;
  html.lang='zh-CN';html.setAttribute('translate','no');html.classList.add('notranslate');
  const translated=()=>/\\btranslated-(?:ltr|rtl)\\b/.test(html.className)||!!document.querySelector(
    'font[style*="vertical-align: inherit"],[_msttexthash],[data-immersive-translate-walked]');
  const warn=()=>{
    if(!translated()||document.getElementById('thais-translate-warning'))return;
    const note=document.createElement('div');note.id='thais-translate-warning';note.setAttribute('translate','no');
    note.textContent='检测到浏览器正在翻译本页，这会导致页面崩溃。请在地址栏翻译图标中选择“一律不翻译”或关闭翻译插件，然后刷新页面。';
    note.style.cssText='position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#b83148;color:#fff;padding:10px 16px;font:14px/1.5 sans-serif;text-align:center';
    document.body.appendChild(note);
    console.warn('[thais] browser translation detected; page must be reloaded with translation off');
  };
  warn();
  if(!window.__thaisTranslationWatch){
    window.__thaisTranslationWatch=new MutationObserver(warn);
    window.__thaisTranslationWatch.observe(html,{attributes:true,attributeFilter:['class','lang']});
    setTimeout(warn,3000);
  }
})();</script>"""


def _translation_guard():
    with st.container(key="news_translation_guard"):
        st.html(_TRANSLATION_GUARD, unsafe_allow_javascript=True)


def _app_theme():
    st.html("""<style>
    .stApp {background:#f7f6f3;color:#30263c;--st-primary-color:#713b9e;
      --st-text-color:#30263c;--st-secondary-background-color:#f4f2ef}
    [data-testid="stHeader"] {background:transparent}
    .stApp h1,.stApp h2,.stApp h3,.stApp label,.stApp [data-testid="stMarkdownContainer"],
    .stApp [data-testid="stCaptionContainer"] {color:#493c57}
    .stApp a {color:#673394}
    .stApp [data-testid="stForm"],.stApp [data-testid="stExpander"],
    .st-key-news_login_card,.st-key-news_staff_accounts [data-testid="stVerticalBlockBorderWrapper"] {
      background:#fff;border-color:#ded8e7!important;border-radius:8px}
    .st-key-news_create_card,.st-key-news_result_card,
    [class*="st-key-news_article_card_"],[class*="st-key-staff_account_card_"] {
      background:#fff!important;border:1px solid #dedbd7!important;border-radius:8px}
    .st-key-news_create_card {padding:26px!important;gap:22px!important}
    .st-key-news_result_card {padding:26px!important;gap:18px!important;margin-top:8px}
    .st-key-news_import_mode [role="radiogroup"] {gap:12px!important;flex-wrap:wrap}
    .st-key-news_import_mode [data-testid="stWidgetLabel"] {margin-bottom:10px}
    .st-key-news_import_mode button[data-variant="segmented_control"] {
      min-width:144px;min-height:44px;margin:0!important;padding:10px 22px!important}
    .st-key-news_create_card [data-testid="stTextInputRootElement"] {min-height:46px}
    [class*="st-key-news_article_card_"] {padding:18px 20px!important;margin-bottom:10px}
    [class*="st-key-news_article_card_"] [data-testid="stMarkdownContainer"] p {line-height:1.65}
    [class*="st-key-news_article_card_"] button[kind="secondary"] {
      background:linear-gradient(120deg,#623394,#8b4dc4)!important;
      color:#fff!important;border-color:#713b9e!important;min-height:40px}
    [class*="st-key-news_article_card_"] button[kind="secondary"] * {color:#fff!important}
    .stApp [role="tablist"] {gap:20px;padding-top:6px;margin-bottom:14px}
    .stApp [data-testid="stExpander"] details {
      background:#fff;border:1px solid #dedbd7;border-radius:6px;overflow:hidden}
    .stApp [data-testid="stExpander"] summary {
      background:#fff!important;color:#573176!important;border-radius:6px}
    .stApp [data-testid="stExpander"] summary:hover {background:#f5f0f9!important}
    .stApp [data-testid="stExpander"] details[open]>summary {
      border-bottom:1px solid #e6e1e8;border-radius:6px 6px 0 0}
    .stApp [data-testid="stExpander"] summary [data-testid="stMarkdownContainer"],
    .stApp [data-testid="stExpander"] summary [data-testid="stMarkdownContainer"] p,
    .stApp [data-testid="stExpander"] summary [data-testid="stIconMaterial"] {color:#573176!important}
    .stApp [data-testid="stExpanderDetails"] {background:#fff;color:#41384b}
    .stApp [data-testid="stCaptionContainer"],
    .stApp [data-testid="stCaptionContainer"] p {color:#73697c!important}
    .stApp [data-testid="stSelectbox"] [role="group"] {
      background:#fff;border-color:#dedbd7;border-radius:6px}
    .stApp [data-testid="stSelectbox"] button {color:#65358b}
    .stApp [data-testid="stTooltipIcon"] {color:#81718d}
    .stApp [data-testid="stMetricLabel"],.stApp [data-testid="stMetricValue"],
    .stApp [data-testid="stWidgetLabel"],.stApp [data-testid="stWidgetLabel"] * {color:#41384b}
    .stApp [role="tablist"] {border-bottom-color:#dedbd7}
    .stApp [data-testid="stTextInputRootElement"],
    .stApp [data-testid="stTextAreaRootElement"],
    .stApp [data-testid="stNumberInputContainer"],
    .stApp [role="combobox"] {background:#fff;color:#30263c;border-color:#dedbd7}
    .stApp input,.stApp textarea {background:#fff;color:#30263c}
    .stApp [data-testid="stTextInputRootElement"],.stApp [role="combobox"],
    .stApp [data-testid="stTextAreaRootElement"] {border-radius:6px}
    .stApp [data-testid="stButton"] button,.stApp [data-testid="stFormSubmitButton"] button {border-radius:6px}
    .stApp [role="combobox"]:focus-within {border-color:#8a52b0}
    [role="listbox"],[role="option"] {background:#fff;color:#30263c}
    [role="option"][aria-selected="true"] {background:#eee6f5;color:#542a77}
    .stApp [data-baseweb="input"],.stApp [data-baseweb="select"]>div {
      background:#fff;color:#30263c;border-color:#d6cfde}
    .stApp input {color:#30263c!important}
    .stApp input::placeholder,.stApp textarea::placeholder {
      color:#8a8590!important;opacity:1!important;-webkit-text-fill-color:#8a8590!important}
    .stApp button[kind="primary"],.stApp [data-testid="stFormSubmitButton"] button {
      background:linear-gradient(120deg,#623394,#8b4dc4)!important;
      color:#fff!important;border-color:#713b9e!important;border-radius:6px}
    .stApp button[kind="primary"] *,
    .stApp [data-testid="stFormSubmitButton"] button * {color:#fff!important}
    .stApp button[kind="secondary"] {background:white;color:#65358b;border-color:#d5c6e3}
    .stApp button[kind="secondary"]:hover {background:#f1eaf7;border-color:#a478c4}
    .stApp [role="tab"] {color:#776b83}
    .stApp [role="tab"][aria-selected="true"],
    .stApp [role="tab"][aria-selected="true"] [data-testid="stMarkdownContainer"] {color:#6b3594}
    .stApp [data-baseweb="tab-highlight"] {background:linear-gradient(90deg,#9651d2,#cca2f1)}
    .stApp button[data-variant="segmented_control"] {
      background:#fff!important;border:1px solid #d5c6e3!important;color:#65358b!important;border-radius:6px}
    .stApp button[data-variant="segmented_control"] * {color:#65358b!important}
    .stApp button[data-variant="segmented_control"][aria-checked="true"] {
      background:linear-gradient(120deg,#623394,#8b4dc4)!important;border-color:#713b9e!important;color:#fff!important}
    .stApp button[data-variant="segmented_control"][aria-checked="true"] * {color:#fff!important}
    .stApp .react-aria-SelectionIndicator {background:linear-gradient(90deg,#9651d2,#cca2f1)!important}
    .stApp [data-testid="stCode"] {background:#f5f1f8;border:1px solid #e4dbe9;border-radius:6px}
    .stApp [data-testid="stCode"] pre {background:#f5f1f8}
    .stApp [data-testid="stCode"] code {color:#593176!important}
    .stApp [data-testid="stElementToolbar"] {
      opacity:1!important;visibility:visible!important}
    .st-key-news_staff_accounts [data-testid="stCode"]>div {
      opacity:1!important;visibility:visible!important}
    .st-key-news_staff_accounts button[aria-label="Copy to clipboard"] {
      color:#65358b!important;opacity:1!important;visibility:visible!important}
    .st-key-news_title_clipboard [data-testid="stCode"] {
      background:transparent;border:0;overflow:visible}
    .st-key-news_title_clipboard [data-testid="stCode"] pre {display:none}
    .st-key-news_title_clipboard [data-testid="stCode"]>div,
    .st-key-news_title_clipboard [data-testid="stCode"]>div>div {
      position:static!important;opacity:1!important;visibility:visible!important;
      display:flex;justify-content:flex-start;transform:none!important}
    .st-key-news_title_clipboard button[kind="elementToolbar"] {
      background:linear-gradient(120deg,#623394,#8b4dc4)!important;
      color:#fff!important;border:1px solid #713b9e;border-radius:6px;
      width:auto!important;height:auto!important;min-height:44px;padding:8px 14px;gap:6px}
    .st-key-news_result_card [data-testid="stTextInputRootElement"] {min-height:44px}
    .st-key-news_title_clipboard button[kind="elementToolbar"]::after {
      content:"复制标题";font-size:14px;white-space:nowrap}
    .stApp [data-testid="stAlert"] {color:#493c57}
    /* Alert bodies must not inherit a dark markdown background. */
    .stApp [data-testid="stAlert"] [data-testid="stAlertContent"],
    .stApp [data-testid="stAlert"] [data-testid="stMarkdownContainer"],
    .stApp [data-testid="stAlert"] [data-testid="stMarkdownContainer"] :is(p,span,strong,em) {
      background:transparent!important;background-color:transparent!important;
      color:#493c57!important;-webkit-text-fill-color:#493c57!important;opacity:1!important}
    .st-key-news_translation_guard {display:none!important}
    .st-key-news_session_cookie_set,.st-key-news_session_cookie_clear {display:none!important}
    </style>""")


def _local_time(value):
    return (
        datetime.fromisoformat(value)
        .astimezone(ZoneInfo("Asia/Bangkok"))
        .strftime("%Y-%m-%d %H:%M:%S")
    )


def _expiry_label(account):
    expiry = account.get("expires_at")
    if not expiry:
        return "长期有效"
    label = "已过期" if StaffStore.is_expired(account) else "有效至"
    return f"{label} {_local_time(expiry)}（泰国时间）"


def render_staff_admin():
    user = current_user()
    if not user or user["role"] != "admin":
        return
    store = StaffStore()
    unified = _unified_web() and store.workspace == "th"
    actor = user["employee_id"]

    def peer_admin(country, operation, **fields):
        token = st.session_state.get("news_session_token") or _session_cookie()
        return kpos_workspaces.manage_staff(store, token, country, client_ip(), operation, **fields)

    account_tab, audit_tab, ip_tab = st.tabs(["工号管理", "登录记录", "IP封禁"])
    with account_tab:
        country = store.workspace
        prefix = store.code_prefix
        if unified:
            country = st.selectbox(
                "新增员工所属国家", tuple(_STAFF_COUNTRIES),
                format_func=lambda key: " · ".join(_STAFF_COUNTRIES[key]),
                key="new_staff_country",
            )
            prefix = _STAFF_COUNTRIES[country][1]
        elif store.country:
            st.caption(f"{store.country}工作区 · 新工号以 {store.code_prefix} 开头")
        with st.form("create_staff", clear_on_submit=True):
            name = st.text_input("员工姓名或备注", max_chars=80)
            custom, expiry = st.columns([2, 1])
            custom_id = custom.text_input(
                "指定工号（选填，留空随机）", max_chars=7,
                placeholder=f"{prefix}开头的7位数字", key=f"new_staff_custom_id_{country}",
            )
            validity = expiry.selectbox(
                "有效期", [None, 1, 24],
                format_func=lambda value: "长期" if value is None else f"{value}小时",
                key="new_staff_validity",
            )
            create = st.form_submit_button("一键生成工号")
        if create:
            st.session_state.pop("new_staff_account", None)
            try:
                fields = dict(
                    name=name or "员工", employee_id=custom_id.strip() or None,
                    validity_hours=validity,
                )
                account = (
                    peer_admin(country, "create", **fields)["account"] if unified and country != store.workspace
                    else store.create_staff(actor, **fields)
                )
                st.session_state["new_staff_account"] = account
            except ValueError as exc:
                st.error(str(exc))
        account = st.session_state.get("new_staff_account")
        if account:
            st.success(f"已生成：{account['name']}")
            st.code(
                account["employee_id"],
                language=None,
            )
            st.caption("前台固定显示MK-，员工只需填写后面7位数字。")
            st.caption(_expiry_label(account))
        staff = store.list_staff(actor)
        if store.workspace == "th":
            from pathlib import Path
            from app.services import mobile_works
            from app.utils import utils

            tasks = Path(utils.storage_dir("tasks"))
            names = {row["employee_id"]: row["name"] for row in staff if not StaffStore.is_expired(row)}
            existing = set(mobile_works.sharers(tasks))
            with st.form("work_share_permissions"):
                allowed = st.multiselect(
                    "作品分享权限", list(names), default=[code for code in names if code in existing],
                    format_func=lambda code: f"{code} · {names[code]}",
                )
                st.caption("选中的员工可在「作品」里分享和登记发布。管理员默认拥有权限。")
                if st.form_submit_button("保存作品分享权限"):
                    mobile_works.set_sharers(tasks, allowed)
                    st.success("作品分享权限已保存。")
        peers = {}
        if unified:
            for country in _STAFF_COUNTRIES:
                if country == store.workspace:
                    continue
                try:
                    peers[country] = peer_admin(country, "list")
                except ValueError as exc:
                    st.warning(f"暂时无法加载{_STAFF_COUNTRIES[country][0]}工号和登录记录。{exc}")
        accounts = {(store.workspace, row["employee_id"]): row for row in staff}
        accounts.update({(country, row["employee_id"]): row
                         for country, peer in peers.items() for row in peer["staff"]})
        targets = sorted(accounts, key=lambda target: accounts[target]["created_at"], reverse=True)
        st.markdown("**员工工号**")
        st.caption("点击工号右侧的复制图标，即可复制完整工号。")
        with st.container(key="news_staff_accounts"):
            for workspace, employee_id in targets:
                row = accounts[workspace, employee_id]
                with st.container(border=True, key=f"staff_account_card_{workspace}_{employee_id}"):
                    code, detail = st.columns([2, 3], vertical_alignment="center")
                    code.code(employee_id, language=None)
                    detail.write(row["name"])
                    if unified:
                        detail.caption(_STAFF_COUNTRIES[workspace][0])
                    detail.caption(f"创建于 {_local_time(row['created_at'])}（泰国）")
                    detail.caption(_expiry_label(row))
        if targets:
            workspace, employee_id = st.selectbox(
                "选择要删除的工号", targets, key="delete_staff_id",
                format_func=lambda target: (
                    f"{target[1]} · {_STAFF_COUNTRIES[target[0]][0]}" if unified else target[1]
                ),
            )
            if st.button("删除工号", key="delete_staff_button"):
                try:
                    if unified and workspace != store.workspace:
                        peer_admin(workspace, "delete", employee_id=employee_id)
                    else:
                        store.delete_staff(actor, employee_id)
                    st.session_state.pop("new_staff_account", None)
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
    with audit_tab:
        st.markdown("**最近登录记录**")
        records = sorted(
            store.login_records(actor) + [row for peer in peers.values() for row in peer["records"]],
            key=lambda row: row["created_at"], reverse=True,
        )[:100]
        st.dataframe(
            [
                {
                    "时间（泰国）": _local_time(row["created_at"]),
                    "工号": row["employee_id"],
                    "IP地址": row["ip"],
                    "结果": row["event"],
                }
                for row in records
            ],
            hide_index=True,
            use_container_width=True,
        )
        st.caption("记录登录成功、失败及受限情况。本机访问的IP显示为127.0.0.1或::1。")
    with ip_tab:
        with st.form("block_ip_form", clear_on_submit=True):
            address = st.text_input("IP地址", placeholder="例如 203.0.113.10")
            reason = st.text_input("封禁备注", max_chars=200)
            block = st.form_submit_button("封禁IP")
        if block:
            try:
                store.block_ip(
                    user["employee_id"], address, reason, current_ip=client_ip()
                )
                st.success("IP已封禁。")
            except ValueError:
                st.error("请输入有效的IP地址，且不能封禁当前登录IP。")
        banned = store.blocked_ips(user["employee_id"])
        st.dataframe(
            [
                {
                    "IP地址": row["ip"],
                    "备注": row["reason"],
                    "封禁时间（泰国）": _local_time(row["created_at"]),
                }
                for row in banned
            ],
            hide_index=True,
            use_container_width=True,
        )
        if banned:
            target_ip = st.selectbox("选择要解封的IP", [row["ip"] for row in banned])
            if st.button("解除封禁"):
                store.unblock_ip(user["employee_id"], target_ip)
                st.rerun()
