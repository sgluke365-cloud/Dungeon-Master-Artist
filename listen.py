"""Listening worker for the Illustrated Dungeon Master: turns the player's speech into text, on this computer.

It uses NVIDIA's Parakeet TDT 0.6B v2 model through sherpa-onnx. web.py starts it with the
voice Python (voice/env), which setup-voice.sh creates. You don't run it yourself, except to test it:

    voice/env/bin/python listen.py --test some.wav

Protocol on stdin/stdout: a JSON line {"bytes": N} followed by N bytes of WAV audio
(mono, 16-bit). Each reply is one JSON line: {"ok": true, "text": "..."} or {"ok": false, "error": "..."}.
"""
import io
import json
import os
import sys
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL_DIR = HERE / "voice" / "ears" / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
FILES = ["encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"]


def read_wav(data: bytes):
    import numpy as np
    with wave.open(io.BytesIO(data)) as w:
        if w.getsampwidth() != 2:
            raise ValueError("expected 16-bit audio")
        rate, channels = w.getframerate(), w.getnchannels()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    return pcm, rate


class Ears:
    def __init__(self):
        import sherpa_onnx
        m = MODEL_DIR
        self.rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(m / FILES[0]), decoder=str(m / FILES[1]), joiner=str(m / FILES[2]),
            tokens=str(m / FILES[3]), num_threads=max(1, min(4, (os.cpu_count() or 2) // 2)),
            model_type="nemo_transducer")

    def hear(self, wav: bytes) -> str:
        samples, rate = read_wav(wav)
        if len(samples) < rate // 5:  # under 0.2 s: nothing worth hearing
            return ""
        stream = self.rec.create_stream()
        stream.accept_waveform(rate, samples)
        self.rec.decode_stream(stream)
        return stream.result.text.strip()


def serve() -> None:
    # Keep stdout for the protocol only: anything a library prints goes to stderr instead.
    proto = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    stdin = sys.stdin.buffer

    def reply(obj: dict) -> None:
        proto.write((json.dumps(obj) + "\n").encode("utf-8"))
        proto.flush()

    try:
        ears = Ears()
    except Exception as e:  # missing model files, broken install, ...
        reply({"ok": False, "error": f"Speech recognition couldn't start: {e}"})
        return
    reply({"ok": True, "ready": True})
    while True:
        line = stdin.readline()
        if not line:
            break
        if not line.strip():
            continue
        try:
            size = int(json.loads(line).get("bytes", 0))
            data = stdin.read(size)
            reply({"ok": True, "text": ears.hear(data)})
        except Exception as e:
            reply({"ok": False, "error": str(e)})


def test(path: str) -> None:
    start = time.time()
    ears = Ears()
    loaded = time.time() - start
    if path:
        start = time.time()
        text = ears.hear(Path(path).read_bytes())
        print(f"Heard: {text!r} in {time.time() - start:.2f} s (model loaded in {loaded:.1f} s).")
    else:
        print(f"Listening works (model loaded in {loaded:.1f} s).")


if __name__ == "__main__":
    if "--test" in sys.argv:
        rest = [a for a in sys.argv[1:] if a != "--test"]
        test(rest[0] if rest else "")
    else:
        serve()
