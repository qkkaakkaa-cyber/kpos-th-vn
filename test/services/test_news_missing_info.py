import pytest
from app.services import news

@pytest.mark.parametrize(('source','expected'),[
    ('他们的入境目的报道没有说明。',''),
    ('报道没有说明他们的入境目的。',''),
    ('原文未提及具体细节。',''),
    ('具体原因不详。',''),
    ('警方逮捕两名中国男子，报道未说明他们的入境目的，两人已被拘留。','警方逮捕两名中国男子，两人已被拘留。'),
    ('警方逮捕两名中国男子；原文未提及入境目的；两人已被拘留。','警方逮捕两名中国男子，两人已被拘留。'),
    ('报道未说明入境目的，警方已经拘留两人。','警方已经拘留两人。'),
    ('警方已经拘留两人，报道未说明入境目的。','警方已经拘留两人。'),
    ('一名身份不明的男子走进店里。','一名身份不明的男子走进店里。'),
    ('警方未透露两人姓名。','警方未透露两人姓名。'),
    ('火灾原因仍在调查。','火灾原因仍在调查。'),
    ('警方称两人涉嫌诈骗，法院尚未判决。','警方称两人涉嫌诈骗，法院尚未判决。'),
    ('警方拘留两人。报道未提及入境目的。法院明天审理。','警方拘留两人。法院明天审理。'),
])
def test_drop_only_missing_information_clauses(source,expected):
    assert news._drop_missing_info(source)==expected

def test_missing_information_does_not_return_when_whole_text_removed():
    assert news.normalize_news_narration('他们的入境目的报道没有说明。')==''

def test_rule_is_present_in_model_instructions():
    assert '原文没有的信息直接不提' in news.NEWS_STYLE
