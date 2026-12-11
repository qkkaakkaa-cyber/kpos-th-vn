from unittest.mock import patch

import pytest

from app.services import news_music


ALL_TRACKS = sorted(news_music._TRACKS)


@pytest.mark.parametrize(
    "title,script,category,filename",
    [
        ("新一代人工智能芯片发布", "", "technology", "news-tech-flash.mp3"),
        ("泰国央行调整利率", "", "economy", "news-thinking-report.mp3"),
        ("清迈文化节吸引游客", "", "lifestyle", "user-garage-alex-morgan-601099.mp3"),
        ("警方通报查获走私物品", "", "breaking", "user-news-krasnoshchok-607255.mp3"),
        ("市政服务窗口延长开放时间", "", "general", "news-daily-report.mp3"),
        ("今日报道", "卫星技术取得新进展。", "technology", "news-tech-flash.mp3"),
        ("AI技术进展", "", "technology", "news-tech-flash.mp3"),
        ("Thailand daily update", "", "general", "news-daily-report.mp3"),
        ("Trade talks make progress", "", "economy", "news-thinking-report.mp3"),
        ("旅游警察升级游客服务", "", "lifestyle", "user-garage-alex-morgan-601099.mp3"),
        ("Tourist police improve visitor services", "", "lifestyle", "user-garage-alex-morgan-601099.mp3"),
    ],
)
def test_selects_track_for_title_and_final_narration(title, script, category, filename):
    selected = news_music.select_news_music(title, script, available_files=ALL_TRACKS)
    assert selected["category"] == category
    assert selected["file"] == filename
    assert selected["reason"]


@pytest.mark.parametrize("title,script", [
    ("AI参与洪灾救援", ""),
    ("旅游巴士事故", "事故造成多人死亡。"),
    ("科技公司消息", "A factory explosion killed several workers."),
    ("Economic consequences of war", ""),
    ("Floods disrupt tourist destinations", ""),
    ("警方通报谋杀案", ""),
    ("游客遭性侵", ""),
    ("科技公司高管遭绑架", ""),
    ("音乐节报道", "现场事故造成多名观众受伤。"),
    ("Tourism update", "Several visitors were injured in the accident."),
    ("Tourist reports sexual assault", ""),
])
def test_serious_content_takes_priority_over_other_topics(title, script):
    selected = news_music.select_news_music(title, script, available_files=ALL_TRACKS)
    assert selected["category"] == "serious"
    assert selected["file"] == "news-thinking-report.mp3"


@pytest.mark.parametrize("title,script", [
    ("游客遭诈骗，警方逮捕嫌疑人", ""),
    ("游客被逮捕", ""),
    ("音乐节涉毒", ""),
    ("科技公司涉嫌诈骗", ""),
    ("投资诈骗案", "警方已查获涉案资金。"),
    ("Tourists arrested for drug trafficking", ""),
])
def test_explicit_crime_takes_priority_over_technology_economy_and_lifestyle(title, script):
    selected = news_music.select_news_music(title, script, available_files=ALL_TRACKS)
    assert selected["category"] == "breaking"
    assert selected["file"] == "user-news-krasnoshchok-607255.mp3"


def test_serious_news_uses_restrained_backup_and_never_energetic_music():
    selected = news_music.select_news_music(
        "地震造成伤亡", available_files=["news-thinking-report.mp3", "news-tech-flash.mp3"]
    )
    assert selected["file"] == "news-thinking-report.mp3"
    selected = news_music.select_news_music(
        "地震造成伤亡", available_files=["news-tech-flash.mp3", "output001.mp3"]
    )
    assert selected["file"] == ""


def test_missing_topic_music_falls_back_only_to_available_neutral_tracks():
    selected = news_music.select_news_music(
        "人工智能芯片", available_files=["news-daily-report.mp3", "user-garage-alex-morgan-601099.mp3"]
    )
    assert selected["file"] == "news-daily-report.mp3"
    assert "备用" in selected["reason"]


def test_empty_or_unknown_library_produces_no_music():
    for files in ([], ["news-bed.wav", "output000.mp3", "unreviewed.mp3"]):
        selected = news_music.select_news_music("日常新闻", available_files=files)
        assert selected["file"] == ""


def test_external_paths_and_symlinks_are_not_recommended(tmp_path):
    outside = tmp_path / "outside"
    builtin = tmp_path / "songs"
    outside.mkdir()
    builtin.mkdir()
    external = outside / "news-thinking-report.mp3"
    external.touch()
    link = builtin / "news-thinking-report.mp3"
    link.symlink_to(external)
    with patch.object(news_music.bgm.utils, "song_dir", return_value=str(builtin)):
        selected = news_music.select_news_music(
            "地震", available_files=[str(external), str(link), "../news-thinking-report.mp3"]
        )
    assert selected["file"] == ""


def test_reads_valid_builtin_paths_from_the_existing_music_service(tmp_path):
    track = tmp_path / "news-tech-flash.mp3"
    track.touch()
    with (
        patch.object(news_music.bgm.utils, "song_dir", return_value=str(tmp_path)),
        patch.object(news_music.bgm, "list_builtin_bgm_files", return_value=[str(track)]) as listing,
    ):
        selected = news_music.select_news_music("AI innovation")
    listing.assert_called_once_with()
    assert selected["file"] == track.name


@pytest.mark.parametrize("value,expected", [
    (None, 0.0), ("invalid", 0.0), (True, 0.0), (float("nan"), 0.0),
    (float("inf"), 0.0), (float("-inf"), 0.0), (-0.1, 0.0),
    (0, 0.0), (0.02, 0.02), ("0.04", 0.04), (0.05, 0.05), (0.25, 0.25), (0.5, 0.5), (1.0, 1.0), (1.5, 1.0),
])
def test_volume_ceiling_handles_old_settings_and_invalid_values(value, expected):
    assert news_music.clamp_news_bgm_volume(value) == expected
