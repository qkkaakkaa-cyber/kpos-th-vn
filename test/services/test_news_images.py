import json
import base64
import io
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import pytest

from app.services import news, news_images


def _pictures(tmp_path, count):
    files = []
    for index in range(count):
        path = tmp_path / f"photo-{index}.jpg"
        Image.new("RGB", (300, 220), (index * 30, 80, 150)).save(path)
        files.append(str(path))
    return files


def _settings(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir(exist_ok=True)
    return (
        patch.object(news_images.config, "app", {"llm_provider": "moonshot", "moonshot_api_key": "test"}),
        patch.object(news_images.utils, "storage_dir", return_value=str(cache)),
    )


def test_review_reads_images_and_source_reuses_cache_and_excludes_ads(tmp_path):
    paths = _pictures(tmp_path, 4)
    article = {"title": "中国留学生遭遇租房骗局", "text": "受害者到犯罪调查局报案。", "url": "https://thais.com/news-1/"}
    script = "律师带受害者到犯罪调查局报案。"
    kinds = ("news", "ad", "unrelated", "uncertain")
    payload = {"images": [dict(index=i, kind=kind, evidence="受害者到犯罪调查局报案", reason=kind)
                           for i, kind in enumerate(kinds, 1)]}
    app, storage = _settings(tmp_path)
    with app, storage, patch.object(news_images, "_review_response", return_value=payload) as review:
        assert news_images.select_news_images(article, paths, script) == paths[:1]
        assert news_images.select_news_images(article, paths, script) == paths[:1]
        assert review.call_count == 1
        assert len(review.call_args.args[-1]) == 4
    audit = json.loads((tmp_path / "image-review.json").read_text())
    assert [row["kind"] for row in audit["images"]] == list(kinds)
    assert audit["accepted_count"] == 1


def test_unsubstantiated_relevance_is_not_approved():
    decisions = news_images._validated_decisions({"images": [dict(index=1, kind="news", evidence="另一所学校招生") ]}, 1, "留学生租房被骗")
    assert decisions[0]["kind"] == "uncertain"


@pytest.mark.parametrize("payload", [
    {"images": []},
    {"images": [{"index": 1, "kind": "news"}, {"index": 1, "kind": "ad"}]},
    {"images": [{"index": True, "kind": "news"}, {"index": 2, "kind": "ad"}]},
])
def test_incomplete_or_ambiguous_reviews_do_not_admit_unchecked_images(tmp_path, payload):
    paths = _pictures(tmp_path, 2)
    app, storage = _settings(tmp_path)
    with app, storage, patch.object(news_images, "_review_response", return_value=payload):
        with pytest.raises(news_images.NewsImageReviewError):
            news_images.select_news_images({"title": "新闻标题"}, paths, "新闻正文")


def test_unavailable_image_model_uses_no_unchecked_photos(tmp_path):
    paths = _pictures(tmp_path, 1)
    app, storage = _settings(tmp_path)
    with app, storage, patch.object(news_images, "_review_response", side_effect=TimeoutError):
        with pytest.raises(news_images.NewsImageReviewError, match="未生成无配图视频"):
            news_images.select_news_images({"title": "新闻标题"}, paths, "新闻正文")
    assert json.loads((tmp_path / "image-review.json").read_text())["status"] == "unavailable"


def test_eight_images_are_reviewed_in_small_cached_groups(tmp_path):
    paths = _pictures(tmp_path, 8)
    app, storage = _settings(tmp_path)
    def approve(*args):
        return {"images": [dict(index=i, kind="news", evidence="国会举行会议")
                           for i in range(1, len(args[-1]) + 1)]}
    with app, storage, patch.object(news_images, "_review_response", side_effect=approve) as review:
        assert news_images.select_news_images({"title": "国会举行会议"}, paths, "会议新闻") == paths
        assert news_images.select_news_images({"title": "国会举行会议"}, paths, "会议新闻") == paths
        assert review.call_count == 2
        assert all(len(call.args[-1]) == 4 for call in review.call_args_list)
    audit = json.loads((tmp_path / "image-review.json").read_text())
    assert [row["index"] for row in audit["images"]] == list(range(1, 9))


def test_one_timed_out_group_does_not_discard_other_approved_photos(tmp_path):
    paths = _pictures(tmp_path, 8)
    app, storage = _settings(tmp_path)
    def review_group(*args):
        with Image.open(io.BytesIO(base64.b64decode(args[-1][0]))) as image:
            if image.getpixel((0, 0))[0] > 100:
                raise TimeoutError
        return {"images": [dict(index=i, kind="news", evidence="国会举行会议")
                           for i in range(1, 5)]}
    with app, storage, patch.object(news_images, "_review_response", side_effect=review_group):
        assert news_images.select_news_images({"title": "国会举行会议"}, paths, "会议新闻") == paths[:4]
    audit = json.loads((tmp_path / "image-review.json").read_text())
    assert audit["status"] == "partial"
    assert audit["error_types"] == ["TimeoutError"]
    assert audit["accepted_count"] == 4


def test_ad_container_images_are_removed_without_removing_admission_news():
    root = news._HTML('''<div class="advertisement-slot"><p><img src="https://img.thais.com/ad.jpg"></p></div>
    <mp-ad-slot><img src="https://img.thais.com/ad2.jpg"></mp-ad-slot>
    <div class="admission-news"><img src="https://img.thais.com/college.jpg"></div>''').root
    assert news._image_urls(root, "https://thais.com/news-1/") == ["https://img.thais.com/college.jpg"]


def test_normal_generation_passes_downloaded_photos_through_image_review():
    from threading import Event
    from app.models.schema import VideoParams
    article = {"title": "新闻标题", "text": "新闻正文", "published_date": "2026-10-23"}
    params = VideoParams(video_subject="https://thais.com/news-1/", news_source_url="https://thais.com/news-1/", news_visual_effects=True)
    reviewing, drafted = Event(), Event()

    def review_originals(*args, **kwargs):
        reviewing.set()
        assert drafted.wait(2), "drafting should run while original images are being reviewed"
        return ["news.jpg"]

    def draft(*args, **kwargs):
        assert reviewing.wait(2), "image review should start before the draft is ready"
        drafted.set()
        return "新闻口播"

    with (patch.object(news, "extract_article", return_value=article),
          patch.object(news, "download_images", return_value=["news.jpg", "ad.jpg"]),
          patch.object(news, "draft_script", side_effect=draft),
          patch.object(news_images, "select_news_images", side_effect=review_originals) as review,
          patch.object(news, "prepare_cards", return_value=[]) as cards):
        news.prepare_video_params(params)
    assert review.call_args.args == (article, ["news.jpg", "ad.jpg"], "")
    assert callable(review.call_args.kwargs["report_progress"])
    assert cards.call_args.args[1] == ["news.jpg"]


@pytest.mark.parametrize("downloaded", [[], ["ad.jpg"]])
def test_generation_never_finishes_with_only_a_blank_background(downloaded):
    from app.models.schema import VideoParams
    params = VideoParams(video_subject="新闻", news_source_url="https://thais.com/news-1/")
    with (patch.object(news, "extract_article", return_value={"title": "新闻标题", "text": "新闻正文"}),
          patch.object(news, "download_images", return_value=downloaded),
          patch.object(news, "draft_script", return_value="新闻口播"),
          patch.object(news_images, "select_news_images", return_value=[]),
          patch.object(news, "prepare_cards") as cards):
        with pytest.raises(news.NewsImportError, match="没有通过审核的新闻配图"):
            news.prepare_video_params(params)
    cards.assert_not_called()


def test_evidence_quoted_from_the_article_body_approves_a_scene_photo(tmp_path):
    paths = _pictures(tmp_path, 2)
    article = {"title": "素可泰水灯节11月举行", "url": "https://thais.com/news-2/",
               "text": "府尹与相关部门在新闻发布会上介绍了活动安排。"}
    script = "素可泰水灯节11月15日举行。"
    payload = {"images": [dict(index=1, kind="news", evidence="在新闻发布会上介绍了活动安排"),
                          dict(index=2, kind="news", evidence="另一场演唱会门票开售")]}
    app, storage = _settings(tmp_path)
    with app, storage, patch.object(news_images, "_review_response", return_value=payload):
        assert news_images.select_news_images(article, paths, script) == paths[:1]
