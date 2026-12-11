import pytest
from app.services import news_spoken_terms as terms,voice,doubao_tts

@pytest.mark.parametrize('term',['APEC','apec','A.P.E.C.','A P E C','亚太经合组织','亚太经济合作组织',
                                 '亚太经合组织（APEC）','APEC（亚太经合组织）'])
def test_apec_spoken_in_chinese_and_displayed_as_acronym(monkeypatch,term):
    monkeypatch.setenv('KPOS_WORKSPACE','th')
    text=f'阿努廷出席{term}领导人会议，提出合作方针。'
    assert voice.speech_name_text(text)=='阿努廷出席亚太经合组织领导人会议，提出合作方针。'
    assert voice.subtitle_display_text(text)=='阿努廷出席APEC领导人会议，提出合作方针。'
    assert terms.speech(terms.speech(text))==terms.speech(text)
    assert terms.subtitles(terms.subtitles(text))==terms.subtitles(text)


def test_existing_name_mapping_and_vietnam_english_unchanged(monkeypatch):
    monkeypatch.setenv('KPOS_WORKSPACE','th')
    assert voice.speech_name_text('中国籍李（Li）姓女子出席APEC会议。')=='中国籍李姓女子出席亚太经合组织会议。'
    assert voice.subtitle_display_text('中国籍李（Li）姓女子出席APEC会议。')=='中国籍Li姓女子出席APEC会议。'
    assert terms.speech('APEC leaders meet in Shenzhen.')=='APEC leaders meet in Shenzhen.'
    assert terms.speech('请查APEC2026和SUPERAPEC编号。')=='请查APEC2026和SUPERAPEC编号。'
    monkeypatch.setenv('KPOS_WORKSPACE','vn')
    assert terms.speech('出席APEC会议。')=='出席APEC会议。'
    assert terms.subtitles('出席亚太经合组织会议。')=='出席亚太经合组织会议。'


def test_actual_doubao_request_and_returned_subtitles_are_separate(tmp_path,monkeypatch):
    monkeypatch.setenv('KPOS_WORKSPACE','th')
    captured=[]
    def synthesize(text,*args):captured.append(text);return b'test-audio'
    monkeypatch.setattr(doubao_tts,'synthesize',synthesize)
    monkeypatch.setattr(doubao_tts,'is_vietnamese_clone',lambda _:False)
    monkeypatch.setattr(voice,'_validate_remote_tts_audio',lambda _:None)
    monkeypatch.setattr(voice,'get_audio_duration',lambda _:30)
    monkeypatch.setattr(voice,'_align_subtitles_to_pauses',lambda maker,*_:maker)
    maker=doubao_tts.tts('阿努廷出席APEC会议，牵头制定APEC反诈骗指南。','S_test',1.05,str(tmp_path/'audio.mp3'))
    assert captured==['阿努廷出席亚太经合组织会议，牵头制定亚太经合组织反诈骗指南。']
    assert 'APEC' in ''.join(maker.subs)
    assert '亚太经合组织' not in ''.join(maker.subs)
