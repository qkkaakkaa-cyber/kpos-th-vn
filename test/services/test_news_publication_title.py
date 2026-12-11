from html.parser import HTMLParser

from app.ui.news import _publication_title_markup


def test_publication_title_is_data_not_executable_markup():
    subject = '\"><script>alert("headline")</script> 河内新闻 #泰国中文社 #泰国中文社'
    markup = _publication_title_markup(subject, 'untrusted\" onclick="alert(1)')
    class Parser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.elements = []
        def handle_starttag(self, tag, attrs):
            self.elements.append((tag, dict(attrs)))
    parser = Parser()
    parser.feed(markup)
    assert sum(tag == "script" for tag, _ in parser.elements) == 1
    assert "headline" not in markup.split("<script>", 1)[1]
    title = next(attrs for tag, attrs in parser.elements if tag == "input")
    assert title["value"] == '\"><script>alert("headline")</script> 河内新闻 #泰国中文社'
    button = next(attrs for tag, attrs in parser.elements if tag == "button")
    assert "onclick" not in button
    assert parser.elements[0][1]["id"].startswith("news-title-")


def test_native_title_copy_uses_exact_visible_value_without_restoring_browser_storage():
    title = '我修改的标题 <新闻> "quoted"'
    markup = _publication_title_markup(title, "task", show_title=False)
    assert 'value="我修改的标题 &lt;新闻&gt; &quot;quoted&quot;"' in markup
    assert 'hidden style="display:none"' in markup
    assert "const editable=false" in markup
    assert "if(!editable)return value.trim()" in markup
