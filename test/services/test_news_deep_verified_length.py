from copy import deepcopy
import pytest
from app.services import news_deep as deep,news_facts


def test_thai_deep_story_instructions_reach_the_writer_only_for_deep(monkeypatch):
    prompts = []

    def writer(prompt, *_):
        prompts.append(prompt)
        return '{"title":"新闻标题","segments":[{"text":"口播测试。"}]}'

    monkeypatch.setattr(deep, 'SITE_HOST', 'thais.com')
    monkeypatch.setattr(deep, '_write', writer)
    monkeypatch.setattr(deep, '_enforce_depth', lambda plan, *_: plan)
    monkeypatch.setattr(deep, '_enforce_brief', lambda plan, *_: plan)
    article = {'title': '测试新闻', 'text': '第一段新闻内容。'}
    deep._step_write({'article': article, 'sources': [], 'target_duration': 180}, lambda _: None)
    deep.write_deep_script(article, [], 60, kind='brief')
    thai_deep_version = deep.script_rules_version('deep')
    brief_version = deep.script_rules_version('brief')
    monkeypatch.setattr(deep, 'SITE_HOST', 'yuenan.com')
    deep.write_deep_script(article, [], 180)

    assert deep.THAI_DEEP_NARRATION in prompts[0]
    assert '小Lin说' in prompts[0]
    assert '不用设问或反问' in prompts[0]
    assert '然后按时间把来龙去脉摆出来' not in prompts[0]
    assert deep.THAI_DEEP_NARRATION not in prompts[1]
    assert deep.THAI_DEEP_NARRATION not in prompts[2]
    assert deep.news_script_styles.THAI_SHORT_NARRATION in prompts[1]
    assert deep.news_script_styles.THAI_SHORT_NARRATION not in prompts[0]
    assert deep.news_script_styles.THAI_SHORT_NARRATION not in prompts[2]
    assert len({thai_deep_version, brief_version, deep.script_rules_version('deep')}) == 3


def plan(chars=254):
    lengths=[chars//4]*4;lengths[-1]+=chars-sum(lengths)
    result = {'kind':'brief','title':'学校环境排查','definition':'学校排查是核对环境情况','signoff':'',
            'segments':[{'part':p,'text':'甲'*n,'sources':['S0'],'visual':{'type':'photo'}}
                        for p,n in zip(('what','term','how','why'),lengths)]}
    deep._measure(result)
    return result

@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(deep,'_corpus',lambda _: '来源原文')
    monkeypatch.setattr(deep,'_unsupported_numbers',lambda *_:[])
    monkeypatch.setattr(deep,'_style_issues',lambda *_:[])
    monkeypatch.setattr(deep,'_check_card',lambda visual,*_:visual)
    monkeypatch.setattr(news_facts,'factual_wording_issues',lambda *_:[])
    monkeypatch.setattr(news_facts,'case_date_issues',lambda *_:[])


def test_overflow_above_estimation_margin_is_shortened_then_fact_checked_again(setup,monkeypatch):
    checked=[];shortened=[]
    monkeypatch.setattr(deep,'_verify_with_model',lambda p,*_:(checked.append(p['chars']) or []))
    monkeypatch.setattr(deep,'_shorten',lambda p,b:(shortened.append(b) or plan(232)))
    record={'plan':plan(290),'kind':'brief','target_duration':60,'article':{'title':'学校排查'}}
    result,_=deep._step_verify(record,lambda _:None)
    assert result['plan']['chars']==232
    assert shortened==[239]  # 251 limit minus headroom for factual wording fixes.
    assert checked==[290,232]
    assert [s['part'] for s in result['plan']['segments']]==deep.BRIEF_PARTS
    assert all(s['sources']==['S0'] for s in result['plan']['segments'])


def test_shortening_is_bounded_and_never_accepts_an_overlong_result(setup,monkeypatch):
    monkeypatch.setattr(deep,'_verify_with_model',lambda *_:[])
    calls=[]
    monkeypatch.setattr(deep,'_shorten',lambda p,b:(calls.append(b) or p))
    with pytest.raises(deep.DeepResearchError,match='出片要求'):
        deep._step_verify({'plan':plan(292),'kind':'brief','target_duration':60,'article':{}},lambda _:None)
    assert len(calls)==1


def test_structural_failures_are_not_hidden_as_length_tolerance(setup,monkeypatch):
    monkeypatch.setattr(deep,'_verify_with_model',lambda *_:[])
    monkeypatch.setattr(deep,'_shorten',lambda *_:pytest.fail('Length-only repair must not bypass missing sections'))
    invalid=plan();invalid['segments'][0]['part']='term'
    with pytest.raises(deep.DeepResearchError,match='四段'):
        deep._step_verify({'plan':invalid,'kind':'brief','target_duration':60,'article':{}},lambda _:None)


def test_one_character_restored_by_fact_check_does_not_fail_one_minute_job(setup,monkeypatch):
    monkeypatch.setattr(deep,'_verify_with_model',lambda *_:[])
    calls=[]
    monkeypatch.setattr(deep,'_shorten',lambda p,b:(calls.append(b) or p))
    result,_=deep._step_verify({'plan':plan(252),'kind':'brief','target_duration':60,'article':{}},lambda _:None)
    assert not calls and result['plan']['chars']==252
    assert result['plan']['estimated_seconds']<60


def test_45_second_draft_two_characters_over_estimate_reaches_fact_check(monkeypatch):
    monkeypatch.setattr(deep,'_write',lambda *_:pytest.fail('Tiny estimate drift must reach factual verification'))
    draft=plan(187)
    assert deep._enforce_brief(draft,{},[],185,'') is draft


def test_repaired_brief_may_continue_with_small_drift_but_not_large_overflow(monkeypatch):
    monkeypatch.setattr(deep,'_write',lambda *_:__import__('json').dumps(plan(187)))
    result=deep._enforce_brief(plan(230),{},[],185,'')
    assert result['chars']==187
    monkeypatch.setattr(deep,'_write',lambda *_:__import__('json').dumps(plan(210)))
    with pytest.raises(deep.DeepResearchError,match='没能写成'):
        deep._enforce_brief(plan(230),{},[],185,'')


def test_small_drift_never_bypasses_missing_brief_sections(monkeypatch):
    draft=plan(187);draft['segments'][0]['part']='term'
    monkeypatch.setattr(deep,'_write',lambda *_:__import__('json').dumps(draft))
    with pytest.raises(deep.DeepResearchError,match='四段'):
        deep._enforce_brief(draft,{},[],185,'')


def test_259_character_verified_brief_reaches_audio_stage(setup,monkeypatch):
    monkeypatch.setattr(deep,'_verify_with_model',lambda *_:[])
    monkeypatch.setattr(deep,'_shorten',lambda *_:pytest.fail('Verified small overflow does not need another rewrite'))
    draft=plan(259)
    result,_=deep._step_verify({'plan':draft,'kind':'brief','target_duration':60,'article':{}},lambda _:None)
    assert result['plan']['chars']==259
    assert result['plan']['estimated_seconds']==59


def test_259_character_brief_reaches_fact_check_without_redrafting(monkeypatch):
    monkeypatch.setattr(deep,'_write',lambda *_:pytest.fail('Draft is inside the small estimate margin'))
    draft=plan(259)
    assert deep._enforce_brief(draft,{},[],251,'') is draft


def test_276_character_verified_brief_can_use_measured_audio_limit(setup,monkeypatch):
    monkeypatch.setattr(deep,'_verify_with_model',lambda *_:[])
    monkeypatch.setattr(deep,'_shorten',lambda *_:pytest.fail('Verified brief is within the estimate margin'))
    draft=plan(276)
    result,_=deep._step_verify({'plan':draft,'kind':'brief','target_duration':60,'article':{}},lambda _:None)
    assert result['plan']['chars']==276
    assert result['plan']['estimated_seconds']==63


def thai_deep_plan(chars):
    return {
        "kind": "deep",
        "title": "新航空服务如何落地",
        "signoff": "",
        "segments": [{"text": "甲" * chars, "sources": ["S0"], "visual": {"type": "photo"}}],
        "answers": {
            "why": {"text": "先试运行再完善规则", "sources": ["S0"]},
            "affected": {"text": "运营企业需要遵守规则", "sources": ["S0"]},
            "status": {"text": "主管部门已经启动讨论", "sources": ["S0"]},
        },
    }


def test_thai_deep_length_follows_selected_limit_and_needs_no_timeline_quota(monkeypatch):
    monkeypatch.setattr(deep, "SITE_HOST", "thais.com")
    cap = round(deep.DEEP_SECONDS * deep._script_rate("deep"))
    assert any(issue.startswith("口播") for issue in deep.depth_problems(thai_deep_plan(500), cap))
    assert deep.depth_problems(thai_deep_plan(850), cap) == []
    assert deep.depth_problems(thai_deep_plan(690), round(120 * deep._script_rate("deep"))) == []
    monkeypatch.setattr(deep, "SITE_HOST", "yuenan.com")
    assert any("时间线" in issue for issue in deep.depth_problems(thai_deep_plan(850), cap))


def test_thai_fact_review_and_shortening_use_same_guidance(monkeypatch):
    prompts = []
    record = {"article": {"title": "新闻", "text": "原文"}, "kind": "deep"}

    def verify(*, prompt, **_):
        prompts.append(prompt)
        return '{"fixes":[]}'

    def write(prompt, *_):
        prompts.append(prompt)
        return '{}'

    monkeypatch.setattr(deep, "SITE_HOST", "thais.com")
    monkeypatch.setattr(deep.llm, "_generate_response", verify)
    monkeypatch.setattr(deep, "_write", write)
    draft = thai_deep_plan(850)
    deep._measure(draft)
    assert deep._verify_with_model(draft, record, [], []) == []
    deep._shorten(draft, 800)
    deep._verify_with_model(plan(), {**record, "kind": "brief"}, [], [])
    assert all(deep.THAI_DEEP_NARRATION in prompt for prompt in prompts[:2])
    assert deep.THAI_DEEP_NARRATION not in prompts[2]


def test_thai_deep_rechecks_length_repair_after_factual_review(setup, monkeypatch):
    monkeypatch.setattr(deep, "SITE_HOST", "thais.com")
    checked = []
    monkeypatch.setattr(deep, "_verify_with_model", lambda draft, *_: checked.append(draft["chars"]) or [])
    repaired = thai_deep_plan(850)
    deep._measure(repaired)
    monkeypatch.setattr(deep, "_enforce_depth", lambda *_: repaired)
    draft = thai_deep_plan(500)
    deep._measure(draft)
    record = {"plan": draft, "kind": "deep", "target_duration": 180, "article": {}}
    result, _ = deep._step_verify(record, lambda _: None)
    assert checked == [500, 850]
    assert result["plan"]["estimated_seconds"] == 142
