import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
import pytest
from app.models.schema import VideoParams
from app.services import news_retry as retry, news_subtitle_render


def setup_task(tmp_path):
    task = str(uuid4());folder = tmp_path / task;folder.mkdir()
    (folder / 'news-owner').write_text('owner')
    original = {'video_subject': 'https://thais.com/news-1/', 'news_source_url': 'https://thais.com/news-1/',
                'news_deep': True, 'video_source': 'local', 'news_visual_effects': True,
                'news_duration_seconds': None, 'voice_name': 'test-voice', 'bgm_volume': .04}
    (folder / 'news-job-request.json').write_text(json.dumps(original))
    return task, folder


def test_retry_can_render_owned_takeover_source_and_preserves_approved_subtitles(tmp_path, monkeypatch):
    task, folder = setup_task(tmp_path)
    clip = folder / "automatic-input-0.mp4"
    clip.touch()
    cue = {"id": "1", "clip": 0, "start": 0, "end": 2, "text": "校对后的字幕"}
    original = {"video_subject": "新闻", "video_source": "local", "news_author_approved": True,
                "news_manual_upload": True, "news_subtitle_only": True, "news_subtitle_cues": [cue],
                "video_materials": [{"provider": "local", "url": str(clip), "duration": 2}]}
    (folder / "news-job-request.json").write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(retry.utils, "storage_dir", lambda name: str(tmp_path if name == "tasks" else tmp_path / name))
    monkeypatch.setattr(retry.news_jobs, "get_status", lambda task_id: {"state": -1})
    approved = VideoParams(**original)
    assert news_subtitle_render._source_path(folder, approved, 0, str(clip)) == str(clip.resolve())
    with patch.object(retry.news_jobs, "submit_generation") as submit:
        new_id = retry.retry_generation(task, "owner")
    params = submit.call_args.args[1]
    assert params.news_subtitle_cues == [cue]
    new_folder = tmp_path / new_id
    new_folder.mkdir()
    (new_folder / "news-owner").write_text("owner", encoding="utf-8")
    assert news_subtitle_render._source_path(new_folder, params, 0, str(clip)) == str(clip.resolve())
    assert params.news_replaces_job_id == task
    with pytest.raises(ValueError, match="outside"):
        news_subtitle_render._source_path(new_folder, params.model_copy(update={"news_replaces_job_id": ""}), 0, str(clip))
    with pytest.raises(ValueError, match="outside"):
        news_subtitle_render._source_path(folder, approved.model_copy(update={"news_author_approved": False}), 0, str(clip))
    (new_folder / "news-owner").write_text("another-owner", encoding="utf-8")
    with pytest.raises(ValueError, match="outside"):
        news_subtitle_render._source_path(new_folder, params, 0, str(clip))
    link = folder / "automatic-input-1.mp4"
    link.symlink_to(clip)
    with pytest.raises(ValueError, match="outside"):
        news_subtitle_render._source_path(folder, approved, 1, str(link))


def test_retry_preserves_settings_and_original_record_and_is_idempotent(tmp_path):
    task, folder = setup_task(tmp_path)
    key = str(uuid4())
    before = (folder / 'news-job-request.json').read_bytes()
    with patch.object(retry.utils, 'storage_dir', return_value=str(tmp_path)), \
         patch.object(retry.news_jobs, 'get_status', return_value={'state': -1}), \
         patch.object(retry.news_jobs, 'submit_generation') as submit:
        new = retry.retry_generation(task, 'owner', key)
        assert retry.retry_generation(task, 'owner', key) == new
    assert submit.call_count == 1 and new != task
    params = submit.call_args.args[1]
    assert params.news_deep and params.news_duration_seconds is None
    assert params.voice_name == 'test-voice' and params.bgm_volume == .04
    assert (folder / 'news-job-request.json').read_bytes() == before


@pytest.mark.parametrize('state', [1, 4, None])
def test_only_terminal_failed_or_cancelled_tasks_can_retry(tmp_path, state):
    task, _ = setup_task(tmp_path)
    with patch.object(retry.utils, 'storage_dir', return_value=str(tmp_path)), \
         patch.object(retry.news_jobs, 'get_status', return_value={'state': state}), \
         patch.object(retry.news_jobs, 'submit_generation') as submit:
        with pytest.raises(retry.RetryError):retry.retry_generation(task, 'owner')
    submit.assert_not_called()


def test_retry_cannot_access_another_editors_task(tmp_path):
    task, _ = setup_task(tmp_path)
    with patch.object(retry.utils, 'storage_dir', return_value=str(tmp_path)), \
         patch.object(retry.news_jobs, 'submit_generation') as submit:
        with pytest.raises(retry.RetryError) as caught:retry.retry_generation(task, 'other-owner')
    assert caught.value.status == 404
    submit.assert_not_called()


@pytest.mark.parametrize("duration, expected", [(45, "已保存的原口播"), (30, "")])
def test_failed_article_video_retry_reuses_draft_if_duration_is_unchanged(tmp_path, duration, expected):
    task, folder = setup_task(tmp_path)
    request = folder / "news-job-request.json"
    video = tmp_path / "source.mp4"
    video.touch()
    request.write_text(json.dumps({
        **json.loads(request.read_text()), "news_deep": False, "news_duration_seconds": 45,
        "news_quick_video_file": str(video),
    }))
    (folder / "news-narration-draft.json").write_text(json.dumps({"script": "已保存的原口播"}))
    with (
        patch.object(retry.utils, "storage_dir", return_value=str(tmp_path)),
        patch.object(retry.news_jobs, "get_status", return_value={"state": -1}),
        patch.object(retry.news_jobs, "submit_generation") as submit,
    ):
        retry.retry_generation(task, "owner", overrides={"news_duration_seconds": duration})
    params = submit.call_args.args[1]
    assert params.video_script == expected and params.news_quick_video_file == str(video)


def test_repeated_button_press_returns_existing_queued_attempt(tmp_path):
    task, folder = setup_task(tmp_path);previous = str(uuid4())
    (folder / 'retry.json').write_text(json.dumps({'latest': previous}))
    def state(identity):return {'state': -1 if identity == task else 4}
    with patch.object(retry.utils, 'storage_dir', return_value=str(tmp_path)), \
         patch.object(retry.news_jobs, 'get_status', side_effect=state), \
         patch.object(retry.news_jobs, 'submit_generation') as submit:
        assert retry.retry_generation(task, 'owner') == previous
    submit.assert_not_called()


def test_regeneration_applies_confirmed_sound_settings_to_completed_job(tmp_path):
    task, folder = setup_task(tmp_path)
    overrides = {"voice_name": "new-voice", "bgm_volume": 0.08, "news_voice_delivery": "energetic"}
    key = str(uuid4())
    with patch.object(retry.utils, "storage_dir", return_value=str(tmp_path)), \
         patch.object(retry.news_jobs, "get_status", return_value={"state": 1}), \
         patch.object(retry.news_jobs, "submit_generation") as submit:
        new = retry.retry_generation(task, "owner", key, overrides=overrides)
        assert retry.retry_generation(task, "owner", key, overrides=overrides) == new
    submit.assert_called_once()
    params = submit.call_args.args[1]
    assert params.voice_name == "new-voice"
    assert params.bgm_volume == 0.08
    assert params.news_voice_delivery == "energetic"
    assert params.news_deep
    assert params.news_duration_seconds is None


@pytest.mark.parametrize("rewrite,error,expected_redraft", [
    (True, None, True),
    (True, "当前口播明显超过所选时长", True),
    (True, "ValueError: 口播只有99.0秒，低于本条约120秒的制作要求", True),
    (False, "原视频时长不足", False),
])
def test_manual_retry_redrafts_automatic_narration_on_duration_change_or_failure(
    tmp_path, rewrite, error, expected_redraft,
):
    task, folder = setup_task(tmp_path)
    source = tmp_path / "source.mp4"
    source.touch()
    card = tmp_path / "card.png"
    card.touch()
    original = {
        "video_subject": "新闻", "video_source": "local",
        "news_manual_upload": True, "news_manual_rewrite": rewrite,
        "news_manual_text": "编辑输入的新闻资料", "news_duration_seconds": 30 if error else 45,
        "video_materials": [{"url": str(source), "provider": "local"}],
    }
    (folder / "news-job-request.json").write_text(json.dumps(original))
    prepared = {**original, "video_script": "原来的长口播", "video_materials": [{"url": str(card)}]}
    (folder / "script.json").write_text(json.dumps({"params": prepared}))
    key = f"{task}-1794981200000"
    with (
        patch.object(retry.utils, "storage_dir", return_value=str(tmp_path)),
        patch.object(retry.news_jobs, "get_status", return_value={"state": -1, "error": error}),
        patch.object(retry.news_jobs, "submit_generation") as submit,
    ):
        new = retry.retry_generation(task, "owner", key, overrides={"news_duration_seconds": 30})
        assert retry.retry_generation(task, "owner", key, overrides={"news_duration_seconds": 30}) == new
    submit.assert_called_once()
    params = submit.call_args.args[1]
    assert params.news_duration_seconds == 30
    assert params.video_script == ("" if expected_redraft else "原来的长口播")
    assert params.video_materials[0].url == str(source if expected_redraft else card)


def test_prepared_manual_retry_caps_the_rewritten_script_to_the_available_footage():
    from app.models.schema import MaterialInfo, VideoParams
    from app.services import news

    params = VideoParams(
        video_subject="新闻标题",
        news_manual_upload=True, news_manual_rewrite=True, news_manual_text="编辑提供的稿源",
        news_duration_seconds=45, news_replaces_job_id="earlier-task",
        video_materials=[MaterialInfo(url="prepared.png", source_info={
            "manual_upload_asset": True, "kind": "video", "start": 0.0, "end": 41.449,
        })],
    )
    with patch.object(news, "prepare_manual_text", return_value=("重新写好的短稿", params.video_subject)) as draft:
        prepared = news.prepare_manual_params(params)
    assert draft.call_args.args[0].news_duration_seconds == 41
    assert prepared.news_duration_seconds == 41
    assert prepared.video_script == "重新写好的短稿"
    assert prepared.video_materials == params.video_materials


def test_opening_generation_settings_never_creates_a_job(tmp_path):
    import asyncio
    import httpx
    from starlette.applications import Starlette
    from app.services import mobile_api

    task, folder = setup_task(tmp_path)

    async def user(_request):
        return {"employee_id": "owner"}

    route = next(route for route in mobile_api.routes if route.path.endswith("/generation-settings"))

    async def read_settings():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=Starlette(routes=[route])), base_url="http://test"
        ) as client:
            return await client.get(f"{mobile_api.PREFIX}/jobs/{task}/generation-settings")

    with patch.object(mobile_api, "_user", user), \
         patch.object(mobile_api, "_owned_folder", return_value=folder), \
         patch.object(retry.news_jobs, "submit_generation") as submit:
        response = asyncio.run(read_settings())
    assert response.status_code == 200
    assert response.json()["voice"] == "test-voice"
    assert response.json()["bgm_volume"] == 4
    submit.assert_not_called()


def test_underlength_retry_without_setting_changes_discards_cached_120_second_draft(tmp_path):
    task,folder=setup_task(tmp_path)
    source=tmp_path/'video.mp4';source.touch()
    original={'video_subject':'芭提雅盗窃案','video_source':'local','news_manual_upload':True,
              'news_manual_rewrite':True,'news_manual_text':'来源完整经过','news_duration_seconds':45,
              'video_materials':[{'provider':'local','url':str(source)}]}
    (folder/'news-job-request.json').write_text(json.dumps(original))
    (folder/'script.json').write_text(json.dumps({'params':{**original,'video_script':'旧稿'*299,'news_duration_seconds':120}}))
    with patch.object(retry.utils,'storage_dir',return_value=str(tmp_path)),\
         patch.object(retry.news_jobs,'get_status',return_value={'state':-1,'error':'口播只有99.0秒，低于本条约120秒'}),\
         patch.object(retry.news_jobs,'submit_generation') as submit:
        retry.retry_generation(task,'owner')
    params=submit.call_args.args[1]
    assert params.news_duration_seconds==45 and params.video_script==''
    assert params.news_upload_preparation_id==''
