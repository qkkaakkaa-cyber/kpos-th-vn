from contextlib import closing
from datetime import timedelta, timezone
import json

import pytest

from app.services import news, news_brain, news_feed, mobile_tuwen_editorial
from app.services import postiz_auto_facebook as auto, postiz_site_sync as site, postiz_auto_rules as rules
from test.services.test_postiz_auto_facebook import setup, NOW, CHANNEL, candidate


LINK = 'https://thais.com/news-355146/'
TITLE = '春武里警方截获套牌皮卡 查获2名中国籍男子'
BODY = '警方称，车内有2名中国籍男子，其中一人姓陈，另有1名越南籍男子。两人涉嫌非法入境，目前案件仍在调查中，尚无电诈定论。'
PHOTO = 'https://thais.com/wp-content/uploads/2026/11/scene.jpg'


def post(**overrides):
    return {'id': 355146, 'link': LINK, 'status': 'publish',
            'date_gmt': NOW.astimezone(timezone.utc).replace(tzinfo=None).isoformat(),
            'title': {'rendered': TITLE},
            'content': {'rendered': '<p>' + BODY + '</p><img src="' + PHOTO + '">', 'protected': False},
            **overrides}


def own():
    return {**candidate(), 'source_url': LINK, 'title': TITLE, 'summary': BODY,
            'identity': 'article:' + LINK, 'event_id': None, 'own': {'url': LINK}}


@pytest.fixture
def newsroom(setup, monkeypatch):
    monkeypatch.setattr(news, '_fetch', lambda *a, **kw: (json.dumps(post()), None))
    monkeypatch.setattr(news, 'validate_public_url', lambda url: url)
    monkeypatch.setattr(auto, '_article_images', lambda *a, **kw: ([PHOTO], [{'url': PHOTO, 'safe': True}]))
    monkeypatch.setattr(mobile_tuwen_editorial, '_ask', lambda *a, **kw: pytest.fail('Published original must not be rewritten or reviewed again'))
    monkeypatch.setattr(auto, '_material', lambda *a, **kw: pytest.fail('Published original must not require extra sources'))


def test_published_crime_copies_original_names_numbers_qualifiers_and_images(newsroom):
    prepared = auto.prepare(own())
    assert prepared['title'] == TITLE
    assert prepared['body'] == BODY
    assert prepared['images'] == [PHOTO]
    assert prepared['message'].startswith(TITLE + '\n\n' + BODY)
    assert prepared['message'].endswith('泰国中文社11月19日报道\n#泰国中文社')
    assert prepared['china_related'] is True
    assert auto._checked_for_publish(own(), prepared)
    assert 'china_check' not in prepared


@pytest.mark.parametrize('overrides', [
    {'status': 'draft'}, {'status': 'private'}, {'id': 12},
    {'link': 'https://external.example/news-355146/'},
    {'content': {'rendered': BODY, 'protected': True}},
])
def test_not_public_or_not_the_same_article_is_not_synced(newsroom, monkeypatch, overrides):
    monkeypatch.setattr(news, '_fetch', lambda *a, **kw: (json.dumps(post(**overrides)), None))
    with pytest.raises(rules.AutoReject):
        auto.prepare(own())


@pytest.mark.parametrize('url', ['https://external.example/news-355146/',
    'https://thais.com.evil.example/news-355146/', 'http://thais.com/news-355146/',
    'https://user@thais.com/news-355146/', 'https://thais.com:444/news-355146/',
    'https://thais.com/draft/355146/'])
def test_only_our_public_news_urls_are_own_articles(url):
    assert not site.canonical(url)
    assert not auto._own_link(url)
    assert not site.is_candidate({**own(), 'source_url': url})


def test_external_leads_still_use_existing_material_checks(setup, monkeypatch):
    assert not site.is_candidate(candidate())
    def reject(*args):
        raise rules.AutoReject('External lead still needs corroboration')
    monkeypatch.setattr(auto, '_material', reject)
    with pytest.raises(rules.AutoReject, match='corroboration'):
        auto.prepare(candidate())


@pytest.mark.parametrize('key,value', [('title', 'different'), ('body', BODY + '确认电诈'),
    ('message', 'rewritten'), ('images', ['https://other.example/unrelated.jpg']),
    ('source_urls', ['https://other.example/']), ('policy_version', -1)])
def test_changed_prepared_payload_cannot_reuse_confirmation(newsroom, key, value):
    prepared = auto.prepare(own())
    prepared[key] = value
    assert not auto._checked_for_publish(own(), prepared)


def test_matching_video_does_not_block_site_photo_post_but_same_article_does(newsroom):
    prepared = auto.prepare(own())
    with closing(auto.db()) as db, db:
        db.execute("INSERT INTO publications(id,content_id,channel,state,created_at,title) VALUES('video','work:123',?,'published',?,?)",
                   (CHANNEL['id'], NOW.isoformat(), TITLE))
    assert auto._reserve(own(), prepared, CHANNEL, NOW, auto.settings(), '08:30')
    assert auto._reserve(own(), prepared, CHANNEL, NOW + timedelta(hours=1), auto.settings(), '09:30') is None
    with closing(auto.db()) as db:
        assert db.execute('SELECT COUNT(*) FROM publications WHERE content_id=?', (LINK,)).fetchone()[0] == 1


def test_matching_photo_post_still_prevents_duplicate(newsroom):
    prepared = auto.prepare(own())
    with closing(auto.db()) as db, db:
        db.execute("INSERT INTO publications(id,content_id,channel,state,created_at,title) VALUES('photo','https://thais.com/news-123/',?,'published',?,?)",
                   (CHANNEL['id'], NOW.isoformat(), TITLE))
    assert auto._reserve(own(), prepared, CHANNEL, NOW, auto.settings(), '08:30') is None


def test_archive_scans_beyond_twenty_items_and_excludes_old_private_posts(monkeypatch):
    calls = []
    def fetch(url, **kwargs):
        calls.append(url)
        posts = [post(id=i, link=f'https://thais.com/news-{i}/') for i in range(100)] if 'page=1&' in url else [
            post(), post(status='private'),
            post(id=9, date_gmt=(NOW - timedelta(days=2)).isoformat()),
        ]
        return json.dumps(posts), None
    monkeypatch.setattr(news, '_fetch', fetch)
    rows = site.recent(NOW)
    assert len(calls) == 2
    assert len(rows) == 101 and rows[-1]['url'] == LINK


def test_collect_includes_published_crime_even_when_latest_feed_misses_it(setup, monkeypatch):
    def unavailable(*args):
        raise news_brain.Unavailable('offline')
    monkeypatch.setattr(news_brain, 'read', unavailable)
    monkeypatch.setattr(news_feed, 'load_feeds', lambda: {'latest': []})
    monkeypatch.setattr(auto, '_site_feed', lambda moment: [
        {'url': LINK, 'title': TITLE, 'summary': BODY, 'date': NOW.isoformat()}])
    rows = auto.collect(NOW)
    assert len(rows) == 1 and rows[0]['source_url'] == LINK
    assert site.is_candidate(rows[0])


@pytest.mark.parametrize('delta', [timedelta(days=2), -timedelta(minutes=1)])
def test_stale_or_future_dated_article_is_not_presented_as_current(newsroom, monkeypatch, delta):
    value = (NOW - delta).astimezone(timezone.utc).replace(tzinfo=None).isoformat()
    monkeypatch.setattr(news, '_fetch', lambda *a, **kw: (json.dumps(post(date_gmt=value)), None))
    with pytest.raises(rules.AutoReject, match='24小时'):
        auto.prepare(own())


def test_old_website_breaking_article_remains_regular_not_overnight_breaking(setup, monkeypatch):
    def unavailable(*args):
        raise news_brain.Unavailable('offline')
    monkeypatch.setattr(news_brain, 'read', unavailable)
    monkeypatch.setattr(news_feed, 'load_feeds', lambda: {})
    monkeypatch.setattr(auto, '_site_feed', lambda moment: [
        {'url': LINK, 'title': '曼谷火灾已扑灭', 'summary': '', 'date': (NOW-timedelta(hours=5)).isoformat()}])
    assert auto.collect(NOW)[0]['kind'] == 'routine'




def test_official_article_confirmation_cannot_bypass_facebook_topic_gate(newsroom, monkeypatch):
    routine = {**own(), 'title': '泰国公布常规停车收费安排', 'summary': '', 'independent_sources': 0}
    raw = post(title={'rendered': routine['title']},
               content={'rendered': '<p>泰国公交公司公布停车安排。停车场会按原计划开放，工作人员请司机依照指示排队，收费方式与原先一致。</p><img src="' + PHOTO + '">', 'protected': False})
    monkeypatch.setattr(news, '_fetch', lambda *a, **kw: (json.dumps(raw), None))
    prepared = site.prepare(routine, '', NOW, auto.DRAFT_VERSION, auto._article_images)
    assert site.checked(routine, prepared, auto.DRAFT_VERSION)
    assert not auto._checked_for_publish(routine, prepared)
    with pytest.raises(rules.AutoReject, match='仅自动发布'):
        auto.prepare(routine)


def test_related_side_story_cannot_supply_facebook_photos(newsroom, monkeypatch):
    side = 'https://thais.com/wp-content/uploads/2026/11/hospital.jpg'
    lead = '缅甸当局将908名被拘人员从妙瓦底转往两处监狱。'
    followup = '泰方正就其中泰国籍人员的处置与缅方交涉。'
    context = '此前，当地官员还到医院探望遭边境炮击受伤的儿童。'
    title = '缅方将908名被拘人员转押'
    raw = post(title={'rendered': title}, content={
        'rendered': f'<p>{lead}</p><p>{followup}</p><p>{context}</p>'
                    f'<img src="{side}"><img src="{PHOTO}">',
        'protected': False,
    })
    monkeypatch.setattr(news, '_fetch', lambda *a, **kw: (json.dumps(raw), None))

    def check_main_event(rows, headline, *, site_main_event):
        assert site_main_event and headline == title
        assert rows[0]['text'] == lead + '\n' + followup
        assert rows[0]['images'] == [side, PHOTO]
        return [PHOTO], [{'url': PHOTO, 'safe': True}]

    prepared = site.prepare(own(), '', NOW, auto.DRAFT_VERSION, check_main_event)
    assert prepared['images'] == [PHOTO]
    assert context in prepared['body']
    assert site.checked(own(), prepared, auto.DRAFT_VERSION)
    prepared['image_checks'] = []
    assert not site.checked(own(), prepared, auto.DRAFT_VERSION)

    with pytest.raises(rules.AutoReject, match='没有通过主事件核对'):
        site.prepare(own(), '', NOW, auto.DRAFT_VERSION, lambda *a, **kw: ([], []))
