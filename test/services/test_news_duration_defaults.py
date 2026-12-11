import pytest
from streamlit.testing.v1 import AppTest


@pytest.mark.parametrize("mode,key,old", [
    ("thais", "news_duration", 45),
    ("wechat", "news_duration", 30),
    ("script", "news_manual_duration", 90),
])
def test_duration_default_updates_open_pages_and_keeps_later_choices(mode, key, old):
    app = AppTest.from_string(
        "from app.ui.news import render_target_duration\n"
        f"render_target_duration({mode!r})"
    )
    app.session_state[key] = old
    app.run()
    assert not app.exception
    assert app.selectbox(key=key).value == 60
    app.selectbox(key=key).select(30).run()
    assert not app.exception
    assert app.selectbox(key=key).value == 30
    app.run()
    assert app.selectbox(key=key).value == 30


def test_active_generation_retains_its_duration_until_controls_unlock():
    app = AppTest.from_string(
        "import streamlit as st\n"
        "from app.ui.news import render_target_duration\n"
        "render_target_duration('script', disabled=st.session_state['busy'])"
    )
    app.session_state['busy'] = True
    app.session_state['news_manual_duration'] = 90
    app.run()
    assert not app.exception
    assert app.selectbox(key='news_manual_duration').value == 90
    app.session_state['busy'] = False
    app.run()
    assert not app.exception
    assert app.selectbox(key='news_manual_duration').value == 60
