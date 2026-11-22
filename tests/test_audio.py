import math
import struct
import wave

from faster_whisper.audio import decode_audio


def test_actual_audio_decoder_compatibility(tmp_path):
    """Exercise the dependency boundary that broke with PyAV 19."""
    source = tmp_path / "tone.wav"
    samples = [int(4000 * math.sin(index * 0.09)) for index in range(16000)]
    with wave.open(str(source), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    decoded = decode_audio(str(source), sampling_rate=16000)
    assert decoded.shape == (16000,)
    assert 0.1 < float(abs(decoded).max()) < 0.2
