from contextlib import contextmanager
from unittest.mock import Mock
import pytest
from app.services import postiz_site_sync as site, postiz_auto_facebook as auto, mobile_postiz as postiz, news, postiz_auto_rules as rules
from test.services.test_postiz_site_sync import newsroom, own, post, BODY, LINK, PHOTO
from test.services.test_postiz_auto_facebook import setup, NOW, CHANNEL


def test_source_without_featured_or_inline_images_is_rejected(newsroom,monkeypatch):
    monkeypatch.setattr(news,'_fetch',lambda *a,**kw:(__import__('json').dumps(post(content={'rendered':'<p>'+BODY+'</p>','protected':False})),None))
    with pytest.raises(rules.AutoReject,match='图片'):auto.prepare(own())


def test_cached_empty_media_cannot_pass_even_with_matching_fingerprint(newsroom):
    p=auto.prepare(own());p['images']=[];p['image_checks']=[];p['site_sync']['fingerprint']=site._fingerprint(own(),p)
    assert not site.checked(own(),p,auto.DRAFT_VERSION)
    assert not auto._checked_for_publish(own(),p)


def test_good_source_photos_remain_accepted(newsroom):
    p=auto.prepare(own());assert p['images']==[PHOTO];assert auto._checked_for_publish(own(),p)


def test_empty_media_stops_before_publication_reservation(newsroom):
    p=auto.prepare(own());p['images']=[]
    with pytest.raises(rules.AutoReject,match='图片'):auto._reserve(own(),p,CHANNEL,NOW,auto.settings(),'08:30')


def test_invalid_photo_urls_cannot_fall_through_to_text_post(newsroom,monkeypatch):
    p=auto.prepare(own());monkeypatch.setattr(news,'validate_public_url',Mock(side_effect=ValueError('invalid')))
    send=Mock();store=Mock();monkeypatch.setattr(postiz,'_send',send);monkeypatch.setattr(postiz,'_store',store)
    with pytest.raises(rules.AutoReject,match='图片'):auto._send(own(),p,CHANNEL,'record','not-a-real-secret')
    send.assert_not_called();assert store.call_args.args[1]=='skipped'


def test_auto_photo_send_enables_postiz_media_receipt_guard(newsroom,monkeypatch):
    p=auto.prepare(own());send=Mock();monkeypatch.setattr(postiz,'_send',send)
    auto._send(own(),p,CHANNEL,'record','not-a-real-secret');assert send.call_args.kwargs['require_pictures'] is True


def test_required_photos_stop_before_any_client_is_opened(monkeypatch):
    client=Mock();store=Mock();monkeypatch.setattr(postiz,'_client',client);monkeypatch.setattr(postiz,'_store',store)
    postiz._send('record','fake',CHANNEL,'text',None,[],'',None,require_pictures=True)
    client.assert_not_called();assert store.call_args.args[1]=='skipped'


def test_empty_uploaded_media_receipt_never_creates_post(monkeypatch):
    @contextmanager
    def client(secret):yield object()
    call=Mock();store=Mock();monkeypatch.setattr(postiz,'_enabled',lambda:True);monkeypatch.setattr(postiz,'_client',client)
    monkeypatch.setattr(postiz.mobile_facebook,'_picture',lambda *a:'mock.jpg');monkeypatch.setattr(postiz,'_upload',lambda *a:{'id':'','path':''})
    monkeypatch.setattr(postiz,'_call',call);monkeypatch.setattr(postiz,'_store',store)
    postiz._send('record','fake',CHANNEL,'text',None,['photo'],'',None,require_pictures=True)
    call.assert_not_called();assert store.call_args.args[1]=='failed'
