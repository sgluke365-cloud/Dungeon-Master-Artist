"""Tests for the pictures in the game: the engine, the server and the look book, with a fake
Ollama and a fake Cloudflare (no model, account or internet needed).

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parent
sys.path.insert(0, str(GAME))
sys.path.insert(0, str(HERE))

from fake_cloudflare import ACCOUNT, GOOD_TOKEN, Fake  # noqa: E402
from fake_ollama import FakeOllama  # noqa: E402

CLOUD = Fake().start()
os.environ["STORY_PICTURES_API"] = CLOUD.url  # read when web.py loads storypictures.py
CONFIG = tempfile.TemporaryDirectory()
os.environ["STORY_PICTURES_CONFIG"] = CONFIG.name

import dm  # noqa: E402
import web  # noqa: E402

OLD_SAVE = {  # an adventure saved by Local Dungeon Master 1.7.0: no looks, no pictures
    "version": 1, "created": "2026-12-05T13:37:29", "setting": "A rain-soaked river town",
    "character": dm.make_character("Luke", "Fighter", dm.roll_stats("Fighter"), ""),
    "location": "The Gilded Goose", "quests": ["Find the missing miller"], "summary": "",
    "history": [{"role": "user", "content": "(Engine) A new adventure begins."},
                {"role": "assistant", "content": "[LOCATION The Gilded Goose] Rain on the shutters."}],
    "pending": [], "turn": 1, "length": "short", "hardcore": False, "main_quest": "Find the missing miller",
    "log": [{"k": "dm", "s": "Rain on the shutters.", "say": []}], "trail": ["The Gilded Goose"],
    "places": {"The Gilded Goose": "tavern"}, "cast": {}, "app_version": "1.7.0",
}


def set_up_cloudflare(on: bool = True) -> None:
    path = Path(CONFIG.name) / "settings.json"
    if on:
        path.write_text(json.dumps({"account_id": ACCOUNT, "api_token": GOOD_TOKEN}))
    elif path.exists():
        path.unlink()


class GameBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saves = Path(self.tmp.name) / "saves"
        self.ollama = FakeOllama(chunk=12, delay=0.02).start()
        CLOUD.requests.clear()
        CLOUD.mode, CLOUD.delay = "ok", 0.05
        set_up_cloudflare(True)
        self.app = web.App(dm.Ollama(self.ollama.url, "dungeon-master", 8192), self.saves)
        self.events = []

    def tearDown(self):
        self.ollama.stop()
        self.tmp.cleanup()

    def new_game(self, **kw):
        self.app.new_game(dict({"name": "Wren", "class": "Rogue", "setting": 0}, **kw))
        return self.app.session

    def turn(self, action, text="", pictures=True):
        self.app.turn(action, text, self.events.append, "", pictures)

    def settle(self, timeout=8.0):
        """Wait for the picture desk to finish, then keep its pictures (as the page's poll does)."""
        end = time.time() + timeout
        while time.time() < end:
            with self.app.pictures.cond:
                idle = not self.app.pictures.drawing and self.app.pictures.waiting is None
            if idle:
                break
            time.sleep(0.05)
        self.app.picture_events(0)
        return self.app.session

    def system_prompt(self):
        return self.ollama.requests[-1]["messages"][0]["content"]

    def scene_requests(self):
        return [r for r in CLOUD.requests if r["fields"].get("width") == "1024"]


class TestPictures(GameBase):
    def test_opening_draws_hero_place_and_scene(self):
        s = self.new_game()
        self.turn("begin")
        prompt = self.system_prompt()
        self.assertIn("PICTURES", prompt)
        self.assertIn("[SHOT wide: Wren pushes open", prompt)
        self.assertIn("[LOOK Wren: ...] describing how Wren looks", self.ollama.requests[-1]["messages"][-1]["content"])
        s = self.settle()
        looks = s.g["looks"]
        self.assertEqual(looks["people"]["Wren"]["look"], "young woman, short copper hair, freckles, green hooded cloak")
        self.assertTrue(looks["people"]["Wren"]["player"])
        self.assertIn("The Gilded Goose", looks["places"])
        self.assertTrue(looks["people"]["Wren"].get("ref"))
        self.assertTrue(looks["places"]["The Gilded Goose"].get("ref"))
        dm_entry = [e for e in s.g["log"] if e["k"] == "dm"][-1]
        self.assertTrue(dm_entry.get("pic"))
        self.assertTrue((s.picture_dir() / dm_entry["pic"]).is_file())
        scene = self.scene_requests()[-1]
        self.assertEqual(len(scene["images"]), 2)  # the tavern and Wren
        self.assertIn("night", scene["fields"]["prompt"])
        v = self.app.view()
        self.assertTrue(v["picture"]["url"].endswith(dm_entry["pic"]))
        self.assertEqual({l["name"] for l in v["looks"]}, {"Wren", "The Gilded Goose"})
        # LOOK and SHOT tags never reach the screen
        self.assertNotIn("[", dm_entry["s"])
        self.assertNotIn("LOOK", "".join(e.get("s", "") for e in self.events if e.get("t") == "text"))
        self.assertEqual([e["t"] for e in self.events][:1], ["begin"])
        self.assertTrue(self.events[0]["id"])

    def test_picture_starts_while_the_dm_is_still_writing(self):
        self.ollama.delay = 0.08  # a slow model: about 3.6 seconds for the opening
        s = self.new_game()
        self.turn("begin")
        reply_end = time.time()
        first_cloud = min(r["time"] for r in CLOUD.requests)
        # The tags come first, so drawing starts well before the reply is written.
        self.assertLess(first_cloud, reply_end - 1.0)
        self.settle()

    def test_new_character_gets_a_portrait_and_is_reused(self):
        self.new_game()
        self.turn("begin")
        self.settle()
        CLOUD.requests.clear()
        self.turn("say", "I talk to the innkeeper")
        s = self.settle()
        self.assertIn("Hobb", s.g["looks"]["people"])
        portraits = [r for r in CLOUD.requests if r["fields"]["width"] == "400"]
        self.assertEqual(len(portraits), 1)  # only Hobb is new
        scene = self.scene_requests()[-1]
        self.assertEqual(len(scene["images"]), 3)  # tavern, Hobb, Wren
        self.assertIn("Close-up", scene["fields"]["prompt"])
        self.assertIn("Already described with LOOK", self.system_prompt())
        CLOUD.requests.clear()
        self.turn("say", "I talk to the innkeeper again")
        self.settle()
        self.assertEqual(len(CLOUD.requests), 1)  # nothing new: just the scene

    def test_first_look_is_kept_unless_it_changes_with_now(self):
        self.new_game()
        self.turn("begin")
        self.turn("say", "I talk to the innkeeper")
        s = self.settle()
        hobb = s.g["looks"]["people"]["Hobb"]
        old_ref = hobb["ref"]
        self.turn("say", "describe him again")
        s = self.settle()
        self.assertIn("grey beard", s.g["looks"]["people"]["Hobb"]["look"])  # the new words were ignored
        CLOUD.requests.clear()
        self.turn("say", "Hobb goes to put on mourning clothes")
        s = self.settle()
        hobb = s.g["looks"]["people"]["Hobb"]
        self.assertIn("black mourning coat", hobb["look"])
        self.assertFalse(hobb["look"].startswith("now"))
        self.assertNotEqual(hobb["ref"], old_ref)
        redraw = [r for r in CLOUD.requests if "Keep exactly the same person" in r["fields"]["prompt"]]
        self.assertEqual(len(redraw), 1)
        self.assertEqual(len(redraw[0]["images"]), 1)

    def test_no_shot_still_gets_a_picture(self):
        self.new_game()
        self.turn("begin")
        self.settle()
        CLOUD.requests.clear()
        self.turn("say", "I look around")
        s = self.settle()
        self.assertEqual(len(self.scene_requests()), 1)
        self.assertIn("The common room is warm and loud", self.scene_requests()[0]["fields"]["prompt"])
        self.assertTrue([e for e in s.g["log"] if e["k"] == "dm"][-1].get("pic"))

    def test_voice_without_look_gets_a_guessed_look(self):
        self.new_game()
        self.turn("begin")
        self.turn("say", "Maera calls")
        s = self.settle()
        maera = s.g["looks"]["people"]["Maera"]
        self.assertTrue(maera["guessed"])
        self.assertEqual(maera["look"], "old woman")
        self.assertTrue(maera.get("ref"))

    def test_new_place(self):
        self.new_game()
        self.turn("begin")
        self.settle()
        self.turn("say", "I go to the mine")
        s = self.settle()
        self.assertEqual(s.g["looks"]["places"]["Old Mine"]["look"], "narrow timber-propped shaft, rusted cart rails")
        self.assertTrue(s.g["looks"]["places"]["Old Mine"].get("ref"))
        self.assertIn("in Old Mine", self.scene_requests()[-1]["fields"]["prompt"])

    def test_undo_goes_back_to_the_earlier_picture(self):
        self.new_game()
        self.turn("begin")
        first = self.settle().latest_picture()
        self.turn("say", "I talk to the innkeeper")
        second = self.settle().latest_picture()
        self.assertNotEqual(first["file"], second["file"])
        self.assertTrue(self.app.session.undo_turn())
        self.assertEqual(self.app.session.latest_picture()["file"], first["file"])
        self.assertNotIn("Hobb", self.app.session.g["looks"]["people"])

    def test_players_own_look_wins(self):
        s = self.new_game(looks="tall elf, silver hair, blue robes", style="anime")
        self.turn("begin")
        s = self.settle()
        self.assertEqual(s.g["looks"]["people"]["Wren"]["look"], "tall elf, silver hair, blue robes")
        self.assertEqual(s.g["looks"]["style"], "anime")
        self.assertIn("Looks: tall elf, silver hair, blue robes", self.system_prompt())
        self.assertNotIn("[LOOK Wren: ...] describing", self.ollama.requests[-1]["messages"][-1]["content"])
        self.assertIn("anime", self.scene_requests()[-1]["fields"]["prompt"])

    def test_pictures_off(self):
        self.new_game()
        self.turn("begin", pictures=False)
        self.settle()
        self.assertNotIn("PICTURES", self.system_prompt())
        self.assertEqual(CLOUD.requests, [])

    def test_not_set_up(self):
        set_up_cloudflare(False)
        try:
            self.new_game()
            self.turn("begin")
            self.settle()
            self.assertNotIn("PICTURES", self.system_prompt())
            self.assertEqual(CLOUD.requests, [])
            self.assertFalse(self.app.pictures.status()["ready"])
            self.assertTrue(self.app.session.g["log"])  # the story went on
        finally:
            set_up_cloudflare(True)

    def test_daily_limit_does_not_stop_the_story(self):
        CLOUD.mode = "limit"
        self.new_game()
        self.turn("begin")
        events, _ = self.app.pictures.wait(0, timeout=0)
        self.settle()
        events, _ = self.app.pictures.wait(0, timeout=0)
        failed = [e for e in events if e["kind"] == "failed"]
        self.assertTrue(failed)
        self.assertIn("used up", failed[-1]["error"])
        self.assertTrue([e for e in self.app.session.g["log"] if e["k"] == "dm"])

    def test_old_save_loads_and_is_asked_for_looks(self):
        self.saves.mkdir(parents=True)
        (self.saves / "luke-20261205-133729.json").write_text(json.dumps(OLD_SAVE))
        self.app.load("luke-20261205-133729.json")
        self.ollama.name = "Luke"
        s = self.app.session
        self.assertEqual(s.g["looks"], {"style": "storybook", "people": {}, "places": {}})
        self.assertIsNone(self.app.view()["picture"])
        self.turn("say", "I talk to the innkeeper")
        sent = self.ollama.requests[-1]["messages"][-1]["content"]
        self.assertIn("Pictures are on now", sent)
        self.assertIn("[LOOK Luke: ...]", sent)
        s = self.settle()
        self.assertTrue([e for e in s.g["log"] if e["k"] == "dm"][-1].get("pic"))
        luke = s.g["looks"]["people"]["Luke"]
        self.assertTrue(luke["guessed"] and luke["player"])  # a guess from the class, until the DM describes him
        self.turn("say", "I look around again")
        self.assertNotIn("Pictures are on now", self.ollama.requests[-1]["messages"][-1]["content"])

    def test_redraw(self):
        self.new_game()
        self.turn("begin")
        first = self.settle().latest_picture()
        CLOUD.requests.clear()
        self.assertTrue(self.app.session.redraw_picture())
        s = self.settle()
        self.assertEqual(len(CLOUD.requests), 1)
        self.assertNotEqual(s.latest_picture()["file"], first["file"])
        self.assertEqual(s.latest_picture()["id"], first["id"])

    def test_save_points_keep_pictures(self):
        self.new_game()
        self.turn("begin")
        self.settle()
        point = self.app.session.save_point("Before the innkeeper")
        self.turn("say", "I talk to the innkeeper")
        self.settle()
        self.app.session.go_back(point["file"])
        s = self.app.session
        self.assertNotIn("Hobb", s.g["looks"]["people"])
        self.assertTrue((s.picture_dir() / s.latest_picture()["file"]).is_file())

    def test_terminal_ignores_pictures(self):
        game = copy.deepcopy(OLD_SAVE)
        s = dm.Session(game, dm.Ollama(self.ollama.url, "dungeon-master", 8192), self.saves / "t.json",
                       web.quiet_ui())
        self.assertFalse(s.pictures_on())
        s.act("I talk to the innkeeper")
        self.assertNotIn("PICTURES", self.system_prompt())
        self.assertIn("Hobb", s.g["looks"]["people"])  # looks are still kept, for later
        self.assertNotIn("LOOK", s.g["log"][-1]["s"])


class TestEarlyPortraitsAndPlaces(GameBase):
    def test_described_place_is_a_place(self):
        self.ollama.extra = [("square", "[LOCATION Oakhaven Village] [SCENE town day] "
                              "[LOOK Village Square: cobblestone paving, timber-framed houses, hanging flower "
                              "baskets, central fountain] [LOOK Bram: wiry old man, bald, leather apron] "
                              "[SHOT wide: {name} stands in the village square beside Bram]\nThe square is busy.")]
        self.new_game()
        self.turn("say", "I walk to the square")
        s = self.settle()
        self.assertIn("Village Square", s.g["looks"]["places"])
        self.assertNotIn("Village Square", s.g["looks"]["people"])
        self.assertIn("Bram", s.g["looks"]["people"])

    def test_place_filed_as_a_person_by_1_0_0_is_moved(self):
        game = dict(OLD_SAVE, looks={"style": "storybook", "places": {}, "people": {
            "Luke": {"look": "athletic man", "player": True, "ref": "person-luke.jpg"},
            "Village Square": {"look": "cobblestone paving, timber-framed houses, central fountain",
                               "ref": "person-village-square.jpg", "ref_look": "x"},
            "Hobb": {"look": "stout old man, grey beard"}}})
        self.saves.mkdir(parents=True)
        (self.saves / "luke.json").write_text(json.dumps(game))
        self.app.load("luke.json")
        looks = self.app.session.g["looks"]
        self.assertEqual(looks["places"]["Village Square"], {"look": "cobblestone paving, timber-framed houses, central fountain"})
        self.assertEqual(set(looks["people"]), {"Luke", "Hobb"})

    def test_portrait_starts_when_described(self):
        self.ollama.delay = 0.06
        long_story = " ".join(["The fire crackles and the rain keeps on."] * 12)
        self.ollama.extra = [("stranger", "[LOOK Hobb: stout old innkeeper, bald, grey beard, stained apron]\n"
                              + long_story + " [SHOT close: Hobb leans toward {name}]")]
        self.new_game()
        self.turn("begin")
        self.settle()
        CLOUD.requests.clear()
        start = time.time()
        self.turn("say", "I greet the stranger")
        reply_end = time.time()
        s = self.settle()
        portraits = [r for r in CLOUD.requests if r["fields"]["width"] == "400"]
        self.assertEqual(len(portraits), 1)  # started early, drawn once, used by the scene
        self.assertLess(portraits[0]["time"] - start, (reply_end - start) / 2)
        scene = self.scene_requests()[-1]
        self.assertEqual(len(scene["images"]), 3)  # tavern, Hobb, Wren
        self.assertTrue(s.g["looks"]["people"]["Hobb"].get("ref"))

    def test_heros_portrait_starts_when_created(self):
        self.ollama.delay = 0.05
        self.new_game(looks="young woman, short copper hair, green hooded cloak")
        end = time.time() + 5
        while time.time() < end and not CLOUD.requests:
            time.sleep(0.05)
        self.assertEqual(CLOUD.requests[0]["fields"]["width"], "400")  # before the DM says a word
        self.turn("begin")
        s = self.settle()
        wren = [r for r in CLOUD.requests if r["fields"]["width"] == "400" and "of Wren" in r["fields"]["prompt"]]
        self.assertEqual(len(wren), 1)
        self.assertTrue(s.g["looks"]["people"]["Wren"].get("ref"))


class TestDeleting(GameBase):
    def make_adventure(self, name="Wren"):
        self.new_game(name=name)
        self.turn("begin")
        s = self.settle()
        s.save_point("Before the inn")
        path = s.path
        self.app.session = None
        return path

    def test_delete_and_bring_back(self):
        path = self.make_adventure()
        pics = path.parent / "pictures" / path.stem
        self.assertTrue(path.is_file() and dm.points_dir(path).is_dir() and pics.is_dir())
        name = dm.delete_adventure(path)
        self.assertFalse(path.exists() or dm.points_dir(path).exists() or pics.exists())
        trash = path.parent / "deleted" / name
        self.assertTrue((trash / path.name).is_file() and (trash / "points").is_dir() and (trash / "pictures").is_dir())
        self.assertEqual(self.app.saves(), [])
        self.assertEqual(dm.deleted_adventures(path.parent)["count"], 1)
        self.assertEqual(dm.restore_adventure(path.parent, name), path.name)
        self.assertTrue(path.is_file() and dm.points_dir(path).is_dir() and pics.is_dir())
        self.assertFalse(trash.exists())
        self.assertEqual(len(self.app.saves()[0]["points"]), 1)
        self.assertGreaterEqual(self.app.saves()[0]["pictures"], 1)

    def test_deleted_twice_and_emptied(self):
        path = self.make_adventure()
        first = dm.delete_adventure(path)
        path.write_text(json.dumps(OLD_SAVE))  # an adventure of the same name again
        second = dm.delete_adventure(path)
        self.assertNotEqual(first, second)
        self.assertEqual(dm.deleted_adventures(path.parent)["count"], 2)
        self.assertEqual(dm.empty_deleted(path.parent), 2)
        self.assertEqual(dm.deleted_adventures(path.parent), {"count": 0, "mb": 0.0})
        with self.assertRaises(ValueError):
            dm.restore_adventure(path.parent, first)

    def test_bad_names(self):
        for bad in ("", "../x", "a/b", "deleted/../../x"):
            with self.assertRaises(ValueError):
                dm.restore_adventure(self.saves, bad)
        with self.assertRaises(ValueError):
            dm.delete_adventure(self.saves / "nothing.json")

    def test_restore_merges_a_late_picture(self):
        path = self.make_adventure()
        name = dm.delete_adventure(path)
        late = path.parent / "pictures" / path.stem
        late.mkdir(parents=True)
        (late / "scene-late.jpg").write_bytes(b"x")  # finished drawing after the delete
        dm.restore_adventure(path.parent, name)
        self.assertTrue((late / "scene-late.jpg").is_file())
        self.assertGreater(len(list(late.glob("scene-*"))), 1)


class TestServer(GameBase):
    def setUp(self):
        super().setUp()
        web.Handler.app = self.app
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        self.httpd.daemon_threads = True
        web.Handler.port = self.httpd.server_address[1]
        web.Handler.httpd = self.httpd
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{web.Handler.port}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def get(self, path, timeout=30):
        with urllib.request.urlopen(self.base + path, timeout=timeout) as r:
            return r.status, r.headers.get("Content-Type"), r.read()

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()

    def test_hello_turn_poll_and_files(self):
        hello = json.loads(self.get("/api/hello")[2])
        self.assertEqual(hello["game"], "Dungeon Master Artist")
        self.assertTrue(hello["pictures"]["ready"])
        self.assertEqual(hello["version"], dm.__version__)
        self.post("/api/new", {"name": "Wren", "class": "Rogue", "setting": 0, "looks": "", "style": "ink"})
        lines = self.post("/api/turn", {"action": "begin", "pictures": True}).decode().splitlines()
        begin = json.loads(lines[0])
        self.assertEqual(begin["t"], "begin")
        seq, got = 0, []
        end = time.time() + 10
        while time.time() < end and not any(e["kind"] == "picture" for e in got):
            d = json.loads(self.get(f"/api/pictures?after={seq}")[2])
            got += d["events"]
            seq = d["seq"]
        pic = [e for e in got if e["kind"] == "picture"][0]
        self.assertEqual(pic["id"], begin["id"])
        status, kind, data = self.get(pic["url"])
        self.assertEqual((status, kind), (200, "image/png"))
        self.assertTrue(data.startswith(b"\x89PNG"))
        state = json.loads(self.get("/api/state")[2])["state"]
        self.assertEqual(state["picture"]["url"], pic["url"])  # kept in the adventure by the poll
        self.assertEqual(state["style"], "ink")
        saves = json.loads(self.get("/api/hello")[2])["saves"]
        self.assertEqual(saves[0]["picture"], pic["url"])

    def test_only_story_pictures_are_served(self):
        for bad in ("/pictures/../dm.py", "/pictures/x/..%2f..%2fdm.py", "/pictures/x/nothing.jpg",
                    "/pictures/x/y.txt"):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.get(bad)
            self.assertEqual(e.exception.code, 404)

    def test_settings(self):
        self.post("/api/new", {"name": "Wren", "class": "Rogue", "setting": 0})
        d = json.loads(self.post("/api/pictures/settings", {"on": False, "style": "dark"}))
        self.assertFalse(d["pictures"]["on"])
        self.assertEqual(d["state"]["style"], "dark")
        self.assertFalse(self.app.pictures.ready())
        self.post("/api/pictures/settings", {"on": True})
        self.assertTrue(self.app.pictures.ready())

    def test_delete_restore_empty(self):
        self.post("/api/new", {"name": "Wren", "class": "Rogue", "setting": 0})
        self.post("/api/turn", {"action": "begin", "pictures": False})
        file = json.loads(self.get("/api/state")[2])["state"]["file"]
        d = json.loads(self.post("/api/delete", {"file": file}))  # the open adventure: closes it
        self.assertEqual(d["saves"], [])
        self.assertEqual(d["deleted"]["count"], 1)
        self.assertIsNone(self.app.session)
        r = json.loads(self.post("/api/restore", {"undo": d["undo"]}))
        self.assertEqual([s["file"] for s in r["saves"]], [file])
        self.post("/api/delete", {"file": file})
        e = json.loads(self.post("/api/deleted/empty", {}))
        self.assertEqual((e["emptied"], e["deleted"]["count"], e["saves"]), (1, 0, []))
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.post("/api/delete", {"file": "../web.py"})
        self.assertEqual(err.exception.code, 400)
        self.assertTrue((GAME / "web.py").is_file())

    def test_poll_waits_then_answers(self):
        t = time.time()
        threading.Timer(0.4, lambda: self.app.pictures.request(
            {"id": "x", "save": "none.json", "folder": self.tmp.name, "book": {}, "shot": "a road"})).start()
        d = json.loads(self.get("/api/pictures?after=0")[2])
        self.assertGreater(time.time() - t, 0.3)
        self.assertEqual(d["events"][0]["kind"], "drawing")


if __name__ == "__main__":
    unittest.main()
