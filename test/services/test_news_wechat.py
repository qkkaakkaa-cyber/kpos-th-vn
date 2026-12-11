from unittest.mock import patch

import pytest

from app.services import news
from app.ui.news import _video_params


URL = "https://mp.weixin.qq.com/s/TlyL1zUUGZYz1JGH_u0uAg"
HTML = '''<meta property="og:title" content="河内地铁项目签约">
<nav>微信导航</nav><h1>河内地铁项目签约</h1>
<div id="js_content"><p>河内地铁项目签约，联合体计划建设五条地铁线路，预计于2030年投入运营，工程不包含征地费用。</p>
<img data-src="https://mmbiz.qpic.cn/mmbiz_jpg/photo/640?from=appmsg" src="data:image/gif;base64,xxx"></div>
<div>关注公众号和广告</div><script>var createTime = '2026-10-16 17:29';</script>'''


def test_wechat_extracts_article_body_lazy_images_and_original_date():
    with patch.object(news, "validate_public_url", side_effect=lambda u: u), patch.object(news, "_fetch", return_value=(HTML.encode(), URL)) as fetch:
        article = news.extract_article(URL, source_mode="wechat")
    assert article["title"] == "河内地铁项目签约"
    assert article["published_date"] == "2026-10-16"
    assert "微信导航" not in article["text"] and "广告" not in article["text"]
    assert article["image_urls"] == ["https://mmbiz.qpic.cn/mmbiz_jpg/photo/640?from=appmsg"]
    assert fetch.call_args.kwargs["limit"] == 8_000_000


@pytest.mark.parametrize("url,mode", [
    (URL, "thais"), ("https://thais.com/news-1/", "wechat"),
    ("https://mp.weixin.qq.com.evil.test/s/a", "wechat"),
    ("https://mp.weixin.qq.com@evil.test/s/a", "wechat"),
    ("https://mp.weixin.qq.com/cgi-bin/login", "wechat"),
])
def test_import_mode_rejects_other_sources_before_network(url, mode):
    with patch.object(news.requests, "get") as get, pytest.raises(news.NewsImportError):
        news.extract_article(url, source_mode=mode)
    get.assert_not_called()


def test_wechat_verification_page_is_not_imported_as_news():
    with pytest.raises(news.NewsImportError, match="验证"):
        news.parse_article_html('<h1>环境异常</h1><p>请完成安全验证</p>', URL)


def test_wechat_mode_keeps_news_template_audio_and_subtitle_settings():
    params = _video_params(URL, 45, "新闻男声 · 云扬", 15, "wechat")
    assert params.news_source_url == URL
    assert params.news_duration_seconds == 45
    assert params.news_visual_effects and params.subtitle_enabled
    assert params.font_size == 40 and params.custom_position == 73
    assert params.bgm_volume == .15
    assert not params.news_facebook_search


def test_ad_slots_are_excluded_but_news_photos_of_billboards_remain():
    root = news._HTML('<img alt="广告位 1" data-src="https://mmbiz.qpic.cn/ad.jpg"><img alt="广告牌倒塌现场" data-src="https://mmbiz.qpic.cn/news.jpg"><img alt="公众号二维码" src="https://mmbiz.qpic.cn/qr.jpg">').root
    assert news._image_urls(root, URL) == ["https://mmbiz.qpic.cn/news.jpg"]


def test_wechat_story_photos_skip_header_ads_and_footer_promotions():
    html = ('<div id="js_content"><img data-src="https://a.cn/banner.jpg"><img data-src="https://a.cn/ad.jpg">'
            '<p>河内地铁项目签约，联合体计划建设五条地铁线路，预计于2030年投入运营。</p><img data-src="https://a.cn/n1.jpg">'
            '<p>第二段内容，工程不包含征地费用，相关部门正在推进。</p><img data-src="https://a.cn/n2.jpg">'
            '<img data-src="https://a.cn/n3.jpg"><p>了解中泰最新资讯</p><img data-src="https://a.cn/qr.jpg"></div>')
    assert news._wechat_story_images(news._HTML(html).root, URL) == [
        "https://a.cn/n1.jpg", "https://a.cn/n2.jpg", "https://a.cn/n3.jpg"]
