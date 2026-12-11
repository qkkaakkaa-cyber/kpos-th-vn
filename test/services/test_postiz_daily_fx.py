from datetime import date, datetime
from io import BytesIO
import json
from zipfile import ZipFile

import httpx
from PIL import Image
import pytest

from app.services import daily_fx_image as image, postiz_daily_fx as fx


def source(day="2026-11-18", *, missing=None, bad=False):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        rows = []
        for code, _, _, amount in image.CURRENCIES:
            if code in ("TWD", missing):
                continue
            buy = {"CNY": "5.0285", "JPY": "20.9427", "USD": "33.6920"}.get(code, "4.2798")
            if bad and code == "CNY":
                buy = "NaN"
            rows.append(f"Country {amount}|{code}|0.0001|{buy}|100.0000")
        archive.writestr(f"ER_CSV1_{day}.csv", "\n".join(rows))
        archive.writestr(f"ER_CSV2_{day}.csv", "TAIWAN|TWD|1.0236|1.0335")
    return data.getvalue()


def test_quotes_keep_source_precision_currency_units_and_caption_link(tmp_path):
    quote = image.parse_quotes(source(), date(2026, 11, 19))
    assert len(quote["rows"]) == 9
    assert quote["rows"]["JPY"]["buy"] == "20.9427"
    assert quote["rows"]["JPY"]["amount"] == 100
    assert quote["rows"]["CNY"]["buy"] == "5.0285"
    assert quote["rows"]["TWD"]["buy"] == "1.0236"
    caption = image.caption(date(2026, 11, 19), quote)
    assert "2026年11月19日08:00" in caption and "2026-11-18" not in caption
    assert image.ARTICLE in caption and "100日元" in caption
    path = image.render(quote, None, date(2026, 11, 19), tmp_path/"preview.png")
    with Image.open(path) as poster:
        assert poster.size == (1080, 1350)


@pytest.mark.parametrize("content", [b"broken zip", source(day="2026-11-20"), source(day="2026-11-01"),
                                      source(missing="JPY"), source(bad=True)])
def test_bad_incomplete_future_or_stale_source_is_not_published(content):
    with pytest.raises(ValueError):
        image.parse_quotes(content, date(2026, 11, 19))


@pytest.mark.parametrize("timeout", [False, True])
def test_daily_publish_is_once_per_day_at_eight_and_respects_both_switches(tmp_path, monkeypatch, timeout):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(fx.utils, "root_dir", lambda: str(tmp_path))
    key = tmp_path/"postiz.key"; key.write_text("not-a-real-key")
    monkeypatch.setenv("KPOS_POSTIZ_KEY_FILE", str(key))
    monkeypatch.setenv("KPOS_POSTIZ_FACEBOOK_CHANNEL", "facebook-1")
    quote = image.parse_quotes(source(), date(2026, 11, 19))
    monkeypatch.setattr(image, "fetch_quotes", lambda _: quote)
    def render(_, __, day, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"image")
        return path
    monkeypatch.setattr(image, "render", render)
    calls = []
    def transport(request):
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/integrations"):
            return httpx.Response(200, json=[{"id": "facebook-1", "identifier": "facebook", "name": "Newsroom"}])
        if request.url.path.endswith("/upload"):
            return httpx.Response(200, json={"id": "image-1", "path": "https://uploads.postiz.com/our-fx.png"})
        if request.method == "GET":
            return httpx.Response(200, json={"posts": [{"id": "post-1", "state": "PUBLISHED", "releaseURL": "https://facebook.com/our-post"}]})
        payload = json.loads(request.content)
        assert payload["type"] == "now"
        assert payload["posts"][0]["integration"]["id"] == "facebook-1"
        assert image.ARTICLE in payload["posts"][0]["value"][0]["content"]
        if timeout:
            raise httpx.ReadTimeout("unknown result", request=request)
        return httpx.Response(200, json=[{"postId": "post-1", "integration": "facebook-1"}])
    monkeypatch.setattr(fx.postiz, "_client", lambda _: httpx.Client(transport=httpx.MockTransport(transport)))
    fx.set_enabled(True)
    prepare_at = datetime(2026, 11, 19, 7, 50, tzinfo=fx.ZONE)
    publish_at = prepare_at.replace(hour=8, minute=0)
    monkeypatch.setattr(fx, "now", lambda: publish_at)
    assert fx.prepare(prepare_at, upload=False)["state"] == "preview"
    assert not calls
    assert fx.prepare(prepare_at)["state"] == "prepared"
    assert fx.prepare(prepare_at)["state"] == "prepared"
    assert len([call for call in calls if call[1].endswith("/upload")]) == 1
    with pytest.raises(ValueError):
        fx.publish(prepare_at)
    with fx.db() as conn:
        conn.execute("INSERT INTO settings(key,value) VALUES('daily_fx_error','source validation failed')")
    with pytest.raises(ValueError, match="准备检查未通过"):
        fx.publish(publish_at)
    with fx.db() as conn:
        conn.execute("DELETE FROM settings WHERE key='daily_fx_error'")
    if timeout:
        with pytest.raises(ValueError):
            fx.publish(publish_at)
        assert fx.publish(publish_at)["state"] == "unconfirmed"
    else:
        assert fx.publish(publish_at)["state"] == "submitted"
        assert fx.publish(publish_at)["state"] == "submitted"
        fx.refresh_status()
        assert fx.status()["state"] == "published"
        assert fx.status()["permalink"] == "https://facebook.com/our-post"
    assert len([call for call in calls if call == ("POST", "/public/v1/posts")]) == 1
    fx.postiz._set_enabled(False)
    assert fx.publish(publish_at)["state"] == "disabled"
    fx.postiz._set_enabled(True)
    fx.set_enabled(False)
    assert fx.publish(publish_at)["state"] == "disabled"
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    assert not fx.active()


def test_paused_prepare_keeps_previous_source_failure_visible(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(fx.utils, "root_dir", lambda: str(tmp_path))
    monkeypatch.setattr("sys.argv", ["daily-fx", "prepare"])
    fx.set_enabled(True)
    fx.postiz._set_enabled(False)
    with fx.db() as conn:
        conn.execute("INSERT INTO settings(key,value) VALUES('daily_fx_error','source check failed')")
    fx.main()
    assert fx.status()["error"] == "source check failed"

