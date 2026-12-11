"""作品封面选图：限时搜同一事件的新闻图，搜不到或没回来就用原片的帧。外部搜索和下载全部是假的。"""
import io
import json
import random
import sqlite3
import time
from datetime import date
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw, ImageFilter

from app.services import mobile_works as works
from app.services import mobile_works_cover as cover
from app.services import news_brain

UPLOADED = date(2026, 11, 15)
PLAN = {"terms": ["呵叻", "火车脱轨"], "thai": ["รถไฟตกราง โคราช"], "event_date": "11月14日"}
FULL = [0, 0, 1000, 1000]
PASS = {"review": {"state": "pass"}}


def photo(size=(1600, 1000), seed=1, *, blur=0, jpeg=92):
    """一张有细节的「照片」：很多随机色块和线条。"""
    rng = random.Random(seed)
    image = Image.new("RGB", size, (rng.randrange(40, 200),) * 3)
    draw = ImageDraw.Draw(image)
    for _ in range(260):
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        w, h = rng.randrange(8, size[0] // 6), rng.randrange(8, size[1] // 6)
        draw.rectangle((x, y, x + w, y + h), fill=tuple(rng.randrange(256) for _ in range(3)))
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=jpeg)
    return out.getvalue()


def no_faces(_image):
    return []


# ---------- 图够不够格（按封面上实际展示的大小） ----------

def test_clear_small_photo_is_usable_and_low_quality_small_photo_is_not():
    clear = photo((720, 480), seed=2)                         # 放大 1.5 倍
    image, score = cover.quality(clear, faces=no_faces)
    assert image is not None and image.size == (720, 480) and score > 0
    assert cover.quality(photo((720, 480), seed=2, blur=3), faces=no_faces) == (None, "放大后会糊")
    blocky = cover.quality(photo((720, 480), seed=2, blur=1, jpeg=4), faces=no_faces)
    assert blocky[0] is None and blocky[1] in {"压缩痕迹明显", "放大后会糊"}


def test_too_small_too_stretched_flat_and_banner_images_are_rejected():
    assert cover.quality(photo((300, 300)), faces=no_faces) == (None, "太小")
    assert cover.quality(photo((500, 400)), faces=no_faces) == (None, "放大太多")       # 要放大 2.16 倍
    assert cover.quality(photo((2400, 600)), faces=no_faces) == (None, "比例不合适")
    flat = io.BytesIO()
    Image.new("RGB", (1600, 1000), "#336").save(flat, format="JPEG")
    assert cover.quality(flat.getvalue(), faces=no_faces)[1] == "近乎纯色，像图形或占位图"
    assert cover.quality(b"not an image", faces=no_faces) == (None, "不是图片")


def test_blur_tolerance_depends_on_how_much_the_cover_enlarges_the_picture():
    """同样轻微发软的画面：不用放大的大图可以用，要放大 1.7 倍的小图不行。"""
    with Image.open(io.BytesIO(photo((640, 420), seed=3))) as tile:
        small = tile.convert("RGB")
    big = Image.new("RGB", (1920, 1260))
    for x in range(3):
        for y in range(3):
            big.paste(small, (x * 640, y * 420))

    def soft(image):
        out = io.BytesIO()
        image.filter(ImageFilter.GaussianBlur(1.2)).save(out, format="JPEG", quality=92)
        return out.getvalue()

    assert cover.quality(soft(big), faces=no_faces)[0] is not None
    assert cover.quality(soft(small), faces=no_faces) == (None, "放大后会糊")


def test_a_face_filling_the_frame_is_rejected_but_a_person_in_context_is_fine():
    data = photo((1200, 900), seed=4)
    assert cover.quality(data, faces=lambda image: [(300, 100, 800, 700, 0.9)]) == (None, "脸铺满画面")
    assert cover.quality(data, faces=lambda image: [(500, 200, 650, 400, 0.9)])[0] is not None


def test_upscale_is_measured_against_what_the_cover_actually_shows():
    assert cover.upscale(1080, 1300) == 1
    assert cover.upscale(1600, 900) == pytest.approx(0.675)        # 宽图整张铺满宽度
    assert cover.upscale(540, 960) == pytest.approx(2.0)           # 竖图铺满展示区


# ---------- 新闻大脑里对同一件事 ----------

def brain(rows):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(news_brain.SCHEMA)
    db.execute("INSERT INTO events(id,title,summary,category,website_state,search_text,source_count,last_seen) "
               "VALUES(7,'呵叻火车脱轨 三人受伤','','','',?,3,'2026-11-14')", (news_brain.search_text("呵叻火车脱轨 三人受伤"),))
    db.execute("INSERT INTO events(id,title,summary,category,website_state,search_text,source_count,last_seen) "
               "VALUES(8,'呵叻夜市开幕','','','',?,1,'2026-11-14')", (news_brain.search_text("呵叻夜市开幕"),))
    for index, (event, title, image, published, state) in enumerate(rows, 1):
        db.execute("INSERT INTO sources(id,event_id,state,title,title_zh,outlet,media_key,lang,url,url_key,image_url,"
                   "published_at,first_seen,body_available,search_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                   (index, event, state, title, "", "Thairath", "thairath", "th", f"https://www.thairath.co.th/news/{index}",
                    f"thairath.co.th/news/{index}", image, published, published, news_brain.search_text(title)))
    return lambda fn, *args: (fn(db, *args), {})


def find(rows, images, tmp_path, *, plan=PLAN, search=None, seconds=2.0):
    calls = []

    def fetch(url, limit=0):
        calls.append(url)
        return images[url]

    target = tmp_path / "found.jpg"
    credit = cover.find_event_photo(plan, UPLOADED, target, seconds=seconds, read=brain(rows), fetch=fetch, search=search)
    return credit, target, calls


def test_same_event_photo_is_found_with_its_source_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(cover, "quality", lambda data, **_: cover.__dict__["_real_quality"](data, faces=no_faces))
    rows = [(7, "รถไฟตกราง โคราช เจ็บ 3", "https://img.example/a.jpg", "2026-11-14T03:00:00Z", "ready"),
            (7, "รถไฟตกราง โคราช ล่าสุด", "https://img.example/b.jpg", "2026-11-14T05:00:00Z", "ready")]
    images = {"https://img.example/a.jpg": photo((900, 600), 5), "https://img.example/b.jpg": photo((1800, 1200), 6)}
    credit, target, calls = find(rows, images, tmp_path)
    assert credit["image"] == "https://img.example/b.jpg"                 # 两张都合格，用大的
    assert credit["outlet"] == "Thairath" and credit["event_id"] == 7 and credit["via"] == "brain"
    assert credit["url"].startswith("https://www.thairath.co.th/") and credit["published"] == "2026-11-14"
    assert Image.open(target).size == (1800, 1200)


def test_one_matching_term_is_not_enough_to_call_it_the_same_event(tmp_path):
    rows = [(8, "ตลาดกลางคืน โคราช", "https://img.example/a.jpg", "2026-11-14T03:00:00Z", "ready")]
    credit, target, calls = find(rows, {"https://img.example/a.jpg": photo()}, tmp_path,
                                 plan={"terms": ["呵叻", "火车脱轨"], "thai": [], "event_date": "11月14日"})
    assert credit is None and calls == [] and not target.exists()        # 只对上「呵叻」：同地不同事


def test_related_links_do_not_make_a_state_visit_photo_match_an_arrest():
    read = brain([(7, "หลี่ เฉียง เยือนไทย", "https://img.example/visit.jpg",
                   "2026-11-14T03:00:00Z", "ready")])

    def candidates(db):
        db.execute("UPDATE events SET title=?, search_text=? WHERE id=7",
                   ("中国总理李强正式访问泰国", "中国总理李强正式访问泰国 清莱 网络犯罪"))
        # The two words occur in the main event's indexed material, not its title.
        assert news_brain.events(db, q="清莱")[0]["id"] == 7
        assert news_brain.events(db, q="网络犯罪")[0]["id"] == 7
        plan = {"terms": ["清莱", "网络犯罪"], "thai": [], "event_date": "11月14日"}
        assert cover.brain_candidates(db, plan, cover.event_day(plan["event_date"], UPLOADED), UPLOADED) == []
        # A misfiled photo is also rejected if the parent event really is the arrest.
        db.execute("UPDATE events SET title=? WHERE id=7", ("清莱网络犯罪案抓获两人",))
        return cover.brain_candidates(db, plan, cover.event_day(plan["event_date"], UPLOADED), UPLOADED)

    assert read(candidates)[0] == []


def test_web_article_must_match_in_its_own_headline():
    plan = {**PLAN, "thai": ["เชียงราย", "บัญชีม้า"]}
    rows = [{"url": "https://www.khaosod.co.th/news/9", "title": "รถไฟความเร็วสูงไทย–จีน",
             "date": "2026-11-14", "text": "ข่าวอื่น: เชียงราย จับบัญชีม้า"},
            {"url": "https://www.khaosod.co.th/news/10", "title": "เชียงราย จับผู้ต้องหาขายบัญชีม้า",
             "date": "2026-11-14", "text": ""}]
    candidates = cover.web_candidates(plan, UPLOADED, UPLOADED, lambda *a, **kw: rows, timeout=1)
    assert [row["url"] for row in candidates] == ["https://www.khaosod.co.th/news/10"]


def test_old_reports_stock_pictures_and_filtered_sources_are_skipped(tmp_path):
    rows = [(7, "รถไฟตกราง โคราช", "https://img.example/old.jpg", "2026-10-02T03:00:00Z", "ready"),       # 旧闻
            (7, "รถไฟตกราง โคราช (แฟ้มภาพ)", "https://img.example/stock.jpg", "2026-11-14T03:00:00Z", "ready"),
            (7, "รถไฟตกราง โคราช", "https://img.example/fb.jpg", "2026-11-14T03:00:00Z", "facebook_post"),
            (7, "รถไฟตกราง โคราช", "https://img.example/site-logo.png", "2026-11-14T03:00:00Z", "ready")]
    credit, _, calls = find(rows, {}, tmp_path)
    assert credit is None and calls == []


def test_media_search_runs_once_and_only_when_the_brain_has_no_usable_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(cover, "quality", lambda data, **_: cover.__dict__["_real_quality"](data, faces=no_faces))
    monkeypatch.setattr("app.services.news_deep._vision_json", lambda *args, **kwargs: {"watermarks": {"1": 0}})
    searches = []

    def search(query, limit, sites, *, timeout):
        searches.append(query)
        return [{"url": "https://www.khaosod.co.th/news/9", "title": "รถไฟตกราง โคราช เจ็บ 3 ราย", "site": "Khaosod",
                 "date": "2026-11-14", "text": ""},
                {"url": "https://www.khaosod.co.th/news/1", "title": "รถไฟตกราง โคราช ปีก่อน", "site": "Khaosod",
                 "date": "2025-03-01", "text": ""},                                               # 旧闻
                {"url": "https://blog.example/x", "title": "รถไฟตกราง โคราช", "site": "blog", "date": "2026-11-14",
                 "text": ""}]                                                                    # 不是可信媒体
    page = b'<html><head><meta property="og:image" content="https://img.example/k.jpg"></head></html>'
    images = {"https://www.khaosod.co.th/news/9": page, "https://img.example/k.jpg": photo((1500, 1000), 7)}
    credit, _, calls = find([], images, tmp_path, search=search)
    assert searches == ["รถไฟตกราง โคราช"] and credit["via"] == "web" and credit["outlet"] == "Khaosod"
    assert calls == ["https://www.khaosod.co.th/news/9", "https://img.example/k.jpg"]

    searches.clear()
    rows = [(7, "รถไฟตกราง โคราช", "https://img.example/a.jpg", "2026-11-14T03:00:00Z", "ready")]
    find(rows, {"https://img.example/a.jpg": photo((1500, 1000), 8)}, tmp_path, search=search)
    assert searches == []

    credit, _, calls = find(rows, {**images, "https://img.example/a.jpg": b"broken image"},
                            tmp_path, search=search)
    assert credit["via"] == "web"
    assert calls[0] == "https://img.example/a.jpg"
    assert searches == ["รถไฟตกราง โคราช"]


def test_external_search_prefers_a_clean_photo_over_a_larger_watermarked_photo(tmp_path, monkeypatch):
    monkeypatch.setattr(cover, "quality", lambda data, **_: cover._real_quality(data, faces=no_faces))
    monkeypatch.setattr("app.services.news_deep._vision_json",
                        lambda *args, **kwargs: {"watermarks": {"1": 1, "2": 0}})

    pages = [f"https://www.khaosod.co.th/news/{i}" for i in (1, 2)]
    images = [f"https://img.example/{i}.jpg" for i in (1, 2)]

    def search(*args, **kwargs):
        return [{"url": page, "title": "รถไฟตกราง โคราช", "date": "2026-11-14"} for page in pages]

    responses = {page: f'<meta property="og:image" content="{url}">'.encode() for page, url in zip(pages, images)}
    responses.update({images[0]: photo((1800, 1200)), images[1]: photo((1200, 800))})
    credit, _, _ = find([], responses, tmp_path, search=search, seconds=20)
    assert credit["via"] == "web" and credit["image"] == images[1]

    monkeypatch.setattr("app.services.news_deep._vision_json", lambda *args, **kwargs: None)
    credit, _, _ = find([], responses, tmp_path, search=search, seconds=20)
    assert credit is None


def test_search_stops_at_its_time_limit(tmp_path):
    rows = [(7, "รถไฟตกราง โคราช", f"https://img.example/{i}.jpg", "2026-11-14T03:00:00Z", "ready") for i in range(3)]

    def slow(url, limit=0):
        time.sleep(0.25)
        return b"broken"

    began = time.monotonic()
    credit = cover.find_event_photo(PLAN, UPLOADED, tmp_path / "x.jpg", seconds=0.4, read=brain(rows), fetch=slow)
    assert credit is None and time.monotonic() - began < 0.9             # 没看完三张就收工


def test_event_day_and_search_plan_are_validated():
    assert cover.event_day("11月14日", UPLOADED) == date(2026, 11, 14)
    assert cover.event_day("12月30日", UPLOADED) == date(2025, 12, 30)      # 落在未来的算去年
    assert cover.event_day("2月30日", UPLOADED) is None and cover.event_day("", UPLOADED) is None
    plan = cover.search_plan({"terms": ["呵叻", "呵叻", "x", 5, "火车脱轨"], "thai": "รถไฟ", "event_date": "昨天"})
    assert plan == {"terms": ["呵叻", "火车脱轨"], "thai": [], "event_date": ""}
    assert cover.search_plan(None) == {"terms": [], "thai": [], "event_date": ""}


# ---------- 原片的帧：有几张用几张 ----------

def solid(colour, size=(960, 640)):
    return Image.new("RGB", size, colour)


def test_frames_are_fused_into_one_photo_without_hard_seams():
    red, green, blue, yellow = "#C0392B", "#27AE60", "#2980B9", "#F1C40F"
    two = cover.blend([solid(red), solid(green)])
    assert two.size == (1080, 1300)                                      # 原模板照片区的大小
    assert two.getpixel((540, 200))[0] > 150 and two.getpixel((540, 900))[1] > 150
    seam = two.getpixel((540, cover.TOP))                                # 交界处是两张图各一半，不是一条缝
    assert 80 < seam[0] < 150 and 80 < seam[1] < 150
    three = cover.blend([solid(red), solid(green), solid(blue)])
    assert three.getpixel((200, 900))[1] > 150 and three.getpixel((880, 900))[2] > 150
    middle = three.getpixel((540, 900))
    assert 60 < middle[1] < 160 and 70 < middle[2] < 170                 # 左右两张在中间互相渐变
    four = cover.blend([solid(red), solid(green), solid(blue), solid(yellow)])     # 四宫格：上两张、下两张
    assert four.getpixel((200, 200))[0] > 150 and four.getpixel((880, 200))[1] > 150
    assert four.getpixel((200, 900))[2] > 150 and four.getpixel((880, 900))[0] > 200 and four.getpixel((880, 900))[1] > 150
    centre = four.getpixel((540, cover.TOP))                              # 四张在中心互相渐变
    assert all(40 < value < 220 for value in centre)
    with pytest.raises(ValueError):
        cover.grid([solid(red)])


def test_wide_single_photo_fills_much_more_of_the_cover_than_plain_letterboxing():
    from app.services import news

    wide = cover.blend([solid("#27AE60", (1080, 576))])                  # 这条作品的抽帧比例
    assert wide.size == (1080, 1300)
    assert wide.getpixel((540, 700))[1] > 150
    assert wide.getpixel((540, 1290))[1] > 150                           # 不提前混进紫色底
    canvas = Image.new("RGB", news.NEWS_COVER_SIZE, "#200830")
    import numpy as np

    rendered = news._cover_photo_on_background(
        canvas, np.zeros((1920, 1080, 3), dtype=np.float32), io.BytesIO(_png(wide)), news.NEWS_COVER_PHOTO_HEIGHT)
    assert rendered.getpixel((540, 714)) == wide.getpixel((540, 714))
    assert 8 < rendered.getpixel((540, 1100))[1] < wide.getpixel((540, 1100))[1]
    assert rendered.getpixel((540, 1300)) == (32, 8, 48)
    assert cover.is_wide(solid("#000", (1600, 1000))) and not cover.is_wide(solid("#000", (1080, 1920)))
    tall = cover.blend([solid("#27AE60", (1080, 1920))])
    assert tall.getpixel((540, 1290))[1] > 150                           # 竖图本来就能铺满


def _png(image):
    raw = io.BytesIO()
    image.save(raw, format="PNG")
    return raw.getvalue()


def test_near_identical_frames_are_not_repeated_to_fill_the_grid():
    kept = cover.distinct([solid("#C0392B"), solid("#C13A2C"), solid("#27AE60")])
    assert len(kept) == 2


class Works:
    """mobile_works 里选帧、截帧的替身：按秒数给不同颜色的画面。"""
    FRAME = works.FRAME
    _cover_choice = staticmethod(works._cover_choice)
    colours = {2: "#27AE60", 9: "#C0392B", 14: "#2980B9", 18: "#F1C40F"}

    def __init__(self):
        self.captured = []

    def _capture_cover_frame(self, movie, folder, pick):
        self.captured.append(pick[0])
        solid(self.colours.get(pick[0], "#888888")).save(folder / works.FRAME)

    def _select_cover_frame(self, folder, movie, result, times, *, landscape=False):
        main = works._cover_choice(result.get("cover"), times)
        if main is None:
            return "neutral"
        self._capture_cover_frame(movie, folder, main)
        context = works._cover_choice(result.get("cover_context"), times)
        return "scene"


TIMES = [2, 9, 14, 18]


def picks(*frames, extra=(), search=PLAN):
    result = {**PASS, "cover": {"frame": frames[0], "crop": FULL} if frames else None,
              "cover_context": {"frame": frames[1], "crop": FULL} if len(frames) > 1 else None,
              "cover_extra": [{"frame": f, "crop": FULL} for f in extra], "cover_search": search}
    return result


def run(tmp_path, result, find, **kwargs):
    folder = tmp_path / str(uuid4())
    folder.mkdir()
    double = Works()
    began = time.monotonic()
    source, detail = cover.choose(folder, folder / "final-1.mp4", result, TIMES, landscape=kwargs.pop("landscape", False),
                                  uploaded=UPLOADED, works=double, find=find, **kwargs)
    return folder, source, detail, time.monotonic() - began, double


def test_fast_hit_uses_the_event_photo_and_keeps_its_source(tmp_path):
    def find(plan, uploaded, target, **_):
        solid("#8E44AD", (1600, 1000)).save(target)
        return {"outlet": "Thairath", "url": "https://www.thairath.co.th/news/1", "via": "brain"}

    def slow_capture(self, movie, folder, pick):                        # 让帧准备稍慢于搜图，保证搜图已经回来
        time.sleep(0.05)
        Works._capture_cover_frame(self, movie, folder, pick)

    folder = tmp_path / "w"
    folder.mkdir()
    double = Works()
    double._capture_cover_frame = lambda *a: slow_capture(double, *a)
    double._select_cover_frame = lambda f, m, r, t, **k: (double._capture_cover_frame(m, f, (9, FULL)), "scene")[1]
    source, detail = cover.choose(folder, folder / "final-1.mp4", picks(2), TIMES, landscape=False, uploaded=UPLOADED,
                                  works=double, find=find)
    assert source == "scene" and detail["kind"] == "event_photo" and detail["search"] == "hit"
    assert detail["credit"]["outlet"] == "Thairath"
    assert Image.open(folder / works.FRAME).size == (1080, 1300)         # 封面底图换成了新闻图（横图已铺满照片区）
    assert Image.open(folder / works.FRAME).getpixel((540, 300))[2] > 120
    assert not list(folder.glob(".event-photo-*"))


def test_stuck_search_never_delays_or_overwrites_the_cover(tmp_path):
    finished = []

    def stuck(plan, uploaded, target, *, abandoned, **_):
        time.sleep(0.6)
        if not abandoned.is_set():
            solid("#8E44AD").save(target)
        finished.append(abandoned.is_set())
        return {"outlet": "late"} if not abandoned.is_set() else None

    folder, source, detail, seconds, _ = run(tmp_path, picks(2, 1), stuck, seconds=0.25)
    assert source == "scene" and detail["kind"] == "frames" and detail["frames"] == 1 and detail["search"] == "not_ready"
    assert seconds < 0.5                                                 # 只等到 0.25 秒的时限，没等搜图那 0.6 秒
    before = (folder / works.FRAME).read_bytes()
    time.sleep(0.8)                                                      # 搜图线程这时才回来
    assert finished == [True] and (folder / works.FRAME).read_bytes() == before
    assert not list(folder.glob(".event-photo-*"))                       # 晚到的不留文件


def test_late_file_written_by_a_careless_search_is_still_cleaned_up(tmp_path):
    def careless(plan, uploaded, target, **_):
        time.sleep(0.3)
        solid("#8E44AD").save(target)                                    # 不看 abandoned，硬写
        return {"outlet": "late"}

    folder, source, detail, _, _ = run(tmp_path, picks(2, 1), careless, seconds=0.1)
    before = (folder / works.FRAME).read_bytes()
    time.sleep(0.6)
    assert source == "scene" and (folder / works.FRAME).read_bytes() == before
    assert not list(folder.glob(".event-photo-*"))


def test_automatic_cover_uses_the_subject_only_even_with_four_candidates(tmp_path):
    folder, source, detail, _, double = run(
        tmp_path, picks(2, 1, extra=(3, 4)), lambda *a, **k: None)
    assert (source, detail["frames"], detail["kind"]) == ("scene", 1, "frames")
    assert double.captured == [9]
    with Image.open(folder / works.FRAME) as image:
        red, green, blue = image.getpixel((100, 100))
        assert red > green + 60 and red > blue + 60


def test_automatic_cover_tries_a_backup_if_the_primary_frame_fails(tmp_path, monkeypatch):
    original = Works._capture_cover_frame

    def unavailable(self, movie, folder, pick):
        if pick[0] == 9:
            raise OSError("primary frame unavailable")
        original(self, movie, folder, pick)

    monkeypatch.setattr(Works, "_capture_cover_frame", unavailable)
    _, source, detail, _, double = run(
        tmp_path, picks(2, 1, extra=(3, 4)), lambda *a, **k: None)
    assert (source, detail["frames"]) == ("scene", 1)
    assert double.captured == [2]


def test_search_result_is_preferred_when_it_arrives_within_the_limit(tmp_path):
    def later(plan, uploaded, target, **_):
        time.sleep(0.25)                                                 # 帧早就准备好了，搜图稍后才回来
        solid("#8E44AD", (1600, 1000)).save(target)
        return {"outlet": "Thairath"}

    _, source, detail, seconds, _ = run(tmp_path, picks(2, 1), later, seconds=1.0)
    assert detail["kind"] == "event_photo" and detail["search"] == "hit" and seconds < 0.9


def test_no_usable_frame_waits_only_the_remaining_search_time(tmp_path):
    def later(plan, uploaded, target, **_):
        time.sleep(0.2)
        solid("#8E44AD", (1600, 1000)).save(target)
        return {"outlet": "Thairath"}

    _, source, detail, seconds, _ = run(tmp_path, picks(), later, seconds=1.0)
    assert source == "scene" and detail["kind"] == "event_photo" and seconds < 0.8

    _, source, detail, seconds, _ = run(tmp_path, picks(), lambda *a, **k: time.sleep(3), seconds=0.3)
    assert source == "neutral" and detail["search"] == "not_ready" and seconds < 0.8


def test_failed_review_landscape_and_missing_terms_skip_the_search(tmp_path):
    called = []
    find = lambda *a, **k: called.append(1)
    _, source, detail, _, _ = run(tmp_path, {**picks(2, 1), "review": {"state": "look"}}, find)
    assert source == "neutral" and detail["search"] == "off"
    _, source, _, _, _ = run(tmp_path, picks(2, 1), find, landscape=True)
    assert source == "scene"
    run(tmp_path, picks(2, 1, search={"terms": ["呵叻"]}), find)         # 只有一个词：对不出同一件事
    run(tmp_path, picks(2, 1), find, seconds=0)                          # 时限设 0：不搜
    assert called == []


def test_review_warning_can_use_only_the_explicitly_cleared_cover_frame(tmp_path):
    def unexpected_search(*args, **kwargs):
        pytest.fail("a video awaiting review should use its cleared source frame")

    result = {**picks(2, 1), "review": {"state": "look"}, "safe_cover_frames": [1]}
    _, source, detail, _, double = run(tmp_path, result, unexpected_search)
    assert source == "scene" and detail["search"] == "off"
    assert double.captured == [2]


def test_review_answer_carries_extra_frames_and_search_terms_through():
    result = works.verdict({"checks": {}, "cover_extra": [{"frame": 3, "crop": FULL}],
                            "cover_search": {"terms": ["呵叻", "火车脱轨"], "event_date": "11月14日"}})
    assert result["cover_extra"] == [{"frame": 3, "crop": FULL}]
    assert cover.search_plan(result["cover_search"])["terms"] == ["呵叻", "火车脱轨"]
    assert "cover_extra" in works._PROMPT and "cover_search" in works._PROMPT


def test_search_time_limit_and_media_search_switch_come_from_settings():
    assert works._cover_search_seconds({}) == 20
    assert works._cover_search_seconds({"works_cover_search_seconds": "0.5"}) == 0.5
    assert works._cover_search_seconds({"works_cover_search_seconds": "abc"}) == 20
    assert works._cover_search_seconds({"works_cover_search_seconds": 99}) == 20
    assert works._cover_media_search({"works_cover_media_search": "false"}) is None
    assert works._cover_media_search({}) is not None


def test_date_sits_just_under_the_headline_whatever_its_height(tmp_path):
    from app.services import news

    for title in ("清迈夜市美食合集 十种小吃一次看完", "呵叻火车脱轨"):
        canvas = works._portrait_work_cover(title, None, "", "")
        bottom = works._title_bottom(canvas, news.NEWS_COVER_TITLE_CENTER)
        assert news.NEWS_COVER_TITLE_CENTER < bottom < news.NEWS_COVER_TITLE_CENTER + 260
        dated = works._portrait_work_cover(title, None, "", "11月15日")
        band = dated.crop((100, bottom + 20, 400, bottom + 80)).convert("L")
        assert max(band.getdata()) > 200                                 # 日期就在标题底边下面 30 像素处
        assert max(dated.crop((100, bottom + 110, 400, bottom + 300)).convert("L").getdata()) < 150
