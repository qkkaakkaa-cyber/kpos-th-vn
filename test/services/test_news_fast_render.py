import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from moviepy import AudioClip, ImageClip, VideoFileClip
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.models.schema import VideoParams
from app.services import mobile_api, news_visuals, task
from app.services.news_fast_render import encode_final, render_photo_timeline, run_encoder


def test_quick_submission_keeps_article_only_narration_and_legacy_search_disabled():
    scope = {"type": "http", "method": "POST", "path": "/jobs", "headers": []}
    req = Request(scope)
    body = {"url": "https://thais.com/news-123/", "deep": False}
    with patch.object(mobile_api, "_user", AsyncMock(return_value={"employee_id": "test"})), \
         patch.object(mobile_api, "_json", AsyncMock(return_value=body)), \
         patch.object(mobile_api.news, "news_source_mode", return_value="thais"), \
         patch.object(mobile_api.news, "validate_news_source_url", return_value=body["url"]), \
         patch.object(mobile_api, "_settings", return_value={}), \
         patch.object(mobile_api, "_submit", return_value={"ok": True}) as submit:
        response = asyncio.run(mobile_api.create_job(req))
    assert response.status_code == 201
    params = submit.call_args.args[0]
    assert params.news_deep is False
    assert params.news_facebook_search is False


def test_quick_request_renders_original_images_without_external_lookup():
    params = VideoParams(video_subject="测试新闻", video_source="local", news_source_url="https://thais.com/news-123/",
                         news_visual_effects=True, news_facebook_search=True)
    with patch("app.services.news_footage.find_footage", side_effect=AssertionError("external lookup called")), \
         patch("app.services.news_quick_footage.start", side_effect=AssertionError("external lookup called")), \
         patch.object(news_visuals, "render_news_visuals", return_value="prepared.mp4"), \
         patch.object(task.sm.state, "update_task"), patch.object(task.sm.state, "patch_task"):
        assert task.get_video_materials("test", params, [], 10) == ["prepared.mp4"]


@pytest.mark.parametrize("failure", [False, True])
def test_private_api_responses_are_never_http_cached(failure):
    async def handler(request):
        if failure:
            raise mobile_api.ApiError("test", 400)
        return JSONResponse({"ok": True})
    response = asyncio.run(mobile_api._endpoint(handler)(None))
    assert response.status_code == (400 if failure else 200)
    assert "no-store" in response.headers["cache-control"]
    assert "Authorization" in response.headers["vary"]


def test_prepared_timeline_is_reused_but_incomplete_source_is_not(tmp_path):
    source = tmp_path / "news-photo-effects.mp4"
    source.write_bytes(b"already encoded complete timeline")
    target = tmp_path / "combined-1.mp4"
    params = VideoParams(video_subject="测试新闻", news_source_url="https://thais.com/news-123/", news_visual_effects=True,
                         video_clip_duration=11)
    clip = MagicMock(size=(1080, 1920), fps=30, duration=10.2)
    with patch.object(news_visuals.utils, "task_dir", return_value=str(tmp_path)), \
         patch.object(news_visuals, "VideoFileClip") as factory:
        factory.return_value.__enter__.return_value = clip
        assert news_visuals.reuse_prepared_news_video("test", params, [str(source)], str(target), 10)
        assert target.read_bytes() == source.read_bytes()
        target.unlink()
        clip.duration = 9.9
        assert not news_visuals.reuse_prepared_news_video("test", params, [str(source)], str(target), 10)
        assert not target.exists()


def test_completed_fullscreen_upload_is_reused_only_with_matching_settings(tmp_path):
    source = tmp_path / "news-reviewed-materials.mp4"
    source.write_bytes(b"completed uploaded timeline")
    target = tmp_path / "combined-1.mp4"
    params = VideoParams(
        video_subject="测试全屏新闻", news_manual_upload=True, news_visual_effects=True,
        video_clip_duration=11, video_materials=[{
            "provider": "local", "url": "clip.mov",
            "source_info": {"manual_upload_asset": True, "layout": "fullscreen"},
        }],
    )
    clip = MagicMock(size=(1080, 1920), fps=30, duration=10.2)
    with patch.object(news_visuals.utils, "task_dir", return_value=str(tmp_path)), \
         patch.object(news_visuals, "VideoFileClip") as factory:
        factory.return_value.__enter__.return_value = clip
        assert news_visuals.reuse_prepared_news_video("test", params, [str(source)], str(target), 10)
        assert target.read_bytes() == source.read_bytes()
        target.unlink()
        assert not news_visuals.reuse_prepared_news_video("test", params, [str(source)], str(target), 10.2)
        params.video_materials[0].source_info["layout"] = "newsroom"
        assert not news_visuals.reuse_prepared_news_video("test", params, [str(source)], str(target), 10)
        assert not target.exists()


@pytest.mark.parametrize("embedded", [True, False])
def test_fullscreen_cover_enters_final_render_before_fallback(tmp_path, embedded):
    cover = tmp_path / "news-fullscreen-cover.jpg"
    cover.write_bytes(b"fullscreen cover")
    params = VideoParams(
        video_subject="测试新闻", news_manual_upload=True, news_cover_image="older.jpg",
        video_materials=[{"url": "frame.jpg", "source_info": {
            "layout": "fullscreen", "width": 1080, "height": 1920, "fit": "auto",
        }}],
    )

    def final_render(*, output_file, params, **_):
        assert params.news_cover_image == str(cover)
        Path(output_file).write_bytes(b"video")
        params._news_cover_embedded = embedded
        return True

    with patch.object(task.utils, "task_dir", return_value=str(tmp_path)), \
         patch.object(news_visuals, "reuse_prepared_news_video", return_value=True), \
         patch.object(task.video, "generate_video", side_effect=final_render), \
         patch.object(task.sm.state, "update_task"), patch.object(task.sm.state, "patch_task"), \
         patch("app.services.news.apply_cover_frame") as fallback:
        task.generate_final_videos("test", params, [], "audio.wav", "", 3)
    assert fallback.call_count == int(not embedded)
    assert (tmp_path / "cover.jpg").read_bytes() == cover.read_bytes()


def test_manual_newsroom_images_do_not_add_fullscreen_brand(tmp_path):
    params = VideoParams(video_subject="测试新闻", news_manual_upload=True, video_aspect="9:16",
                         video_materials=[{"provider": "local", "url": "card.jpg", "duration": 0}])
    with patch.object(task.utils, "task_dir", return_value=str(tmp_path)), \
         patch.object(news_visuals, "reuse_prepared_news_video", return_value=True), \
         patch.object(task.video, "generate_video", return_value=True), \
         patch.object(task.sm.state, "update_task"), patch.object(task.sm.state, "patch_task"), \
         patch("app.services.news_layouts.prepare_generated_brand") as add_brand:
        task.generate_final_videos("test", params, [], "audio.wav", "", 3)
    add_brand.assert_not_called()


def test_native_photo_motion_preserves_layout_and_smooth_transition(tmp_path):
    base = np.full((180, 160, 3), (32, 48, 64), dtype=np.uint8)
    red, blue = base.copy(), base.copy()
    red[40:120] = (220, 30, 30)
    blue[40:120] = (30, 30, 220)
    timeline = news_visuals.NewsPhotoTimeline([red, blue], 4, photo_box=(0, 40, 160, 120))
    path = tmp_path / "motion.mp4"
    render_photo_timeline(timeline, str(path), threads=2)
    with VideoFileClip(str(path), audio=False) as clip:
        assert clip.duration >= 4 - 1/30
        first, last = clip.get_frame(0.1), clip.get_frame(3.9)
        assert int(first[80, 80, 0]) > int(first[80, 80, 2]) + 100
        assert int(last[80, 80, 2]) > int(last[80, 80, 0]) + 100
        np.testing.assert_allclose(first[15, 50].astype(int), (32,48,64), atol=5)
        np.testing.assert_allclose(last[15, 50].astype(int), (32,48,64), atol=5)


def test_news_timeline_keeps_a_photo_caption_at_the_edge(tmp_path):
    card = np.zeros((180, 160, 3), dtype=np.uint8)
    card[109:120, 4:156] = (255, 255, 255)
    timeline = news_visuals.NewsPhotoTimeline([card], 3, photo_box=(0, 40, 160, 120),
                                              preserve_photo_edges=True)
    output = tmp_path / "uncropped.mp4"
    render_photo_timeline(timeline, str(output), threads=2)
    with VideoFileClip(str(output), audio=False) as clip:
        for at in (0.1, 2.9):
            assert clip.get_frame(at)[115, 10].min() > 225
            assert timeline.frame(at)[115, 10].min() == 255


@pytest.mark.parametrize(('seconds', 'expected'), [(28, ['video']), (10, ['video', 'photo'])])
def test_flash_plan_uses_all_available_verified_footage(seconds, expected):
    card = np.zeros((180, 160, 3), dtype=np.uint8)
    timeline = news_visuals.NewsPhotoTimeline([card], 25, photo_box=(0, 40, 160, 120),
                                              verified_footage=[SimpleNamespace(duration=seconds)],
                                              prefer_full_footage=True)
    assert [kind for kind, _ in timeline.scenes] == expected
    assert timeline.scene_starts[-1] + timeline.scene_durations[-1] == pytest.approx(25)


def test_native_final_preserves_subtitle_timing_position_and_audio(tmp_path):
    source = tmp_path / "source.mp4"
    run_encoder(["-f","lavfi","-i","color=c=blue:s=1080x1920:r=30:d=2", "-an",
                 "-c:v","libx264","-preset","ultrafast","-pix_fmt","yuv420p",str(source)], 2)
    pixels = np.full((60,200,4),255,dtype=np.uint8)
    caption = ImageClip(pixels).with_start(0.5).with_end(1.5).with_position(("center",1400))
    audio = AudioClip(lambda t: 0.05*np.sin(2*np.pi*440*t), duration=2, fps=44100)
    progress = []
    result = tmp_path / "final.mp4"
    try:
        assert not encode_final(str(source),audio,[caption],str(result),2,progress=progress.append)
        with VideoFileClip(str(result)) as clip:
            assert tuple(clip.size)==(1080,1920)
            assert clip.audio is not None
            assert abs(clip.duration-2)<0.08
            for time in (0.2,1.8):
                pixel=clip.get_frame(time)[1420,540]
                assert pixel[2]>180 and pixel[0]<40
            assert min(clip.get_frame(0.8)[1420,540])>220
        assert progress[-1] == 1
    finally:
        audio.close();caption.close()


def test_slow_photo_zoom_keeps_vertical_subject_stable_at_subpixel_precision(tmp_path):
    # A centred feature must not bounce vertically during a purely horizontal
    # camera move. Integer zoom/crop jumps fail this decoded-video regression.
    width,height=320,180
    yy,xx=np.indices((height,width));spot=190*np.exp(-((xx-160)**2+(yy-90)**2)/(2*8**2))
    photo=np.repeat((30+spot).astype(np.uint8)[:,:,None],3,axis=2)
    card=np.full((260,width,3),30,dtype=np.uint8);card[40:220]=photo
    timeline=news_visuals.NewsPhotoTimeline([card],3,photo_box=(0,40,width,220))
    path=tmp_path/'stable.mp4';render_photo_timeline(timeline,str(path),threads=1)
    centers=[]
    with VideoFileClip(str(path),audio=False) as clip:
        for n in range(10,80):
            frame=clip.get_frame(n/30)[40:220,:,0].astype(float)
            weights=np.maximum(frame-40,0)
            centers.append(float((weights*yy).sum()/weights.sum()))
    assert np.std(centers)<0.12
    assert np.max(np.abs(np.diff(centers)))<0.15


def test_native_timeline_includes_real_motion_then_returns_to_photos_without_freezing(tmp_path):
    source = tmp_path / 'scene.mp4'
    run_encoder(['-f', 'lavfi', '-i', 'testsrc2=s=160x80:r=30:d=3', '-an',
                 '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(source)], 3)
    card = np.full((180, 160, 3), (32, 48, 64), dtype=np.uint8)
    card[40:120] = (220, 30, 30)
    target = tmp_path / 'mixed.mp4'
    with VideoFileClip(str(source), audio=False) as footage:
        timeline = news_visuals.NewsPhotoTimeline([card], 10, photo_box=(0, 40, 160, 120), footage=footage)
        assert timeline.scene_durations[0] < footage.duration
        assert timeline.scene_starts[1] < footage.duration
        render_photo_timeline(timeline, str(target), threads=1)
    with VideoFileClip(str(target), audio=False) as result:
        assert result.duration >= 10 - 1/30
        first, next_frame, last = (result.get_frame(t) for t in (0.2, 1.5, 9.5))
        assert np.abs(first[40:120].astype(int) - next_frame[40:120].astype(int)).mean() > 10
        np.testing.assert_allclose(last[80, 80], (220, 30, 30), atol=8)
        np.testing.assert_allclose(first[15, 50], (32, 48, 64), atol=8)


def test_native_article_mix_encodes_two_distinct_sources_at_eighty_percent(tmp_path):
    files = [tmp_path / 'red.mp4', tmp_path / 'blue.mp4']
    for color, source in zip(('red', 'blue'), files):
        run_encoder(['-f', 'lavfi', '-i', f'color=c={color}:s=160x80:r=30:d=4.6', '-an',
                     '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(source)], 4.6)
    card = np.full((180, 160, 3), (30, 210, 30), dtype=np.uint8)
    target = tmp_path / 'mixed.mp4'
    with VideoFileClip(str(files[0]), audio=False) as first, VideoFileClip(str(files[1]), audio=False) as second:
        timeline = news_visuals.NewsPhotoTimeline([card], 10, photo_box=(0, 40, 160, 120),
                                                  verified_footage=[first, second])
        assert timeline.scenes == [('video', 0), ('video', 1), ('photo', 0)]
        assert sum(timeline.scene_durations[:2]) == pytest.approx(8)
        assert timeline.video_start(1) == 0
        short = news_visuals.NewsPhotoTimeline([card], 10, photo_box=(0, 40, 160, 120), verified_footage=[first])
        assert short.scene_durations[0] == pytest.approx(first.duration - 0.05)
        render_photo_timeline(timeline, str(target), threads=1)
    with VideoFileClip(str(target), audio=False) as result:
        assert result.duration == pytest.approx(10, abs=1/30)
        assert [np.argmax(result.get_frame(t)[80, 80]) for t in (1, 5.4, 9.5)] == [0, 2, 1]


def test_completed_deep_timeline_is_copied_without_another_encode(tmp_path):
    from app.models.schema import MaterialInfo
    source = tmp_path / 'news-reviewed-materials.mp4'
    source.write_bytes(b'complete vetted deep timeline')
    target = tmp_path / 'combined-1.mp4'
    params = VideoParams(video_subject='测试深度',news_source_url='https://thais.com/news-1/',
                         news_deep=True,news_visual_effects=True,video_clip_duration=131,
                         video_materials=[MaterialInfo(provider='local',url='card.jpg',source_info={'deep_asset':True})])
    clip = MagicMock(size=(1080,1920),fps=30,duration=130.2)
    with patch.object(news_visuals.utils,'task_dir',return_value=str(tmp_path)), \
         patch.object(news_visuals,'VideoFileClip') as factory:
        factory.return_value.__enter__.return_value=clip
        assert news_visuals.reuse_prepared_news_video('test',params,[str(source)],str(target),130)
        assert target.read_bytes()==source.read_bytes()
        params.news_deep=False
        assert not news_visuals.reuse_prepared_news_video('test',params,[str(source)],str(target),130)
        params.news_deep=True
        params.video_materials[0].source_info={}
        assert not news_visuals.reuse_prepared_news_video('test',params,[str(source)],str(target),130)
