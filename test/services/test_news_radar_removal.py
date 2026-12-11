from types import SimpleNamespace
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

from app.ui import news_login


APP = '''
from app.ui import news as ui
ui.render_voice_speed=lambda **kw:None
ui.render_voice_volume=lambda **kw:None
ui.render_music_volume=lambda **kw:0.02
ui.render_voice_controls=lambda **kw:('test-voice',True)
ui.render_voice_gallery=lambda **kw:None
ui.render_music_gallery=lambda **kw:None
ui._render_news_feeds=lambda *args:None
ui.render_news_workspace()
'''


def test_old_radar_selection_migrates_to_normal_news_workspace():
    app=AppTest.from_string(APP)
    app.session_state['news_import_mode']='radar'
    app.session_state['news_radar_auto_start']={'article_url':'https://news.invalid/old'}
    app.run()
    assert not app.exception
    assert '雷达模式' not in app.get('button_group')[0].options
    assert app.session_state['news_import_mode']=='thais'
    assert 'news_radar_auto_start' not in app.session_state
    assert any(button.label=='一键生成视频' for button in app.button)


def test_retired_handoff_cannot_log_an_anonymous_browser_in(monkeypatch):
    fake=SimpleNamespace(query_params={'radar_ticket':'x'*43,'radar_state':'a'*64,'news_task':'kept'},
                         session_state={},context=SimpleNamespace(cookies={}))
    monkeypatch.setattr(news_login,'st',fake)
    store=Mock()
    assert news_login.current_user(store) is None
    store.get_user.assert_not_called()
    store.create_session.assert_not_called()
    assert fake.query_params=={'news_task':'kept'}


def test_regular_signed_in_user_still_resolves_after_old_query_is_removed(monkeypatch):
    fake=SimpleNamespace(query_params={'radar_begin':'x'*43},session_state={'news_employee_id':'test-editor','news_login_expires':9999999999})
    monkeypatch.setattr(news_login,'st',fake)
    store=Mock();store.get_user.return_value={'employee_id':'test-editor','role':'editor'}
    assert news_login.current_user(store)['employee_id']=='test-editor'
    store.get_user.assert_called_once_with('test-editor')
    assert not fake.query_params
