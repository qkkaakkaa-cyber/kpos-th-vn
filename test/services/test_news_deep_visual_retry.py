from unittest.mock import patch
from app.services import news_deep as deep, news_images


def test_deep_review_uses_same_guard_for_all_images_and_streams_real_progress():
    paths = [f'image-{index}.jpg' for index in range(31)]
    report = lambda message: None
    with patch.object(news_images, 'select_news_images', return_value=paths[:3]) as review:
        assert deep._review_images({'title': '事件'}, paths, '同一事件口播', report) == paths[:3]
    assert review.call_args.kwargs == {'report_progress': report, 'max_images': 48}


def test_image_assignment_uses_small_parallel_batches_and_keeps_local_indexes():
    paths = [f'image-{index}.jpg' for index in range(17)]
    calls = []
    def check(prompt, images, **options):
        calls.append((images, options))
        return {'segments': [{'segment': 0, 'images': [0]}], 'general': [], 'watermarked': []}
    with patch.object(deep, '_vision_json', side_effect=check):
        relevant, general, marked = deep._assign_images({'segments': [{'text': '已核对的新闻事实'}]}, paths)
    assert set(relevant[0]) == {'image-0.jpg', 'image-8.jpg', 'image-16.jpg'}
    assert all(len(images) <= 8 and options['attempts'] == 1 and options['timeout'] == 45 for images,options in calls)
    assert not general and not marked


def test_duplicate_check_keeps_policy_and_rejects_invalid_indexes():
    with patch.object(deep, '_vision_json', return_value={'groups': [[1,2,999]]}) as check:
        assert deep._ai_duplicate_groups(['a.jpg','b.jpg']) == [[0,1]]
    assert check.call_args.args[0] == deep.DUPLICATE_PROMPT
    assert check.call_args.kwargs['timeout'] == 45


def test_vision_cache_reuses_only_complete_successful_responses(tmp_path):
    from types import SimpleNamespace
    from PIL import Image
    import openai
    path = tmp_path / 'image.jpg';Image.new('RGB',(64,64),'blue').save(path)
    response = SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content='{"groups":[]}'))])
    with patch.dict(deep.config.app, {'llm_provider':'moonshot','moonshot_api_key':'test-key','moonshot_model_name':'kimi-k3'}), \
         patch.object(deep.utils, 'storage_dir', return_value=str(tmp_path)), \
         patch.object(openai,'OpenAI') as client:
        client.return_value.__enter__.return_value.chat.completions.create.return_value=response
        assert deep._vision_json('check duplicates',[('图片1',str(path))],timeout=45,attempts=1)=={'groups':[]}
        assert deep._vision_json('check duplicates',[('图片1',str(path))],timeout=45,attempts=1)=={'groups':[]}
        assert client.call_count==1


def test_deep_retries_photo_collection_instead_of_repeating_a_single_photo(tmp_path):
    import pytest

    from app.services import news

    record = {
        'url': 'https://thais.com/news-1/',
        'article': {'title': '事件', 'url': 'https://thais.com/news-1/'},
        'plan': {'narration': '口播', 'segments': [{'text': '口播', 'visual': {'type': 'photo'}}]},
        'images': ['original.jpg'],
    }
    with (
        patch.object(deep, '_review_images', side_effect=[['original.jpg'], []]),
        patch.object(deep, '_remove_duplicates', side_effect=lambda images: (images, [])),
        patch.object(deep, '_cache_folder', return_value=tmp_path),
        patch.object(news, 'topic_photo_urls', return_value=[('https://example.org/photo.jpg', '关联报道')]) as collect,
        patch.object(news, 'download_images', return_value=['related.jpg']),
        pytest.raises(deep.DeepResearchError, match='仅有1张通过审核'),
    ):
        deep._step_visuals(record, lambda _: None)
    collect.assert_called_once()


def test_mixed_unit_number_card_animates_an_honest_percentage_ring(tmp_path, monkeypatch):
    from PIL import Image, ImageChops, ImageFont

    from app.services import news_deep_cards as cards

    monkeypatch.setattr(cards, "_font", lambda _, size: ImageFont.load_default(size=size))
    items = [
        {"value": "12880", "label": "Rejected"},
        {"value": "0.26%", "label": "Rejection rate"},
    ]
    assert cards.comparison(items) is None
    assert cards.number_style(items) == "ring"
    assert cards.number_style(list(reversed(items))) == "ring"
    start = cards.number_picture(items, 0)
    middle = cards.number_picture(items, 0.3)
    final = cards.number_picture(items, 1)
    from collections import Counter
    final_colors = Counter(final.crop((130, 150, 490, 250)).getdata())
    start_colors = Counter(start.crop((130, 150, 490, 250)).getdata())
    assert final_colors[cards.YELLOW] > start_colors[cards.YELLOW]
    assert ImageChops.difference(start, middle).getbbox()
    assert ImageChops.difference(middle, final).getbbox()
    path = str(tmp_path / "card.png")
    cards.number_card(items, path)
    with Image.open(path) as saved:
        assert ImageChops.difference(saved, final).getbbox() is None


def test_number_card_fills_the_taller_video_window_without_scaling_its_labels():
    import numpy as np
    from PIL import Image, ImageDraw

    from app.services.news_reviewed_visuals import _fit_number_card

    picture = Image.new("RGB", (1080, 608), (13, 16, 40))
    ImageDraw.Draw(picture).rectangle((60, 46, 120, 71), fill="white")
    frame = _fit_number_card(picture, (1080, 708))

    assert frame.shape == (708, 1080, 3)
    np.testing.assert_array_equal(frame[50:658], picture)
    np.testing.assert_array_equal(frame[0], frame[50])
    np.testing.assert_array_equal(frame[-1], frame[657])


def test_part_to_whole_card_reveals_total_then_subset_then_percentage(monkeypatch):
    from PIL import ImageChops, ImageFont

    from app.services import news_deep_cards as cards

    monkeypatch.setattr(cards, "_font", lambda _, size: ImageFont.load_default(size=size))
    total = {"value": "4,879,002", "label": "Arrivals"}
    rejected = {"value": "12,880", "label": "Rejected"}
    percentage = {"value": "0.26%", "label": "Rate"}
    items = [percentage, rejected, total]
    assert cards.part_to_whole_items(items) == [total, rejected, percentage]
    assert cards.part_to_whole_items([total, rejected, {**percentage, "value": "26%"}]) is None

    def changes(start, end, region):
        return ImageChops.difference(start.crop(region), end.crop(region)).getbbox() is not None

    opening, first, second, final = (cards.number_picture(items, step) for step in (0, 0.29, 0.59, 1))
    top, lower, ring = (565, 160, 1015, 301), (565, 309, 1015, 448), (120, 140, 502, 520)
    assert changes(opening, first, top)
    assert not changes(opening, first, lower)
    assert changes(first, second, lower)
    assert not changes(opening, second, ring)
    assert changes(second, final, ring)
