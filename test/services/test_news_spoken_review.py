import json
from unittest.mock import patch

import pytest
from app.services import news, news_spoken_review as review

REAL_REVIEW_RUNTIME = review._review_runtime


@pytest.fixture(autouse=True)
def private_review_test(monkeypatch, tmp_path):
    monkeypatch.setattr(review.paths, 'runtime_root', lambda: tmp_path)
    monkeypatch.setattr(review, '_review_runtime', lambda: ({},
        {'provider': 'moonshot', 'model': 'kimi-k3'},
        {'provider': 'moonshot', 'model': 'kimi-k3.1-pro'}))


ARTICLE = {'title': '春武里警方截获套牌皮卡', 'text': '11月19日，警方逮捕5人。三名外籍人员供称经尖竹汶入境，警方正查电诈关联。'}
DRAFT = '11月19日，警方在春武里抓获5名嫌疑人，其中包括陈伟（CHEN WEI）和胡登少（HU DENG SHAO）。三名外籍人员供称经尖竹汶入境，警方正在调查他们是否与电诈网络有关。泰国中文社11月21日报道。'

def approved(**changes):
    return {'checks': {key: {'passed': True, 'reason': '逐项核对完成'} for key in review.CHECKS}, 'evidence': [{'claim': '11月19日', 'quote': '11月19日，警方逮捕5人。'}], 'approved': True, 'facts_unchanged': True, 'natural_chinese': True, 'issues': [], 'script': DRAFT, **changes}

@pytest.mark.parametrize('data', [approved(approved=False), approved(facts_unchanged=False), approved(natural_chinese=False), approved(issues=['路线不清']), approved(approved='true'), approved(script=''), [], None])
def test_rejected_or_incomplete_review_never_returns_original_draft(data):
    with patch.object(review, '_request_review', return_value=json.dumps(data)):
        with pytest.raises(news.NewsImportError, match='终稿未通过'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')

@pytest.mark.parametrize('response', ['{', '普通口播正文', ''])
def test_missing_review_json_keeps_draft_and_stops(response):
    with patch.object(review, '_request_review', return_value=response):
        with pytest.raises(news.NewsImportError, match='未完成.*草稿已保留'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')

def test_timed_out_review_does_not_accept_original_text_or_retry():
    with patch.object(review, '_request_review', side_effect=TimeoutError('provider')) as model:
        with pytest.raises(news.NewsImportError, match='未完成'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')
    assert model.call_count == 1

def test_accepted_review_keeps_names_and_returns_checked_script_once():
    with patch.object(review, '_request_review', return_value=json.dumps(approved())) as model:
        assert review.review(DRAFT, ARTICLE, 300, '2026-11-21') == DRAFT.replace('其中包括', '包括')
    assert model.call_count == 1


@pytest.mark.parametrize('second_script', ['exact', None])
def test_corrections_to_the_draft_get_one_fresh_verification(second_script):
    fixed = DRAFT.replace('警方在春武里抓获', '警方抓获')
    first = approved(approved=False, facts_unchanged=False, issues=['原文未写春武里'], script=fixed)
    second = approved(unchanged=True, script=fixed if second_script == 'exact' else None)
    with patch.object(review, '_request_review', side_effect=[json.dumps(first), json.dumps(second)]) as model:
        assert review.review(DRAFT, ARTICLE, 300, '2026-11-21') == fixed.replace('其中包括', '包括')
    assert model.call_count == 2
    assert fixed in model.call_args.args[0]
    assert '不再改写' in model.call_args.args[0]


def test_recheck_of_correction_cannot_approve_a_different_script():
    fixed = DRAFT.replace('警方在春武里抓获', '警方抓获')
    first = approved(approved=False, issues=['原文未写春武里'], script=fixed)
    with patch.object(review, '_request_review', side_effect=[json.dumps(first), json.dumps(approved())]) as model:
        with pytest.raises(news.NewsImportError, match='复核改变了待审口播'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')
    assert model.call_count == 2


def test_no_usable_correction_stops_with_specific_editor_feedback():
    first = approved(approved=False, issues=['原文未写春武里'])
    with patch.object(review, '_request_review', return_value=json.dumps(first)) as model:
        with pytest.raises(news.NewsImportError, match='原文未写春武里'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')
    assert model.call_count == 1


def test_known_public_role_still_requires_support_from_the_submitted_source():
    source = {'title': '股票税案', 'text': '税务厅说，他信已向法院提出申诉。'}
    assert review._unsupported_roles('前总理他信已向法院提出申诉。', source)
    assert review._unsupported_roles('税务厅发言人说，他信已向法院提出申诉。', source)
    source['text'] = 'Former Prime Minister Thaksin filed a petition, a Revenue Department spokesperson said.'
    assert review._unsupported_roles('泰国税务厅发言人说，前总理他信已向法院提出申诉。', source) == []


def test_short_manual_review_can_approve_the_exact_draft_without_repeating_it():
    with patch.object(review, '_request_review',
                      return_value=json.dumps(approved(unchanged=True, script=None))) as model:
        assert review.review(DRAFT, ARTICLE, 300, '2026-11-21') == DRAFT.replace('其中包括', '包括')
    assert model.call_count == 1
    assert all(key in model.call_args.args[0] for key in review.CHECKS)


def test_short_manual_review_cannot_approve_without_source_evidence():
    with patch.object(review, '_request_review',
                      return_value=json.dumps(approved(unchanged=True, script=None, evidence=[]))):
        with pytest.raises(news.NewsImportError, match='引文校验'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')


def test_review_cannot_drop_verified_name_even_when_model_claims_approval():
    with patch.object(review, '_request_review', return_value=json.dumps(approved(script=DRAFT.replace('CHEN WEI', '某某')))):
        with pytest.raises(news.NewsImportError, match='姓名'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')


NAMES_ARTICLE = {
    'title': '芭提雅洗钱案',
    'text': ('警方在一处豪宅逮捕5名中国人，包括35岁男子Li Longzhou、35岁男子Zhao Sanchuan、'
             '42岁男子Liu Xu、37岁男子Liu Xin和56岁女子Tang Jianping。'
             '警方控制另一名中国男子He Yalong。地址附近有View Point村。'),
}
NAMES_DRAFT = ('警方在芭提雅一处豪宅逮捕五名中国籍嫌疑人，分别是Li Longzhou、Zhao Sanchuan、'
               'Liu Xu、Liu Xin和Tang Jianping。另一处公寓里，警方控制了何亚龙（He Yalong）。'
               '泰国中文社11月27日报道。')
NAMES_FIXED = NAMES_DRAFT.replace('Li Longzhou', '李龙舟（Li Longzhou）').replace(
    'Zhao Sanchuan', '赵三川（Zhao Sanchuan）').replace('Liu Xu', '刘旭（Liu Xu）').replace(
    'Liu Xin', '刘新（Liu Xin）').replace('Tang Jianping', '唐建平（Tang Jianping）')


def names_packet(script):
    return approved(script=script, evidence=[{'claim': '一处豪宅逮捕', 'quote': '警方在一处豪宅逮捕5名中国人'}])


def test_source_list_without_ages_uses_explicit_chinese_identity():
    assert review._chinese_pinyin_names({
        'text': '中国籍嫌疑人名单包括Liu Xin和Tang Jianping。另有品牌View Point在附近。',
    }) == ('Liu Xin', 'Tang Jianping')
    assert review._chinese_pinyin_names({'text': '两名游客分别是Liu Xin和Tang Jianping。'}) == ()


def test_final_review_repairs_bare_source_spellings_and_splits_speech_from_subtitles():
    from app.services import doubao_tts, voice

    with patch.object(review, '_request_review', side_effect=[json.dumps(names_packet(NAMES_DRAFT)),
                                                             json.dumps(names_packet(NAMES_FIXED))]) as model:
        result = review.review(NAMES_DRAFT, NAMES_ARTICLE, 300, '2026-11-27')

    assert result == NAMES_FIXED and model.call_count == 2
    assert 'Liu Xin、Tang Jianping' in model.call_args_list[0].args[0]
    assert 'View Point' not in review._chinese_pinyin_names(NAMES_ARTICLE)
    assert '刘新和唐建平' in voice.speech_name_text(result)
    assert 'Liu Xin和Tang Jianping' in voice.subtitle_display_text(result)
    with patch.object(doubao_tts, 'synthesize', return_value=None) as synthesize:
        doubao_tts.tts(result, 'test-cn', 1, 'unused.mp3')
    spoken = synthesize.call_args.args[0]
    assert '刘新和唐建平' in spoken and 'Liu Xin' not in spoken and 'Tang Jianping' not in spoken
    assert '刘新' not in voice.subtitle_display_text(result)


@pytest.mark.parametrize('draft', [NAMES_DRAFT, NAMES_FIXED.replace('刘新（Liu Xin）', ''),
                                  NAMES_FIXED.replace('唐建平（Tang Jianping）', '唐（Tang Jianping）'),
                                  NAMES_FIXED.replace('唐建平（Tang Jianping）。', '唐建平（Tang Jianping）。唐氏拼作Tang Jianping。')])
def test_bare_lost_or_unusable_source_name_blocks_model_approval(draft):
    with patch.object(review, '_request_review', return_value=json.dumps(names_packet(draft))) as model:
        with pytest.raises(news.NewsImportError, match='姓名缺少中文读音或原拼写'):
            review.review(NAMES_DRAFT, NAMES_ARTICLE, 300, '2026-11-27')
    assert model.call_count == 2


def test_final_review_runs_after_duration_expansion_and_has_no_polish_fallback(monkeypatch):
    from app.services import news_duration_policy
    monkeypatch.setattr(news, 'SITE_HOST', 'thais.com')
    expanded = DRAFT + '追查逃走的前导车。'
    saved = []
    with patch.object(news, '_draft_script_core', return_value=DRAFT), patch.object(news, '_polish_narration') as polish, patch.object(news_duration_policy, 'complete', return_value=expanded), patch.object(review, 'review', return_value=DRAFT) as final:
        assert news.draft_script(ARTICLE.copy(), 45, '2026-11-21', upload_voice_rate=1.05, save_draft=saved.append) == DRAFT
    polish.assert_not_called()
    assert final.call_args.args[0] == expanded
    assert saved == [DRAFT, DRAFT]


def test_oversize_review_gets_only_one_bounded_repair_and_then_stops():
    too_long = DRAFT * 4
    with patch.object(review, '_request_review', return_value=json.dumps(approved(script=too_long))) as model:
        with pytest.raises(news.NewsImportError, match='篇幅'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')
    assert model.call_count == 2


def test_review_length_repair_reuses_the_same_facts_and_does_not_generate_video():
    with patch.object(review, '_request_review', side_effect=[json.dumps(approved(script=DRAFT * 4)), json.dumps(approved())]) as model:
        assert review.review(DRAFT, ARTICLE, 300, '2026-11-21') == DRAFT.replace('其中包括', '包括')
    assert model.call_count == 2


def test_slightly_below_estimated_target_does_not_require_a_second_review():
    with patch.object(review, '_request_review', return_value=json.dumps(approved())) as model:
        result = review.review(DRAFT, ARTICLE, 300, '2026-11-21', minimum_length=len(DRAFT) + 2)
    assert result == DRAFT.replace('其中包括', '包括')
    assert model.call_count == 1


def test_prepared_draft_requires_current_review_version_for_rewrite_only(monkeypatch):
    from types import SimpleNamespace
    from app.services import mobile_manual, news_country
    monkeypatch.setattr(news_country, 'SITE_HOST', 'thais.com')
    old = {'script': DRAFT, 'title': ARTICLE['title']}
    assert not mobile_manual._current_text(old, SimpleNamespace(news_manual_rewrite=True))
    assert mobile_manual._current_text({**old, 'editorial_version': review.VERSION}, SimpleNamespace(news_manual_rewrite=True))
    assert mobile_manual._current_text(old, SimpleNamespace(news_manual_rewrite=False))


def test_legacy_preparation_is_rewritten_once_then_reviewed_result_is_reused(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.services import mobile_manual, news_country
    monkeypatch.setattr(news_country, 'SITE_HOST', 'thais.com')
    params = SimpleNamespace(news_manual_rewrite=True, video_subject=ARTICLE['title'], news_manual_text=ARTICLE['text'])
    mobile_manual.write(tmp_path / mobile_manual.RESULT, {'script': DRAFT, 'title': ARTICLE['title']})
    with patch.object(mobile_manual, '_matching_folder', return_value=tmp_path), patch.object(news, 'draft_manual_text', return_value=(DRAFT, ARTICLE['title'])) as draft, patch.object(news, '_card_title', return_value=ARTICLE['title']):
        first = mobile_manual.reuse_or_write_text(params)
        second = mobile_manual.reuse_or_write_text(params)
    assert first == second and first['editorial_version'] == review.VERSION
    draft.assert_called_once()


def test_removing_redundant_connector_keeps_subset_and_reviewed_names():
    value = DRAFT
    with patch.object(review, '_request_review', return_value=json.dumps(approved(script=value))):
        result = review.review(value, ARTICLE, 300, '2026-11-21')
    assert '其中包括' not in result
    assert '包括陈伟（CHEN WEI）和胡登少（HU DENG SHAO）' in result


def test_model_selection_is_independent_and_does_not_mutate_writer_settings():
    settings = {'llm_provider': 'moonshot', 'moonshot_model_name': 'kimi-k3', 'moonshot_api_key': 'test-key'}
    with patch.object(review.config, 'app', settings):
        snapshot, writer, reviewer_id = REAL_REVIEW_RUNTIME()
    assert writer['model'] == 'kimi-k3' and reviewer_id['model'] == 'kimi-k3.1-pro'
    assert snapshot['moonshot_model_name'] == 'kimi-k3.1-pro'
    assert settings['moonshot_model_name'] == 'kimi-k3'


def test_same_model_cannot_be_configured_as_independent_reviewer():
    with patch.object(review.config, 'app', {'llm_provider': 'moonshot', 'moonshot_model_name': 'kimi-k3', 'moonshot_api_key': 'test-key', 'news_review_model': 'kimi-k3'}):
        with pytest.raises(ValueError, match='differ'):
            REAL_REVIEW_RUNTIME()


def test_provider_cannot_silently_return_the_writer_model():
    runtime = ({'moonshot_api_key': 'test-key'}, {'model': 'kimi-k3'}, {'provider': 'moonshot', 'model': 'kimi-k3.1-pro'})
    packet = {'model': 'kimi-k3', 'choices': [{'finish_reason': 'stop', 'message': {'content': '{}'}}]}
    with patch.object(review.requests, 'post') as post, patch.object(review.llm, '_generate_response') as default:
        post.return_value.status_code = 200
        post.return_value.json.return_value = packet
        with pytest.raises(ValueError, match='identity'):
            review._request_review('audit', runtime)
    default.assert_not_called()
    assert post.call_args.kwargs['json']['model'] == 'kimi-k3.1-pro'


@pytest.mark.parametrize('change', [
    {'checks': {}},
    {'checks': {key: {'passed': True, 'reason': ''} for key in review.CHECKS}},
    {'evidence': []},
    {'evidence': [{'claim': '11月19日', 'quote': '不存在于原文的引文'}]},
])
def test_missing_checklist_or_invented_evidence_blocks_even_approved_response(change):
    with patch.object(review, '_request_review', return_value=json.dumps(approved(**change))):
        with pytest.raises(news.NewsImportError, match='终稿未通过'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')


def test_review_audit_names_both_models_and_never_contains_credentials(tmp_path):
    with patch.object(review, '_request_review', return_value=json.dumps(approved())):
        review.review(DRAFT, ARTICLE, 300, '2026-11-21')
    files = list((tmp_path / 'private/news-spoken-reviews').glob('*.json'))
    assert len(files) == 1
    saved = json.loads(files[0].read_text())
    assert saved['writer']['model'] == 'kimi-k3'
    assert saved['reviewer']['model'] == 'kimi-k3.1-pro'
    assert saved['state'] == 'approved' and set(saved['checks']) == set(review.CHECKS)
    assert files[0].stat().st_mode & 0o777 == 0o600
    assert 'api_key' not in files[0].read_text()


@pytest.mark.parametrize('text', [
    '警方正调查其与电诈的关联。',
    '两人此前经老挝赴柬。',
    '警方拘留了一名男子。时间是11月29日。',
    '原视频配文称，警方已经找到失踪人员。',
])
def test_actual_compressed_written_phrases_are_not_mistaken_for_natural_speech(text):
    assert review._spoken_issues(text)


@pytest.mark.parametrize('text', ['警方正调查他们是否与电诈有关。', '其中两人准备前往清迈。', '尤其与邻国有关的安排。', '他此前赴柬埔寨工作。'])
def test_normal_pronouns_and_full_country_names_do_not_trigger_style_guard(text):
    assert review._spoken_issues(text) == []


def test_failed_requirement_cannot_be_repaired_into_pass_without_changing_script():
    value = approved();value['checks']['facts'] = {'passed': False, 'reason': '日期不符'}
    with patch.object(review, '_request_review', return_value=json.dumps(value)) as model:
        with pytest.raises(news.NewsImportError, match='不合格项目'):
            review.review(DRAFT, ARTICLE, 300, '2026-11-21')
    assert model.call_count == 1


def test_all_generated_rollout_routes_regular_thai_article_to_independent_review():
    with patch.object(review, 'review_all_generated', return_value=True), patch.object(news, 'SITE_HOST', 'thais.com'), patch.object(news, '_draft_script_core', return_value=DRAFT), patch.object(news, '_polish_narration') as old, patch.object(review, 'review', return_value=DRAFT) as independent:
        assert news.draft_script(ARTICLE.copy(), 45, '2026-11-21') == DRAFT
    old.assert_not_called()
    independent.assert_called_once()


def test_quick_link_uses_the_enabled_independent_review_without_generic_polish():
    final = '芭提雅警方查获老虎机，正追查租客。泰国中文社11月21日报道。'
    with (
        patch.object(review, 'review_all_generated', return_value=True),
        patch.object(news, 'SITE_HOST', 'thais.com'),
        patch.object(news, '_draft_script_core', return_value=DRAFT) as writer,
        patch.object(news, '_polish_narration') as polish,
        patch.object(review, 'review', return_value=final) as independent,
    ):
        saved = []
        assert news.draft_script(ARTICLE.copy(), 45, '2026-11-21',
                                 final_model_review=False, save_draft=saved.append) == final
    writer.assert_called_once()
    assert saved == [DRAFT, final]
    polish.assert_not_called()
    independent.assert_called_once()


def test_short_manual_review_includes_full_newsroom_style():
    prompt = review._short_manual_prompt(DRAFT, ARTICLE, ARTICLE['text'], 10, 300, '泰国中文社11月21日报道。')
    assert '时间与对应动作放在同一句' in prompt
    assert '不猜媒体名称' in prompt


def test_quick_link_saves_the_draft_when_no_pictures_pass(monkeypatch):
    from app.models.schema import VideoParams
    from app.services import news_images

    article = {**ARTICLE, "url": "https://thais.com/news-1/", "image_urls": ["https://thais.com/photo.jpg"],
               "published_date": "2026-11-21"}
    params = VideoParams(video_subject=article["title"], news_source_url=article["url"])
    monkeypatch.setattr(news, "extract_article", lambda *args, **kwargs: article)
    monkeypatch.setattr(news, "translate_article", lambda article, *args, **kwargs: article)
    monkeypatch.setattr(news, "download_images", lambda article: ["photo.jpg"])
    monkeypatch.setattr(news, "topic_photo_urls", lambda *args: [])
    monkeypatch.setattr(news, "draft_script", lambda *args, **kwargs: DRAFT)
    monkeypatch.setattr(news_images, "select_news_images", lambda *args, **kwargs: [])
    saved = []
    with pytest.raises(news.NewsImportError, match="没有通过审核的新闻配图"):
        news.prepare_video_params(params, save_draft=saved.append)
    assert saved == [DRAFT]
