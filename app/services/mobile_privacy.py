"""Public, factual privacy information for the newsroom's native app."""

from html import escape
import os

from starlette.responses import HTMLResponse

from app.config import config
from app.models.llm_provider import get_llm_provider
from app.services import doubao_tts, news_deep_writer
from app.services.news_country import BRAND, IS_VIETNAM

VERSION = "2026-11-08.1"
CONTACT = "jon@mika.com"


def _works_enabled():
    return os.environ.get("KPOS_WORKSPACE", "").strip().lower() in ("", "th")


def _works_notice(service):
    return (" 上传作品后，系统将音频交给 ElevenLabs 转写，再把文字和视频抽帧交给 "
            f"{service} 检查并生成标题。内部推送沿用已有标题和封面，补查画面与评分。"
            "同一工作区的员工可以在「作品」查看，只有有分享权限的工号可以分享。作品视频最长保留7天。")


def processing_notice():
    provider_id = str(config.app.get("llm_provider") or "moonshot").lower()
    provider = get_llm_provider(provider_id)
    services = [provider.default_label if provider else provider_id]
    claude_writer = news_deep_writer.enabled()
    if claude_writer:
        services.append("Anthropic Claude")
    # Only the voice provider selected for a job receives its narration.
    services.extend(["ElevenLabs", "MiniMax"])
    if IS_VIETNAM and doubao_tts.is_enabled():
        services.append("豆包")
    version = "2026-11-15.1" if _works_enabled() else ("2026-11-14.1" if claude_writer else VERSION)
    return {
        "version": "2026-11-17.1" if IS_VIETNAM else version,
        "services": services,
        "summary": "生成任务会把新闻链接、正文、你输入的文字和所选图片、视频上传到 KPOS 服务器，"
        "并与员工工号关联。文字及用于画面核对的配图可能交给写稿服务处理；口播文字交给你选择的配音服务合成。"
        "文案、素材和任务记录保存在服务器供你继续编辑；生成的视频副本保留7天。可在成片页手动保存到手机相册。"
        + (_works_notice(services[0]) if _works_enabled() else ""),
        "privacy_path": "/privacy",
    }


def _page(title, body):
    return HTMLResponse(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{escape(title)} · {escape(BRAND)}</title>'
        '<style>body{font:17px/1.8 system-ui,sans-serif;max-width:780px;margin:auto;'
        'padding:32px 22px;color:#30283c;background:#faf9fc}h1{font-size:28px}'
        'h2{font-size:20px;margin-top:28px}a{color:#65509e}</style>'
        f'<main><h1>{escape(title)}</h1>{body}</main></html>',
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


async def privacy(request):
    names = processing_notice()["services"]
    services = "、".join(escape(name) for name in names)
    updated = "2026 年 11 月 15 日" if _works_enabled() else (
        "2026 年 11 月 14 日" if news_deep_writer.enabled() else "2026 年 11 月 8 日")
    if IS_VIETNAM:
        updated = "2026 年 11 月 17 日"
    works = f"<p>{escape(_works_notice(names[0]))}</p>" if _works_enabled() else ""
    return _page("隐私政策", f"""
<p>{escape(BRAND)} App 是新闻编辑使用的视频制作工具，由 MIKA LIFE COMPANY LIMITED 提供。更新日期：{updated}。</p>
<h2>处理哪些信息</h2>
<p>登录时，服务器处理员工工号、账号身份、登录凭证及请求 IP，用于验证身份、保护账号并确定任务归属。
管理员登录时还会提交管理员账号和密码。登录凭证保存在手机钥匙串中。</p>
<p>你主动提交的新闻链接、文字、图片、视频，以及生成的文案、音频、封面、视频和任务状态，
会由 KPOS 服务器处理、保存，并与你的员工工号关联，用于制作、修改和下载成片。</p>
<h2>第三方 AI 与配音服务</h2>
<p>本服务使用 {services}。写稿、翻译和深度分析可能发送新闻文字及用于画面核对的配图；
配音仅向你选定的服务发送口播文字。首次生成前，App 会说明数据用途并征求同意。
不要提交未经授权的个人资料。服务配置发生变化时，App 会重新征求生成处理的同意。</p>
{works}
<p>AI 服务可能在境外处理数据，其保存和处理方式受相应服务条款及隐私政策约束。
我们不将 App 数据用于广告追踪，App 未集成广告或第三方用户行为分析 SDK。</p>
<h2>手机权限和本地缓存</h2>
<p>只有你选择的相册素材才用于上传。手动保存成片或使用需要相册的分享功能时，App 会请求写入相册的权限。
本地缓存可在“我的”中清除，也可设置自动清理。清除 App 缓存不会删除服务器副本或已存入相册的文件。</p>
<h2>保存、撤回与删除</h2>
<p>服务器上的生成视频副本保留7天，到期自动清理。上线前已有的视频，从此保留政策启用时起保留7天。保存相册成功不会提前删除服务器副本。任务记录、文案和原始素材继续保留，供查看记录和再次编辑；退出登录不会自动删除这些内容。服务器视频到期后，请从手机相册查看或分享已保存的成片。
在“我的”中可以撤回 AI 处理同意，撤回后不会开始新的生成处理，已提交的任务不会因此自动取消。
你可以联系管理员申请停用工号、删除账号关联的任务和素材，或查询具体保存情况。</p>
<h2>联系我们</h2><p>隐私、数据删除和技术支持：<a href="mailto:{CONTACT}">{CONTACT}</a>。
请提供工号和相关任务编号，勿发送密码或登录凭证。</p>
""")


async def support(request):
    return _page("技术支持", f"""
<p>{escape(BRAND)}是供新闻编辑使用的视频工作台，需要由管理员提供员工工号。</p>
<p>遇到登录、生成或下载问题，请联系 <a href="mailto:{CONTACT}">{CONTACT}</a>，
说明 App 版本、工号、任务编号和错误信息。请勿发送密码或接口 Key。</p>
<p>登录问题请由管理员检查工号是否启用；生成任务在服务器运行，可在“记录”查看进度。</p>
<p><a href="privacy">查看隐私政策及数据删除方式</a></p>
""")
