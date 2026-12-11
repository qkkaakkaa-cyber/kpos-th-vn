import sqlite3
import pytest
from app.services import mobile_brain as mobile, news_brain as brain, mobile_tuwen_editorial as editorial

CLUE = "写个新闻稿 佩通坦和他信主持婚礼的"


@pytest.fixture
def db():
    value = sqlite3.connect(":memory:")
    value.row_factory = sqlite3.Row
    value.executescript(brain.SCHEMA)
    yield value
    value.close()


def source(db, identity, title, *, state="published", score=None):
    db.execute("INSERT INTO sources(id,state,title,title_zh,outlet,media_key,lang,url,url_key,image_url,"
               "body_available,editorial_score,search_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (identity, state, title, title, "来源", "source", "zh", f"https://news.example/{identity}",
                f"news.example/{identity}", "", 1, score, brain.search_text(title)))


def plan(monkeypatch, response):
    monkeypatch.setattr(editorial, "_ask", lambda *a, **k: response)
    return mobile._plan_terms(CLUE, True, with_requirements=True)


def test_instruction_words_cannot_be_the_only_match(db, monkeypatch):
    terms, expanded, required = plan(monkeypatch, {"terms": ["佩通坦 主持婚礼", "他信 主持婚礼",
        "佩通坦 他信 婚礼", "แพทองธาร ชินวัตร งานแต่งงาน", "新闻稿"]})
    source(db, 1, "前法官批评泰央行董事会主席公开指责行长 新闻稿")
    assert expanded and "新闻稿" not in terms and "写个" not in terms
    assert "婚礼" in terms and "佩通坦" in terms and "他信" in terms
    assert brain.discover(db, terms, required_groups=required)["reports"] == []


def test_person_and_event_are_required_together_with_cross_language_aliases(db, monkeypatch):
    terms, expanded, required = plan(monkeypatch, {
        "terms": ["佩通坦", "他信", "婚礼", "แพทองธาร", "ทักษิณ", "งานแต่ง", "วิวาห์"],
        "subjects": ["佩通坦", "他信", "แพทองธาร", "ทักษิณ"],
        "event_terms": ["婚礼", "งานแต่ง", "วิวาห์"],
    })
    source(db, 1, "前法官批评央行董事会主席 新闻稿")
    source(db, 2, "他信就经济政策发言")
    source(db, 3, "THE TOYS举办婚礼")
    source(db, 4, "佩通坦出席婚礼")
    source(db, 5, "ทักษิณ ร่วมงานแต่ง")
    source(db, 6, "แพทองธาร ร่วมวิวาห์")
    source(db, 7, "佩通坦出席婚礼", state="filtered")
    assert {r["id"] for r in brain.discover(db, terms, required_groups=required)["reports"]} == {4, 5, 6}


def test_constraints_apply_before_limit_and_facebook_priority(db):
    for identity in range(1, 30):
        source(db, identity, "他信谈经济政策", state="facebook_lead", score=100)
    source(db, 100, "他信出席婚礼")
    result = brain.discover(db, ["他信", "婚礼"], required_groups=[["他信"], ["婚礼"]])
    assert [r["id"] for r in result["reports"]] == [100]


def test_ai_timeout_uses_original_person_and_event_instead_of_instruction(db, monkeypatch):
    def timeout(*a, **k): raise TimeoutError
    monkeypatch.setattr(editorial, "_ask", timeout)
    terms, expanded, required = mobile._plan_terms(CLUE, True, with_requirements=True)
    source(db, 1, "新闻稿中提到央行主席")
    source(db, 2, "佩通坦谈经济")
    source(db, 3, "佩通坦参加婚礼")
    assert not expanded
    assert [r["id"] for r in brain.discover(db, terms, required_groups=required)["reports"]] == [3]


def test_unmentioned_ai_subject_cannot_replace_the_clue(monkeypatch):
    terms, _, required = plan(monkeypatch, {"terms": ["婚礼"],
        "subjects": ["别的人", "Somebody Else"], "event_terms": ["婚礼", "wedding"]})
    assert "佩通坦" in required[0] and "别的人" not in required[0]


def test_subject_only_and_existing_unconstrained_search_still_work(db, monkeypatch):
    terms, _, required = mobile._plan_terms("佩通坦", False, with_requirements=True)
    source(db, 1, "佩通坦发言")
    assert [r["id"] for r in brain.discover(db, terms, required_groups=required)["reports"]] == [1]
    assert [r["id"] for r in brain.discover(db, ["发言"])["reports"]] == [1]


def test_aliases_joined_by_model_are_split_without_losing_thai_name(db, monkeypatch):
    terms, _, required = plan(monkeypatch, {
        "terms": ["佩通坦", "แพทองธาร", "婚礼", "งานแต่งงาน"],
        "subjects": ["佩通坦｜Paetongtarn Shinawatra｜แพทองธาร ชินวัตร", "他信｜Thaksin Shinawatra｜ทักษิณ ชินวัตร"],
        "event_terms": ["婚礼｜wedding｜งานแต่งงาน"],
    })
    source(db, 1, "แพทองธาร ร่วมงานแต่งงาน")
    source(db, 2, "ทักษิณ กล่าวถึงนโยบายเศรษฐกิจ")
    assert "แพทองธาร" in required[0] and "งานแต่งงาน" in required[1]
    assert [r["id"] for r in brain.discover(db, terms, required_groups=required)["reports"]] == [1]
