"""The KPOS employee sign-in layout, separate from session and routing logic."""

import base64
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import streamlit as st

from app.utils import utils


@lru_cache(maxsize=1)
def _hero_style():
    photo = Path(utils.public_dir()) / "kpos-login-hero.webp"
    if not photo.is_file():
        return ""
    encoded = base64.b64encode(photo.read_bytes()).decode("ascii")
    return f' style="--kpos-hero-image:url(data:image/webp;base64,{encoded})"'


@contextmanager
def employee_login_panel():
    st.html(Path(__file__).with_name("kpos_login.css"))
    with st.container(key="kpos_login_layout"):
        hero, panel = st.columns([53, 47], gap=None)
        with hero:
            st.html(f"""
                <div class="kpos-hero"{_hero_style()}>
                    <div class="kpos-brand">
                        <span class="kpos-mark" aria-hidden="true">K</span>
                        <div><strong>KPOS</strong><span>中文社传媒</span></div>
                    </div>
                    <div class="kpos-hero-copy">
                        <p class="kpos-eyebrow">KPOS 剪辑工作台</p>
                        <h1>贴一条新闻链接<br>几分钟后拿到能发的<br class="kpos-wide-break">竖屏视频</h1>
                        <p class="kpos-hero-description">自动写口播、配音、加字幕，把新闻做成竖屏成片。</p>
                        <dl class="kpos-hero-facts">
                            <div><dt>3 个</dt><dd>新闻工作区</dd></div>
                            <div><dt>2 种</dt><dd>快讯与深度解析</dd></div>
                            <div><dt>一键</dt><dd>生成竖屏视频</dd></div>
                        </dl>
                    </div>
                    <div class="kpos-hero-footer">
                        <span>kpos.com</span><span>中文社传媒内部系统</span>
                    </div>
                </div>
            """)
        with panel, st.container(key="kpos_login_panel"):
            st.html("""
                <div class="kpos-sign-in-heading">
                    <span class="kpos-internal"><span aria-hidden="true">◆</span> 内部系统</span>
                    <h2>登录 KPOS</h2>
                    <p>输入你的工号</p>
                </div>
            """)
            yield
            st.html("""
                <div class="kpos-sign-in-note">
                    工号是你的登录凭证，请妥善保管。<br>
                    没有工号，请联系管理员开通。
                </div>
            """)
