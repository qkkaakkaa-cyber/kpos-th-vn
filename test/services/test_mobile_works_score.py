"""作品百分制评分：系统审核时一并打分，等级跟着分数走，坏数据不当分数。"""
import json
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.services import mobile_works as works
from app.services import mobile_works_profile as page

ZONE = ZoneInfo("Asia/Bangkok")
NOW = datetime(2026, 11, 15, 17, 0, tzinfo=ZONE).timestamp()
ME = {"employee_id": "MK-6612333", "role": "editor"}
CHECKS = {key: {"state": "pass", "note": ""} for key, _ in works.RULES}


def make(root, minutes_ago=8):
    folder = root / str(uuid4())
    folder.mkdir()
    (folder / "news-owner").write_text(ME["employee_id"])
    (folder / "news-job-request.json").write_text(json.dumps({"video_subject": "标题", "news_finished_work": True}))
    (folder / "final-1.mp4").write_bytes(b"0" * 10)
    works.register(folder, now=NOW - minutes_ago * 60)
    return folder


def run(folder, answer):
    return works.process(folder, probe=lambda _: {"width": 1080, "height": 1920, "duration": 42.0},
                         frames=lambda *_: (["x"], [1.0]), speech=lambda *_: "口播", judge=lambda *_: answer,
                         cover=lambda f, r: None, settings={})


def answer(scene, quality, logic, **more):
    return {"title": "曼谷素坤逸路车祸两人受伤", "grade": "中", "grade_reason": "开头慢",
            "scores": {"scene": scene, "quality": quality, "logic": logic}, "checks": CHECKS, **more}


@pytest.mark.parametrize("seconds,points", [(60, 25), (45, 25), (75, 25), (44, 20), (90, 20), (29, 12), (119, 12), (120, 25), (300, 25), (301, 20), (421, 12),
                                            (19, 5), (10, 5), (0, None), (None, None), ("x", None)])
def test_length_points_peak_around_one_minute(seconds, points):
    assert works.length_points(seconds) == points


def test_four_parts_of_25_add_up_and_level_follows_total():
    out = works.verdict(answer(25, 20, 15), 60)["grade"]
    assert (out["score"], out["level"], out["reason"]) == (85, "优", "开头慢")
    assert [(p["key"], p["label"], p["points"], p["max"]) for p in out["parts"]] == [
        ("scene", "现场画面", 25, 25), ("length", "时长", 25, 25), ("quality", "画质", 20, 25), ("logic", "逻辑清晰", 15, 25)]
    assert works.verdict(answer(20, 15, 15), 60)["grade"]["level"] == "中"        # 75
    assert works.verdict(answer(10, 10, 10), 200)["grade"]["level"] == "一般"     # 35


@pytest.mark.parametrize("scores", [None, {}, {"scene": 20, "quality": 20}, {"scene": 26, "quality": 20, "logic": 20},
                                    {"scene": "20", "quality": 20, "logic": 20}, {"scene": True, "quality": 20, "logic": 20},
                                    {"scene": -1, "quality": 20, "logic": 20}])
def test_incomplete_or_bad_scores_give_no_score_and_keep_model_level(scores):
    out = works.verdict({"grade": "优", "scores": scores, "checks": CHECKS}, 60)["grade"]
    assert (out["score"], out["parts"], out["level"]) == (None, [], "优")


def test_no_duration_no_score():
    assert works.verdict(answer(25, 25, 25))["grade"]["score"] is None


def test_prompt_asks_for_the_three_parts_and_leaves_length_to_the_system():
    for word in ('"scores"', "scene", "quality", "logic", "现场画面", "画质", "逻辑清晰", "时长那一项由系统", "没有挡住人物面部就不影响"):
        assert word in works._PROMPT


def test_score_is_saved_listed_and_averaged_by_how_it_was_made(tmp_path):
    first, second, third = make(tmp_path, 5), make(tmp_path, 6), make(tmp_path, 7)
    run(first, answer(25, 20, 20))                      # 42 秒 → 时长 20，共 85
    run(second, answer(15, 15, 15))                     # 共 65
    run(third, {"title": "芭提雅公寓起火住户疏散", "grade": "中", "checks": CHECKS})      # 模型没给分
    rows = works.listing(tmp_path, ME, now=NOW, zone=ZONE)["works"]
    assert [(r["grade"]["score"], r["grade"]["level"], r["made"]) for r in rows] == [
        (85, "优", "手工剪辑"), (65, "中", "手工剪辑"), (None, "中", "手工剪辑")]
    assert len(rows[0]["grade"]["parts"]) == 4 and rows[2]["grade"]["parts"] == []
    out = page.profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)
    assert out["score_avg"] == 75
    assert out["score_by"] == [{"made": "平台剪辑", "avg": None, "count": 0}, {"made": "手工剪辑", "avg": 75, "count": 2}]


def test_no_scores_no_average(tmp_path):
    make(tmp_path)
    assert page.profile(tmp_path, ME, ME["employee_id"], now=NOW, zone=ZONE)["score_avg"] is None


def test_old_work_can_finish_review_without_receiving_a_score(tmp_path):
    folder = make(tmp_path)
    record = works._read(folder / works.WORK)
    record.pop("score_enabled")
    works._write(folder / works.WORK, record)
    works.register(folder)

    reviewed = run(folder, answer(25, 25, 25))
    assert reviewed["review"]["state"] == "pass"
    assert reviewed["grade"]["level"] == "中"
    assert reviewed["grade"]["score"] is None
    assert reviewed["grade"]["parts"] == []


def test_every_scored_part_has_a_rule_people_can_read():
    assert set(works.SCORE_RULES) == {key for key, _ in works.SCORE_PARTS}
    assert "45–75 秒 25 分" in works.SCORE_RULES["length"] and "没有挡住人物面部不扣分" in works.SCORE_RULES["quality"]
    assert "80 分及以上为优" in works.SCORE_RULES_NOTE
    for seconds, text in ((60, "45–75 秒 25 分"), (85, "30–90 秒 20 分"), (110, "2 分钟以内 12 分"), (150, "2–5 分钟 25 分"), (360, "5–7 分钟 20 分"), (10, "其余 5 分")):
        assert f"{works.length_points(seconds)} 分" in text          # 写给人看的和实际算的一致
