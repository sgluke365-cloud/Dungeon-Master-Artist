"""A stand-in for Ollama, for tests: scripted DM replies, streamed in small pieces like a real model.

The reply is chosen by a phrase in the newest message ("I talk to the innkeeper" -> SCRIPT entry).
Every request is recorded, so tests can read the system prompt the game sent.

    python3 tests/fake_ollama.py --port 11500     run it on its own (for browser tests)
"""
from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List, Optional

SCRIPT = [
    ("A new adventure begins",
     "[LOCATION The Gilded Goose] [SCENE tavern night rain] "
     "[LOOK {name}: young woman, short copper hair, freckles, green hooded cloak] "
     "[LOOK The Gilded Goose: low-beamed tavern, roaring hearth, brass lanterns] "
     "[SHOT wide: {name} shakes the rain from her cloak inside the Gilded Goose]\n"
     "Rain drums on the shutters of the Gilded Goose. The fire is high, the room is loud, and a girl "
     "in a soaked shawl is staring straight at you from the corner table. On the notice board by the "
     "door, a sheet with the miller's name flaps in the draught.\n[QUEST + Find the missing miller]"),
    ("talk to the innkeeper",
     "[LOOK Hobb: stout old innkeeper, bald, bushy grey beard, stained leather apron] "
     "[SHOT close: Hobb leans across the bar toward {name}, glancing at the door]\n"
     "The innkeeper sets down a mug and leans close. [VOICE Hobb man] \"Tam? Went up the hill road "
     "three days back. Never came down.\" He glances at the door as if the hill might hear him."),
    ("look around",
     "The common room is warm and loud. Hobb polishes a mug that was clean an hour ago. Somewhere "
     "behind the stairs a fiddle starts up, slow and sad."),
    ("describe him again",
     "[LOOK Hobb: tall thin man with a red cloak] [SHOT medium: Hobb and {name} by the fire]\n"
     "Hobb pokes the fire and says nothing more."),
    ("mourning",
     "[LOOK Hobb: now stout old innkeeper, bald, bushy grey beard, black mourning coat] "
     "[SHOT medium: Hobb in a black coat stands beside {name} at the door]\n"
     "Hobb comes back down the stairs in a black coat, buttoned to the throat."),
    ("go to the mine",
     "[LOCATION Old Mine] [SCENE cave] [LOOK Old Mine: narrow timber-propped shaft, rusted cart rails] "
     "[SHOT wide: {name} climbs down into the dark shaft, lantern raised]\n"
     "Cold air rises from the shaft. Your lantern catches rusted rails and, deeper in, a scratching sound."),
    ("Maera",
     "[VOICE Maera woman old] \"You there,\" an old woman calls from the shadows. [SHOT medium: Maera "
     "beckons {name} from the shadows]\nShe doesn't wait for an answer."),
]
DEFAULT = "[SHOT medium: {name} waits by the fire]\nThe fire crackles. Nothing stirs for now."


class FakeOllama:
    def __init__(self, chunk: int = 14, delay: float = 0.02):
        self.chunk = chunk
        self.delay = delay
        self.requests: List[dict] = []
        self.name = "Wren"
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.extra: List[tuple] = []  # tests can add (phrase, reply) pairs, checked first

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def reply_for(self, messages: List[dict]) -> str:
        last = messages[-1]["content"] if messages else ""
        for phrase, reply in self.extra + SCRIPT:
            if phrase.lower() in last.lower():
                return reply.format(name=self.name)
        return DEFAULT.format(name=self.name)

    def start(self, port: int = 0) -> "FakeOllama":
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/api/tags":
                    data = json.dumps({"models": [{"name": "dungeon-master:latest"}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_error(404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                fake.requests.append(dict(body, time=time.time()))
                if not body.get("stream"):
                    data = json.dumps({"message": {"content": "The hero arrived at the Gilded Goose."}, "done": True}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                text = fake.reply_for(body.get("messages", []))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for i in range(0, len(text), fake.chunk):
                    line = json.dumps({"message": {"content": text[i:i + fake.chunk]}, "done": False}) + "\n"
                    self.wfile.write(line.encode())
                    self.wfile.flush()
                    time.sleep(fake.delay)
                self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=11500)
    ap.add_argument("--delay", type=float, default=0.03)
    ap.add_argument("--name", default="Wren")
    a = ap.parse_args()
    f = FakeOllama(delay=a.delay)
    f.name = a.name
    f.start(a.port)
    print(f"Fake Ollama at {f.url}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
