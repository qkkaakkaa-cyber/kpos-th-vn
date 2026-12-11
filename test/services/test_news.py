import json
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import edge_tts

from app.models.const import NEWS_DEEP_MAX_SECONDS, NEWS_UPLOAD_MAX_SECONDS
from app.models.schema import VideoParams
from app.services import news


class TestNewsImport(unittest.TestCase):
    def test_source_allowlist_rejects_external_and_lookalike_domains_before_network(
        self,
    ):
        with patch.object(news.requests, "get") as get:
            for url in [
                "https://example.com/news",
                "https://thais.com.evil.test/a",
                "https://thais.com@evil.test/a",
                "https://img.thais.com/news-1/",
                "https://thais.com:8501/a",
            ]:
                with self.subTest(url=url), self.assertRaises(news.NewsImportError):
                    news.extract_article(url)
            get.assert_not_called()
        self.assertEqual(
            news.validate_news_source_url("https://THAIS.com/news-1/"),
            "https://THAIS.com/news-1/",
        )
        self.assertEqual(
            news.validate_news_source_url("https://www.thais.com/news-1/"),
            "https://www.thais.com/news-1/",
        )

    def test_article_redirect_cannot_escape_source_allowlist(self):
        from unittest.mock import MagicMock

        response = MagicMock()
        response.__enter__.return_value = response
        response.is_redirect = True
        response.headers = {"Location": "https://other.test/news"}
        with (
            patch.object(news, "validate_public_url", side_effect=lambda url: url),
            patch.object(news.requests, "get", return_value=response) as get,
        ):
            with self.assertRaises(news.NewsImportError):
                news._fetch("https://thais.com/story", news_source=True)
            self.assertEqual(get.call_count, 1)

    def test_public_links_reject_private_and_credential_urls(self):
        for url in [
            "file:///etc/passwd",
            "http://user:secret@example.com/",
            "https://example.com:bad/",
            "http://example.com:8501/",
        ]:
            with self.subTest(url=url), self.assertRaises(news.NewsImportError):
                news.validate_public_url(url)
        private = [(2, 1, 6, "", ("127.0.0.1", 443))]
        with patch.object(news.socket, "getaddrinfo", return_value=private):
            with self.assertRaises(news.NewsImportError):
                news.validate_public_url("https://example.com/news")

    def test_wordpress_uses_publication_date_and_full_size_images(self):
        post = {
            "date": "2026-10-22T00:38:29",
            "modified": "2026-10-23T12:00:00",
            "title": {"rendered": "最新天气 &amp; 出行"},
            "content": {
                "rendered": "<p>"
                + "气象厅发布最新天气预报，提醒民众注意降雨。" * 4
                + "</p>"
                '<img src="https://img.thais.com/photo-400x300.jpg" '
                'srcset="https://img.thais.com/photo.jpg 1200w">'
            },
            "_embedded": {
                "wp:featuredmedia": [
                    {"source_url": "https://img.thais.com/photo-800x600.jpg"}
                ]
            },
        }
        with (
            patch.object(news, "validate_public_url", side_effect=lambda u: u),
            patch.object(
                news,
                "_fetch",
                return_value=(json.dumps(post).encode(), "https://thais.com/"),
            ),
        ):
            article = news.extract_article("https://thais.com/news-218155/")
        self.assertEqual(article["published_date"], "2026-10-22")
        self.assertEqual(article["title"], "最新天气 & 出行")
        self.assertEqual(len(article["image_urls"]), 1)
        self.assertNotIn("<p>", article["text"])

    def test_existing_proxy_dns_only_allows_known_news_hosts(self):
        addresses = [
            (2, 1, 6, "", ("198.18.0.209", 443)),
            (10, 1, 6, "", ("fdfe:dcba:9876::d5", 443, 0, 0)),
        ]
        with patch.object(news.socket, "getaddrinfo", return_value=addresses):
            self.assertEqual(
                news.validate_public_url("https://thais.com/news-1/"),
                "https://thais.com/news-1/",
            )
            with self.assertRaises(news.NewsImportError):
                news.validate_public_url("https://thais.com.evil.example/")

    def test_html_import_keeps_article_and_jsonld_publication_date(self):
        html = (
            '<html><head><meta property="og:title" content="天气新闻">'
            '<script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-10-21T18:00:00+07:00"}</script>'
            '</head><body><nav>网站菜单</nav><article><div class="entry-content"><p>'
            + "当地气象部门提醒居民关注降雨和出行安全。" * 4
            + '</p><img src="/photo.jpg"></div></article><footer>广告内容</footer></body></html>'
        )
        article = news.parse_article_html(html, "https://example.com/story")
        self.assertEqual(article["published_date"], "2026-10-21")
        self.assertNotIn("广告内容", article["text"])
        self.assertNotIn("网站菜单", article["text"])
        self.assertEqual(article["image_urls"], ["https://example.com/photo.jpg"])

    def test_isranews_import_uses_the_publisher_article_body(self):
        text = "สำนักข่าวรายงานผลการตรวจสอบการจัดซื้อของหน่วยงานรัฐ" * 3
        article = news.parse_article_html(
            '<meta property="og:title" content="ตรวจสอบการจัดซื้อ">'
            '<div itemprop="articleBody" class="flexi group description">'
            f'<div class="desc-content field_text"><p>{text}</p><img src="/photo.jpg"></div>'
            '<div class="desc-content field_custom-ads-1"><p>广告</p></div></div>',
            "https://www.isranews.org/article/isranews-news/150557-politics-660.html",
            full_text=True,
        )
        self.assertEqual(article["text"], text)
        self.assertEqual(article["image_urls"], ["https://www.isranews.org/photo.jpg"])

    def test_html_import_reads_deeply_nested_text_in_document_order(self):
        opening, closing = "<span>" * 1500, "</span>" * 1500
        text = "当地气象部门提醒居民关注降雨和出行安全。" * 4
        article = news.parse_article_html(
            f"<article><h1>气象新闻</h1><p>第一段，{opening}{text}{closing}"
            "<aside>推广内容</aside>这是结尾。</p><p>下一段更新。</p>"
            '<img src="/weather.jpg"></article>',
            "https://example.com/story",
        )
        self.assertEqual(article["title"], "气象新闻")
        self.assertIn(f"第一段，{text}这是结尾。", article["text"])
        self.assertIn("下一段更新。", article["text"])
        self.assertNotIn("推广内容", article["text"])
        self.assertEqual(article["image_urls"], ["https://example.com/weather.jpg"])

    def test_optional_reference_parser_failure_does_not_drop_other_sources(self):
        from app.services import thais_event

        broken = "https://example.com/unreadable"
        good = "https://example.com/weather"
        material = {"url": "https://thais.com/news-1/", "sources": [
            {"url": broken, "publisher": "来源甲", "time": ""},
            {"url": good, "publisher": "来源乙", "time": ""},
        ]}
        article = {"url": good, "title": "天气新闻", "text": "已核实的天气报道。"}
        def parse(_, url, **kwargs):
            if url == broken:
                raise RecursionError("parser limit")
            return article

        with (
            patch.object(news, "validate_news_source_url", side_effect=lambda url, **_: url),
            patch.object(news, "validate_public_url", side_effect=lambda url: url),
            patch.object(news, "_fetch", side_effect=lambda url, **_: (b"markup", url)),
            patch.object(news, "parse_article_html", side_effect=parse),
        ):
            self.assertEqual([row["url"] for row in thais_event.read_sources(material, news)], [good])

    def test_missing_date_is_not_invented(self):
        article = news.parse_article_html(
            "<h1>新闻</h1><article><p>" + "真实新闻正文。" * 12 + "</p></article>",
            "https://example.com/",
        )
        self.assertEqual(article["published_date"], "")

    def test_editorial_prompt_preserves_full_source_and_correct_footer(self):
        article = {"title": "天气新闻", "text": "气象部门表示可能有降雨。" * 500}
        with patch.object(
            news.llm,
            "generate_script",
            return_value="气象部门发布预报。泰国中文社10月1日报道。",
        ) as generate:
            script = news.draft_script(article, 45, "2026-10-22")
        self.assertTrue(script.endswith("泰国中文社10月22日报道。"))
        self.assertEqual(script.count("泰国中文社"), 1)
        self.assertIn(article["text"], generate.call_args.kwargs["video_subject"])
        self.assertIn("BBC", generate.call_args.kwargs["custom_system_prompt"])
        self.assertIn("不确定性", generate.call_args.kwargs["custom_system_prompt"])

    def test_news_duration_limit_does_not_apply_to_regular_videos(self):
        self.assertIsNone(VideoParams(video_subject="regular").news_duration_seconds)
        for invalid in [0, 14, max(NEWS_DEEP_MAX_SECONDS, NEWS_UPLOAD_MAX_SECONDS) + 1]:
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                VideoParams(video_subject="news", news_duration_seconds=invalid)

    def test_duration_correction_preserves_complete_narration_and_subtitles(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Path(directory) / "original.wav"
            with wave.open(str(original), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(24000)
                output.writeframes(bytes(24000 * 2 * 62))
            original_size = original.stat().st_size
            cues = edge_tts.SubMaker()
            cues.feed(
                {
                    "type": "WordBoundary",
                    "offset": 59 * 10_000_000,
                    "duration": 2 * 10_000_000,
                    "text": "泰国中文社10月22日报道",
                }
            )
            with patch.object(news.utils, "task_dir", return_value=directory):
                path, duration, adjusted = news.limit_narration(
                    "test", str(original), cues, 60
                )
            self.assertLessEqual(duration, 60)
            with wave.open(path) as output:
                self.assertEqual(output.getnframes() / output.getframerate(), 60)
            self.assertLess(adjusted.cues[-1].end.total_seconds(), 60)
            self.assertEqual(cues.cues[-1].end, timedelta(seconds=61))
            self.assertEqual(original.stat().st_size, original_size)


if __name__ == "__main__":
    unittest.main()
