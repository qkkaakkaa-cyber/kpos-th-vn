import json
import subprocess
from pathlib import Path
import pytest
from PIL import Image
from app.services import mobile_cover_video as video, material_upload
from app.utils import utils


def frame(path,second):
    command=[utils.get_ffmpeg_binary(),'-nostdin','-v','error','-ss',str(second),'-i',str(path),'-frames:v','1','-f','image2pipe','-vcodec','png','-']
    return Image.open(__import__('io').BytesIO(subprocess.check_output(command))).convert('RGB').resize((1,1)).getpixel((0,0))


@pytest.mark.parametrize('subtitle',[True,False])
def test_cover_is_in_actual_mp4_and_reselection_never_stacks_intros(tmp_path,subtitle):
    movie=tmp_path/'final-1.mp4'
    subprocess.run([utils.get_ffmpeg_binary(),'-nostdin','-v','error','-y','-f','lavfi','-i','color=c=blue:s=160x90:r=30:d=2',
                    '-f','lavfi','-i','sine=frequency=440:duration=2','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(movie)],check=True)
    (tmp_path/'news-job-request.json').write_text(json.dumps({'news_subtitle_only':subtitle}))
    source=movie.read_bytes()
    for color in ['red','green']:
        from io import BytesIO
        output=BytesIO();Image.new('RGB',(160,90),color).save(output,'JPEG')
        progress=[]
        rendered=video.prepare(tmp_path,output.getvalue(),color,on_progress=progress.append);rendered.replace(movie)
        assert progress[0]==0 and progress[-1]==1 and progress==sorted(progress)
        (tmp_path/'cover.jpg').write_bytes(output.getvalue())
        (tmp_path/video.MANIFEST).write_text(json.dumps({'cover_id':__import__('hashlib').sha256(output.getvalue()).hexdigest(),'movie_stamp':video.stamp(movie)}))
        assert video.embedded(tmp_path)
        assert (tmp_path/video.SOURCE).read_bytes()==source
        duration=material_upload.mobile_video_metadata(str(movie))['duration']
        assert abs(duration-(3 if subtitle else 2))<.1
        pixel=frame(movie,0)
        assert pixel[0]>200 if color=='red' else pixel[1]>90 and pixel[0]<30
        later=frame(movie,1.5 if subtitle else .5)
        assert later[2]>200 and later[0]<30
        audio=subprocess.check_output(['ffprobe','-v','error','-select_streams','a:0','-show_entries','stream=index','-of','csv=p=0',str(movie)])
        assert audio.strip()


def test_legacy_source_is_migrated_into_existing_retention_pattern(tmp_path):
    (tmp_path/'app-cover-source.mp4').write_bytes(b'original')
    source=video._original(tmp_path)
    assert source.name.startswith('final-') and source.read_bytes()==b'original'
    assert not (tmp_path/'app-cover-source.mp4').exists()


def test_overlay_preserves_25fps_timeline_and_the_copied_audio_track(tmp_path):
    from io import BytesIO

    movie = tmp_path / 'final-1.mp4'
    ffmpeg = utils.get_ffmpeg_binary()
    subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                    'testsrc2=s=108x192:r=25:d=3.44', '-f', 'lavfi', '-i',
                    'sine=frequency=440:duration=3.44', '-c:v', 'libx264',
                    '-c:a', 'aac', str(movie)], check=True)
    cover = BytesIO()
    Image.new('RGB', (54, 96), 'red').save(cover, 'JPEG')
    rendered = video.prepare(tmp_path, cover.getvalue(), 'cover')

    def frame_count(path):
        return int(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams',
                                            'V:0', '-show_entries', 'stream=nb_frames',
                                            '-of', 'csv=p=0', str(path)]))

    def audio_hash(path):
        return subprocess.check_output([ffmpeg, '-nostdin', '-v', 'error', '-i', str(path),
                                        '-map', '0:a:0', '-c:a', 'copy', '-f', 'hash', '-'])

    assert frame_count(movie) == frame_count(rendered) == 86
    assert audio_hash(rendered) == audio_hash(movie)
    assert frame(rendered, 0)[0] > 200


@pytest.mark.parametrize('workspace,subtitle_only,expected_seconds', [('th', False, 4), ('th', True, 2), ('vn', False, 2)])
def test_generated_news_outro_follows_the_original_timeline(tmp_path, monkeypatch, workspace, subtitle_only, expected_seconds):
    from types import SimpleNamespace

    monkeypatch.setenv('KPOS_WORKSPACE', workspace)
    movie = tmp_path / 'final-1.mp4'
    ffmpeg = utils.get_ffmpeg_binary()
    subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=108x192:r=30:d=2',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2', '-c:v', 'libx264',
                    '-c:a', 'aac', str(movie)], check=True)
    original = movie.read_bytes()
    video.add_generated_outro(movie, SimpleNamespace(news_source_url='https://example.test/news',
                                                     news_subtitle_only=subtitle_only))
    assert material_upload.mobile_video_metadata(str(movie)) == {
        'duration': pytest.approx(expected_seconds, abs=.1), 'width': 108, 'height': 192,
    }
    assert frame(movie, 1.8)[2] > 200
    if expected_seconds == 2:
        assert movie.read_bytes() == original
    else:
        assert frame(movie, 2.7)[2] < 200
        subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', str(movie),
                        '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'], check=True)


@pytest.mark.parametrize(('geometry', 'has_audio'), [('108x192', True), ('160x90', False)])
def test_uploaded_thai_work_adds_outro_once_after_complete_body(tmp_path, monkeypatch, geometry, has_audio):
    from io import BytesIO

    monkeypatch.setenv('KPOS_WORKSPACE', 'th')
    movie = tmp_path / 'final-1.mp4'
    ffmpeg = utils.get_ffmpeg_binary()
    inputs = ['-f', 'lavfi', '-i', f'color=c=blue:s={geometry}:r=30:d=2']
    if has_audio:
        inputs += ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=2', '-c:a', 'aac']
    subprocess.run([ffmpeg, '-nostdin', '-v', 'error', *inputs, '-c:v', 'libx264',
                    '-pix_fmt', 'yuv420p', str(movie)], check=True)
    original = movie.read_bytes()
    (tmp_path / 'news-job-request.json').write_text(json.dumps({'news_finished_work': True}))
    width, height = map(int, geometry.split('x'))
    for color in ('red', 'green'):
        cover = BytesIO()
        Image.new('RGB', (width, height), color).save(cover, 'JPEG')
        rendered = video.prepare(tmp_path, cover.getvalue(), color)
        rendered.replace(movie)
        (tmp_path / video.MANIFEST).write_text(json.dumps({
            'cover_id': color, 'movie_stamp': video.stamp(movie), 'outro': video.THAI_OUTRO_VERSION,
        }))
        assert material_upload.mobile_video_metadata(str(movie)) == {
            'duration': pytest.approx(5, abs=.07), 'width': width, 'height': height,
        }
        intro = frame(movie, .5)
        assert intro[0] > 200 if color == 'red' else intro[1] > 90
        assert frame(movie, 2.85)[2] > 200
        assert frame(movie, 3.7)[2] < 200
        assert (tmp_path / video.SOURCE).read_bytes() == original
        subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', str(movie), '-map', '0:v:0',
                        '-map', '0:a:0', '-f', 'null', '-'], check=True)


@pytest.mark.parametrize('field',['out_time_us','out_time_ms'])
def test_progress_uses_ffmpeg_microseconds_not_elapsed_wall_time(tmp_path,field):
    report=tmp_path/'progress.txt';report.write_text(f'{field}=500000\nprogress=continue\n')
    assert video._fraction(report,2)==.25
    report.write_text(f'{field}=99999999\nprogress=end\n')
    assert video._fraction(report,2)==1
