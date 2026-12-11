from concurrent.futures import ThreadPoolExecutor
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_brain, mobile_api, mobile_tuwen, mobile_tuwen_editorial as editorial
from app.services import news_social_search as social


@pytest.fixture(autouse=True)
def cache():
    social._cache.clear()
    social._pending.clear()
    yield
    social._cache.clear()


def test_native_keywords_preserved_without_chinese_fillers_or_model(monkeypatch):
    monkeypatch.setattr(editorial, '_ask', lambda *a, **kw: pytest.fail('Already native'))
    rows = mobile_tuwen._article_searches({'keywords': ['春武里', 'ชลบุรี จับคนจีน', 'ชลบุรี จับคนจีน']}, '春武里拘捕中国籍男子')
    assert [r['keyword'] for r in rows] == ['ชลบุรี จับคนจีน']
    for key in ('tiktok', 'facebook', 'facebook_posts'):
        assert parse_qs(urlsplit(rows[0][key]).query)['q'] == ['ชลบุรี จับคนจีน']


def test_chinese_title_is_translated_not_used_as_search_query(monkeypatch):
    calls = []
    def ask(prompt, **kwargs):
        calls.append(prompt)
        return {'thai_keywords': ['ทักษิณ งานแต่ง', 'แพทองธาร งานแต่ง', '曼谷婚礼', '泰语：งานแต่ง', 'ทักษิณ งานแต่ง']}
    monkeypatch.setattr(editorial, '_ask', ask)
    rows = social.searches('他信、佩通坦出席婚礼')
    assert [r['keyword'] for r in rows] == ['ทักษิณ งานแต่ง', 'แพทองธาร งานแต่ง']
    for r in rows:
        assert not social.HAN.search(r['keyword'])
        assert social.THAI.search(r['keyword'])
        assert parse_qs(urlsplit(r['tiktok']).query)['q'] == [r['keyword']]
        assert parse_qs(urlsplit(r['facebook_posts']).query)['q'] == [r['keyword']]
    assert social.searches('他信、佩通坦出席婚礼') == rows and len(calls) == 1


def test_model_failure_does_not_fall_back_to_chinese_and_is_retryable(monkeypatch):
    def fail(*a, **kw):
        raise TimeoutError()
    monkeypatch.setattr(editorial, '_ask', fail)
    assert social.searches('中文标题需要翻译') == []
    monkeypatch.setattr(editorial, '_ask', lambda *a, **kw: {'thai_keywords': ['กรุงเทพ น้ำท่วม']})
    assert social.keywords('中文标题需要翻译') == ['กรุงเทพ น้ำท่วม']


def test_concurrent_views_share_one_translation_request(monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []
    def ask(*a, **kw):
        calls.append(1); started.set()
        assert release.wait(3)
        return {'thai_keywords': ['ชลบุรี รถทะเบียนปลอม']}
    monkeypatch.setattr(editorial, '_ask', ask)
    with ThreadPoolExecutor(max_workers=4) as pool:
        one = pool.submit(social.keywords, '春武里套牌皮卡')
        assert started.wait(3)
        others = [pool.submit(social.keywords, '春武里套牌皮卡') for _ in range(3)]
        release.set()
        assert [f.result() for f in [one, *others]] == [['ชลบุรี รถทะเบียนปลอม']] * 4
    assert len(calls) == 1


def test_article_endpoint_returns_thai_for_existing_app(monkeypatch):
    async def user(request):
        return {'employee_id': 'editor'}
    monkeypatch.setattr(mobile_api, '_user', user)
    monkeypatch.setattr(mobile_tuwen, '_event_material', lambda url: {'keywords': []})
    monkeypatch.setattr(editorial, '_ask', lambda *a, **kw: {'thai_keywords': ['ชลบุรี จับคนจีน']})
    with TestClient(Starlette(routes=mobile_tuwen.routes)) as client:
        response = client.get(mobile_api.PREFIX + '/tuwen/leads', params={'url': 'https://thais.com/news-355146/', 'title': '春武里拘捕中国籍男子', 'article': '1'})
    assert response.status_code == 200
    assert response.json()['searches'][0]['keyword'] == 'ชลบุรี จับคนจีน'


def test_discover_keeps_multilingual_database_terms_and_returns_thai_link_first(monkeypatch):
    async def user(request):
        return {'employee_id': 'editor'}
    async def read(request, fn, terms, **kwargs):
        assert terms == ['他信', '婚礼', 'ทักษิณ งานแต่ง']
        return {'reports': [], 'events': []}, {}
    monkeypatch.setattr(mobile_brain, '_brain_editor', user)
    monkeypatch.setattr(mobile_brain, '_read', read)
    monkeypatch.setattr(mobile_brain, '_plan_terms', lambda *a, **kw: (['他信', '婚礼', 'ทักษิณ งานแต่ง'], True, []))
    monkeypatch.setattr(mobile_brain.brain, 'browsing_workspace', lambda: 'th')
    with TestClient(Starlette(routes=mobile_brain.routes)) as client:
        response = client.post(mobile_api.PREFIX + '/brain/discover', json={'text': '他信主持婚礼', 'expand': False})
    assert response.status_code == 200, response.text
    assert response.json()['terms'][0] == 'ทักษิณ งานแต่ง'
    assert response.json()['social_searches'][0]['keyword'] == 'ทักษิณ งานแต่ง'
