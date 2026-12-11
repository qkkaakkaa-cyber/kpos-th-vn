from pathlib import Path
import pytest
from PIL import features,ImageFont
from app.services import news_subtitle_render as render
from app.utils import utils


def test_song_title_stays_one_thai_run_with_all_marks():
    text='第一首歌《ใจสั่งมา》（心所命）'
    runs=list(render._caption_runs(text))
    assert ''.join(value for value,thai in runs)==text
    assert [value for value,thai in runs if thai]==['ใจสั่งมา']
    font=ImageFont.truetype(str(Path(utils.font_dir())/render.THAI_FONT),46)
    missing=bytes(font.getmask('\U0010ffff'))
    assert all(bytes(font.getmask(char))!=missing for char in 'ใจสั่งมา')


def test_cjk_only_caption_keeps_the_original_renderer(monkeypatch):
    monkeypatch.setattr(render,'_mixed_caption_mask',lambda *args:pytest.fail('Chinese captions must keep existing typography'))
    rgb,alpha=render._caption_mask('大家好，欢迎收看。')
    assert rgb.shape[:2]==alpha.shape[:2] and alpha.max()==1


def test_missing_thai_shaping_fails_instead_of_exporting_boxes(monkeypatch):
    monkeypatch.setattr(render.features,'check_feature',lambda name:False)
    with pytest.raises(ValueError,match='泰语排版'):
        render._mixed_fonts.__wrapped__('primary','thai',46)


@pytest.mark.skipif(not features.check_feature('raqm'),reason='Thai shaping visual rendering runs on the production Linux renderer')
def test_mixed_caption_is_readable_and_not_overwide():
    rgb,alpha=render._caption_mask('但第一首歌我先来唱哦。《ใจสั่งมา》（心所命）')
    assert 40<rgb.shape[0]<200 and rgb.shape[1]<=860 and alpha.max()==1
