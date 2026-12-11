"""Bake a chosen cover into a replacement movie from one immutable source."""
import json
import hashlib
from pathlib import Path
import os
import subprocess
import time
from tempfile import TemporaryDirectory, TemporaryFile
from app.utils import utils

SOURCE = 'final-cover-source.mp4'
MANIFEST = 'app-cover-video.json'
THAI_OUTRO = Path(__file__).resolve().parents[2] / 'resource' / 'outros' / 'thais-earth.mp4'
THAI_OUTRO_VERSION = 'thais-earth-v1'
THAI_OUTRO_SECONDS = 2
THAI_OUTRO_ENABLED = False


def outro_version(params):
    if THAI_OUTRO_ENABLED and os.environ.get('KPOS_WORKSPACE') == 'th' and params.get('news_finished_work') is True:
        return THAI_OUTRO_VERSION
    return None


def _outro_video(input_index, width, height):
    return [
        f'[{input_index}:V:0]split[tail_bg][tail_fg]',
        f'[tail_bg]scale={width}:{height}:force_original_aspect_ratio=increase,'
        f'crop={width}:{height},boxblur=12:2[bg]',
        f'[tail_fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fg]',
        f'[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,setsar=1,fps=30,'
        f'trim=duration={THAI_OUTRO_SECONDS},setpts=PTS-STARTPTS[outro]',
    ]


def _finished_work_filters(width, height, duration, has_audio):
    lead = 1
    tail = THAI_OUTRO_SECONDS
    # Keep the uploaded video's geometry. Use the outro itself as the backdrop
    # when the native portrait asset cannot fill the canvas without cropping.
    return ';'.join([
        f'[1:v]scale={width}:{height}:force_original_aspect_ratio=decrease,'
        f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,trim=duration={lead},setpts=PTS-STARTPTS[cover]',
        f'[0:V:0]scale={width}:{height},setsar=1,fps=30,setpts=PTS-STARTPTS[body]',
        *_outro_video(2, width, height),
        '[cover][body][outro]concat=n=3:v=1:a=0[v]',
        f'anullsrc=r=48000:cl=stereo,atrim=duration={lead}[lead_audio]',
        ('[0:a:0]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad,'
         if has_audio else 'anullsrc=r=48000:cl=stereo,')
        + f'atrim=duration={duration},asetpts=PTS-STARTPTS[body_audio]',
        f'[2:a:0]aresample=48000,aformat=channel_layouts=stereo,apad,'
        f'atrim=duration={tail},asetpts=PTS-STARTPTS[tail_audio]',
        '[lead_audio][body_audio][tail_audio]concat=n=3:v=0:a=1[audio]',
    ])


def read(folder):
    try:
        return json.loads((Path(folder)/MANIFEST).read_text())
    except (OSError, ValueError):
        return {}


def stamp(path):
    s = path.stat()
    return [s.st_size, s.st_mtime_ns]


def rendered(folder):
    state = read(folder)
    movie = Path(folder)/'final-1.mp4'
    return bool(state.get('cover_id') and movie.is_file() and state.get('movie_stamp') == stamp(movie))


def embedded(folder):
    state = read(folder)
    cover = Path(folder)/'cover.jpg'
    if not rendered(folder) or not cover.is_file():
        return False
    return hashlib.sha256(cover.read_bytes()).hexdigest() == state.get('cover_id')


def _original(folder):
    folder = Path(folder)
    path = folder/SOURCE
    legacy = folder/'app-cover-source.mp4'
    if not path.exists() and legacy.is_file() and not legacy.is_symlink():
        try:
            legacy.replace(path)
        except FileNotFoundError:
            if not path.is_file():raise
    return path


def source(folder):
    folder = Path(folder)
    movie, original = folder/'final-1.mp4', _original(folder)
    if original.is_file() and rendered(folder):
        return original
    return movie


def _fraction(path,duration):
    try:
        values={key:value for line in path.read_text().splitlines() if '=' in line for key,value in [line.split('=',1)]}
        elapsed=float(values.get('out_time_us',values.get('out_time_ms','0')))/1_000_000
        return max(0.,min(1.,elapsed/duration)) if duration>0 else 0.
    except (OSError,ValueError):return 0.


def _encode(command,report,duration,on_progress):
    """Poll FFmpeg's own output timestamp; never estimate from wall-clock time."""
    started=time.monotonic();last=0.
    with TemporaryFile() as errors:
        process=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=errors)
        try:
            while True:
                fraction=max(last,_fraction(report,duration))
                if on_progress and fraction>last:on_progress(fraction)
                last=fraction
                try:process.wait(timeout=.25);break
                except subprocess.TimeoutExpired:
                    if time.monotonic()-started>600:raise subprocess.TimeoutExpired(command,600)
            if process.returncode:
                errors.seek(0)
                raise subprocess.CalledProcessError(process.returncode,command,stderr=errors.read()[-8000:])
            if on_progress:on_progress(1.)
        except BaseException:
            if process.poll() is None:
                process.kill();process.wait()
            raise


def add_generated_outro(movie, params):
    """Finish a newly rendered Thai news movie before it becomes available."""
    if (not THAI_OUTRO_ENABLED or os.environ.get('KPOS_WORKSPACE') != 'th' or getattr(params, 'news_subtitle_only', False)
            or not (params.news_source_url or getattr(params, 'news_manual_upload', False)
                    or getattr(params, 'news_review_id', None))):
        return

    from app.services import material_upload

    movie = Path(movie)
    original = material_upload.mobile_video_metadata(str(movie))
    width, height, duration = original['width'], original['height'], original['duration']
    total = duration + THAI_OUTRO_SECONDS
    filters = [
        f'[0:V:0]setsar=1,fps=30,tpad=stop_mode=clone:stop_duration={duration},'
        f'trim=duration={duration},setpts=PTS-STARTPTS[body]',
        *_outro_video(1, width, height),
        '[body][outro]concat=n=2:v=1:a=0[v]',
        '[0:a:0]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad,'
        f'atrim=duration={duration},asetpts=PTS-STARTPTS[body_audio]',
        '[1:a:0]aresample=48000,aformat=channel_layouts=stereo,apad,'
        f'atrim=duration={THAI_OUTRO_SECONDS},asetpts=PTS-STARTPTS[tail_audio]',
        '[body_audio][tail_audio]concat=n=2:v=0:a=1[audio]',
    ]
    with TemporaryDirectory(prefix='.news-outro-', dir=movie.parent) as directory:
        output = Path(directory) / 'finished.mp4'
        report = Path(directory) / 'progress.txt'
        _encode([utils.get_ffmpeg_binary(), '-nostdin', '-v', 'error', '-y',
                 '-i', str(movie), '-i', str(THAI_OUTRO), '-filter_complex_threads', '2',
                 '-filter_complex', ';'.join(filters), '-map', '[v]', '-map', '[audio]',
                 '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-threads', '2',
                 '-c:a', 'aac', '-b:a', '192k', '-pix_fmt', 'yuv420p', '-t', str(total),
                 '-movflags', '+faststart', '-progress', str(report), '-nostats', str(output)],
                report, total, None)
        final = material_upload.mobile_video_metadata(str(output))
        if abs(final['duration'] - total) > .16:
            raise ValueError('incomplete movie with news outro')
        output.replace(movie)


def _outro_frame(movie, when, crop=""):
    """Decode a tiny luma sample after removing the bars around the inserted logo."""
    filters = f"{crop}scale=32:32,format=gray"
    result = subprocess.run(
        [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-ss", f"{when:.3f}",
         "-i", str(movie), "-map", "0:V:0", "-filter_threads", "1", "-vf", filters,
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-threads", "1", "pipe:1"],
        capture_output=True, check=True, timeout=12,
    )
    return result.stdout


def _has_appended_outro(movie, metadata):
    manifest = read(movie.parent)
    if (manifest.get("outro") == THAI_OUTRO_VERSION
            and manifest.get("movie_stamp") == stamp(movie)):
        return True
    duration = metadata["duration"]
    if duration <= THAI_OUTRO_SECONDS + 1 or not THAI_OUTRO.is_file():
        return False

    from app.services import material_upload

    reference = material_upload.mobile_video_metadata(str(THAI_OUTRO))
    width, height = metadata["width"], metadata["height"]
    fit = min(width / reference["width"], height / reference["height"])
    crop_width = max(2, int(reference["width"] * fit) // 2 * 2)
    crop_height = max(2, int(reference["height"] * fit) // 2 * 2)
    crop = f"crop={crop_width}:{crop_height}:(iw-ow)/2:(ih-oh)/2,"
    for offset in (0.30, 0.85, 1.45):
        original = _outro_frame(THAI_OUTRO, offset)
        ending = _outro_frame(movie, duration - THAI_OUTRO_SECONDS + offset, crop)
        if len(original) != 1024 or len(ending) != 1024:
            return False
        error = sum(abs(a - b) for a, b in zip(original, ending)) / 1024
        if error > 14:
            return False
    return True


def prepare_handoff(movie, cover, output):
    """Export Weixiang's single MP4 with the chosen cover and no house outro."""
    from app.services import material_upload

    movie, output = Path(movie), Path(output)
    original = material_upload.mobile_video_metadata(str(movie))
    has_outro = _has_appended_outro(movie, original)
    duration = original["duration"] - (THAI_OUTRO_SECONDS if has_outro else 0)
    if not cover and not has_outro:
        os.link(movie, output)
        return
    command = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", "-i", str(movie)]
    if cover:
        command += ["-loop", "1", "-i", str(cover), "-filter_complex_threads", "2",
                    "-filter_complex", "[1:v][0:V:0]scale2ref[c][base];[c]setsar=1[cover];"
                    "[base][cover]overlay=0:0:enable='lt(t,0.12)':shortest=1[v]", "-map", "[v]"]
    else:
        command += ["-map", "0:V:0"]
    command += ["-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "2",
                "-pix_fmt", "yuv420p", "-c:a", "aac" if has_outro else "copy"]
    if has_outro:
        command += ["-t", f"{duration:.6f}"]
    report = output.with_suffix(".progress")
    _encode([*command, "-movflags", "+faststart", "-progress", str(report), "-nostats", str(output)],
            report, duration, None)
    after = material_upload.mobile_video_metadata(str(output))
    if output.stat().st_size < 1000 or abs(after["duration"] - duration) > 0.16:
        raise ValueError("incomplete Weixiang handoff video")


def prepare(folder, cover, cover_id, *, on_progress=None):
    """Render before committing. Caller owns lifecycle lock and commits atomically."""
    folder = Path(folder)
    movie = folder/'final-1.mp4'
    original = _original(folder)
    if not original.is_file() or not rendered(folder):
        temporary = folder/'.app-cover-source-new.mp4'
        temporary.unlink(missing_ok=True)
        os.link(movie, temporary)
        temporary.replace(original)
    try:
        # Most requests are flat; retain compatibility with nested request files.
        raw = json.loads((folder/'news-job-request.json').read_text())
        params = raw.get('params') if isinstance(raw.get('params'),dict) else raw
    except (OSError, ValueError):
        params = {}
    from app.services import material_upload
    metadata = material_upload.mobile_video_metadata(str(original))
    overlay = not params.get('news_subtitle_only') and not params.get('news_finished_work')
    add_outro = outro_version(params) is not None
    ffmpeg = utils.get_ffmpeg_binary()
    output = folder/'.app-cover-render.mp4'
    output.unlink(missing_ok=True)
    if on_progress:on_progress(0.)
    with TemporaryDirectory(prefix='.cover-render-', dir=folder) as temp:
        image = Path(temp)/'cover.jpg'; image.write_bytes(cover)
        base = [ffmpeg,'-nostdin','-v','error','-y','-i',str(original),'-loop','1','-i',str(image)]
        if overlay:
            width, height = metadata['width'], metadata['height']
            # Keep the original video as the direct timeline for the overlay.
            filters = (f'[1:v]scale={width}:{height},setsar=1[cover];'
                       "[0:V:0][cover]overlay=0:0:enable='lt(t,0.12)':shortest=1[v]")
            maps = ['-map','[v]','-map','0:a?','-c:a','copy']
        else:
            # The title card is prepended, preserving every original picture/sound.
            # Probe using ffmpeg's bundled ffprobe sibling when available.
            meta = metadata
            width,height = int(meta['width']), int(meta['height'])
            probe = subprocess.run(['ffprobe','-v','error','-select_streams','a:0','-show_entries','stream=index','-of','csv=p=0',str(original)],capture_output=True,check=True,timeout=15)
            has_audio = bool(probe.stdout.strip())
            if add_outro:
                # One encode for the cover, uploaded video, and the outro.
                width += width % 2
                height += height % 2
                base += ['-i', str(THAI_OUTRO), '-filter_complex_threads', '2']
                filters = _finished_work_filters(width, height, metadata['duration'], has_audio)
                maps = ['-map', '[v]', '-map', '[audio]', '-c:a', 'aac', '-b:a', '192k']
            else:
                filters = (f'[1:v]scale={width}:{height}:force_original_aspect_ratio=decrease,'
                           f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,trim=duration=1,setpts=PTS-STARTPTS[c];'
                           '[0:v]setsar=1,fps=30,setpts=PTS-STARTPTS[b];[c][b]concat=n=2:v=1:a=0[v]')
                if has_audio:
                    filters += ';anullsrc=r=48000:cl=stereo,atrim=duration=1[s];[0:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a];[s][a]concat=n=2:v=0:a=1[audio]'
                    maps = ['-map','[v]','-map','[audio]','-c:a','aac','-b:a','128k']
                else:
                    maps = ['-map','[v]']
        try:
            duration = metadata['duration'] + (0 if overlay else 1) + (THAI_OUTRO_SECONDS if add_outro else 0)
            report=Path(temp)/'progress.txt'
            _encode([*base,'-filter_complex',filters,*maps,'-c:v','libx264','-preset','veryfast','-crf','20',
                     '-threads','2','-t',str(duration),'-pix_fmt','yuv420p','-movflags','+faststart',
                     '-progress',str(report),'-nostats',str(output)],report,duration,on_progress)
            from app.services import material_upload
            after = material_upload.mobile_video_metadata(str(output))
            if output.stat().st_size < 1000 or abs(after['duration'] - duration) > .16:
                raise ValueError('incomplete cover movie')
            return output
        except BaseException:
            output.unlink(missing_ok=True)
            raise
