"""Narration worker for the Illustrated Dungeon Master: turns text into speech with Kokoro.

web.py starts this with the narration Python (voice/env), which setup-voice.sh creates,
because Kokoro needs Python 3.10 or newer and its own packages. You don't run it yourself,
except to test it:

    voice/env/bin/python voice.py --test

Protocol on stdin/stdout: one JSON request per line, {"text": ..., "voice": ..., "speed": ...}.
Each reply is one JSON line, {"ok": true, "bytes": N} followed by N bytes of WAV audio,
or {"ok": false, "error": "..."}. A voice may be a blend of two, written "af_sarah+af_nicole".
"""
import io
import json
import os
import sys
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
VOICE_DIR = HERE / "voice"
MODEL = VOICE_DIR / "kokoro-v1.0.onnx"
VOICES = VOICE_DIR / "voices-v1.0.bin"


def to_wav(samples, rate: int) -> bytes:
    import numpy as np
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


class Voice:
    def __init__(self):
        from kokoro_onnx import Kokoro
        self.kokoro = Kokoro(str(MODEL), str(VOICES))
        self.names = set(self.kokoro.get_voices())
        self.styles = {}

    def style(self, voice: str):
        """A voice name, or the average of two voices for a blend."""
        parts = voice.split("+")
        if len(parts) == 1 or any(p not in self.names for p in parts):
            return parts[0] if parts[0] in self.names else "af_heart"
        if voice not in self.styles:
            import numpy as np
            mix = sum(self.kokoro.get_voice_style(p) for p in parts) / len(parts)
            self.styles[voice] = mix.astype(np.float32)
        return self.styles[voice]

    def speak(self, text: str, voice: str = "af_heart", speed: float = 1.0) -> bytes:
        lang = "en-gb" if voice.startswith("b") else "en-us"
        speed = min(2.0, max(0.5, float(speed)))
        samples, rate = self.kokoro.create(text, voice=self.style(voice), speed=speed, lang=lang)
        return to_wav(samples, rate)


def serve() -> None:
    # Keep stdout for the protocol only: anything a library prints goes to stderr instead.
    proto = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)

    def reply(obj: dict, data: bytes = b"") -> None:
        proto.write((json.dumps(obj) + "\n").encode("utf-8") + data)
        proto.flush()

    try:
        voice = Voice()
    except Exception as e:  # missing model files, broken install, ...
        reply({"ok": False, "error": f"Kokoro couldn't start: {e}"})
        return
    reply({"ok": True, "ready": True})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            text = str(req.get("text", "")).strip()[:1200]
            if not text:
                raise ValueError("nothing to say")
            wav = voice.speak(text, str(req.get("voice") or "af_heart"), req.get("speed", 1.0))
            reply({"ok": True, "bytes": len(wav)}, wav)
        except Exception as e:
            reply({"ok": False, "error": str(e)})


def test() -> None:
    start = time.time()
    voice = Voice()
    loaded = time.time() - start
    start = time.time()
    wav = voice.speak("The lantern flickers, and somewhere below, a door creaks open.", "bm_fable")
    seconds = (len(wav) - 44) / 2 / 24000
    print(f"Narration works: {seconds:.1f} s of speech in {time.time() - start:.1f} s "
          f"(model loaded in {loaded:.1f} s).")


if __name__ == "__main__":
    test() if "--test" in sys.argv else serve()
