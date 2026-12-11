import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services import mobile_oneclick as m


DESCRIPTION = "日本鹿儿岛县樱岛火山喷发，火山灰烟柱升至火山口上方约1000米。视频发布者称，当地仍维持三级警戒。"
SCRIPT = "日本樱岛火山喷发，烟柱高约千米，维持三级警戒。"


def translation(title, script, source_ids=(1,)):
    return {"title": {"text": title, "source_ids": list(source_ids)},
            "sentences": [{"text": script, "source_ids": list(source_ids)}]}


class CaptionOneClickTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.folder = Path(self.temp.name)
        self.captions = [];self.fetched = [];self.reviews = []
        self.payload = {'owner': 'test', 'url': 'https://www.tiktok.com/@armymilitaryforce/video/7710559617482312968',
                        'style': 'standard', 'caption_only': True}
        self.paths = patch.object(m.mobile_download, '_base', return_value=self.folder);self.paths.start()

    def tearDown(self):
        self.paths.stop();self.temp.cleanup()

    def fetch(self, payload):
        self.fetched.append(payload['url']);folder=self.folder / payload['job_id'];folder.mkdir()
        (folder/'media.mp4').write_bytes(b'fixture')
        return {'file_type': 'mp4', 'title': DESCRIPTION[:20], 'description': DESCRIPTION}

    def write(self, payload):
        self.captions.append(payload)
        return {'title': '日本樱岛火山喷发', 'script': SCRIPT, 'chars': len(SCRIPT), 'seconds': 6, 'check': []}

    def review(self, draft, material, sources):
        self.reviews.append((material, sources));return draft

    def run_clip(self, duration=13.3, width=1080, height=1920, **kwargs):
        with patch.object(m, 'probe', return_value={'duration': duration, 'width': width, 'height': height, 'has_audio': True}):
            return m._recognise(self.payload, fetch=kwargs.get('fetch',self.fetch), write=kwargs.get('write',self.write),
                                listen=lambda p: self.fail('caption mode must not transcribe music'),
                                research=lambda *a: self.fail('caption mode must not search unrelated reports'),
                                review=kwargs.get('review',self.review),register=lambda *a:'a'*32)

    def test_thirteen_second_portrait_uses_caption_and_fullscreen(self):
        result=self.run_clip()
        self.assertEqual(result['layout'],'fullscreen');self.assertEqual(result['duration'],13.3)
        self.assertEqual(result['script_basis'],'title_description');self.assertFalse(result['heard'])
        self.assertTrue(self.captions[0]['caption_only']);self.assertEqual(self.captions[0]['seconds'],8)
        self.assertEqual(self.captions[0]['text'].count(DESCRIPTION[:20]),1)
        self.assertEqual(self.reviews[0][1],[])

    def test_landscape_uses_existing_newsroom_template(self):
        result=self.run_clip(49,1920,1080)
        self.assertEqual(result['layout'],'newsroom');self.assertEqual(result['frame_fit'],'contain')
        self.assertEqual(self.captions[0]['seconds'],41)

    def test_square_stays_newsroom(self):
        self.assertEqual(self.run_clip(30,1080,1080)['layout'],'newsroom')

    def test_military_caption_uses_the_real_clip_budget_and_leaves_three_seconds(self):
        from app.services import news_military

        self.payload['owner'] = news_military.OWNER
        result = self.run_clip(16.9)
        self.assertAlmostEqual(self.captions[0]['seconds'], 13.9)
        self.assertEqual(self.captions[0]['military_caption_budget'], 68)
        self.assertEqual(result['max_script_chars'], 68)
        with patch.object(m, '_answer', return_value=translation('樱岛火山喷发', SCRIPT)) as answer:
            m._write_fast(self.captions[0])
        prompt = answer.call_args.args[0]
        self.assertIn('唯一事实来源是发布者提供的原标题和原描述', prompt)
        self.assertIn('不要为时长复述同一个事实、加背景知识或套话', prompt)
        self.assertNotIn('接近可用视频时长', prompt)
        self.assertNotIn('只用一句', prompt)

    def test_military_caption_does_not_extract_visuals_or_audio(self):
        from app.services import news_deep, news_military

        self.payload['owner'] = news_military.OWNER
        with patch.object(news_deep, '_vision_json') as vision, patch.object(m.speech_to_text, 'transcribe') as transcribe:
            result = self.run_clip(50)
        vision.assert_not_called()
        transcribe.assert_not_called()
        self.assertEqual(self.captions[0]['text'], '视频说明：' + DESCRIPTION)
        self.assertEqual(self.reviews, [('视频说明：' + DESCRIPTION, [])])
        self.assertEqual(result['script_basis'], 'title_description')
        self.assertFalse(result['heard'])

    def test_short_factual_military_caption_does_not_require_padding(self):
        from app.services import news_military

        self.payload['owner'] = news_military.OWNER

        def fetch(payload):
            item = self.fetch(payload)
            return {**item, 'title': '日本樱岛火山口升起烟柱', 'description': ''}

        self.run_clip(25, fetch=fetch)
        self.assertEqual(self.captions[0]['title'], '日本樱岛火山口升起烟柱')
        self.assertEqual(len(self.captions), 1)

    def test_military_verbatim_removes_dated_signoff_and_keeps_event_year(self):
        from app.models.schema import VideoParams
        from app.services import news

        body = '2020年，巡逻队撤回。'
        params = VideoParams(video_subject='历史画面', news_manual_upload=True,
                             news_manual_rewrite=False, news_manual_signoff=True,
                             news_manual_text=body + '泰国中文社11月30日报道。')
        with patch.object(news.news_military, 'in_render', return_value=True):
            self.assertEqual(news.draft_manual_text(params)[0], body)
            params.news_manual_text = '巡逻队撤回。'
            self.assertEqual(news.draft_manual_text(params)[0], params.news_manual_text)

    def test_short_military_submission_stays_free_of_signoff(self):
        from app.services import news_military

        body = {'mode': 'verbatim', 'title': '历史画面', 'text': '巡逻队撤回。', 'signoff': True}
        material = {'provider': 'local', 'url': 'fixture.mp4'}
        with patch.object(m.api, '_uploaded_materials', return_value=[material]), \
             patch.object(m.api, '_settings', return_value={'voice_name': 'en-US-GuyNeural'}):
            params = m.api._manual_params(body, news_military.OWNER, '', military_caption=True)
            self.assertEqual(params.news_manual_text, body['text'])
            self.assertFalse(params.news_manual_signoff)
            with self.assertRaises(m.api.ApiError):
                m.api._manual_params(body, 'test', '')

    def test_military_tank_caption_removes_visual_additions_and_ignores_hashtags(self):
        from app.services import news_military

        self.payload['owner'] = news_military.OWNER
        description = 'รถถังหลัก Mitsubishi Type 10 ของกองกำลังป้องกันตนเองภาคพื้นดินของญี่ปุ่น (JGSDF)'
        corrected = {'ok': True, 'title': '日本陆上自卫队三菱10式主战坦克',
                     'script': '三菱10式是日本陆上自卫队的主战坦克。'}
        initial = {'title': '日本10式坦克实弹射击', 'script': corrected['script'] + '民众举起手机拍摄。'}

        def fetch(payload):
            return {**self.fetch(payload), 'title': description, 'description': description + ' #实弹射击'}

        disallowed = {'ok': False, 'issues': ['原描述没写实弹射击或民众举起手机。']}
        approved = {'ok': True, 'issues': [], 'person_names': []}
        with patch.object(m, '_answer', side_effect=[
            disallowed, translation(corrected['title'], corrected['script']), approved
        ]) as answer:
            result = self.run_clip(50, fetch=fetch, write=lambda _: initial.copy(), review=m._review)
        verifier, translation_prompt, final_verification = [call.args[0] for call in answer.call_args_list]
        self.assertIn(description, verifier)
        self.assertIn('民众举起手机拍摄', verifier)
        self.assertNotIn('#实弹射击', verifier)
        self.assertIn(description, translation_prompt)
        self.assertNotIn('民众举起手机拍摄', translation_prompt)
        self.assertNotIn('日本10式坦克实弹射击', translation_prompt)
        self.assertIn(corrected['script'], final_verification)
        self.assertEqual(result['script'], corrected['script'])
        self.assertEqual(result['title'], corrected['title'])
        self.assertEqual(result['_caption_evidence'][-1]['quotes'], [description])

    def test_military_caption_uses_available_time_past_two_minutes(self):
        from app.services import news_military

        self.payload['owner'] = news_military.OWNER
        result = self.run_clip(164.9)
        self.assertAlmostEqual(self.captions[0]['seconds'], 161.9)
        self.assertEqual(result['max_script_chars'], 800)

    def test_military_writer_and_reviewer_receive_end_of_long_title(self):
        from app.services import news_military

        self.payload['owner'] = news_military.OWNER
        description = DESCRIPTION * 6 + '最后一项已核实信息。'

        def fetch(payload):
            item = self.fetch(payload)
            return {**item, 'title': description[:200], 'description': description}

        self.run_clip(45, fetch=fetch)
        self.assertEqual(self.captions[0]['title'], description)
        self.assertIn('最后一项已核实信息。', self.captions[0]['text'])
        self.assertIn('最后一项已核实信息。', self.reviews[0][0])

    def test_military_fact_correction_keeps_details_after_the_headline(self):
        lead = '一架运输机从列城机场起飞'
        detail = '机组当天运送救援物资，随后返回基地。'
        material = f'视频说明：{lead} - {detail}'
        draft = {'title': lead, 'script': lead + '。当天现场有群众围观。',
                 '_caption_max_chars': 120, '_own_footage': True}
        issue = '原文没有写群众围观。'
        corrected = {'title': {'text': lead, 'source_ids': [1]},
                     'sentences': [{'text': lead, 'source_ids': [1]},
                                   {'text': detail, 'source_ids': [2]}]}
        with patch.object(m, '_answer', side_effect=[
            {'ok': False, 'issues': [issue]}, corrected, {'ok': True, 'issues': []}
        ]) as answer:
            result = m._review(draft, material, [])
        rewrite_prompt = answer.call_args_list[1].args[0]
        self.assertIn(detail, rewrite_prompt)
        self.assertIn(issue, rewrite_prompt)
        self.assertIn('保留仍有原文依据的细节', rewrite_prompt)
        self.assertNotIn(draft['script'], rewrite_prompt)
        self.assertEqual(result['script'], lead + '。' + detail)
        self.assertEqual(result['_evidence'][-1]['quotes'], [detail])

    def test_military_caption_never_keeps_internal_video_attribution(self):
        from app.services import news_military

        self.payload['owner'] = news_military.OWNER

        corrected = {'title': '日本樱岛火山喷发', 'script': '日本樱岛火山喷发，火山口上方升起烟柱。'}
        for draft in (
            '据原视频配文，日本樱岛火山喷发，火山口上方升起烟柱。',
            '這段影片是展示的日本樱岛火山喷发，火山口上方升起烟柱。',
            '视频里可以看到日本樱岛火山口上方升起烟柱。',
            '画面先以远景视角呈现，火山口上方升起烟柱。',
            '有報道稱，日本樱岛火山喷发，火山口上方升起烟柱。',
        ):
            bad = {**corrected, 'script': draft}
            with patch.object(m, '_answer', side_effect=[
                translation(corrected['title'], corrected['script']), {'ok': True, 'issues': []}
            ]) as answer:
                self.assertEqual(self.run_clip(write=lambda _: bad.copy(), review=m._review)['script'], corrected['script'])
                self.assertIn('不能改稿', answer.call_args.args[0])
            with patch.object(m, '_answer', return_value={**bad, 'ok': True}), self.assertRaises(m.tools.ToolError):
                self.run_clip(write=lambda _: bad.copy(), review=m._review)

    def test_military_caption_requires_an_approved_final_edit(self):
        from app.services import news_military

        self.payload['owner'] = news_military.OWNER
        issue = '原视频配文没有说明战机可以在哪些舰船上起降。'

        for response in ({'ok': False, 'issues': [issue]}, {'title': '日本樱岛火山喷发', 'script': SCRIPT}):
            replacement = translation('日本樱岛火山喷发', SCRIPT + '这是该国新一代主力战车。')
            with patch.object(m, '_answer', side_effect=[response, replacement, response]) as answer, self.assertRaises(m.CaptionFactMismatch):
                self.run_clip(review=m._review)
            self.assertEqual(answer.call_count, 3)

    def test_military_caption_keeps_first_attached_to_the_original_action(self):
        from app.services import news_military

        self.payload['owner'] = news_military.OWNER
        source = '他是首位到天宫空间站执行短期任务的外籍航天员。他搭乘神舟二十四号升空。'
        wrong = {'title': '天宫迎来外籍航天员', 'script': '他是首位搭乘神舟二十四号升空的外籍航天员。'}
        repaired = translation(wrong['title'], source, (2, 3))
        rejection = {'ok': False, 'issues': ['把首位接到了搭乘神舟二十四号上。']}

        def fetch(payload):
            return {**self.fetch(payload), 'title': wrong['title'], 'description': source}

        with patch.object(m, '_answer', side_effect=[rejection, repaired, {'ok': True, 'issues': []}]) as answer:
            result = self.run_clip(45, fetch=fetch, write=lambda _: wrong.copy(), review=m._review)
        self.assertEqual(result['script'], source)
        repair_prompt = answer.call_args_list[1].args[0]
        self.assertIn('相邻事件用短句写开', repair_prompt)
        self.assertNotIn(wrong['script'], repair_prompt)

    def test_military_translation_rejects_a_quote_not_in_the_source(self):
        invented = translation('日本10式坦克开火', '坦克进行实弹射击。', (99,))
        with patch.object(m, '_answer', return_value=invented), self.assertRaisesRegex(m.CaptionFactMismatch, '待核对'):
            m._translate_military_caption('视频说明：รถถังหลัก Mitsubishi Type 10', 50)

    def test_military_recovery_does_not_make_capsule_the_crew(self):
        original = '天宫空间站任务结束后，神舟二十三号返回舱安全着陆。'
        initial = {'title': '神舟二十三号返回', 'script': '返回舱此前完成了天宫空间站任务。',
                   '_caption_max_chars': 80, '_own_footage': True}
        fixed = {'title': '神舟二十三号返回舱着陆', 'script': '神舟二十三号返回舱安全着陆。'}
        with patch.object(m, '_answer', side_effect=[
            translation(fixed['title'], fixed['script']), {'ok': True, 'issues': []}
        ]) as answer:
            self.assertEqual(m._review(initial, original, [])['script'], fixed['script'])
        self.assertEqual(answer.call_count, 2)
        self.assertNotIn(initial['script'], answer.call_args_list[0].args[0])

    def test_military_caption_does_not_guess_chinese_names_from_thai(self):
        original = 'หลี่ เจียอิ๋ง นักบินอวกาศคนแรกจากฮ่องกง'
        initial = {'title': '香港首位航天员', 'script': '李嘉颖是香港首位航天员。',
                   '_caption_max_chars': 80, '_own_footage': True}
        fixed = '来自香港的首位航天员。'
        with patch.object(m, '_answer', side_effect=[
            {'ok': True, 'issues': [], 'person_names': ['李嘉颖']},
            translation(initial['title'], fixed),
            {'ok': True, 'issues': [], 'person_names': []},
        ]):
            self.assertEqual(m._review(initial, original, [])['script'], fixed)

    def test_ordinary_oneclick_retains_minimum_rule(self):
        self.payload['caption_only']=False
        with self.assertRaises(m.tools.ToolError): self.run_clip()
        self.assertFalse(self.captions)

    def test_empty_metadata_does_not_call_model(self):
        def fetch(p):
            self.fetch(p);return {'file_type':'mp4','title':'#video #viral','description':''}
        with self.assertRaisesRegex(m.tools.ToolError,'信息不足'): self.run_clip(fetch=fetch)
        self.assertFalse(self.captions)

    def test_review_timeout_does_not_release_unreviewed_draft_or_refetch(self):
        def failed(*a):raise TimeoutError()
        with self.assertRaisesRegex(m.tools.ToolError,'核对暂未完成'):self.run_clip(review=failed)
        self.run_clip()
        self.assertEqual(len(self.fetched),1)

    def test_sub_three_second_clip_not_sent_to_writer(self):
        with self.assertRaises(m.tools.ToolError):self.run_clip(2)
        self.assertFalse(self.captions)

    def test_empty_review_result_is_rejected(self):
        with self.assertRaises(m.tools.ToolError):self.run_clip(review=lambda *a:{'script':''})

    def test_review_must_keep_short_video_budget_instead_of_expanding_script(self):
        def expands(draft, material, sources):
            self.assertEqual(draft['_caption_max_chars'],29)
            return {**draft,'script':DESCRIPTION * 2}
        with self.assertRaisesRegex(m.tools.ToolError,'超过原视频可用时长'):self.run_clip(review=expands)

    def test_caption_fact_review_never_rewrites_the_approved_short_draft(self):
        draft=self.write({'text':DESCRIPTION});draft['_caption_max_chars']=29
        with patch.object(m,'_answer',return_value={'ok':True,'issues':[],'script':DESCRIPTION * 2}):
            reviewed=m._review(draft,DESCRIPTION,[])
        self.assertEqual(reviewed['script'],SCRIPT)

    def test_caption_fact_review_cannot_silently_pass_uncertain_facts(self):
        draft=self.write({'text':DESCRIPTION});draft['_caption_max_chars']=29
        for answer in [{'ok':False,'issues':['无法核实']},{'ok':'true','issues':[]},{'ok':True}]:
            with patch.object(m,'_answer',return_value=answer),self.assertRaises(m.tools.ToolError):
                m._review(draft,DESCRIPTION,[])

    def test_generation_keeps_portrait_layout_and_full_original_timeline(self):
        materials=[{'provider':'local','url':'fixture.mp4','source_info':{'oneclick':True}}]
        with patch.object(m.api,'_uploaded_materials',return_value=materials), \
             patch.object(m.api,'_settings',return_value={'voice_name':'en-US-GuyNeural','voice_rate':1.05}):
            params=m.api._manual_params({'mode':'verbatim','title':'日本樱岛火山喷发','text':SCRIPT,
                                         'layout':'fullscreen','frame_fit':'cover','source_trim_start':0,
                                         'source_volume':10,'voice_rate':1.05},'test','')
        self.assertEqual(params.news_layout,'fullscreen')
        self.assertEqual(params.news_source_trim_start,0)
        self.assertIsNone(params.news_duration_seconds)
        self.assertEqual(params.voice_rate,1.05)

    def test_portrait_brand_unavailable_is_not_silently_changed_to_newsroom(self):
        from app.services import news_layouts
        materials=[{'provider':'local','url':'fixture.mp4','source_info':{'oneclick':True}}]
        with patch.object(m.api,'_uploaded_materials',return_value=materials), \
             patch.object(m.api,'_settings',return_value={'voice_name':'en-US-GuyNeural','voice_rate':1.05}), \
             patch.object(news_layouts,'brand_path',return_value=None),self.assertRaises(ValueError):
            m.api._manual_params({'mode':'verbatim','title':'标题','text':SCRIPT,'layout':'fullscreen'},'test','')


if __name__=='__main__':unittest.main()
