"""Native FFmpeg encoding for the existing news layout, with bounded progress."""
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

import numpy as np
from PIL import Image

from app.utils import utils


def run_encoder(arguments, duration, progress=None):
    with tempfile.TemporaryDirectory(prefix="news-encode-") as directory:
        status = Path(directory) / "progress.txt"
        with (Path(directory) / "stderr.txt").open("w+") as errors:
            command = [utils.get_ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                       "-progress", str(status), "-nostats", *arguments]
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errors)
            started, reported = time.monotonic(), -1.0
            try:
                while process.poll() is None:
                    if time.monotonic() - started > max(120, duration * 5):
                        raise TimeoutError("新闻画面编码超过等待上限。")
                    if progress and status.exists():
                        matches = re.findall(r"out_time_us=(\d+)", status.read_text(errors="replace"))
                        if matches:
                            fraction = min(0.99, int(matches[-1]) / 1_000_000 / duration)
                            if fraction >= reported + 0.01:
                                progress(fraction)
                                reported = fraction
                    time.sleep(0.2)
                if process.returncode:
                    errors.seek(0)
                    raise RuntimeError("FFmpeg news encode failed: " + errors.read()[-1200:])
                if progress:
                    progress(1.0)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)


def render_photo_timeline(timeline, destination, threads=4, progress=None):
    """Preserve the fixed card, 8-second easing/pan and 0.55s smooth dissolves."""
    fps = 30
    crf = "17" if timeline.prefer_full_footage else "20"
    resampling = ":flags=lanczos" if timeline.prefer_full_footage else ""
    target = Path(destination)
    with tempfile.TemporaryDirectory(prefix="native-photos-", dir=target.parent) as directory:
        folder = Path(directory)
        Image.fromarray(timeline.base).save(folder / "base.png")
        arguments = ["-framerate", str(fps), "-i", str(folder / "base.png")]
        filters = [f"[0:v]loop=loop=-1:size=1:start=0,setpts=N/({fps}*TB),format=rgb24[base]"]
        width, height = timeline.photos[0].size
        for index, (kind, identity) in enumerate(timeline.scenes):
            seconds = timeline.scene_durations[index]
            if kind == "video":
                arguments += ["-ss", str(timeline.video_start(index)), "-i", str(timeline.video_clip(index).filename)]
                if timeline.preserve_photo_edges:
                    geometry = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2{resampling},"
                                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
                else:
                    geometry = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
                filters.append(
                    f"[{index+1}:v]setpts=PTS-STARTPTS,{geometry},fps={fps},tpad=stop_mode=clone:stop_duration=0.04,"
                    f"trim=duration={seconds:.9f},settb=1/{fps},setsar=1,format=gbrp[p{index}]")
                continue
            photo = timeline.photos[identity]
            photo.save(folder / f"photo-{index}.png")
            arguments += ["-framerate", str(fps), "-i", str(folder / f"photo-{index}.png")]
            count = math.ceil(seconds * fps)
            if timeline.preserve_photo_edges:
                filters.append(f"[{index+1}:v]loop=loop=-1:size=1:start=0,trim=end_frame={count},"
                               f"setpts=N/({fps}*TB),settb=1/{fps},setsar=1,format=gbrp[p{index}]")
                continue
            # zoompan rounds its crop position/size to integer pixels, which
            # makes slow moves shudder. Perspective interpolates fractional
            # source coordinates while keeping the template completely fixed.
            phase = f"mod(max(0,on-1)/{fps}/{min(timeline.segment, 8.0):.9f},2)"
            triangle = f"if(lte({phase},1),{phase},2-({phase}))"
            smooth = f"(({triangle})*({triangle})*(3-2*({triangle})))"
            direction = 1 if identity % 2 == 0 else -1
            zoom_progress = smooth if identity % 2 == 0 else f"1-({smooth})"
            zoom = f"(1.08+0.12*({zoom_progress}))"
            x = f"((W-W/{zoom})*(0.5+{direction}*(({smooth})-0.5)*0.8))"
            y = f"((H-H/{zoom})/2)"
            right, bottom = f"({x}+W/{zoom})", f"({y}+H/{zoom})"
            filters.append(
                f"[{index+1}:v]loop=loop=-1:size=1:start=0,trim=end_frame={count},"
                f"setpts=N/({fps}*TB),settb=1/{fps},setsar=1,format=gbrp,"
                f"perspective=x0='{x}':y0='{y}':x1='{right}':y1='{y}':"
                f"x2='{x}':y2='{bottom}':x3='{right}':y3='{bottom}':"
                f"sense=source:eval=frame:interpolation=linear,fps={fps},settb=1/{fps}[p{index}]"
            )
        current = "p0"
        for index in range(1, len(timeline.scenes)):
            out = f"blend{index}"
            if timeline.transition:
                filters.append(f"[{current}][p{index}]xfade=transition=custom:duration={timeline.transition:.9f}:"
                               f"offset={timeline.scene_starts[index]:.9f}:expr='A*(P*P*(3-2*P))+B*(1-P*P*(3-2*P))'[{out}]")
            else:
                filters.append(f"[{current}][p{index}]concat=n=2:v=1:a=0[{out}]")
            current = out
        left, top, _, _ = timeline.box
        filters.append(f"[base][{current}]overlay=x={left}:y={top}:shortest=1,format=yuv420p[out]")
        temporary = folder / "encoded.mp4"
        arguments += ["-filter_complex_threads", str(threads or 4), "-filter_complex", ";".join(filters),
                      "-map", "[out]", "-an", "-t", str(timeline.duration), "-r", str(fps),
                      "-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-pix_fmt", "yuv420p",
                      "-threads", str(threads or 4), "-movflags", "+faststart", str(temporary)]
        run_encoder(arguments, timeline.duration, progress)
        os.replace(temporary, destination)


def encode_final(video_path, audio_clip, text_clips, destination, threads=4, cover=None, progress=None, *, crf=20):
    """Encode the same pre-rendered subtitle pixels without per-frame Python composition."""
    target = Path(destination)
    with tempfile.TemporaryDirectory(prefix="native-final-", dir=target.parent) as directory:
        folder = Path(directory)
        audio = folder / "mix.wav"
        audio_clip.write_audiofile(str(audio), fps=int(audio_clip.fps or 44100), codec="pcm_s16le", logger=None)
        arguments = ["-i", str(video_path), "-i", str(audio)]
        filters, current = ["[0:v]setpts=PTS-STARTPTS[base]"], "base"
        width, height = 1080, 1920
        for index, clip in enumerate(text_clips):
            frame = np.clip(clip.get_frame(0), 0, 255).astype(np.uint8)
            alpha = (np.clip(clip.mask.get_frame(0), 0, 1) * 255).astype(np.uint8) if clip.mask is not None else np.full(frame.shape[:2], 255, dtype=np.uint8)
            image = folder / f"caption-{index}.png"
            Image.fromarray(np.dstack([frame[:, :, :3], alpha])).save(image)
            arguments += ["-i", str(image)]
            x, y = clip.pos(0)
            x = (width - clip.w) / 2 if x == "center" else x
            y = (height - clip.h) / 2 if y == "center" else y
            if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                raise ValueError("Unsupported subtitle placement")
            out = f"caption{index}"
            filters.append(f"[{current}][{index+2}:v]overlay=x={round(x)}:y={round(y)}:"
                           f"enable='gte(t,{clip.start:.9f})*lt(t,{clip.end:.9f})':eof_action=repeat[{out}]")
            current = out
        embedded = bool(cover and Path(cover).is_file())
        if embedded:
            from app.services.news import NEWS_COVER_FRAME_SECONDS
            arguments += ["-i", str(cover)]
            index = len(text_clips) + 2
            filters.append(f"[{index}:v]scale={width}:{height}[cover]")
            filters.append(f"[{current}][cover]overlay=0:0:enable='lt(t,{NEWS_COVER_FRAME_SECONDS})':eof_action=repeat[covered]")
            current = "covered"
        temporary = folder / "encoded.mp4"
        arguments += ["-filter_complex_threads", "1", "-filter_complex", ";".join(filters),
                      "-map", f"[{current}]", "-map", "1:a:0", "-t", str(audio_clip.duration),
                      "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                      "-threads", str(threads or 4), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(temporary)]
        run_encoder(arguments, audio_clip.duration, progress)
        os.replace(temporary, destination)
        return embedded
