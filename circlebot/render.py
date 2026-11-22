import math
import hashlib
import re
import subprocess
import textwrap
from pathlib import Path

import av
import imageio_ffmpeg

SIZE = 512
FONTS = {"sans": "DejaVu Sans", "serif": "DejaVu Serif", "mono": "DejaVu Sans Mono"}
COLORS = {"white": "&H00FFFFFF", "yellow": "&H0040DEFF", "cyan": "&H00FFEB65"}
# Anchor, horizontal position, vertical position, conservative wrap width.
POSITIONS = {"top": (8,256,104,19), "center": (5,256,256,22),
             "bottom": (2,256,407,19), "left": (4,50,256,18), "right": (6,462,256,18)}
MONEY = re.compile(r"\b(?:деньг(?:и|ам|ами|ах)|денег|деньгах|рубл(?:ь|я|ю|ём|ем|е|и|ей|ям|ями|ях))\b", re.I)
TIME = re.compile(r"\b(?:время|времен(?:и|ем|а|ам|ами|ах)|час(?:а|ы|ов)?|минут(?:а|у|ы|ой|е|ах|ами)?)\b", re.I)
# Portable vector emoji drawn by libass even on hosts without an emoji font.
DISC = "m 10 0 b 16 0 20 4 20 10 b 20 16 16 20 10 20 b 4 20 0 16 0 10 b 0 4 4 0 10 0"
COIN = r"{\p1\c&H20CFFF&}" + DISC + r"{\p0} "
CLOCK = r"{\p1\c&HFFFFFF&}" + DISC + r"{\p0} "

def emoji_events(text, x, y, timing):
    icons = []
    if MONEY.search(text):
        icons.append((COIN, "₽"))
    if TIME.search(text):
        icons.append((CLOCK, "◷"))
    events = []
    for i, (disc, mark) in enumerate(icons):
        left = x + 24 * i - 12 * len(icons)
        base = rf"{{\an7\pos({left},{y})\bord1\shad0}}"
        events.append(f"Dialogue: 1,{timing},Default,,0,0,0,,{base}{disc}")
        label = rf"{{\an5\pos({left+10},{y+10})\fnDejaVu Sans\fs18\bord0\shad0\c&H202020&}}"
        events.append(f"Dialogue: 2,{timing},Default,,0,0,0,,{label}{mark}")
    return events


def ass_time(seconds: float) -> str:
    centiseconds = max(0, int(seconds * 100))
    return f"{centiseconds // 360000}:{centiseconds // 6000 % 60:02d}:{centiseconds // 100 % 60:02d}.{centiseconds % 100:02d}"


def subtitle_text(text: str, width=28) -> str:
    # Do not interpret recognized speech as ASS formatting/control sequences.
    clean = " ".join(text.replace("\\", "＼").replace("{", "（").replace("}", "）").split())
    lines = textwrap.wrap(clean, width=width, break_long_words=True, break_on_hyphens=False)
    return "\\N".join(lines)


def write_ass(path: Path, cues: list[dict], duration: float, style=None):
    style = style or {}
    font = FONTS[style.get("font", "sans")]
    color = COLORS[style.get("color", "white")]
    anchor, x, y, width = POSITIONS[style.get("position", "bottom")]
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 512
PlayResY: 512
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,25,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,80,80,105,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    header = header.replace("Default,DejaVu Sans,25,&H00FFFFFF", f"Default,{font},25,{color}")
    events = []
    for cue in cues:
        start = max(0.12, float(cue["start"]))
        end = min(float(cue["end"]), max(0, duration - 0.22))
        text = subtitle_text(cue["text"], width)
        if end > start and text:
            timing = f"{ass_time(start)},{ass_time(end)}"
            position = rf"{{\an{anchor}\pos({x},{y})}}"
            events.append(f"Dialogue: 0,{timing},Default,,0,0,0,,{position}{text}")
            if style.get("emoji", True):
                icon_x = min(430, max(82, x))
                icon_y = y + 6 if anchor == 2 else y - 26 if anchor == 8 else y - 75
                events.extend(emoji_events(cue["text"], icon_x, icon_y, timing))
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def render_note(folder: Path, cues: list[dict], style=None) -> tuple[Path, int]:
    folder = folder.resolve()
    source = folder / "video.mp4"
    with av.open(str(source)) as video:
        duration = float(video.duration / av.time_base) if video.duration else 0
    if not 0 < duration <= 61:
        raise ValueError("Unsupported video duration")
    script = folder / ("styled.ass" if style is not None else "captions.ass")
    write_ass(script, cues, duration, style)
    content = script.read_bytes()
    digest = hashlib.sha256(content).hexdigest()[:16]
    stamp = folder / "subtitled.sha256"
    output = folder / (f"subtitled-{digest}.mp4" if style is not None else "subtitled.mp4")
    if output.exists() and (style is not None or stamp.exists() and stamp.read_text() == digest):
        return output, min(60, math.ceil(duration))
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    filters = f"scale=512:512:force_original_aspect_ratio=increase,crop=512:512,setsar=1,subtitles={script.name}"
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", "video.mp4",
               "-map", "0:v:0", "-map", "0:a:0?", "-vf", filters,
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
               "-profile:v", "main", "-level", "3.1", "-r", "30", "-threads", "2",
               "-c:a", "aac", "-b:a", "96k", "-ac", "1", "-movflags", "+faststart", "-t", "60",
               "subtitled.tmp.mp4"]
    try:
        subprocess.run(command, cwd=folder, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)
        (folder / "subtitled.tmp.mp4").replace(output)
        if style is None:
            stamp.write_text(digest)
    finally:
        (folder / "subtitled.tmp.mp4").unlink(missing_ok=True)
    return output, min(60, math.ceil(duration))
