import threading
from unittest.mock import patch
import pytest
from app.services import news


def test_cover_and_title_overlap_and_keep_the_original_inputs():
    title_started, cover_started = threading.Event(), threading.Event()
    def short(title, script):
        assert (title, script) == ('checked title', 'checked script')
        title_started.set()
        assert cover_started.wait(2), 'cover did not run concurrently'
        return 'short title'
    def cover(title, script, pictures):
        assert (title, script, pictures) == ('checked title', 'checked script', ['one','two'])
        cover_started.set()
        assert title_started.wait(2), 'title did not run concurrently'
        return ['two','one']
    with patch.object(news,'_card_title',side_effect=short) as t, patch.object(news.news_images,'choose_cover_image',side_effect=cover) as c:
        assert news._prepare_cover_and_title('checked title','checked script',['one','two']) == (['two','one'],'short title')
        t.assert_called_once(); c.assert_called_once()


def test_cover_failure_still_stops_preparation():
    with patch.object(news,'_card_title',return_value='short'), patch.object(news.news_images,'choose_cover_image',side_effect=ValueError('unusable source')):
        with pytest.raises(ValueError,match='unusable source'):
            news._prepare_cover_and_title('title','script',['one'])
