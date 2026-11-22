from pathlib import Path


def make_cues(segments, max_chars: int = 44, max_seconds: float = 3.0) -> list[dict]:
    """Group word timestamps into short, non-overlapping subtitle phrases."""
    cues = []
    for segment in segments:
        words = list(segment.words or [])
        if not words:
            # Missing word alignment: proportionally estimate timings for short phrases.
            text = segment.text.strip()
            tokens = text.split()
            duration = float(segment.end) - float(segment.start)
            if duration <= 0:
                continue
            char_budget = min(max_chars, max(1, int(sum(map(len, tokens)) * max_seconds / duration)))
            chunks, chunk = [], ""
            for token in tokens:
                candidate = f"{chunk} {token}".strip()
                if chunk and len(candidate) > char_budget:
                    chunks.append(chunk)
                    chunk = token
                else:
                    chunk = candidate
            if chunk:
                chunks.append(chunk)
            total = sum(len(part) for part in chunks)
            start = float(segment.start)
            for part in chunks:
                end = start + duration * len(part) / total
                cues.append(dict(start=start, end=min(end, start + max_seconds), text=part))
                start = end
            continue
        start, end, text = None, 0.0, ""
        for word in words:
            value = word.word
            if text and (len(text + value) > max_chars or word.end - start > max_seconds):
                cues.append(dict(start=start, end=end, text=text.strip()))
                start, text = None, ""
            if start is None:
                start = float(word.start)
            text += value
            end = float(word.end)
            if text.rstrip().endswith((".", "!", "?", "…")):
                cues.append(dict(start=start, end=end, text=text.strip()))
                start, text = None, ""
        if text.strip():
            cues.append(dict(start=start, end=end, text=text.strip()))
    result = []
    for cue in sorted(cues, key=lambda c: c["start"]):
        cue["start"] = max(0.0, cue["start"], result[-1]["end"] if result else 0.0)
        if cue["end"] > cue["start"] and cue["text"]:
            result.append(cue)
    return result


class Transcriber:
    def __init__(self, model: str, threads: int, language: str | None):
        self.model_name = model
        self.threads = threads
        self.language = language
        self.model = None

    def load(self):
        if self.model is None:
            from faster_whisper import WhisperModel
            self.model = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=self.threads,
                                      download_root=".cache/whisper")

    def transcribe(self, video: Path) -> tuple[list[dict], str]:
        self.load()
        segments, info = self.model.transcribe(str(video), language=self.language, beam_size=5,
                                                word_timestamps=True, vad_filter=True,
                                                condition_on_previous_text=False)
        return make_cues(segments), info.language
