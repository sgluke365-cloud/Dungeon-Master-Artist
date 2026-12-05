"""Tests for Story Pictures, against a fake Cloudflare (no account or internet needed).

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import storypictures as sp  # noqa: E402
from fake_cloudflare import ACCOUNT, GOOD_TOKEN, Fake  # noqa: E402

BOOK = {
    "style": "storybook",
    "people": {
        "Wren": {"look": "young woman, short copper hair, green hooded cloak", "player": True},
        "Hobb": {"look": "stout old innkeeper, grey beard, stained apron"},
        "Mira Vell": {"look": "tall tiefling bard, lavender skin, curled horns"},
        "Brother Anselm": {"look": "gaunt monk, shaved head, grey robes"},
    },
    "places": {"The Gilded Goose": {"look": "low-beamed tavern, roaring hearth"}},
}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = Fake().start()

    @classmethod
    def tearDownClass(cls):
        cls.fake.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        os.environ["STORY_PICTURES_CONFIG"] = str(self.dir / "config")
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID", None)
        os.environ.pop("CLOUDFLARE_API_TOKEN", None)
        self.fake.requests.clear()
        self.fake.mode = "ok"
        self.fake.delay = 0
        self.client = sp.Cloudflare(ACCOUNT, GOOD_TOKEN, base=self.fake.url)
        self.folder = self.dir / "pics"

    def tearDown(self):
        self.tmp.cleanup()

    def book(self):
        return json.loads(json.dumps(BOOK))


class TestBasics(Base):
    def test_multipart_request(self):
        data = self.client.draw("a lantern", (256, 256), 7, [self.fake_png(100, 120), self.fake_png(200, 100)])
        self.assertEqual(sp.image_size(data), (256, 256))
        req = self.fake.requests[-1]
        self.assertEqual(req["fields"]["prompt"], "a lantern")
        self.assertEqual(req["fields"]["seed"], "7")
        self.assertEqual(set(req["images"]), {"input_image_0", "input_image_1"})
        self.assertEqual(req["images"]["input_image_1"]["size"], (200, 100))

    def fake_png(self, w, h):
        from fake_cloudflare import png
        return png(w, h)

    def test_errors_in_plain_words(self):
        bad = sp.Cloudflare(ACCOUNT, "wrong-token-xxxxxxxxxxxxxx", base=self.fake.url)
        with self.assertRaisesRegex(sp.PictureError, "didn't accept the API token"):
            bad.draw("x", (256, 256))
        wrong_account = sp.Cloudflare("f" * 32, GOOD_TOKEN, base=self.fake.url)
        with self.assertRaisesRegex(sp.PictureError, "couldn't find that account"):
            wrong_account.draw("x", (256, 256))
        self.fake.mode = "limit"
        with self.assertRaisesRegex(sp.PictureError, "free Cloudflare pictures are used up"):
            self.client.draw("x", (256, 256))
        self.fake.mode = "flagged"
        with self.assertRaisesRegex(sp.PictureError, "safety filter"):
            self.client.draw("x", (256, 256))

    def test_retries_once_after_a_server_error(self):
        self.fake.mode = "flaky"  # odd-numbered requests fail
        self.fake.count = 0
        data = self.client.draw("x", (256, 256))
        self.assertTrue(data.startswith(b"\x89PNG"))
        self.fake.mode = "error500"
        with self.assertRaisesRegex(sp.PictureError, "HTTP 500"):
            self.client.draw("x", (256, 256))

    def test_unreachable(self):
        c = sp.Cloudflare(ACCOUNT, GOOD_TOKEN, base="http://127.0.0.1:9/client/v4", timeout=2)
        with self.assertRaisesRegex(sp.PictureError, "Couldn't reach Cloudflare"):
            c.draw("x", (256, 256))

    def test_settings_saved_privately(self):
        self.assertFalse(sp.is_set_up())
        path = sp.save_settings({"account_id": ACCOUNT, "api_token": GOOD_TOKEN, "model": "flux-2-klein-4b"})
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertTrue(sp.is_set_up())
        self.assertTrue(sp.status()["ready"])
        os.environ["CLOUDFLARE_API_TOKEN"] = "from-env"
        try:
            self.assertEqual(sp.load_settings()["api_token"], "from-env")
        finally:
            del os.environ["CLOUDFLARE_API_TOKEN"]

    def test_usage_counted(self):
        self.client.draw("x", (1024, 512))
        self.client.draw("x", (400, 496))
        u = sp.usage_today()
        self.assertEqual(u["pictures"], 2)
        self.assertAlmostEqual(u["neurons"], round(2 * 26.1 + 26.1), delta=1)

    def test_image_size_jpeg(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow isn't installed")
        import io
        buf = io.BytesIO()
        Image.new("RGB", (321, 123)).save(buf, "JPEG")
        self.assertEqual(sp.image_size(buf.getvalue()), (321, 123))
        self.assertEqual(sp.image_kind(buf.getvalue()), ("jpg", "image/jpeg"))


class TestLookBook(Base):
    def test_who_is_in(self):
        b = self.book()
        self.assertEqual(sp.who_is_in(b, "Hobb pours you an ale while Mira tunes her lute"),
                         ["Hobb", "Wren", "Mira Vell"])
        self.assertEqual(sp.who_is_in(b, "the hobbit runs"), [])   # names are whole words, with capitals
        self.assertEqual(sp.who_is_in(b, "Anselm prays", ["Hobb"]), ["Brother Anselm", "Hobb"])
        self.assertEqual(sp.who_is_in(b, "An empty road at dusk"), [])

    def test_parse_shot(self):
        self.assertEqual(sp.parse_shot("wide: the hall"), ("wide", "the hall"))
        self.assertEqual(sp.parse_shot("Close-up, Hobb's face"), ("close", "Hobb's face"))
        self.assertEqual(sp.parse_shot("medium shot - two figures"), ("medium", "two figures"))
        self.assertEqual(sp.parse_shot("Hobb at the bar"), ("", "Hobb at the bar"))

    def test_remember(self):
        b = sp.new_book()
        sp.remember(b, "people", "Hobb", "old man")
        sp.remember(b, "people", "hobb", "")          # no look: keeps the old one
        self.assertEqual(b["people"], {"Hobb": {"look": "old man"}})
        sp.remember(b, "places", "The Old Mine", "dark shaft")
        self.assertEqual(sp.find(b["places"], "old mine"), "The Old Mine")


class TestDraw(Base):
    def test_first_scene_draws_references_then_reuses_them(self):
        b = self.book()
        r = sp.draw(b, {"shot": "wide: Wren steps in from the rain; Hobb waves from the bar",
                        "place": "The Gilded Goose"}, self.folder, self.client)
        # place + Wren + Hobb references, then the scene
        self.assertEqual(len(self.fake.requests), 4)
        self.assertEqual(set(r["refs"]["people"]), {"Wren", "Hobb"})
        self.assertEqual(set(r["refs"]["places"]), {"The Gilded Goose"})
        self.assertEqual(r["people"], ["Wren", "Hobb"])
        scene = self.fake.requests[-1]
        self.assertEqual(scene["fields"]["width"], "1024")
        self.assertEqual(len(scene["images"]), 3)
        prompt = scene["fields"]["prompt"]
        self.assertIn("The first reference image is the place The Gilded Goose", prompt)
        self.assertIn("The second reference image is Wren", prompt)
        self.assertIn("The third reference image is Hobb", prompt)
        self.assertIn("Wide shot", prompt)
        self.assertTrue((self.folder / r["file"]).is_file())
        # references are small enough to send back in (the fake refuses 512 and up)
        for req in self.fake.requests[:3]:
            w, h = int(req["fields"]["width"]), int(req["fields"]["height"])
            self.assertTrue(w < 512 and h < 512)
        self.assertTrue(sp.merge_refs(b, r["refs"]))

        self.fake.requests.clear()
        r2 = sp.draw(b, {"shot": "close: Hobb whispers", "place": "The Gilded Goose"}, self.folder, self.client)
        self.assertEqual(len(self.fake.requests), 1)  # nothing new to draw first
        self.assertEqual(r2["refs"], {"people": {}, "places": {}})
        self.assertIn("Close-up", self.fake.requests[0]["fields"]["prompt"])

    def test_book_is_not_changed(self):
        b = self.book()
        before = json.dumps(b, sort_keys=True)
        sp.draw(b, {"shot": "Hobb", "place": "Somewhere New"}, self.folder, self.client)
        self.assertEqual(json.dumps(b, sort_keys=True), before)

    def test_changed_look_redraws_from_the_old_reference(self):
        b = self.book()
        r = sp.draw(b, {"shot": "Hobb at the bar"}, self.folder, self.client)
        sp.merge_refs(b, r["refs"])
        old_ref = b["people"]["Hobb"]["ref"]
        b["people"]["Hobb"]["look"] = "stout old innkeeper, grey beard, now in a black mourning coat"
        self.fake.requests.clear()
        r = sp.draw(b, {"shot": "Hobb at the bar"}, self.folder, self.client)
        redraw = self.fake.requests[0]
        self.assertIn("Keep exactly the same person", redraw["fields"]["prompt"])
        self.assertEqual(len(redraw["images"]), 1)   # drawn from the old reference
        sp.merge_refs(b, r["refs"])
        self.assertNotEqual(b["people"]["Hobb"]["ref"], old_ref)
        # a new art style redraws references too
        b["style"] = "anime"
        self.fake.requests.clear()
        sp.draw(b, {"shot": "Hobb"}, self.folder, self.client)
        self.assertIn("anime", self.fake.requests[0]["fields"]["prompt"])
        self.assertEqual(len(self.fake.requests), 2)

    def test_at_most_four_references(self):
        b = self.book()
        b["people"]["Tam"] = {"look": "miller's boy"}
        sp.draw(b, {"shot": "Wren, Hobb, Mira, Anselm and Tam around a table", "place": "The Gilded Goose"},
                self.folder, self.client)
        scene = self.fake.requests[-1]
        self.assertEqual(len(scene["images"]), 4)  # the place and three people
        self.assertIn("Also in the picture: Brother Anselm, gaunt monk", scene["fields"]["prompt"])
        self.assertIn("Tam, miller's boy", scene["fields"]["prompt"])

    def test_unknown_people_and_no_place(self):
        r = sp.draw(sp.new_book(), {"shot": "An empty moonlit road"}, self.folder, self.client)
        self.assertEqual(len(self.fake.requests), 1)
        self.assertEqual(r["people"], [])
        self.assertIn("Wide shot: An empty moonlit road.", self.fake.requests[0]["fields"]["prompt"])

    def test_references_drawn_at_the_same_time(self):
        self.fake.delay = 0.6
        b = self.book()
        t = time.time()
        sp.draw(b, {"shot": "Wren, Hobb and Mira", "place": "The Gilded Goose"}, self.folder, self.client)
        took = time.time() - t
        self.assertLess(took, 0.6 * 2 + 0.5)  # 4 references at once, then the scene: not 5 in a row

    def test_nothing_works(self):
        self.fake.mode = "limit"
        with self.assertRaisesRegex(sp.PictureError, "used up"):
            sp.draw(self.book(), {"shot": "Hobb", "place": "The Gilded Goose"}, self.folder, self.client)

    def test_drawn_log(self):
        sp.draw(self.book(), {"shot": "Hobb"}, self.folder, self.client)
        lines = (self.folder / "drawn.jsonl").read_text().splitlines()
        self.assertEqual([json.loads(x)["kind"] for x in lines], ["people", "scene"])


class TestCommandLine(Base):
    def test_status_and_version(self):
        self.assertEqual(sp.main(["status"]), 1)   # not set up
        sp.save_settings({"account_id": ACCOUNT, "api_token": GOOD_TOKEN})
        self.assertEqual(sp.main(["status"]), 0)
        with self.assertRaises(SystemExit):
            sp.main(["--version"])

    def test_demo(self):
        sp.save_settings({"account_id": ACCOUNT, "api_token": GOOD_TOKEN})
        os.environ["STORY_PICTURES_API"] = self.fake.url
        old_base, old_here = sp.API_BASE, sp.HERE
        sp.API_BASE, sp.HERE = self.fake.url, self.dir
        try:
            self.assertEqual(sp.main(["demo"]), 0)
        finally:
            sp.API_BASE, sp.HERE = old_base, old_here
            del os.environ["STORY_PICTURES_API"]
        pages = list(self.dir.glob("demo-pictures/*/index.html"))
        self.assertEqual(len(pages), 1)
        self.assertEqual(len(self.fake.requests), 6)  # 3 references + 3 scenes


if __name__ == "__main__":
    unittest.main()
