#!/usr/bin/env python3
"""Story Pictures: pictures of a story, where the characters and places look the same every time.

It draws with FLUX.2 [klein] on Cloudflare Workers AI. Each character and place gets a fixed
description and a reference picture, drawn once. Every scene is then drawn from up to four of
those reference pictures, so faces, clothes and places stay the same from picture to picture.

Standard library only, Python 3.9+.

    python3 storypictures.py setup      save your Cloudflare account ID and API token (once)
    python3 storypictures.py test       draw one picture, to check it works
    python3 storypictures.py demo       draw a short three-picture story with two characters
    python3 storypictures.py status     is it set up, and how many pictures today
    python3 storypictures.py forget     remove the saved token from this Mac
    python3 storypictures.py --version

Dungeon Master Artist imports this file and calls draw(). See README.md, "How the pictures work".
"""
from __future__ import annotations

# Raise on every update and add a CHANGELOG.md entry (MAJOR.MINOR.PATCH).
__version__ = "1.0.0"
# Raise when draw(), the look book or the settings change in a way apps must know about.
API_VERSION = 1

import argparse
import base64
import getpass
import hashlib
import html
import json
import os
import random
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent

# --------------------------------------------------------------------------- settings

API_BASE = os.environ.get("STORY_PICTURES_API") or "https://api.cloudflare.com/client/v4"
FREE_NEURONS = 10_000  # Cloudflare's free daily allowance, reset at midnight UTC

# Prices from https://developers.cloudflare.com/workers-ai/models/flux-2-klein-4b/
# ($0.000287 per output 512x512 tile, $0.000059 per input tile, $0.011 per 1,000 neurons).
MODELS = {
    "flux-2-klein-4b": {"id": "@cf/black-forest-labs/flux-2-klein-4b",
                        "label": "FLUX.2 [klein] 4B: fast, about 100 free pictures a day",
                        "out_tile": 26.1, "in_tile": 5.4},
    "flux-2-klein-9b": {"id": "@cf/black-forest-labs/flux-2-klein-9b",
                        "label": "FLUX.2 [klein] 9B: sharper, slower, fewer free pictures",
                        "out_tile": None, "in_tile": None},
}
DEFAULT_MODEL = "flux-2-klein-4b"

# The art style of an adventure. A look book can also hold its own words instead of a key.
STYLES = {
    "storybook": ("Painted storybook",
                  "painterly fantasy storybook illustration, rich warm colours, soft dramatic light, "
                  "fine brushwork"),
    "dark": ("Dark oil painting",
             "dark fantasy oil painting, moody chiaroscuro lighting, muted earthy palette, "
             "textured brushstrokes"),
    "ink": ("Ink and watercolour",
            "ink and watercolour illustration, loose expressive linework, gentle washes of colour, "
            "paper texture"),
    "anime": ("Anime", "detailed anime illustration, clean line art, vivid cel shading, "
                       "cinematic lighting"),
    "film": ("Cinematic film still", "cinematic film still, realistic, natural light, "
                                     "shallow depth of field, 35mm"),
}
DEFAULT_STYLE = "storybook"

# Sizes. Reference pictures must be smaller than 512x512 to be sent back in, so they're drawn
# that size to begin with (no resizing needed). Scenes are wide, to fit a story screen.
SCENE_SIZE = (1024, 512)
PORTRAIT_SIZE = (400, 496)
PLACE_SIZE = (496, 368)
MAX_REFS = 4  # FLUX.2 [klein] on Workers AI takes up to four reference pictures


def config_dir() -> Path:
    return Path(os.environ.get("STORY_PICTURES_CONFIG") or Path.home() / ".config" / "story-pictures")


class PictureError(Exception):
    """Something went wrong, in words a player can act on."""


def load_settings() -> dict:
    """Saved settings, with CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN overriding them."""
    path = config_dir() / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    if os.environ.get("CLOUDFLARE_ACCOUNT_ID"):
        data["account_id"] = os.environ["CLOUDFLARE_ACCOUNT_ID"]
    if os.environ.get("CLOUDFLARE_API_TOKEN"):
        data["api_token"] = os.environ["CLOUDFLARE_API_TOKEN"]
    if data.get("model") not in MODELS:
        data["model"] = DEFAULT_MODEL
    return data


def save_settings(data: dict) -> Path:
    """Saved only on this computer, readable only by you."""
    folder = config_dir()
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    path = folder / "settings.json"
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)
    path.chmod(0o600)
    return path


def is_set_up(settings: Optional[dict] = None) -> bool:
    s = settings if settings is not None else load_settings()
    return bool(s.get("account_id") and s.get("api_token"))


# --------------------------------------------------------------------------- how much was used

_usage_lock = threading.Lock()


def _utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def usage_today() -> dict:
    """Pictures drawn today (Cloudflare's day runs midnight to midnight UTC), and an estimate
    of the free allowance used."""
    try:
        data = json.loads((config_dir() / "usage.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if data.get("day") != _utc_day():
        data = {"day": _utc_day(), "pictures": 0, "neurons": 0.0}
    used = data.get("neurons") or 0
    left = max(0, int((FREE_NEURONS - used) // 75))  # a scene with references is about 75 neurons
    return {"day": data["day"], "pictures": data.get("pictures", 0),
            "neurons": round(used), "scenes_left": left,
            "resets": reset_time()}


def reset_time() -> str:
    """When the free allowance comes back, in this computer's time (e.g. "8:00")."""
    now = datetime.now(timezone.utc)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    local = midnight.astimezone()
    return local.strftime("%H:%M").lstrip("0") if local.hour else "midnight"


def _record_usage(neurons: Optional[float]) -> None:
    with _usage_lock:
        u = usage_today()
        data = {"day": u["day"], "pictures": u["pictures"] + 1,
                "neurons": (u["neurons"] or 0) + (neurons or 0)}
        try:
            folder = config_dir()
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "usage.json").write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass


def neurons_for(model: str, size: Tuple[int, int], refs: Sequence[bytes]) -> Optional[float]:
    m = MODELS.get(model, {})
    if not m.get("out_tile"):
        return None

    def tiles(w: int, h: int) -> int:
        return max(1, -(-(w * h) // (512 * 512)))
    total = tiles(*size) * m["out_tile"]
    for data in refs:
        total += tiles(*(image_size(data) or (512, 512))) * m["in_tile"]
    return total


# --------------------------------------------------------------------------- pictures as bytes

def image_kind(data: bytes) -> Tuple[str, str]:
    """(file extension, MIME type) from the first bytes."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return "jpg", "application/octet-stream"


def image_size(data: bytes) -> Optional[Tuple[int, int]]:
    """Width and height of a PNG or JPEG, read from its header."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            length = int.from_bytes(data[i + 2:i + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
            i += 2 + length
    return None


def multipart(fields: Sequence[Tuple[str, str]],
              files: Sequence[Tuple[str, str, str, bytes]]) -> Tuple[bytes, str]:
    """A multipart/form-data body: text fields, then (field, filename, type, bytes) files."""
    boundary = "----storypictures" + uuid.uuid4().hex
    out: List[bytes] = []
    for name, value in fields:
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        out.append(str(value).encode("utf-8") + b"\r\n")
    for name, filename, mime, data in files:
        out.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                    f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n').encode("utf-8"))
        out.append(data + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


# --------------------------------------------------------------------------- Cloudflare

def _open(req: urllib.request.Request, timeout: float) -> bytes:
    """urlopen, falling back to macOS's own certificate list if Python can't find one."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError:
        raise
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", None)
        if isinstance(reason, ssl.SSLCertVerificationError) and Path("/etc/ssl/cert.pem").exists():
            ctx = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                return r.read()
        raise


def explain(status: int, data: dict) -> str:
    """Cloudflare's answer, as something a player can act on."""
    msgs = []
    for key in ("errors", "messages"):
        for item in data.get(key) or []:
            if isinstance(item, dict):
                msgs.append(f"{item.get('code', '')} {item.get('message', '')}".strip())
            elif item:
                msgs.append(str(item))
    said = "; ".join(m for m in msgs if m)[:300]
    low = said.lower()
    if status == 429 or "neuron" in low or "daily free" in low or "4006" in low:
        return (f"Today's free Cloudflare pictures are used up (or it asked to slow down). "
                f"The free allowance comes back at {reset_time()}.")
    if status in (401, 403) or "authentication" in low or "unauthorized" in low:
        return ("Cloudflare didn't accept the API token. Make sure it's a Workers AI token for this "
                "account, then run the setup again (double-click Set up Cloudflare).")
    if status == 404 or "could not route" in low or "no route" in low:
        return ("Cloudflare couldn't find that account or model. Check the account ID by running "
                "the setup again (double-click Set up Cloudflare).")
    if "nsfw" in low or "flagged" in low or "safety" in low or "unsafe" in low:
        return "Cloudflare's safety filter turned this picture down."
    if status >= 500:
        return f"Cloudflare had a problem (HTTP {status}). Trying again usually works."
    return f"Cloudflare couldn't draw it (HTTP {status}){': ' + said if said else ''}."


class Cloudflare:
    """FLUX.2 [klein] on Cloudflare Workers AI, through its REST API."""

    def __init__(self, account_id: str, api_token: str, model: str = DEFAULT_MODEL,
                 base: str = "", timeout: float = 90):
        self.account_id = (account_id or "").strip()
        self.token = (api_token or "").strip()
        self.model = model if model in MODELS else DEFAULT_MODEL
        self.base = (base or API_BASE).rstrip("/")
        self.timeout = timeout

    @classmethod
    def from_settings(cls, settings: Optional[dict] = None) -> "Cloudflare":
        s = settings if settings is not None else load_settings()
        if not is_set_up(s):
            raise PictureError("Pictures aren't connected to Cloudflare yet. Double-click "
                               "Set up Cloudflare in the game folder.")
        return cls(s["account_id"], s["api_token"], s.get("model", DEFAULT_MODEL))

    def draw(self, prompt: str, size: Tuple[int, int], seed: Optional[int] = None,
             refs: Sequence[bytes] = ()) -> bytes:
        """Draw one picture. refs: up to four reference pictures, each under 512x512."""
        fields = [("prompt", prompt), ("width", str(size[0])), ("height", str(size[1]))]
        if seed is not None:
            fields.append(("seed", str(int(seed) % 2_147_483_647)))
        files = []
        for i, data in enumerate(list(refs)[:MAX_REFS]):
            ext, mime = image_kind(data)
            files.append((f"input_image_{i}", f"reference-{i}.{ext}", mime, data))
        body, ctype = multipart(fields, files)
        url = f"{self.base}/accounts/{self.account_id}/ai/run/{MODELS[self.model]['id']}"
        last = ""
        for attempt in (1, 2):  # one more try for network trouble or a Cloudflare hiccup
            req = urllib.request.Request(url, data=body, method="POST", headers={
                "Authorization": f"Bearer {self.token}", "Content-Type": ctype,
                "User-Agent": f"StoryPictures/{__version__}"})
            try:
                raw = _open(req, self.timeout)
            except urllib.error.HTTPError as e:
                try:
                    data = json.loads(e.read() or b"{}")
                except ValueError:
                    data = {}
                last = explain(e.code, data if isinstance(data, dict) else {})
                if e.code >= 500 and attempt == 1:
                    time.sleep(1.5)
                    continue
                raise PictureError(last) from None
            except (urllib.error.URLError, OSError) as e:
                last = (f"Couldn't reach Cloudflare ({getattr(e, 'reason', e)}). "
                        "Check the internet connection.")
                if attempt == 1:
                    time.sleep(1.5)
                    continue
                raise PictureError(last) from None
            try:
                data = json.loads(raw)
            except ValueError:
                raise PictureError("Cloudflare sent back something that isn't a picture.") from None
            result = data.get("result") if isinstance(data.get("result"), dict) else data
            image = (result or {}).get("image")
            if data.get("success") is False or not image:
                raise PictureError(explain(200, data))
            if image.startswith("data:"):
                image = image.split(",", 1)[-1]
            try:
                out = base64.b64decode(image)
            except ValueError:
                raise PictureError("Cloudflare sent back a picture that can't be read.") from None
            _record_usage(neurons_for(self.model, size, list(refs)[:MAX_REFS]))
            return out
        raise PictureError(last or "Cloudflare didn't answer.")


# --------------------------------------------------------------------------- the look book
#
# A look book is a plain dict an app saves with its story (so undo and save points keep it):
#
#   {"style": "storybook",
#    "people": {"Hobb": {"look": "stout old man, grey beard, stained apron", "player": false,
#                        "ref": "person-hobb-1a2b.jpg", "ref_look": "...", "ref_style": "storybook"}},
#    "places": {"The Gilded Goose": {"look": "low-beamed tavern, roaring hearth", "ref": "..."}}}
#
# "look" is the fixed description. "ref" is its reference picture, a file in the story's picture
# folder, and "ref_look" / "ref_style" are what it was drawn from: when those no longer match,
# the reference is redrawn from the old one (so the face stays the same).

def new_book(style: str = DEFAULT_STYLE) -> dict:
    return {"style": style, "people": {}, "places": {}}


def style_words(book: dict) -> str:
    style = (book or {}).get("style") or DEFAULT_STYLE
    return STYLES[style][1] if style in STYLES else str(style)[:300]


def find(entries: dict, name: str) -> Optional[str]:
    """The key in entries for name, ignoring case and a leading "the"."""
    if not name:
        return None

    def key(s: str) -> str:
        return re.sub(r"^the\s+", "", " ".join(s.lower().split()))
    want = key(name)
    for k in entries:
        if key(k) == want:
            return k
    return None


def remember(book: dict, kind: str, name: str, look: str = "", player: bool = False) -> dict:
    """Add someone or somewhere, or change their look. kind is "people" or "places"."""
    entries = book.setdefault(kind, {})
    name = " ".join(str(name).split())[:60]
    k = find(entries, name)
    if k is None:
        k = name
        entries[k] = {"look": ""}
    entry = entries[k]
    look = " ".join(str(look or "").split())[:400]
    if look:
        entry["look"] = look
    if player:
        entry["player"] = True
    return entry


WORD = re.compile(r"[A-Za-z][A-Za-z'\-]+")
NOT_NAMES = {"The", "A", "An", "Old", "Young", "Lord", "Lady", "Sir", "Captain", "Master",
             "Mistress", "Brother", "Sister", "Father", "Mother", "Saint", "King", "Queen"}


def mentioned(text: str, name: str) -> int:
    """Where name is first mentioned in text (-1 if not): the whole name, or its first proper word."""
    m = re.search(r"\b" + re.escape(name) + r"\b", text, re.I)
    if m:
        return m.start()
    words = [w for w in WORD.findall(name) if w[0].isupper() and w not in NOT_NAMES and len(w) > 2]
    if words:
        m = re.search(r"\b" + re.escape(words[0]) + r"\b", text)  # case matters: "Hobb", not "hobb"
        if m:
            return m.start()
    return -1


def who_is_in(book: dict, text: str, extra: Sequence[str] = ()) -> List[str]:
    """The people in the look book that the text names, in the order they're named.
    "you"/"your" means the player. extra: names the app knows are there too."""
    people = book.get("people", {})
    found: List[Tuple[int, str]] = []
    for name, entry in people.items():
        at = mentioned(text, name)
        if at < 0 and entry.get("player") and re.search(r"\byou(r|rself)?\b", text, re.I):
            at = re.search(r"\byou(r|rself)?\b", text, re.I).start()
        if at >= 0:
            found.append((at, name))
    names = [n for _, n in sorted(found)]
    for e in extra:
        k = find(people, e)
        if k and k not in names:
            names.append(k)
    return names


FRAMINGS = {"wide": "Wide shot", "medium": "Medium shot", "close": "Close-up"}


def parse_shot(text: str) -> Tuple[str, str]:
    """ "wide: Wren steps into the hall" -> ("wide", "Wren steps into the hall")."""
    text = " ".join(str(text or "").split())
    m = re.match(r"(wide|medium|close)(?:[- ]?(?:up|shot))?\s*[:,|\-]?\s*", text, re.I)
    if m:
        return m.group(1).lower(), text[m.end():].strip()
    return "", text


def _sentence(text: str) -> str:
    text = (text or "").strip().rstrip(",;:")
    return text if not text or text[-1] in ".!?…" else text + "."


def _clip(text: str, words: int) -> str:
    w = (text or "").split()
    return " ".join(w[:words]).rstrip(",;:")


def _ordinal(i: int) -> str:
    return ["first", "second", "third", "fourth"][i]


def portrait_prompt(book: dict, name: str, entry: dict) -> str:
    look = entry.get("look") or "an ordinary-looking person"
    return " ".join([
        f"Character reference portrait of {name}: {_clip(look, 60)}.",
        "Only this one figure, full body from head to feet, standing in a relaxed three-quarter",
        "pose facing the viewer, plain light grey studio background, even soft lighting,",
        "sharp detailed face. No text, no border.",
        f"Style: {_sentence(style_words(book))}",
    ])


def place_prompt(book: dict, name: str, entry: dict) -> str:
    look = entry.get("look") or name
    return " ".join([
        f"Wide establishing shot of {name}: {_clip(look, 70)}.",
        "The whole place clearly visible, empty of people, strong sense of depth and scale.",
        "No text, no border.",
        f"Style: {_sentence(style_words(book))}",
    ])


def redraw_prompt(book: dict, kind: str, name: str, entry: dict) -> str:
    """Redraw a reference after its look (or the art style) changed, from the old reference."""
    if kind == "places":
        return " ".join([
            f"The reference image shows the place {name}. Keep the same place, with the same layout,",
            f"architecture and landmarks, as it looks now: {_clip(entry.get('look') or name, 60)}.",
            "Wide establishing shot, empty of people. No text.",
            f"Style: {_sentence(style_words(book))}",
        ])
    return " ".join([
        f"The reference image shows {name}. Keep exactly the same person, with the same face,",
        f"hair, skin, build and proportions, as they look now: {_clip(entry.get('look') or '', 60)}.",
        "Full body, relaxed three-quarter pose facing the viewer, plain light grey studio background,",
        "even soft lighting. No text.",
        f"Style: {_sentence(style_words(book))}",
    ])


def scene_prompt(book: dict, shot: str, framing: str, place: Optional[str], place_ref: bool,
                 people_refs: List[str], people_text: List[str], context: str = "") -> str:
    """The prompt for a scene. Each reference picture is named in order ("The first reference
    image is ..."), as the FLUX.2 guide advises for several references."""
    places, people = book.get("places", {}), book.get("people", {})
    parts: List[str] = []
    where = ""
    if place:
        look = (places.get(place) or {}).get("look", "")
        where = f" in {place}" + ("" if place_ref or not look else f" ({_clip(look, 40)})")
    parts.append(f"{FRAMINGS.get(framing, 'Medium shot')}{where}: {_sentence(shot) or 'the scene.'}")
    refs = ([("place", place)] if place and place_ref else []) + [("person", n) for n in people_refs]
    for i, (kind, name) in enumerate(refs):
        if kind == "place":
            parts.append(f"The {_ordinal(i)} reference image is the place {name}: keep its layout, "
                         "architecture and colours.")
        else:
            look = _clip(people[name].get("look", ""), 14)
            parts.append(f"The {_ordinal(i)} reference image is {name}" + (f" ({look})." if look else "."))
    if people_refs:
        parts.append("Keep each character's face, hair, build and clothes exactly as in their "
                     "reference image.")
    others = [f"{n}, {_clip(people[n].get('look', ''), 30)}".rstrip(", ") for n in people_text]
    if others:
        parts.append("Also in the picture: " + "; ".join(others) + ".")
    if context:
        parts.append(_sentence(context))
    parts.append("No text, no captions, no border.")
    parts.append(f"Style: {_sentence(style_words(book))}")
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


# --------------------------------------------------------------------------- drawing

def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:40] or "x"


def seed_of(name: str) -> int:
    return int(hashlib.sha1(name.lower().encode("utf-8")).hexdigest()[:8], 16)


def ref_is_current(book: dict, entry: dict, folder: Path) -> bool:
    return bool(entry.get("ref") and (folder / entry["ref"]).is_file()
                and entry.get("ref_look", "") == entry.get("look", "")
                and entry.get("ref_style", DEFAULT_STYLE) == (book.get("style") or DEFAULT_STYLE))


def _save(folder: Path, stem: str, data: bytes) -> str:
    ext, _ = image_kind(data)
    name = f"{stem}-{uuid.uuid4().hex[:6]}.{ext}"
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, folder / name)
    return name


def _note(folder: Path, record: dict) -> None:
    """Keep what each picture was drawn from (prompt, references, time), for looking back."""
    try:
        with open(folder / "drawn.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def draw_reference(client: Cloudflare, book: dict, kind: str, name: str, folder: Path) -> dict:
    """Draw (or redraw) the reference picture of a person or place. Returns the fields to keep."""
    entry = book[kind][name]
    old = folder / entry["ref"] if entry.get("ref") else None
    refs: List[bytes] = []
    if old is not None and old.is_file():
        refs = [old.read_bytes()]
        prompt = redraw_prompt(book, kind, name, entry)
    else:
        prompt = portrait_prompt(book, name, entry) if kind == "people" else place_prompt(book, name, entry)
    size = PORTRAIT_SIZE if kind == "people" else PLACE_SIZE
    start = time.time()
    data = client.draw(prompt, size, seed_of(name), refs)
    file = _save(folder, ("person-" if kind == "people" else "place-") + slug(name), data)
    _note(folder, {"file": file, "kind": kind, "name": name, "prompt": prompt, "refs": len(refs),
                   "seconds": round(time.time() - start, 2), "when": datetime.now().isoformat(timespec="seconds")})
    return {"ref": file, "ref_look": entry.get("look", ""), "ref_style": book.get("style") or DEFAULT_STYLE}


class References:
    """Reference pictures being drawn (or drawn) in this run, shared by prepare() and draw(), so one
    started early, when the story first describes someone, is never drawn twice."""

    def __init__(self, workers: int = 4):
        self.lock = threading.Lock()
        self.futures: Dict[tuple, Future] = {}
        self.pool = ThreadPoolExecutor(max_workers=workers)

    def start(self, client: Cloudflare, book: dict, kind: str, name: str, folder: Path) -> Future:
        entry = book[kind][name]
        key = (str(Path(folder)), kind, name.lower(), entry.get("look", ""),
               book.get("style") or DEFAULT_STYLE, entry.get("ref", ""))
        with self.lock:
            fut = self.futures.get(key)
            if fut is None or (fut.done() and fut.exception() is not None):  # failed: try again
                snapshot = json.loads(json.dumps(book))
                fut = self.pool.submit(draw_reference, client, snapshot, kind, name, Path(folder))
                self.futures[key] = fut
            if len(self.futures) > 300:  # forget old finished ones
                self.futures = {k: f for k, f in self.futures.items() if not f.done() or k == key}
        return fut


def prepare(book: dict, kind: str, name: str, folder: Path, refs: References,
            client: Optional[Cloudflare] = None) -> Optional[Future]:
    """Start drawing someone's (or somewhere's) reference picture now, as soon as the story describes
    them, so the scene asked for a moment later waits less. None if it's drawn already."""
    k = find(book.get(kind, {}), name)
    if k is None or not book[kind][k].get("look") or ref_is_current(book, book[kind][k], Path(folder)):
        return None
    return refs.start(client or Cloudflare.from_settings(), book, kind, k, Path(folder))


def draw(book: dict, request: dict, folder: Path, client: Optional[Cloudflare] = None,
         on_step: Optional[Callable[[str], None]] = None, refs: Optional[References] = None) -> dict:
    """Draw one scene of a story.

    book:    the story's look book (not changed; the reference pictures drawn are returned).
    request: {"shot": "wide: Wren steps into the Gilded Goose; Hobb waves from the bar",
              "place": "The Gilded Goose",   where it happens (optional)
              "people": ["Hobb"],            others the app knows are there (optional)
              "context": "night, rain",      time, weather or mood words (optional)
              "seed": 1234,                  (optional; random otherwise)
              "size": [1024, 512]}           (optional)
    folder:  where this story's pictures are kept.

    Returns {"file": scene file name, "refs": {"people": {name: fields}, "places": {...}},
             "people": names drawn from references, "place": name, "seconds": time taken,
             "prompt": the prompt}. Raises PictureError when it can't."""
    client = client or Cloudflare.from_settings()
    folder = Path(folder)
    started = time.time()
    book = json.loads(json.dumps(book or new_book()))  # a private copy
    book.setdefault("people", {})
    book.setdefault("places", {})
    framing, shot = parse_shot(request.get("shot", ""))
    place = None
    if request.get("place"):
        remember(book, "places", request["place"])  # known by name, even without a look yet
        place = find(book["places"], request["place"])
    people = who_is_in(book, shot, request.get("people") or [])
    if not framing:
        framing = "medium" if people else "wide"

    slots = MAX_REFS - (1 if place else 0)
    with_refs, by_text = people[:slots], people[slots:]

    # Draw the reference pictures that are missing or out of date, all at once.
    todo = ([("places", place)] if place and not ref_is_current(book, book["places"][place], folder) else [])
    todo += [("people", n) for n in with_refs if not ref_is_current(book, book["people"][n], folder)]
    new_refs: Dict[str, dict] = {"people": {}, "places": {}}
    if todo:
        if on_step:
            names = [n for _, n in todo]
            listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            on_step(f"Painting {listed} for the first time")
        shared = refs or References(max(1, len(todo)))  # a reference already on its way is waited for
        futures = [(k, n, shared.start(client, book, k, n, folder)) for k, n in todo]
        failed: List[PictureError] = []
        for kind, name, fut in futures:
            try:
                fields = fut.result()
                new_refs[kind][name] = fields
                book[kind][name].update(fields)
            except PictureError as e:
                failed.append(e)  # an old reference, if any, is used; otherwise words
        if refs is None:
            shared.pool.shutdown(wait=False)
        if failed and len(failed) == len(todo):
            raise failed[0]  # nothing worked (no connection, token, daily limit): the scene won't either

    place_ref = bool(place and book["places"][place].get("ref")
                     and (folder / book["places"][place]["ref"]).is_file())
    ref_people = [n for n in with_refs if book["people"][n].get("ref")
                  and (folder / book["people"][n]["ref"]).is_file()]
    by_text = [n for n in with_refs if n not in ref_people] + by_text

    images = ([(folder / book["places"][place]["ref"]).read_bytes()] if place_ref else [])
    images += [(folder / book["people"][n]["ref"]).read_bytes() for n in ref_people]
    prompt = scene_prompt(book, shot, framing, place, place_ref, ref_people, by_text,
                          request.get("context", ""))
    size = tuple(request.get("size") or SCENE_SIZE)
    seed = request.get("seed")
    if seed is None:
        seed = random.SystemRandom().randrange(1, 2_000_000_000)
    if on_step:
        on_step("Drawing the scene")
    t = time.time()
    data = client.draw(prompt, (int(size[0]), int(size[1])), seed, images)
    file = _save(folder, "scene", data)
    seconds = round(time.time() - started, 2)
    _note(folder, {"file": file, "kind": "scene", "prompt": prompt, "seed": seed,
                   "refs": ([place] if place_ref else []) + ref_people,
                   "seconds": round(time.time() - t, 2), "total_seconds": seconds,
                   "when": datetime.now().isoformat(timespec="seconds")})
    return {"file": file, "refs": new_refs, "people": ref_people, "place": place or "",
            "seconds": seconds, "prompt": prompt, "seed": seed}


def merge_refs(book: dict, refs: dict) -> bool:
    """Keep the reference pictures draw() made, unless the look changed again meanwhile."""
    changed = False
    for kind in ("people", "places"):
        for name, fields in (refs or {}).get(kind, {}).items():
            k = find(book.get(kind, {}), name)
            if k is None:
                continue
            entry = book[kind][k]
            if entry.get("look", "") == fields.get("ref_look", "") or not entry.get("ref"):
                entry.update(fields)
                changed = True
    return changed


def status() -> dict:
    """For an app's settings screen: is it ready, and how much was drawn today."""
    s = load_settings()
    ready = is_set_up(s)
    return {"ready": ready, "version": __version__, "api": API_VERSION,
            "reason": "" if ready else "Pictures aren't connected to Cloudflare yet.",
            "model": MODELS[s["model"]]["label"], "today": usage_today(),
            "styles": [[k, v[0]] for k, v in STYLES.items()], "default_style": DEFAULT_STYLE}


# --------------------------------------------------------------------------- command line

def _open_file(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)


def cmd_setup(args: argparse.Namespace) -> int:
    s = load_settings()
    print("\n  Story Pictures: connect to Cloudflare\n")
    print("  You need two things from your free Cloudflare account:")
    print("    Open https://dash.cloudflare.com/?to=/:account/ai/workers-ai and click Use REST API.")
    print("    1. Create a Workers AI API Token → Create API Token → Copy API Token")
    print("    2. The Account ID, on the same page\n")
    print("  They're saved only on this Mac, in ~/.config/story-pictures, readable only by you.\n")
    account = input(f"  Account ID{' [keep the saved one]' if s.get('account_id') else ''}: ").strip()
    account = account or s.get("account_id", "")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", account):
        print("\n  That doesn't look like an Account ID (32 letters and numbers, 0-9 and a-f). "
              "Nothing was saved.\n")
        return 1
    token = getpass.getpass(f"  API token (hidden as you paste){' [keep the saved one]' if s.get('api_token') else ''}: ").strip()
    token = token or s.get("api_token", "")
    if len(token) < 20 or re.search(r"\s", token):
        print("\n  That doesn't look like an API token. Nothing was saved.\n")
        return 1
    print("\n  Checking it with a small test picture...")
    client = Cloudflare(account, token, s.get("model", DEFAULT_MODEL))
    try:
        start = time.time()
        data = client.draw("A brass lantern glowing on a mossy stone, painterly fantasy illustration",
                           (256, 256), 7)
    except PictureError as e:
        print(f"\n  It didn't work: {e}\n  Nothing was saved. Check both values and try again.\n")
        return 1
    save_settings({"account_id": account, "api_token": token, "model": s.get("model", DEFAULT_MODEL)})
    out = HERE / "test-pictures"
    out.mkdir(exist_ok=True)
    path = out / f"setup-check.{image_kind(data)[0]}"
    path.write_bytes(data)
    print(f"  It works: a picture came back in {time.time() - start:.1f} seconds.")
    print("  Saved. The game draws its pictures from now on.\n")
    _open_file(path)
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    prompt = " ".join(args.prompt) or ("A cosy fantasy tavern at night, rain on the windows, a roaring "
                                       "hearth, painterly storybook illustration")
    try:
        client = Cloudflare.from_settings()
        start = time.time()
        data = client.draw(prompt, SCENE_SIZE)
    except PictureError as e:
        print(f"\n  {e}\n")
        return 1
    out = HERE / "test-pictures"
    out.mkdir(exist_ok=True)
    path = out / f"test-{datetime.now():%Y%m%d-%H%M%S}.{image_kind(data)[0]}"
    path.write_bytes(data)
    print(f"\n  Drawn in {time.time() - start:.1f} seconds: {path}\n")
    _open_file(path)
    return 0


DEMO_BOOK = {
    "style": "storybook",
    "people": {
        "Wren": {"look": "young woman, short copper hair, freckles, green eyes, green hooded cloak "
                         "over studded leather armour, shortsword at her hip", "player": True},
        "Hobb": {"look": "stout old innkeeper, bald head, bushy grey beard, ruddy cheeks, rolled-up "
                         "sleeves, stained leather apron"},
    },
    "places": {
        "The Gilded Goose": {"look": "low-beamed tavern, roaring stone hearth, brass lanterns, crowded "
                                     "wooden tables, barrels behind a long oak bar"},
    },
}
DEMO_SHOTS = [
    "wide: Wren steps in from the rain and shakes out her cloak; behind the bar Hobb raises a hand in welcome",
    "close: Hobb leans across the bar and whispers to Wren, candlelight on his face",
    "medium: Wren and Hobb hurry down the cellar steps behind the bar, Hobb holding a lantern",
]


def cmd_demo(args: argparse.Namespace) -> int:
    """Three scenes with the same two people in the same place, to see the likeness hold."""
    try:
        client = Cloudflare.from_settings()
    except PictureError as e:
        print(f"\n  {e}\n")
        return 1
    folder = HERE / "demo-pictures" / datetime.now().strftime("%Y%m%d-%H%M%S")
    book = json.loads(json.dumps(DEMO_BOOK))
    rows = []
    print("\n  Drawing a three-picture story with Wren and Hobb in the Gilded Goose.")
    print("  The first picture also draws their reference portraits, so it takes longer.\n")
    for i, shot in enumerate(DEMO_SHOTS, 1):
        try:
            result = draw(book, {"shot": shot, "place": "The Gilded Goose"}, folder, client)
        except PictureError as e:
            print(f"  Picture {i} didn't work: {e}\n")
            return 1
        merge_refs(book, result["refs"])
        print(f"  Picture {i}: {result['seconds']:.1f} seconds ({', '.join(result['people']) or 'no one'})")
        rows.append((shot, result))
    refs = [(n, e["ref"]) for kind in ("places", "people") for n, e in book[kind].items() if e.get("ref")]
    page = ["<!doctype html><meta charset=utf-8><title>Story Pictures demo</title>",
            "<style>body{background:#14110e;color:#e9e0cd;font:16px Georgia,serif;margin:32px auto;max-width:1080px}"
            "img{max-width:100%;border-radius:10px}.refs{display:flex;gap:12px}.refs figure{margin:0;width:180px}"
            "figcaption{font:13px -apple-system,sans-serif;color:#a99c86;margin:6px 0 24px}</style>",
            "<h1>Story Pictures demo</h1><h3>References (drawn once)</h3><div class=refs>"]
    page += [f"<figure><img src='{html.escape(f)}'><figcaption>{html.escape(n)}</figcaption></figure>" for n, f in refs]
    page.append("</div><h3>Scenes</h3>")
    for shot, r in rows:
        page.append(f"<img src='{html.escape(r['file'])}'><figcaption>{html.escape(shot)} · "
                    f"{r['seconds']:.1f} s</figcaption>")
    (folder / "index.html").write_text("\n".join(page), encoding="utf-8")
    print(f"\n  Done. The pictures are in {folder}\n")
    _open_file(folder / "index.html")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    st = status()
    print(f"\n  Story Pictures {__version__}")
    print(f"  Cloudflare: {'connected' if st['ready'] else 'not set up yet'}")
    print(f"  Model: {st['model']}")
    t = st["today"]
    print(f"  Today: {t['pictures']} pictures, about {t['neurons']} of {FREE_NEURONS:,} free neurons "
          f"(resets at {t['resets']})\n")
    return 0 if st["ready"] else 1


def cmd_forget(args: argparse.Namespace) -> int:
    path = config_dir() / "settings.json"
    if path.exists():
        path.unlink()
        print("\n  The Cloudflare token was removed from this Mac.\n")
    else:
        print("\n  No Cloudflare token was saved.\n")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="storypictures.py",
                                     description="Pictures of a story, with characters that stay the same.")
    parser.add_argument("--version", action="version", version=f"Story Pictures {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("setup", help="save your Cloudflare account ID and API token")
    t = sub.add_parser("test", help="draw one picture")
    t.add_argument("prompt", nargs="*", help="what to draw")
    sub.add_parser("demo", help="draw a short three-picture story")
    sub.add_parser("status", help="is it set up, and today's pictures")
    sub.add_parser("forget", help="remove the saved token")
    args = parser.parse_args(argv)
    commands = {"setup": cmd_setup, "test": cmd_test, "demo": cmd_demo, "status": cmd_status,
                "forget": cmd_forget}
    if not args.command:
        parser.print_help()
        return 0
    try:
        return commands[args.command](args)
    except (KeyboardInterrupt, EOFError):
        print("\n  Stopped.\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
