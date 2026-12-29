# Standard library imports
from pathlib import Path
from typing import Optional

# Local imports
from fetchly.domain.enums import MediaKind
from fetchly.extractors.config import extractors_settings
from fetchly.extractors.models import MediaItem
from fetchly.extractors.probe import probe_video
from fetchly.extractors.process import run_process


async def build_slideshow(
    photos: list[Path],
    audio: Path,
    *,
    max_seconds: int,
    timeout_seconds: float,
) -> Optional[MediaItem]:
    """Make one video of the photos with the audio as its sound, the way the
    app plays the post.

    The video lasts as long as the audio (at least one round of the photos, at
    most `max_seconds`); photos and sound repeat to fill it. None = ffmpeg
    could not make it.
    """
    first = await probe_video(photos[0], timeout_seconds)
    sound = await probe_video(audio, timeout_seconds)
    if not first.width or not first.height:
        return None

    width, height = _frame_size(first.width, first.height)
    round_seconds = len(photos) * extractors_settings.slide_seconds
    seconds = min(max(sound.duration or 0, round_seconds), max_seconds)
    target = audio.with_name("slideshow.mp4")
    # One silent round of the photos, deleted once the slideshow is built
    one_round = audio.with_name("round.mp4")

    # Two steps, so the round is encoded once however long the sound is
    # First one round of the photos without sound
    # Each photo is decoded once and its frame repeated
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    for photo in photos:
        command += ["-i", str(photo)]

    command += [
        "-filter_complex", _filter(len(photos), width, height),
        "-map", "[v]",
        "-frames:v", str(round_seconds * extractors_settings.slideshow_fps),
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
        "-pix_fmt", "yuv420p",
        str(one_round),
    ]  # fmt: skip

    output = await run_process(command, timeout_seconds)
    if output.returncode != 0 or not one_round.is_file():
        return None

    # Then the round and the sound, each repeated, cut at the wanted length
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-y",
        "-stream_loop", "-1", "-i", str(one_round),
        "-stream_loop", "-1", "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0", "-t", str(seconds),
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart",
        str(target),
    ]  # fmt: skip

    output = await run_process(command, timeout_seconds)
    one_round.unlink(missing_ok=True)
    if output.returncode != 0 or not target.is_file():
        return None

    return MediaItem(
        kind=MediaKind.VIDEO,
        path=target,
        width=width,
        height=height,
        duration=seconds,
    )


def _frame_size(width: int, height: int) -> tuple[int, int]:
    """Size of the first photo within the longest side, even as H.264 needs."""
    scale = min(1, extractors_settings.slideshow_max_side / max(width, height))

    return max(2, round(width * scale / 2) * 2), max(
        2, round(height * scale / 2) * 2
    )


def _filter(count: int, width: int, height: int) -> str:
    """Every photo fitted into the frame on black, shown in turn."""
    frames = (
        extractors_settings.slide_seconds * extractors_settings.slideshow_fps
    )
    fit = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
        # The one frame of the photo, repeated for the time of its slide
        f"loop=loop={frames - 1}:size=1:start=0,"
        f"setpts=N/({extractors_settings.slideshow_fps}*TB),fps={extractors_settings.slideshow_fps}"
    )
    slides = "".join(f"[{index}:v]{fit}[s{index}];" for index in range(count))
    inputs = "".join(f"[s{index}]" for index in range(count))

    return f"{slides}{inputs}concat=n={count}:v=1:a=0[v]"
