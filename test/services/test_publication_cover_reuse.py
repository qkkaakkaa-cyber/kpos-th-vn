from pathlib import Path
import shutil

import numpy as np
import pytest
from PIL import Image

from app.services import news, news_layouts as layouts, news_existing_cover
from app.utils import utils


@pytest.mark.parametrize("renamed", [False, True])
def test_already_titled_publication_cover_is_not_rendered_again(tmp_path, monkeypatch, renamed):
    monkeypatch.setattr(utils, "storage_dir", lambda *_a, **_kw: str(tmp_path))
    task = tmp_path / "job"; task.mkdir()
    monkeypatch.setattr(utils, "task_dir", lambda *_: str(task))
    scene = tmp_path / "raw.jpg"; Image.new("RGB", (1080, 1920), "#62686E").save(scene)
    cover = Path(news.make_news_cover("彭世洛水灯节办活动 寻南水小哥打卡领奖", str(scene)))
    if renamed:
        target = tmp_path / "already-titled-upload.jpg"; shutil.copyfile(cover, target); cover = target
    assert news_existing_cover.from_image(cover) is not None
    def forbidden(*_a, **_kw):
        pytest.fail("a prepared cover must not become the photo for another cover")
    monkeypatch.setattr(news, "cover_or_none", forbidden)
    monkeypatch.setattr(layouts, "add_cover_logo", forbidden)
    layouts._write_publish_cover("job", {"selected_cover": str(cover), "file": str(scene), "kind": "image", "start": 0, "fit": "cover"},
                                 "发布标题", tmp_path / "brand.png")
    with Image.open(cover) as before, Image.open(task / "news-fullscreen-cover.jpg") as after:
        # JPEG copying may re-encode, but the whole headline must remain in its original position.
        assert np.abs(np.asarray(before.convert("RGB"), dtype=float) - np.asarray(after.convert("RGB"), dtype=float)).mean() < 2


def test_raw_photo_still_gets_a_single_cover_render(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "storage_dir", lambda *_a, **_kw: str(tmp_path))
    task = tmp_path / "job"; task.mkdir(); monkeypatch.setattr(utils, "task_dir", lambda *_: str(task))
    scene = tmp_path / "raw.jpg"; Image.new("RGB", (1080, 1920), "#62686E").save(scene)
    calls = []
    def render(title, photos):
        calls.append((title, photos))
        return news.make_news_cover(title, photos[0])
    monkeypatch.setattr(news, "cover_or_none", render)
    monkeypatch.setattr(layouts, "add_cover_logo", lambda image, _brand: image)
    layouts._write_publish_cover("job", {"selected_cover": str(scene), "file": str(scene), "kind": "image", "start": 0, "fit": "cover"},
                                 "彭世洛水灯节办活动", tmp_path / "brand.png")
    assert len(calls) == 1
    assert news_existing_cover.from_image(task / "news-fullscreen-cover.jpg") is not None


def test_military_cover_uses_raw_scene_and_green_background(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "storage_dir", lambda *_a, **_kw: str(tmp_path))
    task = tmp_path / "job"
    task.mkdir()
    monkeypatch.setattr(utils, "task_dir", lambda *_: str(task))
    scene = tmp_path / "raw.jpg"
    Image.new("RGB", (1080, 1920), "#62686E").save(scene)
    monkeypatch.delenv("KPOS_NEWS_TEMPLATE_PROFILE", raising=False)
    baked = Path(news.make_news_cover("没有采用的旧标题", str(scene)))
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_NEWS_TEMPLATE_PROFILE", "military")
    layout_calls = []
    render = news.cover_or_none

    def capture(title, photos):
        layout_calls.append(Path(photos[0]).name)
        return render(title, photos)

    monkeypatch.setattr(news, "cover_or_none", capture)
    layouts._write_publish_cover("job", {
        "selected_cover": str(baked), "file": str(scene), "kind": "image", "start": 0, "fit": "cover",
    }, "军事频道现场画面", layouts.brand_path())
    with Image.open(task / "news-fullscreen-cover.jpg") as result:
        red, green, blue = result.getpixel((45, 1600))
        assert green > max(red, blue) + 12
    assert layout_calls == ["source.jpg"]
