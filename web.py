"""The browser screen for Dungeon Master Artist.

Start it with:   python3 dm.py --web

It serves one page (ui.html) at http://127.0.0.1:8766. Only this computer can open it:
the server listens on the loopback address and refuses requests from other websites.
The DM's words are streamed to the page as they are written. Standard library only.

Pictures of the story come from storypictures.py, which draws them online with Cloudflare. Until
it's set up (double-click Set up Cloudflare), the game shows its silhouette scenes instead.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import traceback
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import dm

HERE = Path(__file__).resolve().parent


class StreamUI:
    """Sends everything the game shows to the browser as lines of JSON."""

    def __init__(self, send: Callable[[dict], None]):
        self.send = send

    def begin_reply(self, reply_id: str = "") -> None:
        self.send({"t": "begin", "id": reply_id})

    def reply_text(self, text: str) -> None:
        if text:
            self.send({"t": "text", "s": text})

    def end_reply(self) -> None:
        self.send({"t": "end"})

    def abort_reply(self) -> None:
        self.send({"t": "abort"})

    def effect(self, kind: str, text: str) -> None:
        self.send({"t": "fx", "kind": kind, "s": text})

    def roll(self, r: dict) -> None:
        self.send(dict(r, t="roll"))

    def info(self, text: str) -> None:
        self.send({"t": "info", "s": text})

    def error(self, text: str) -> None:
        self.send({"t": "error", "s": text})

    def scene(self, scene: dict) -> None:
        self.send({"t": "scene", "scene": scene})

    def speech(self, piece: dict) -> None:
        self.send(dict(piece, t="say"))


def quiet_ui() -> StreamUI:
    return StreamUI(lambda event: None)


class Worker:
    """Runs a helper script (voice.py or listen.py) in the voice Python made by setup-voice.sh.

    One request at a time: a JSON line, optionally followed by bytes; the reply is a JSON line,
    followed by bytes when it says {"bytes": N}."""

    script = ""
    files: List[str] = []
    what = ""

    def __init__(self):
        self.voice_dir = HERE / "voice"
        self.python = self.voice_dir / "env" / "bin" / "python"
        self.log = self.voice_dir / f"{Path(self.script).stem}.log"
        self.proc: Optional[subprocess.Popen] = None
        self.lock = threading.Lock()
        self.error = ""

    def installed(self) -> bool:
        return self.python.exists() and all((self.voice_dir / f).exists() for f in self.files)

    def status(self) -> dict:
        if not self.installed():
            return {"ready": False, "reason": f"{self.what} isn't set up yet. To add it, run "
                                              f"./setup-voice.sh {self.what.lower()} in Terminal from the game folder."}
        return {"ready": not self.error, "reason": self.error}

    def _start(self) -> None:
        log = open(self.log, "ab")
        self.proc = subprocess.Popen([str(self.python), str(HERE / self.script)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=log, cwd=str(HERE))
        log.close()
        hello = json.loads(self.proc.stdout.readline() or b'{"ok": false, "error": "it stopped"}')
        if not hello.get("ok"):
            self.stop()
            raise RuntimeError(hello.get("error", "it didn't start"))

    def warm_up(self) -> None:
        """Load the model in the background so the first request is quick."""
        if self.installed():
            threading.Thread(target=self._warm, daemon=True).start()

    def _warm(self) -> None:
        try:
            with self.lock:
                if self.proc is None:
                    self._start()
        except Exception as e:
            self.error = f"{self.what} couldn't start: {e}. Details are in voice/{self.log.name}."

    def call(self, request: dict, payload: bytes = b"") -> Tuple[dict, bytes]:
        if not self.installed():
            raise RuntimeError(self.status()["reason"])
        with self.lock:
            for attempt in (1, 2):  # if the worker died, start it again once
                try:
                    if self.proc is None or self.proc.poll() is not None:
                        self._start()
                    if payload:
                        request = dict(request, bytes=len(payload))
                    self.proc.stdin.write((json.dumps(request) + "\n").encode("utf-8") + payload)
                    self.proc.stdin.flush()
                    head = json.loads(self.proc.stdout.readline())
                    if not head.get("ok"):
                        raise ValueError(head.get("error", "that didn't work"))
                    data = self.proc.stdout.read(head["bytes"]) if "bytes" in head else b""
                    self.error = ""
                    return head, data
                except ValueError:
                    raise
                except Exception as e:
                    self.stop()
                    if attempt == 2:
                        self.error = f"{self.what} stopped working: {e}. Details are in voice/{self.log.name}."
                        raise RuntimeError(self.error)
        raise RuntimeError(f"{self.what} isn't available.")

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass
            self.proc = None


class VoiceWorker(Worker):
    """Narration: text to speech with Kokoro (voice.py)."""
    script = "voice.py"
    files = ["kokoro-v1.0.onnx", "voices-v1.0.bin"]
    what = "Narration"

    def speak(self, text: str, voice: str, speed: float) -> bytes:
        return self.call({"text": text, "voice": voice, "speed": speed})[1]


class EarsWorker(Worker):
    """Listening: the player's speech to text with Parakeet (listen.py)."""
    script = "listen.py"
    files = ["ears/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/" + f
             for f in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")]
    what = "Listening"

    def hear(self, wav: bytes) -> str:
        return self.call({}, wav)[0].get("text", "")


# --------------------------------------------------------------------------- pictures

PICTURE_FILE = re.compile(r"/pictures/([\w.-]+)/([\w.-]+\.(jpg|png|webp))")
IMAGE_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
STYLES_WITHOUT = [["storybook", "Painted storybook"]]
GAME_NAME = "Dungeon Master Artist"


def load_story_pictures():
    """(the storypictures module next to this file, or None; what went wrong)."""
    try:
        spec = importlib.util.spec_from_file_location("storypictures", HERE / "storypictures.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as e:
        return None, f"The picture drawer (storypictures.py) couldn't start: {e}"
    if getattr(module, "API_VERSION", 0) != 1:
        return None, "storypictures.py is a different version from the rest of the game."
    module.FOLDER = HERE
    return module, ""


class PictureDesk:
    """Draws the story's pictures in the background with Story Pictures, one at a time.

    The engine asks with request(); the page hears about it through wait() (a long poll); the
    finished pictures are merged into their adventure with collect(). A newer request replaces
    one still waiting, so the picture on screen is always the latest moment."""

    def __init__(self, module=None, problem: str = ""):
        self.sp = module
        self.problem = problem
        self.enabled = True
        self.cond = threading.Condition()
        self.seq = 0
        self.events: List[dict] = []
        self.waiting: Optional[dict] = None
        self.done: List[dict] = []
        self.drawing = False
        self.refs = module.References() if module is not None else None  # started early, shared

    def ready(self) -> bool:
        return bool(self.sp is not None and self.enabled and self.sp.is_set_up())

    def status(self) -> dict:
        if self.sp is None:
            return {"installed": False, "ready": False, "on": self.enabled, "reason": self.problem,
                    "styles": STYLES_WITHOUT}
        try:
            st = self.sp.status()
        except Exception as e:
            return {"installed": True, "ready": False, "on": self.enabled, "styles": STYLES_WITHOUT,
                    "reason": f"Story Pictures has a problem: {e}"}
        return dict(st, installed=True, on=self.enabled, folder=str(self.sp.FOLDER), drawing=self.drawing)

    def _emit(self, event: dict) -> None:  # call with self.cond held
        self.seq += 1
        event["seq"] = self.seq
        self.events = (self.events + [event])[-40:]
        self.cond.notify_all()

    def prepare(self, req: dict) -> None:
        """Start one reference picture now (its [LOOK] just arrived). Errors wait for the scene."""
        if not self.ready():
            return
        try:
            self.sp.prepare(req["book"], req["kind"], req["name"], Path(req["folder"]), self.refs)
        except Exception:
            pass

    def request(self, req: dict) -> None:
        with self.cond:
            self.waiting = req
            self._emit({"kind": "drawing", "id": req["id"], "save": req["save"], "step": ""})
            if not self.drawing:
                self.drawing = True
                threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            with self.cond:
                req, self.waiting = self.waiting, None
                if req is None:
                    self.drawing = False
                    self.cond.notify_all()
                    return

            def step(text: str, req: dict = req) -> None:
                with self.cond:
                    self._emit({"kind": "step", "id": req["id"], "save": req["save"], "step": text})
            try:
                result = self.sp.draw(req["book"], req, Path(req["folder"]), on_step=step, refs=self.refs)
            except Exception as e:  # a picture is extra: say what happened and carry on
                error = str(e) if isinstance(e, self.sp.PictureError) else f"Drawing it went wrong: {e}"
                if not isinstance(e, self.sp.PictureError):
                    traceback.print_exc()
                with self.cond:
                    self._emit({"kind": "failed", "id": req["id"], "save": req["save"], "error": error})
                continue
            result.update(id=req["id"], save=req["save"], book=req["book"])
            stem = Path(req["folder"]).name
            with self.cond:
                self.done = (self.done + [result])[-30:]
                self._emit({"kind": "picture", "id": req["id"], "save": req["save"],
                            "url": f"/pictures/{stem}/{result['file']}", "seconds": result["seconds"],
                            "people": result.get("people", []), "place": result.get("place", ""),
                            "shot": req.get("shot", "")})

    def collect(self, save: str) -> List[dict]:
        """Finished pictures of one adventure, to keep in it."""
        with self.cond:
            mine = [r for r in self.done if r["save"] == save]
            self.done = [r for r in self.done if r["save"] != save]
        return mine

    def wait(self, after: int, timeout: float = 25) -> Tuple[List[dict], int]:
        with self.cond:
            if after > self.seq:  # the server restarted: start over
                after = 0
            self.cond.wait_for(lambda: self.seq > after, timeout)
            return [e for e in self.events if e["seq"] > after], self.seq


class App:
    def __init__(self, client: dm.Ollama, save_dir: Path):
        self.client = client
        self.save_dir = save_dir
        self.session: Optional[dm.Session] = None
        self.busy = threading.Lock()
        self.rolled: dict = {}  # class -> stats offered on the new-character screen
        self.voice = VoiceWorker()
        self.ears = EarsWorker()
        self.pictures = PictureDesk(*load_story_pictures())

    # ---- information for the page

    def status(self) -> dict:
        try:
            models = self.client.list_models()
        except dm.OllamaError as e:
            return {"ollama": False, "error": str(e), "model": self.client.model,
                    "has_model": False, "models": []}
        return {"ollama": True, "error": "", "model": self.client.model,
                "has_model": self.client.has_model(models), "models": models}

    def saves(self) -> list:
        if not self.save_dir.exists():
            return []
        out = []
        files = sorted(self.save_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files[:12]:
            try:
                g = json.loads(p.read_text(encoding="utf-8"))
                c = g["character"]
                pic = next((e["pic"] for e in reversed(g.get("log", [])) if e.get("pic")), "")
                pics = self.save_dir / "pictures" / p.stem
                out.append({"file": p.name, "name": c["name"], "class": c["class"],
                            "picture": f"/pictures/{p.stem}/{pic}" if pic else "",
                            "pictures": len(list(pics.glob("scene-*"))) if pics.is_dir() else 0,
                            "level": c["level"], "location": g.get("location", ""),
                            "when": g.get("saved", "")[:16].replace("T", " "),
                            "points": dm.list_points(p),
                            "ended": dm.OUTCOMES.get((g.get("ended") or {}).get("outcome", ""), ""),
                            "scene": g.get("scene") or dm.starting_scene(g.get("setting", ""))})
            except (ValueError, KeyError, OSError):
                continue
        return out

    def view(self) -> Optional[dict]:
        s = self.session
        if s is None:
            return None
        g, c = s.g, s.ch
        lvl = c["level"]
        return {
            "character": {
                "name": c["name"], "class": c["class"], "level": lvl, "xp": c["xp"],
                "next_xp": s.next_level_xp(), "prev_xp": dm.XP_TABLE[lvl - 1],
                "hp": c["hp"], "max_hp": c["max_hp"], "ac": c["ac"], "gold": c["gold"],
                "stats": {k: [v, dm.mod(v)] for k, v in c["stats"].items()},
                "attack": {"name": c["attack"]["name"], "bonus": s.attack_bonus(),
                           "damage": c["attack"]["damage"]
                           + dm.fmt_mod(dm.mod(c["stats"][c["attack"]["stat"]]))},
                "features": c["features"], "backstory": c.get("backstory", ""),
            },
            "inventory": dm.group_items(c["inventory"]),
            "quests": g["quests"],
            "location": g.get("location", ""),
            "scene": g["scene"],
            "trail": g["trail"],
            "places": g["places"],
            "pending": s.pending_labels(),
            "log": g["log"][-120:],
            "can_undo": bool(s.undo) and not g["hardcore"],
            "can_retry": s.can_retry(),
            "story": s.story_view(),
            "started": bool(g["history"]),
            "summary": g.get("summary", ""),
            "setting": g.get("setting", ""),
            "file": s.path.name,
            "points": dm.list_points(s.path),
            "point_name": s.default_point_name(),
            "cast": {name: info["voice"] for name, info in s.g.get("cast", {}).items()},
            "picture": self.picture_view(),
            "pic_base": f"/pictures/{s.path.stem}/",
            "looks": self.looks_view(),
            "style": s.g["looks"].get("style", "storybook"),
        }

    def picture_view(self) -> Optional[dict]:
        latest = self.session.latest_picture() if self.session else None
        if not latest:
            return None
        return dict(latest, url=f"/pictures/{self.session.path.stem}/{latest['file']}")

    def looks_view(self) -> List[dict]:
        """The look book, for the Pictures panel: who and where, with their reference pictures."""
        s = self.session
        out = []
        for kind in ("people", "places"):
            for name, e in s.g["looks"].get(kind, {}).items():
                ref = e.get("ref") if e.get("ref") and (s.picture_dir() / e["ref"]).is_file() else ""
                out.append({"name": name, "kind": kind, "look": e.get("look", ""),
                            "guessed": bool(e.get("guessed")), "player": bool(e.get("player")),
                            "url": f"/pictures/{s.path.stem}/{ref}" if ref else ""})
        return out

    # ---- starting and loading games

    def roll_stats(self, cls: str) -> dict:
        if cls not in dm.CLASSES:
            raise ValueError("Unknown class.")
        self.rolled[cls] = dm.roll_stats(cls)
        return self.rolled[cls]

    def new_game(self, body: dict) -> None:
        name = str(body.get("name") or "").strip()[:40] or "Wren"
        cls = body.get("class")
        if cls not in dm.CLASSES:
            raise ValueError("Choose a class.")
        stats = self.rolled.get(cls) or dm.roll_stats(cls)  # the stats the page showed
        pick = body.get("setting")
        if isinstance(pick, int) and 0 <= pick < len(dm.SETTINGS):
            setting = dm.SETTINGS[pick][1]
        else:
            setting = str(body.get("custom") or "").strip()[:400] or dm.SETTINGS[0][1]
        backstory = str(body.get("backstory") or "").strip()[:400]
        length = body.get("length") if body.get("length") in dm.LENGTHS else dm.DEFAULT_LENGTH
        style = str(body.get("style") or "storybook")[:40]
        now = datetime.now()
        game = {
            "version": 1, "created": now.isoformat(timespec="seconds"), "setting": setting,
            "character": dm.make_character(name, cls, stats, backstory), "location": "",
            "quests": [], "summary": "", "history": [], "pending": [], "turn": 0,
            "length": length, "hardcore": bool(body.get("hardcore")),
            "looks": dm.starting_looks(name, str(body.get("looks") or ""), style),
        }
        path = self.save_dir / f"{dm.slug(name)}-{now:%Y%m%d-%H%M%S}.json"
        self.session = dm.Session(game, self.client, path, quiet_ui())
        self.session.pictures = self.pictures
        self.session.save()
        if game["looks"]["people"]:  # the hero's own look: start their portrait now
            self.session.prepare_picture("people", name)
        self.rolled = {}

    def save_path(self, file: str) -> Path:
        if not re.fullmatch(r"[\w.-]+\.json", file or ""):
            raise ValueError("That isn't a saved game.")
        return self.save_dir / file

    def load(self, file: str) -> None:
        path = self.save_path(file)
        game = json.loads(path.read_text(encoding="utf-8"))
        self.session = dm.Session(game, self.client, path, quiet_ui())
        self.session.pictures = self.pictures
        if self.session.merge_pictures():  # pictures that finished after it was left
            self.session.save()

    # ---- a turn, streamed

    def turn(self, action: str, text: str, send: Callable[[dict], None], narrator: str = "",
             pictures: Optional[bool] = None) -> None:
        s = self.session
        if s is None:
            send({"t": "error", "s": "No adventure is open."})
            return
        if narrator:
            s.set_narrator(narrator)  # so no character is given the narrator's voice
        if pictures is not None:
            self.pictures.enabled = bool(pictures)
        s.ui = StreamUI(send)
        try:
            if action == "begin" and not s.g["history"]:
                s.begin()
            elif action == "say" and text.strip():
                s.act(text.strip()[:2000])
            elif action == "roll" and s.g["pending"]:
                s.roll_now()
            elif action == "attack":
                s.attack(text.strip()[:200])
            elif action == "retry":
                if not s.retry():
                    send({"t": "info", "s": "Nothing to retry yet."})
        except Exception as e:  # keep the server alive whatever happens
            traceback.print_exc()
            send({"t": "error", "s": f"Something went wrong: {e}"})
        finally:
            s.ui = quiet_ui()
        if s.merge_pictures():  # a picture that finished in the last moments of the reply
            s.save()
        send({"t": "state", "state": self.view()})

    def picture_events(self, after: int) -> dict:
        """Waits (up to 25 s) for news about pictures, for the page. Keeps finished pictures in the
        adventure whenever no turn is running (a running turn keeps them itself when it ends)."""
        events, seq = self.pictures.wait(after)
        out: dict = {"events": events, "seq": seq}
        if self.session and self.pictures.done and self.busy.acquire(blocking=False):
            try:
                if self.session and self.session.merge_pictures():
                    self.session.save()
                    out["looks"] = self.looks_view()  # new reference pictures for the look book
            finally:
                self.busy.release()
        if any(e["kind"] in ("picture", "failed") for e in events):
            out["status"] = self.pictures.status()  # today's count
        return out


class Handler(BaseHTTPRequestHandler):
    app: App = None  # set by serve()
    port: int = 0
    httpd = None     # the server, so Quit can stop it
    server_version = "LocalDM/1.0"

    def log_message(self, *args) -> None:
        pass

    # ---- helpers

    def _send_json(self, obj, code: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _same_machine(self) -> bool:
        """Only this page may drive the game: blocks other websites and DNS tricks."""
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"):
            return False
        return True

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 100_000:
            raise ValueError("Request too large.")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw or b"{}")
        return data if isinstance(data, dict) else {}

    # ---- routes

    def do_GET(self) -> None:
        if not self._same_machine():
            return self._send_json({"error": "Not allowed."}, 403)
        path = self.path.split("?")[0]
        app = self.app
        if path in ("/", "/index.html"):
            data = (HERE / "ui.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif path == "/api/hello":
            self._send_json({
                "status": app.status(), "saves": app.saves(), "state": app.view(),
                "classes": [{"name": n, "blurb": c["blurb"]} for n, c in dm.CLASSES.items()],
                "settings": [label for label, _ in dm.SETTINGS],
                "lengths": [{"key": k, "label": v["label"], "blurb": v["blurb"]} for k, v in dm.LENGTHS.items()],
                "version": dm.__version__, "game": GAME_NAME,
                "voice": dict(app.voice.status(), default=dm.DEFAULT_NARRATOR,
                              voices=[[v, dm.voice_label(v)] for v in sorted(dm.ALL_VOICES)]),
                "ears": app.ears.status(),
                "pictures": app.pictures.status(),
                "deleted": dm.deleted_adventures(app.save_dir),
            })
        elif path == "/api/state":
            self._send_json({"state": app.view()})
        elif path == "/api/pictures":
            try:
                after = int(self.path.partition("after=")[2].split("&")[0] or 0)
            except ValueError:
                after = 0
            self._send_json(app.picture_events(after))
        elif path == "/api/pictures/status":
            self._send_json({"pictures": app.pictures.status()})
        elif PICTURE_FILE.fullmatch(path):
            self._picture_file(path)
        else:
            self._send_json({"error": "Not found."}, 404)

    def do_POST(self) -> None:
        path = self.path.split("?")[0]
        kind = self.headers.get("Content-Type") or ""
        if path == "/api/listen" and self._same_machine() and kind.startswith("audio/wav"):
            return self._listen()
        if not self._same_machine() or "application/json" not in kind:
            return self._send_json({"error": "Not allowed."}, 403)
        app = self.app
        try:
            body = self._body()
        except ValueError as e:
            return self._send_json({"error": str(e)}, 400)

        if path == "/api/turn":
            return self._turn(body)
        if path == "/api/speak":
            return self._speak(body)  # runs alongside a turn, so speaking starts while the DM writes
        if not app.busy.acquire(blocking=False):
            return self._send_json({"error": "The DM is still speaking."}, 409)
        try:
            if path == "/api/stats":
                self._send_json({"stats": app.roll_stats(body.get("class", ""))})
            elif path == "/api/new":
                app.new_game(body)
                self._send_json({"state": app.view()})
            elif path == "/api/load":
                app.load(str(body.get("file", "")))
                self._send_json({"state": app.view()})
            elif path == "/api/point/save":
                if app.session is None:
                    raise ValueError("No adventure is open.")
                point = app.session.save_point(str(body.get("name") or ""))
                self._send_json({"point": point, "state": app.view()})
            elif path == "/api/point/load":
                # From the title screen the page names the adventure too.
                if body.get("save"):
                    app.load(str(body["save"]))
                if app.session is None:
                    raise ValueError("No adventure is open.")
                name, kept = app.session.go_back(str(body.get("file", "")))
                self._send_json({"state": app.view(), "name": name, "kept": kept})
            elif path == "/api/delete":
                target = app.save_path(str(body.get("file", "")))
                if app.session is not None and app.session.path == target:
                    app.session = None  # deleting the open adventure closes it
                undo = dm.delete_adventure(target)
                self._send_json({"saves": app.saves(), "undo": undo,
                                 "deleted": dm.deleted_adventures(app.save_dir)})
            elif path == "/api/restore":
                file = dm.restore_adventure(app.save_dir, str(body.get("undo", "")))
                self._send_json({"saves": app.saves(), "file": file,
                                 "deleted": dm.deleted_adventures(app.save_dir)})
            elif path == "/api/deleted/empty":
                count = dm.empty_deleted(app.save_dir)
                self._send_json({"saves": app.saves(), "emptied": count,
                                 "deleted": dm.deleted_adventures(app.save_dir)})
            elif path == "/api/point/delete":
                where = app.save_path(str(body["save"])) if body.get("save") else \
                    app.session.path if app.session else None
                if where is None:
                    raise ValueError("No adventure is open.")
                dm.delete_point(where, str(body.get("file", "")))
                self._send_json({"points": dm.list_points(where), "saves": app.saves()})
            elif path in ("/api/story/wrap", "/api/story/continue"):
                if app.session is None:
                    raise ValueError("No adventure is open.")
                if path.endswith("wrap"):
                    if not app.session.wrap_up():
                        raise ValueError("The story is already heading for its ending.")
                else:
                    app.session.keep_playing()
                self._send_json({"state": app.view()})
            elif path == "/api/pictures/settings":
                if "on" in body:
                    app.pictures.enabled = bool(body["on"])
                if body.get("style") and app.session is not None:
                    app.session.g["looks"]["style"] = str(body["style"])[:300]
                    app.session.save()
                self._send_json({"pictures": app.pictures.status(), "state": app.view()})
            elif path == "/api/pictures/redraw":
                if app.session is None or not app.session.redraw_picture():
                    raise ValueError("There's no picture to draw again yet, or pictures are off.")
                app.session.save()
                self._send_json({"ok": True})
            elif path == "/api/undo":
                if app.session is not None and app.session.g.get("hardcore"):
                    self._send_json({"error": "Hardcore games have no undo."}, 400)
                elif app.session is None or not app.session.undo_turn():
                    self._send_json({"error": "Nothing to undo."}, 400)
                else:
                    self._send_json({"state": app.view()})
            elif path == "/api/quit":
                # Save, answer the page, then stop the server (the Play command then exits).
                if app.session:
                    app.session.save()
                self._send_json({"ok": True})
                threading.Thread(target=self.httpd.shutdown, daemon=True).start()
            elif path == "/api/leave":
                if app.session:
                    app.session.save()
                app.session = None
                self._send_json({"saves": app.saves(), "deleted": dm.deleted_adventures(app.save_dir)})
            else:
                self._send_json({"error": "Not found."}, 404)
        except (ValueError, KeyError, OSError) as e:
            self._send_json({"error": str(e) or "That didn't work."}, 400)
        finally:
            app.busy.release()

    def _picture_file(self, path: str) -> None:
        """A picture of the story: saves/pictures/<adventure>/<file>. They never change once drawn."""
        m = PICTURE_FILE.fullmatch(path)
        folder = (self.app.save_dir / "pictures").resolve()
        file = (folder / m.group(1) / m.group(2)).resolve()
        if folder not in file.parents or not file.is_file():
            return self._send_json({"error": "Not found."}, 404)
        data = file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", IMAGE_TYPES[m.group(3)])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=31536000, immutable")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _listen(self) -> None:
        """The player's recorded words (a WAV from the page) -> text, with the story's names fixed."""
        length = int(self.headers.get("Content-Length") or 0)
        if not 44 < length <= 4_000_000:  # up to about two minutes at 16 kHz
            return self._send_json({"error": "That recording is empty or too long."}, 400)
        wav = self.rfile.read(length)
        try:
            heard = self.app.ears.hear(wav)
        except (RuntimeError, ValueError) as e:
            return self._send_json({"error": str(e)}, 503)
        s = self.app.session
        text = dm.fix_names(heard, s.known_names()) if s and heard else heard
        self._send_json({"text": text, "heard": heard})

    def _speak(self, body: dict) -> None:
        text = dm.speakable(str(body.get("text", "")))[:1200]
        voice = str(body.get("voice") or dm.DEFAULT_NARRATOR)
        try:
            speed = min(2.0, max(0.5, float(body.get("speed", 1.0))))
        except (TypeError, ValueError):
            speed = 1.0
        if not text or not dm.valid_voice(voice):
            return self._send_json({"error": "Nothing to say, or an unknown voice."}, 400)
        try:
            data = self.app.voice.speak(text, voice, speed)
        except (RuntimeError, ValueError) as e:
            return self._send_json({"error": str(e)}, 503)
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the page stopped wanting it (narration skipped)

    def _turn(self, body: dict) -> None:
        app = self.app
        if not app.busy.acquire(blocking=False):
            return self._send_json({"error": "The DM is still speaking."}, 409)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            gone = [False]

            def send(event: dict) -> None:
                if gone[0]:
                    return  # the page was closed; finish the turn anyway so it's saved
                try:
                    self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    gone[0] = True

            app.turn(str(body.get("action", "")), str(body.get("text", "")), send,
                     str(body.get("narrator", "")),
                     bool(body["pictures"]) if "pictures" in body else None)
        finally:
            app.busy.release()


def serve(client: dm.Ollama, save_dir: Path, port: int = 8766, open_browser: bool = True) -> None:
    app = App(client, save_dir)
    app.voice.warm_up()
    app.ears.warm_up()
    httpd = None
    for p in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            break
        except OSError:
            continue
    if httpd is None:
        print(dm.paint(f"  Couldn't find a free port near {port}.", dm.RED))
        sys.exit(1)
    httpd.daemon_threads = True
    Handler.app = app
    Handler.port = httpd.server_address[1]
    Handler.httpd = httpd
    url = f"http://127.0.0.1:{Handler.port}/"
    print(dm.paint("\n  ⚔  DUNGEON MASTER ARTIST  ⚔", dm.BOLD, dm.MAGENTA)
          + dm.paint(f"  v{dm.__version__}", dm.DIM))
    print(f"  Your game is at  {dm.paint(url, dm.CYAN, dm.BOLD)}")
    print(dm.paint("  Only this computer can open it. To stop, click Quit in the game or press Ctrl+C here.", dm.DIM))
    pics = app.pictures.status()
    if pics.get("ready"):
        print(dm.paint("  Pictures: on, drawn online by Cloudflare.", dm.DIM))
    else:
        print(dm.paint(f"  Pictures: off. {pics.get('reason', '')}", dm.DIM))
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if app.session:
            app.session.save()
        app.voice.stop()
        app.ears.stop()
        httpd.server_close()
        print(dm.paint("\n  Game saved. The lantern goes out.", dm.DIM))
