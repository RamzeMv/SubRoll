import shutil
import struct
import subprocess

import av
import imageio_ffmpeg
import numpy as np
import pytest

from circlebot.render import ass_time, render_note, subtitle_text, write_ass


@pytest.mark.parametrize(("seconds", "expected"), [
    (-1, "0:00:00.00"), (0, "0:00:00.00"), (.12, "0:00:00.12"),
    (1.239, "0:00:01.23"), (61.25, "0:01:01.25"), (3661.25, "1:01:01.25"),
])
def test_ass_timestamp_formatting(seconds, expected):
    assert ass_time(seconds) == expected


def test_ass_literals_cannot_override_formatting_or_inject_events(tmp_path):
    dangerous = "{\\an8}test\\N{\\p1}\\h\nDialogue: 0,0,9,Default,,0,0,0,,injected"
    rendered = subtitle_text(dangerous)
    assert "{" not in rendered and "}" not in rendered
    assert "\\an8" not in rendered and "\\p1" not in rendered and "\\h" not in rendered
    assert "\n" not in rendered
    assert "＼an8" in rendered
    path = tmp_path / "captions.ass"
    write_ass(path, [{"start": 0, "end": 1, "text": dangerous}], duration=1.5)
    events = [line for line in path.read_text().splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 1
    assert events[0].startswith("Dialogue: 0,0:00:00.12,0:00:01.00,")


def test_ass_leaves_first_and_last_frames_clean(tmp_path):
    path = tmp_path / "captions.ass"
    write_ass(path, [
        {"start": -1, "end": 2, "text": "Вся запись"},
        {"start": 0, "end": .1, "text": "Слишком рано"},
        {"start": 1.4, "end": 2, "text": "Слишком поздно"},
    ], duration=1.5)
    events = [line for line in path.read_text().splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 1
    assert events[0].startswith("Dialogue: 0,0:00:00.12,0:00:01.28,")
    assert "Вся запись" in events[0]


def test_subtitle_wraps_long_text_without_executable_control_sequences():
    rendered = subtitle_text("оченьдлинноеслово" * 5)
    assert "\\N" in rendered
    assert all(len(line) <= 28 for line in rendered.split("\\N"))
    assert subtitle_text("  Первая\n\tвторая  ") == "Первая вторая"


@pytest.fixture(scope="module")
def rendered_pair(tmp_path_factory):
    root = tmp_path_factory.mktemp("native-render")
    source = root / "video.mp4"
    subprocess.run([
        imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "lavfi", "-i", "testsrc=size=640x480:rate=30:duration=1.5",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "2", "-c:a", "aac", "-shortest", str(source),
    ], check=True, capture_output=True, timeout=60)
    with_text = root / "with-text"
    baseline = root / "baseline"
    with_text.mkdir()
    baseline.mkdir()
    for folder in [with_text, baseline]:
        shutil.copyfile(source, folder / "video.mp4")
    cues = [{"start": 0, "end": 1.5, "text": "Проверка субтитров"}]
    output, duration = render_note(with_text, cues)
    baseline_output, _ = render_note(baseline, [])
    return source, with_text, output, baseline_output, cues, duration


def test_render_produces_telegram_compatible_square_h264_aac_without_duration_drift(rendered_pair):
    source, folder, output, _, _, duration = rendered_pair
    assert output == folder / "subtitled.mp4"
    assert duration == 2
    with av.open(str(output)) as video, av.open(str(source)) as original:
        picture = video.streams.video[0]
        assert (picture.width, picture.height) == (512, 512)
        assert picture.codec_context.name == "h264"
        assert picture.codec_context.format.name == "yuv420p"
        assert picture.average_rate == 30
        audio = video.streams.audio[0]
        assert audio.codec_context.name == "aac"
        assert audio.codec_context.channels == 1
        assert video.duration / av.time_base == pytest.approx(original.duration / av.time_base, abs=.05)
    assert not (folder / "subtitled.tmp.mp4").exists()


def test_render_uses_faststart_mp4_atoms(rendered_pair):
    content = rendered_pair[2].read_bytes()
    atoms = []
    position = 0
    while position + 8 <= len(content):
        size, kind = struct.unpack_from(">I4s", content, position)
        if size == 1:
            size = struct.unpack_from(">Q", content, position + 8)[0]
        elif size == 0:
            size = len(content) - position
        assert size >= 8
        atoms.append(kind)
        position += size
    assert position == len(content)
    assert atoms.index(b"moov") < atoms.index(b"mdat")


def test_styled_render_draws_keyword_icons_and_reuses_matching_style(rendered_pair):
    _, folder, _, _, _, _ = rendered_pair
    cues = [{"start": 0, "end": 1.5, "text": "Деньги и время"}]
    style = dict(font="mono", color="yellow", position="top", emoji=True)
    decorated, _ = render_note(folder, cues, style)
    plain, _ = render_note(folder, cues, dict(style, emoji=False))
    assert decorated != plain
    diff = np.abs(frames(decorated)[20].astype(float) - frames(plain)[20])
    assert diff[76:101, 230:280].mean() > 10
    assert render_note(folder, cues, style)[0] == decorated


def frames(path):
    with av.open(str(path)) as container:
        return [frame.to_ndarray(format="rgb24") for frame in container.decode(video=0)]


def test_subtitles_are_visible_in_lower_video_and_absent_at_first_and_last_frame(rendered_pair):
    with_text, baseline = frames(rendered_pair[2]), frames(rendered_pair[3])
    assert len(with_text) == len(baseline) == 45
    differences = [np.abs(a.astype(np.int16) - b.astype(np.int16)) for a, b in zip(with_text, baseline)]
    # The middle phrase occupies the lower portion inside the circular crop.
    middle = differences[20]
    lower = float(middle[340:420, 80:432].mean())
    upper = float(middle[40:200, 80:432].mean())
    assert lower > 3
    assert lower > upper * 3
    # Compression can differ slightly outside the subtitle interval.
    assert float(differences[0].mean()) < 2
    assert float(differences[-1].mean()) < 2
    assert float(differences[0][340:420, 80:432].mean()) < lower / 3
    assert float(differences[-1][340:420, 80:432].mean()) < lower / 3


def test_render_reuses_cached_result_without_running_ffmpeg(rendered_pair, monkeypatch):
    _, folder, output, _, cues, expected_duration = rendered_pair
    timestamp = output.stat().st_mtime_ns
    def forbidden(*args, **kwargs):
        raise AssertionError("Cached rendering must not start FFmpeg")
    monkeypatch.setattr("circlebot.render.subprocess.run", forbidden)
    cached, duration = render_note(folder, cues)
    assert cached == output
    assert duration == expected_duration
    assert output.stat().st_mtime_ns == timestamp
    assert not (folder / "subtitled.tmp.mp4").exists()


def test_render_cleans_partial_output_after_ffmpeg_failure(rendered_pair, tmp_path, monkeypatch):
    shutil.copyfile(rendered_pair[0], tmp_path / "video.mp4")
    def fail(command, *, cwd, **kwargs):
        (cwd / "subtitled.tmp.mp4").write_bytes(b"incomplete")
        raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr("circlebot.render.subprocess.run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        render_note(tmp_path, rendered_pair[4])
    assert not (tmp_path / "subtitled.tmp.mp4").exists()
    assert not (tmp_path / "subtitled.mp4").exists()
