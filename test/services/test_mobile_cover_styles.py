import base64,io
from pathlib import Path
from PIL import Image,ImageChops,ImageDraw
import pytest
from app.services import mobile_cover_styles as styles,mobile_works as works,news_layouts,news_script_styles


def picture(color):
    image=Image.new('RGB',(720,960),color)
    draw=ImageDraw.Draw(image);draw.ellipse((200,80,500,400),fill='#D2A080');draw.rectangle((130,400,560,960),fill='#39435A')
    return image


@pytest.mark.parametrize("tag", ["自动采集", "自動採集"])
def test_collection_label_is_hidden_and_its_old_cover_cache_is_skipped(tmp_path, tag):
    canvas = picture("red")
    before = canvas.copy()
    styles.news._draw_title_tag(canvas, tag, 100, 820)
    assert ImageChops.difference(canvas, before).getbbox() is None
    styles.news._draw_title_tag(canvas, "深度解析", 100, 820)
    assert ImageChops.difference(canvas, before).getbbox() is not None

    movie = tmp_path / "final-1.mp4"
    movie.write_bytes(b"video fixture")
    stat = movie.stat()
    record = {"title": "测试标题", "tag": tag, "pushed": True}
    works._write(tmp_path / styles.CACHE, {
        "revision": [styles.VERSION, record["title"], tag, False, stat.st_size, stat.st_mtime_ns, None, None],
        "covers": [{"id": "old"}],
    })
    assert styles.choices(tmp_path, record, {}, cached_only=True) is None
    assert record["tag"] == tag


def test_three_compositions_use_source_frames_and_ignore_archive_reference(tmp_path,monkeypatch):
    calls=[]
    def render(title,path,*args):
        calls.append((title,Image.open(path).copy()))
        return Image.open(path).copy().resize((1080,1920))
    monkeypatch.setattr(works,'_work_cover',render)
    monkeypatch.setattr(works,'_cover_date',lambda *args:'11月20日')
    monkeypatch.setattr(works,'_add_work_cover_mark',lambda canvas,record:canvas)
    refs=[(picture('#c5d0dd'),{'name':'他信','url':'https://thais.com/news-1','usage':'资料图'})]
    result=styles.render(tmp_path,'歌手打趣邀他信上台合唱',{}, {},[picture('red'),picture('green'),picture('blue')],refs,{'person':1,'scene':2,'safe_frames':[1,2,3],'reference':1})
    assert len(result['covers'])==3 and len({v['id'] for v in result['covers']})==3
    assert [v['name'] for v in result['covers']]==['人物特写','事件近景','现场全景']
    assert len({title for title,image in calls})==1
    assert result['credit'] is None and result['source_only'] is True


def test_unverified_reference_is_not_used(tmp_path,monkeypatch):
    monkeypatch.setattr(works,'_work_cover',lambda title,path,*args:Image.open(path).copy())
    monkeypatch.setattr(works,'_cover_date',lambda *args:'')
    monkeypatch.setattr(works,'_add_work_cover_mark',lambda canvas,record:canvas)
    result=styles.render(tmp_path,'婚礼献唱',{}, {},[picture('red'),picture('blue')],[(picture('green'),{'name':'他信'})],{'person':1,'scene':2,'safe_frames':[1,2]})
    assert result and result['credit'] is None
    assert result['covers'][2]['name']=='现场全景'


def test_arrest_frames_need_explicit_clearance(tmp_path,monkeypatch):
    seen=[]
    def forbidden(*args):seen.append(args);raise AssertionError('unapproved frame used')
    monkeypatch.setattr(works,'_work_cover',forbidden)
    assert styles.render(tmp_path,'中国籍Li姓女子涉嫌诈骗被捕',{}, {},[picture('red')],[],{'person':1}) is None
    assert not seen


def test_single_cleared_frame_is_a_valid_candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(works, '_work_cover', lambda *_: Image.new('RGB', (108, 192), 'green'))
    monkeypatch.setattr(works, '_cover_date', lambda *_: '')
    result = styles.render(tmp_path, '警方通报', {}, {}, [picture('green')], [], {'safe_frames': [1]})
    assert len(result['covers']) == 1


def test_shared_suspect_name_rule_in_cover_and_review_prompt():
    assert news_script_styles.CHINESE_SUSPECT_NAMES_RULE in styles.RULES
    assert news_script_styles.CHINESE_SUSPECT_NAMES_RULE in works._PROMPT
    assert '不写刘某或李某' in works._PROMPT
    assert '不能凭姓氏推断国籍' in works._PROMPT
    assert 'li的大小写照留' in styles.RULES


def test_verified_reference_is_ignored_even_when_current_vision_call_times_out(tmp_path,monkeypatch):
    monkeypatch.setattr(works,'_work_cover',lambda title,path,*args:Image.open(path).copy())
    monkeypatch.setattr(works,'_cover_date',lambda *args:'')
    refs=[(picture('green'),{'name':'他信','verified':True,'usage':'资料图'})]
    result=styles.render(tmp_path,'歌手打趣邀他信',{}, {},[picture('red'),picture('blue')],refs,{})
    assert result and result['credit'] is None and result['covers'][2]['name']=='现场全景'


def test_original_surname_capitalization_rules_are_not_replaced_by_an_alias():
    assert '字幕必须保留来源拼写' in styles.RULES
    assert '国籍或性别未明确时不补写' in styles.RULES
    assert '完整姓名' in styles.RULES


def test_reviewed_arrest_frames_keep_only_explicitly_cleared_choices(tmp_path,monkeypatch):
    works._write(tmp_path/works.WORK,{'cover_photo_plan':{'state':'look','person':{'frame':1,'crop':[0,0,1000,1000]},'scene':{'frame':2,'crop':[0,0,1000,1000]},'safe_frames':[2],'times':[1.,2.]}})
    captured=[]
    def capture(movie,folder,pick,**kwargs):
        captured.append(pick[0]);picture('blue').save(folder/works.FRAME)
    monkeypatch.setattr(works,'_capture_cover_frame',capture)
    images=styles._reviewed_frames(tmp_path,__import__('time').monotonic()+3)
    assert len(images)==1 and captured==[2.]


def test_cover_selection_never_searches_or_loads_archive_photos(monkeypatch):
    monkeypatch.setattr(styles.news,'_fetch',lambda *args,**kwargs:pytest.fail('No external cover image lookup'))
    assert styles._reference_candidates('歌手打趣邀他信',999999999)==[]
    assert '人物只能取自原片' in styles.RULES


def test_missing_source_frames_never_falls_back_to_an_archive_poster(tmp_path,monkeypatch):
    (tmp_path/'cover.jpg').write_bytes(b'old archive poster')
    monkeypatch.setattr(works,'_existing_cover',lambda *args:tmp_path/'cover.jpg')
    assert styles.render(tmp_path,'歌手邀他信',{}, {},[],[],{}) is None


def test_every_option_uses_the_existing_brand_renderer_with_different_source_subjects(tmp_path,monkeypatch):
    seen=[]
    def brand(title,path,*args):
        photo=Image.open(path).copy();seen.append((title,photo.getpixel((500,100))))
        return photo.resize((1080,1920))
    monkeypatch.setattr(works,'_work_cover',brand)
    monkeypatch.setattr(works,'_cover_date',lambda *args:'11月20日')
    title='泰国歌手婚礼献唱送祝福 打趣要邀他信上台合唱'
    frames=[Image.new('RGB',(720,960),color) for color in ('red','blue','green')]
    result=styles.render(tmp_path,title,{}, {},frames,[],{'person':1,'scene':2,'context':3,'subject':'他信','focus_clause':'打趣要邀他信上台合唱','safe_frames':[1,2,3]})
    assert len(result['covers'])==3 and len(seen)==3
    assert seen[0][0]=='打趣要邀他信上台合唱 泰国歌手婚礼献唱送祝福'
    assert [row[0] for row in seen[1:]]==[title,title]
    assert seen[0][1][0]>240 and seen[1][1][2]>240 and seen[2][1][1]>120
    assert '不新增浅色杂志等外来版式' in styles.RULES


def test_core_clause_moves_first_without_losing_invitation_qualifier():
    title='泰国歌手婚礼献唱送祝福 打趣要邀他信上台合唱'
    assert styles._focus_title(title,{'focus_clause':'打趣要邀他信上台合唱'})=='打趣要邀他信上台合唱 泰国歌手婚礼献唱送祝福'
    assert styles._focus_title(title,{'focus_clause':'他信上台合唱'})==title
    assert styles._focus_title(title,{'focus_clause':title,'subject':'他信'})=='打趣要邀他信上台合唱 泰国歌手婚礼献唱送祝福'


def test_sampling_includes_opening_and_end_instead_of_only_stage_middle():
    assert len([v for v in styles.FRACTIONS if v<.1])>=3
    assert max(styles.FRACTIONS)>.98


def test_branded_source_crop_keeps_heads_above_the_old_crop_line(monkeypatch):
    from app.services import news_focus

    original = Image.new('RGB', (720, 1280), '#233344')
    ImageDraw.Draw(original).rectangle((307, 214, 489, 345), fill='#faad8a')
    monkeypatch.setattr(news_focus, 'detect_faces', lambda _image: [
        (388, 214, 489, 345, .99), (307, 221, 385, 340, .95),
        (24, 70, 42, 92, .99), (199, 778, 243, 959, .98),
    ])

    cropped = news_layouts._cover_frame(original, lambda _image: True)

    assert cropped.tobytes() == original.crop((0, 155, 720, 922)).tobytes()
    assert news_layouts._cover_frame(original, lambda _image: False) is original


def test_style_rejects_torso_only_crop_when_a_clear_face_exists(monkeypatch):
    from app.services import news_focus

    original = picture('blue')
    monkeypatch.setattr(news_focus, 'detect_faces', lambda _image: [(300, 100, 430, 270, .99)])

    assert styles._crop(original, [100, 450, 900, 980]) is original
    assert styles._crop(original, [100, 50, 900, 800]).size == (576, 720)
    assert styles._crop(original, [400, 0, 600, 300]).size == (468, 624)


def test_non_arrest_cover_still_reads_whole_source_for_title_focus(tmp_path,monkeypatch):
    source=tmp_path/'original.mp4';source.write_bytes(b'source')
    monkeypatch.setattr(styles,'_source',lambda *args:(source,True))
    monkeypatch.setattr(styles,'_reviewed_frames',lambda *args:pytest.fail('old generic picks must not bypass title-aware selection'))
    frames=[picture('red'),picture('blue')]
    monkeypatch.setattr(styles,'_frames',lambda *args:frames)
    requested=[]
    def plan(title,pictures,*args):
        requested.append((title,pictures))
        return {'person':1,'scene':2,'subject':'他信'}
    monkeypatch.setattr(styles,'_plan',plan)
    monkeypatch.setattr(styles,'render',lambda *args:{'covers':[{'id':str(i)} for i in range(3)],'source_only':True})
    title='歌手打趣邀他信上台合唱'
    assert len(styles.choices(tmp_path,{'title':title},{}))==3
    assert requested==[(title,frames)]


def test_numeric_strings_from_vision_do_not_silently_choose_the_first_frame():
    plan=styles._normalize_plan({'person':'11','scene':'6','alternate':'3','safe_frames':['2','11',True,'x']})
    assert plan=={'person':11,'scene':6,'alternate':3,'safe_frames':[2,11]}


def test_failed_focus_check_is_not_cached_as_a_guessed_person(tmp_path,monkeypatch):
    source=tmp_path/'original.mp4';source.write_bytes(b'source')
    monkeypatch.setattr(styles,'_source',lambda *args:(source,True))
    monkeypatch.setattr(styles,'_frames',lambda *args:[picture('blue')])
    monkeypatch.setattr(styles,'_plan',lambda *args:{})
    monkeypatch.setattr(styles,'render',lambda *args:pytest.fail('do not guess the first person when selection failed'))
    assert styles.choices(tmp_path,{'title':'歌手邀他信'}, {}) is None
    assert not (tmp_path/styles.CACHE).exists()


def test_opening_faces_are_enlarged_with_original_frame_coordinates(monkeypatch):
    from app.services import news_focus
    monkeypatch.setattr(news_focus,'detect_faces',lambda image:[(350,300,450,420,.99)])
    values=styles._face_details([picture('blue')])
    assert len(values)==1 and values[0][1].size==(512,512)
    assert '原片1人物放大' in values[0][0] and '千分比裁框' in values[0][0]


@pytest.mark.parametrize('changed_source',[False,True])
def test_reviewed_core_focus_survives_layout_changes_only_for_the_same_source(tmp_path,monkeypatch,changed_source):
    source=tmp_path/'original.mp4';source.write_bytes(b'source');stat=source.stat()
    title='歌手打趣邀他信上台合唱'
    selected={'person':2,'scene':1,'subject':'他信'}
    works._write(tmp_path/styles.FOCUS,{'title':title,'source':[stat.st_size+int(changed_source),stat.st_mtime_ns],
                                      'fractions':list(styles.FRACTIONS),'editorially_reviewed':True,'plan':selected})
    monkeypatch.setattr(styles,'_source',lambda *args:(source,True))
    monkeypatch.setattr(styles,'_frames',lambda *args:[picture('red'),picture('blue')])
    called=[]
    monkeypatch.setattr(styles,'_plan',lambda *args:called.append(True) or {'person':1})
    seen=[]
    def render(*args):
        seen.append(args[-1]);return {'covers':[{'id':str(i)} for i in range(3)]}
    monkeypatch.setattr(styles,'render',render)
    assert len(styles.choices(tmp_path,{'title':title},{}))==3
    assert bool(called)==changed_source
    assert seen[0]['person']==(1 if changed_source else 2)


def test_pushing_a_job_keeps_the_same_cached_cover_choices(tmp_path, monkeypatch):
    from app.services import mobile_cover_selection

    monkeypatch.setenv('KPOS_WORKSPACE', 'th')
    movie = tmp_path / 'final-1.mp4'
    movie.write_bytes(b'source video')
    picture('red').save(tmp_path / 'cover.jpg')
    title = '已生成的口播标题'
    works._write(tmp_path / 'news-job-request.json', {'video_subject': 'https://thais.com/news-123/'})
    works._write(tmp_path / 'script.json', {'params': {'video_subject': title}})
    ready = [{'id': str(i), 'image': 'cached'} for i in range(3)]
    stat = movie.stat()
    works._write(tmp_path / styles.CACHE, {
        'revision': [styles.VERSION, title, '', False, stat.st_size, stat.st_mtime_ns, None, None],
        'covers': ready,
    })
    monkeypatch.setattr(mobile_cover_selection, 'prewarm', lambda *_: pytest.fail('cover was regenerated'))

    before = mobile_cover_selection.view(tmp_path, can_select=True)
    works._write(tmp_path / works.WORK, {
        'pushed': True, 'title': title, 'tag': '', 'landscape': False,
        'cover_photo_plan': {'state': 'pass', 'safe_frames': [1, 2, 3]},
    })
    after = mobile_cover_selection.view(tmp_path, can_select=True)
    assert before['covers'] == after['covers'] == ready
    assert before['selected_id'] == after['selected_id']


@pytest.mark.parametrize("cleared", [[2, 3], [2, 3, 4]])
def test_unsafe_primary_uses_only_cleared_source_frames(tmp_path, monkeypatch, cleared):
    frames = [Image.new('RGB', (60, 90), color) for color in ['red', 'blue', 'green', 'yellow']]
    captured, titles = [], []
    def canvas(title, path, *args):
        image = Image.open(path).convert('RGB')
        captured.append(image.getpixel((20, 20)))
        titles.append(title)
        return image.copy()
    monkeypatch.setattr(works, '_work_cover', canvas)
    monkeypatch.setattr(works, '_cover_date', lambda *args: '')
    monkeypatch.setattr(news_layouts, 'brand_path', lambda: None)
    title = '警方抓获嫌疑人 调查仍在继续'
    result = styles.render(tmp_path, title, {}, {}, frames, [], {
        'person': 1, 'person_box': [0, 0, 10, 10], 'scene': 2, 'context': 3,
        'safe_frames': cleared, 'focus_clause': '调查仍在继续',
    })
    assert result and len(result['covers']) == 3
    assert len({value['id'] for value in result['covers']}) == 3
    assert result['covers'][0]['name'] == '现场画面'
    assert titles == [title] * 3
    assert all(not (red > 180 and green < 80 and blue < 80) for red, green, blue in captured)


@pytest.mark.parametrize("title", ["警方抓获嫌疑人", "市场举办庆祝活动"])
def test_no_cleared_frame_blocks_the_cover(tmp_path, monkeypatch, title):
    def forbidden(*args, **kwargs):
        raise AssertionError('unapproved frame was rendered')
    monkeypatch.setattr(works, '_work_cover', forbidden)
    frames = [Image.new('RGB', (60, 90), 'red')]
    assert styles.render(tmp_path, title, {}, {}, frames, [], {
        'person': 1, 'safe_frames': [],
    }) is None
