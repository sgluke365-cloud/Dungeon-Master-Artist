#!/usr/bin/env python3
"""Dungeon Master Artist: a solo tabletop RPG run by an AI model on your own computer,
with a picture of every moment.

Needs Python 3.9+ and Ollama (https://ollama.com) with the "dungeon-master" model
built by ./setup.sh. No other packages. Pictures are drawn online by Cloudflare through
storypictures.py, once it's set up (double-click Set up Cloudflare). Based on Local Dungeon
Master 1.7.0; versioned on its own from 1.0.0.

    python3 dm.py                      continue a saved game or start a new one
    python3 dm.py --new                start a new game straight away
    python3 dm.py --model gemma4:12b   use any Ollama model directly
    python3 dm.py --web                play in your browser
    python3 dm.py --version            show which version this is

The model tells the story. This script does what language models are bad at:
real dice, the character sheet, hit points, inventory, saving, and remembering
the story once it no longer fits in the model's context window.
"""
from __future__ import annotations

# The version of the game. Raise it on every update and add a CHANGELOG.md entry
# (MAJOR.MINOR.PATCH: fixes -> patch, new features -> minor, breaking changes -> major).
__version__ = "1.1.0"

import argparse
import copy
import difflib
import hashlib
import json
import os
import random
import re
import shutil
import uuid
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Tuple

try:
    import readline  # noqa: F401  arrow keys and history at the prompt
except ImportError:  # pragma: no cover
    pass


# --------------------------------------------------------------------------- terminal

COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
BOLD, DIM, ITALIC = "1", "2", "3"
RED, GREEN, YELLOW, BLUE, MAGENTA, CYAN = "31", "32", "33", "34", "35", "36"


def paint(text: str, *codes: str) -> str:
    if not COLOR or not codes:
        return text
    return "\033[" + ";".join(codes) + "m" + text + "\033[0m"


def term_width() -> int:
    cols = shutil.get_terminal_size((90, 24)).columns
    if cols < 30:  # some terminals report 0 columns
        cols = 90
    return min(cols, 96) - 2


def prompt_text() -> str:
    if not COLOR:
        return "> "
    # \001 and \002 tell readline the colour codes take no space on screen.
    return "\001\033[1;36m\002> \001\033[0m\002"


def ask(question: str, default: str = "") -> str:
    try:
        answer = input(question).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(0)
    return answer or default


# --------------------------------------------------------------------------- dice

RNG = random.SystemRandom()  # real randomness from the operating system
DICE_RE = re.compile(r"^\s*(\d*)\s*d\s*(\d+)\s*(?:([+-])\s*(\d+))?\s*$", re.I)


def die(sides: int) -> int:
    return RNG.randint(1, sides)


def roll_dice(expr: str) -> Tuple[int, str]:
    """Roll an expression like '2d6+3'. Returns (total, 'rolls + modifier' text)."""
    m = DICE_RE.match(expr)
    if not m:
        raise ValueError(f"'{expr}' isn't a dice roll. Try something like 1d20+3 or 2d6.")
    count, sides = int(m.group(1) or 1), int(m.group(2))
    if not (1 <= count <= 100 and 2 <= sides <= 1000):
        raise ValueError("That's a lot of dice. Keep it to 100 dice of up to 1000 sides.")
    modifier = int(m.group(4) or 0) * (-1 if m.group(3) == "-" else 1)
    rolls = [die(sides) for _ in range(count)]
    detail = " + ".join(str(r) for r in rolls)
    if count > 1:
        detail = f"({detail})"
    if modifier:
        detail += f" {'+' if modifier > 0 else '-'} {abs(modifier)}"
    return sum(rolls) + modifier, detail


def dice_tray() -> str:
    """Pre-rolled dice the DM must use for enemies and random events."""
    tray = [(20, 6), (12, 2), (10, 3), (8, 4), (6, 6), (4, 4), (100, 2)]
    return "  ".join(f"d{s}: " + ", ".join(str(die(s)) for _ in range(n)) for s, n in tray)


# --------------------------------------------------------------------------- rules

STATS = ["STR", "DEX", "CON", "INT", "WIS", "CHA"]
STAT_NAMES = {"STR": "Strength", "DEX": "Dexterity", "CON": "Constitution",
              "INT": "Intelligence", "WIS": "Wisdom", "CHA": "Charisma"}
SKILLS = {
    "athletics": "STR", "acrobatics": "DEX", "stealth": "DEX", "sleight": "DEX",
    "lockpicking": "DEX", "arcana": "INT", "history": "INT", "investigation": "INT",
    "nature": "INT", "religion": "INT", "perception": "WIS", "insight": "WIS",
    "survival": "WIS", "medicine": "WIS", "animal": "WIS", "persuasion": "CHA",
    "deception": "CHA", "intimidation": "CHA", "performance": "CHA",
}
XP_TABLE = [0, 300, 900, 2700, 6500, 14000, 23000, 34000, 48000, 64000]  # level cap 10

# How long a story runs. The DM is paced through three acts and a finale, then writes the ending.
LENGTHS = {
    "short": {"label": "Short story", "turns": 30, "blurb": "one evening, about 30 turns"},
    "campaign": {"label": "Campaign", "turns": 100, "blurb": "several evenings, about 100 turns"},
    "endless": {"label": "Endless", "turns": 0, "blurb": "no set ending, as long as you like"},
}
DEFAULT_LENGTH = "short"
OUTCOMES = {"victory": "Victory", "defeat": "Defeat", "bittersweet": "A bittersweet ending",
            "death": "Fallen"}
OUTCOME_WORDS = {"victory": "victory", "win": "victory", "won": "victory", "triumph": "victory",
                 "success": "victory", "defeat": "defeat", "loss": "defeat", "lost": "defeat",
                 "failure": "defeat", "bittersweet": "bittersweet", "mixed": "bittersweet",
                 "death": "death", "dead": "death", "died": "death"}
# Where a story is, by how far through its length it is: (stage, fraction it lasts until).
STAGES = [("beginning", 0.2), ("middle", 0.6), ("climax", 0.85), ("finale", 1.2), ("overdue", 1.5)]
STAGE_TEXT = {
    "beginning": "Act 1 of 3, the beginning. Introduce the world, the main quest and the people who "
                 "matter. Give the story one clear main goal that can be won or lost by the end. "
                 "Plant a mystery or two.",
    "middle": "Act 2 of 3, the middle. Raise the stakes: complications, clues, a setback or a "
              "betrayal. Steer the story toward the main quest's final showdown.",
    "climax": "Act 3 of 3, the climax is coming. No new side quests. Tie the threads together and "
              "lead the player to the final confrontation of the main quest.",
    "finale": "The finale. The final confrontation is now. Resolve the main quest within the next "
              "turn or two, win or lose. Once it is resolved, write the final scene and a short "
              "epilogue (what becomes of {name} and the world), then end your reply with "
              "[END victory], [END defeat] or [END bittersweet].",
    "overdue": "The story has run past its length. End it in this reply: resolve the main quest now, "
               "write the final scene and a short epilogue, then [END victory], [END defeat] or "
               "[END bittersweet].",
}

CLASSES = {
    "Fighter": {
        "blurb": "tough, armored, hits hard",
        "hit_die": 10,
        "priority": ["STR", "CON", "DEX", "WIS", "CHA", "INT"],
        "ac": ("fixed", 16),
        "attack": {"name": "Longsword", "stat": "STR", "damage": "1d8"},
        "features": ["Second Wind: once per rest, heal 1d10 + level"],
        "items": ["Longsword", "Chain mail", "Backpack", "Rations", "Torch", "Torch",
                  "Healing potion"],
    },
    "Rogue": {
        "blurb": "sneaky, quick, deadly from the shadows",
        "hit_die": 8,
        "priority": ["DEX", "CON", "CHA", "WIS", "INT", "STR"],
        "ac": ("dex", 11),
        "attack": {"name": "Shortsword", "stat": "DEX", "damage": "1d6"},
        "features": ["Sneak Attack: +1d6 damage once per turn when the target is distracted "
                     "or caught unaware",
                     "Expert at stealth, lockpicking and spotting traps"],
        "items": ["Shortsword", "Dagger", "Dagger", "Leather armor", "Thieves' tools",
                  "Rope (50 ft)", "Healing potion"],
    },
    "Wizard": {
        "blurb": "fragile, but commands arcane magic",
        "hit_die": 6,
        "priority": ["INT", "CON", "DEX", "WIS", "CHA", "STR"],
        "ac": ("dex", 10),
        "attack": {"name": "Fire Bolt", "stat": "INT", "damage": "1d10"},
        "features": ["Spells: Fire Bolt (at will), Magic Missile (three 1d4+1 darts that never "
                     "miss), Sleep, Shield. 2 spell slots, restored by a long rest"],
        "items": ["Spellbook", "Quarterstaff", "Arcane focus", "Ink and quill", "Rations",
                  "Healing potion"],
    },
    "Cleric": {
        "blurb": "divine healer and holy warrior",
        "hit_die": 8,
        "priority": ["WIS", "CON", "STR", "CHA", "DEX", "INT"],
        "ac": ("fixed", 16),
        "attack": {"name": "Mace", "stat": "STR", "damage": "1d6"},
        "features": ["Spells: Sacred Flame (at will, 1d8 radiant), Cure Wounds (heal 1d8 + WIS), "
                     "Bless, Guiding Bolt. 2 spell slots, restored by a long rest"],
        "items": ["Mace", "Scale mail", "Shield", "Holy symbol", "Rations", "Healing potion"],
    },
}

SETTINGS = [
    ("Classic fantasy", "a classic high-fantasy realm of taverns, ancient ruins, "
                        "scheming nobles and dragons"),
    ("Grim and dark", "a grim, rain-soaked land of plague villages, cursed forests and "
                      "hard moral choices"),
    ("Cosmic horror", "a fog-bound coastal region where something old stirs beneath the "
                      "sea and people's sanity frays"),
    ("Pirates and islands", "a sun-bleached archipelago of pirate havens, sunken treasure, "
                            "storms and sea monsters"),
]


def mod(score: int) -> int:
    return (score - 10) // 2


def prof_bonus(level: int) -> int:
    return 2 + (level - 1) // 4


def roll_stats(cls: str) -> dict:
    """4d6 drop the lowest, six times, best scores in the class's key stats."""
    scores = sorted((sum(sorted(die(6) for _ in range(4))[1:]) for _ in range(6)), reverse=True)
    by_priority = dict(zip(CLASSES[cls]["priority"], scores))
    return {s: by_priority[s] for s in STATS}


def make_character(name: str, cls: str, stats: dict, backstory: str) -> dict:
    info = CLASSES[cls]
    max_hp = max(1, info["hit_die"] + mod(stats["CON"]))
    kind, base = info["ac"]
    return {
        "name": name, "class": cls, "level": 1, "xp": 0,
        "hp": max_hp, "max_hp": max_hp,
        "ac": base + (mod(stats["DEX"]) if kind == "dex" else 0),
        "stats": stats, "attack": dict(info["attack"]),
        "features": list(info["features"]), "inventory": list(info["items"]),
        "gold": 15, "backstory": backstory,
    }


def fmt_mod(n: int) -> str:
    return f"{n:+d}"


def group_items(items: List[str]) -> List[str]:
    counts = Counter(items)
    return [f"{name} x{n}" if n > 1 else name for name, n in counts.items()]


def norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()
    return s[:-1] if s.endswith("s") else s


def find_match(items: List[str], wanted: str) -> Optional[int]:
    w = norm(wanted)
    for i, item in enumerate(items):
        if norm(item) == w:
            return i
    for i, item in enumerate(items):
        n = norm(item)
        if w and (w in n or n in w):
            return i
    return None


# --------------------------------------------------------------------------- Ollama

class OllamaError(Exception):
    pass


def normalize_host(host: str) -> str:
    host = host.strip()
    if "://" not in host:
        host = "http://" + host
    parts = urllib.parse.urlparse(host)
    name = parts.hostname or "localhost"
    if name == "0.0.0.0":
        name = "127.0.0.1"
    return f"{parts.scheme}://{name}:{parts.port or 11434}"


class Ollama:
    def __init__(self, host: str, model: str, ctx: int):
        self.host = normalize_host(host)
        self.model = model
        self.ctx = ctx
        self.send_think = True  # ask thinking models to skip thinking: faster replies
        # Talk to Ollama directly, never through a system proxy.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def unreachable(self) -> OllamaError:
        return OllamaError(f"Can't reach Ollama at {self.host}. Open the Ollama app "
                           "(or run `ollama serve` in another terminal) and try again.")

    def list_models(self) -> List[str]:
        try:
            with self.opener.open(self.host + "/api/tags", timeout=5) as resp:
                return [m.get("name", "") for m in json.load(resp).get("models", [])]
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise self.unreachable() from e

    def has_model(self, names: List[str]) -> bool:
        if ":" in self.model:
            return self.model in names
        return any(n.split(":")[0] == self.model for n in names)

    def chat(self, messages: List[dict], on_text: Optional[Callable[[str], None]] = None,
             max_tokens: int = 700) -> str:
        body = {"model": self.model, "messages": messages, "stream": on_text is not None,
                "options": {"num_ctx": self.ctx, "num_predict": max_tokens}}
        if self.send_think:
            body["think"] = False
        request = urllib.request.Request(self.host + "/api/chat",
                                         data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        try:
            resp = self.opener.open(request, timeout=900)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("error", detail)
            except ValueError:
                pass
            if self.send_think and e.code == 400 and "think" in detail.lower():
                self.send_think = False  # this model has no thinking switch; ask again without it
                return self.chat(messages, on_text, max_tokens)
            if e.code == 404:
                raise OllamaError(f"Ollama doesn't have a model called '{self.model}'. "
                                  "Run ./setup.sh, or pick another with --model.") from e
            raise OllamaError(f"Ollama error {e.code}: {detail}") from e
        except (urllib.error.URLError, OSError) as e:
            raise self.unreachable() from e

        try:
            with resp:
                if on_text is None:
                    data = json.load(resp)
                    if "error" in data:
                        raise OllamaError(str(data["error"]))
                    return data.get("message", {}).get("content", "")
                parts = []
                for raw in resp:
                    if not raw.strip():
                        continue
                    data = json.loads(raw)
                    if "error" in data:
                        raise OllamaError(str(data["error"]))
                    piece = data.get("message", {}).get("content", "")
                    if piece:
                        parts.append(piece)
                        on_text(piece)
                    if data.get("done"):
                        break
                return "".join(parts)
        except (OSError, ValueError) as e:
            raise OllamaError(f"Lost the connection to Ollama mid-reply ({e}).") from e


# --------------------------------------------------------------------------- text output

TAG_NAMES = "HP|GOLD|XP|ITEM|QUEST|LOCATION|SCENE|VOICE|CHECK|ATTACK|ROLL|END|LOOK|SHOT"
TAG_RE = re.compile(r"\[\s*(" + TAG_NAMES + r")\b([^\]\n]*)\]", re.I)
THINK_RE = re.compile(r"<think>.*?(</think>|$)", re.S)


def strip_tags(text: str) -> str:
    text = THINK_RE.sub("", text)
    text = TAG_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class StreamFilter:
    """Removes [TAGS] and <think> blocks from streamed text and collects the tags.

    on_event, if given, hears ("text", s) and ("tag", name, arg) in the order they occur,
    so narration knows which words a [VOICE ...] tag applies to."""

    def __init__(self, on_event: Optional[Callable[..., None]] = None):
        self.buf = ""
        self.in_think = False
        self.tags: List[Tuple[str, str]] = []
        self.on_event = on_event

    def feed(self, text: str) -> str:
        self.buf += text
        out: List[str] = []

        def emit(piece: str) -> None:
            if piece:
                out.append(piece)
                if self.on_event:
                    self.on_event("text", piece)
        while self.buf:
            if self.in_think:
                end = self.buf.find("</think>")
                if end == -1:
                    self.buf = self.buf[-7:]  # might hold the start of </think>
                    break
                self.buf = self.buf[end + 8:]
                self.in_think = False
                continue
            m = re.search(r"[\[<]", self.buf)
            if not m:
                emit(self.buf)
                self.buf = ""
                break
            emit(self.buf[:m.start()])
            self.buf = self.buf[m.start():]
            if self.buf[0] == "<":
                if self.buf.startswith("<think>"):
                    self.buf = self.buf[7:]
                    self.in_think = True
                elif "<think>".startswith(self.buf):
                    break  # wait for more text
                else:
                    emit("<")
                    self.buf = self.buf[1:]
                continue
            close, newline = self.buf.find("]"), self.buf.find("\n")
            if newline != -1 and (close == -1 or newline < close):
                emit("[")  # not a tag: tags never span lines
                self.buf = self.buf[1:]
            elif close == -1:
                if len(self.buf) > 160:
                    emit("[")
                    self.buf = self.buf[1:]
                else:
                    break  # wait for the rest of the tag
            else:
                tag = TAG_RE.fullmatch(self.buf[:close + 1])
                if tag:
                    name, arg = tag.group(1).upper(), tag.group(2).strip()
                    self.tags.append((name, arg))
                    if self.on_event:
                        self.on_event("tag", name, arg)
                    self.buf = self.buf[close + 1:]
                else:
                    emit("[")
                    self.buf = self.buf[1:]
        return "".join(out)

    def flush(self) -> str:
        rest, self.buf = ("" if self.in_think else self.buf), ""
        if rest and self.on_event:
            self.on_event("text", rest)
        return rest


class Printer:
    """Word-wraps streamed text and turns **bold** / *italic* into terminal styles."""

    def __init__(self, width: int, margin: str = "  "):
        self.width, self.margin = width, margin
        self.col = 0
        self.word: List[str] = []
        self.word_len = 0
        self.space = False
        self.started = False  # has any visible text been written?
        self.newlines = 0     # line breaks held back until more text arrives (max 2)
        self.stars = 0
        self.bold = self.italic = False

    def _line_start(self) -> bool:
        return (self.col == 0 or self.newlines > 0) and not self.word

    def _style(self) -> str:
        codes = [c for c, on in ((BOLD, self.bold), (ITALIC, self.italic)) if on]
        return "\033[0m" + ("\033[" + ";".join(codes) + "m" if codes else "")

    def _stars(self, next_char: str) -> None:
        n, self.stars = self.stars, 0
        if n == 1 and next_char == " " and self._line_start():
            self._add("•")  # markdown bullet
            return
        if n >= 2:
            self.bold = not self.bold
        if n % 2 == 1:
            self.italic = not self.italic
        if COLOR:
            self.word.append(self._style())

    def _add(self, text: str) -> None:
        self.word.append(text)
        self.word_len += len(text)

    def _flush_word(self) -> None:
        if not self.word:
            return
        if self.word_len:
            if self.newlines:
                sys.stdout.write("\n" * self.newlines)
                self.col, self.newlines, self.space = 0, 0, False
            if self.col > len(self.margin) and \
                    self.col + self.word_len + (1 if self.space else 0) > self.width:
                sys.stdout.write("\n")
                self.col, self.space = 0, False
            if self.col == 0:
                sys.stdout.write(self.margin)
                self.col = len(self.margin)
            elif self.space:
                sys.stdout.write(" ")
                self.col += 1
            self.started, self.space = True, False
        sys.stdout.write("".join(self.word))
        self.col += self.word_len
        self.word, self.word_len = [], 0

    def write(self, text: str) -> None:
        for ch in text:
            if ch == "*":
                self.stars += 1
                continue
            if self.stars:
                self._stars(ch)
            if ch == "\r":
                continue
            if ch == "\n":
                self._flush_word()
                if self.started:
                    self.newlines = min(self.newlines + 1, 2)
                self.space = False
            elif ch in " \t":
                self._flush_word()
                if self.col > 0 and not self.newlines:
                    self.space = True
            elif ch == "#" and self._line_start():
                continue  # markdown heading marks
            else:
                self._add(ch)
        sys.stdout.flush()

    def finish(self) -> None:
        self.stars = 0
        self._flush_word()
        if COLOR:
            sys.stdout.write("\033[0m")
        if self.started:
            sys.stdout.write("\n")
        sys.stdout.flush()


# --------------------------------------------------------------------------- narration

# Kokoro's English voices, best first within each group (from Kokoro's own quality grades).
FEMALE_VOICES = ["af_heart", "af_bella", "af_nicole", "bf_emma", "af_aoede", "af_kore", "af_sarah",
                 "bf_isabella", "af_alloy", "af_nova", "af_sky", "bf_alice", "bf_lily", "af_jessica",
                 "af_river"]
MALE_VOICES = ["am_fenrir", "am_michael", "am_puck", "bm_george", "bm_fable", "bm_lewis", "am_echo",
               "am_eric", "am_liam", "am_onyx", "bm_daniel", "am_santa", "am_adam"]
DEEP_VOICES = ["am_onyx", "am_fenrir", "bm_lewis", "bm_daniel"]  # monsters and creatures
ALL_VOICES = FEMALE_VOICES + MALE_VOICES
DEFAULT_NARRATOR = "af_heart"


def voice_label(voice: str) -> str:
    """'bm_fable' -> 'Fable (British man)'."""
    accent = {"a": "American", "b": "British"}.get(voice[:1], "")
    who = {"f": "woman", "m": "man"}.get(voice[1:2], "")
    return f"{voice[3:].capitalize()} ({accent} {who})".replace("( ", "(").replace(" )", ")")


def valid_voice(voice: str) -> bool:
    """A Kokoro voice, or a blend of two written 'af_sarah+af_nicole'."""
    parts = str(voice).split("+")
    return 1 <= len(parts) <= 2 and all(v in ALL_VOICES for v in parts)


KIND_WORDS = {
    "female": {"woman", "women", "girl", "lady", "female", "she", "her", "queen", "witch", "mother",
               "grandmother", "wife", "daughter", "sister", "maiden", "matron", "priestess", "princess",
               "duchess", "aunt", "crone", "hag", "widow"},
    "male": {"man", "men", "boy", "male", "he", "him", "king", "father", "grandfather", "husband",
             "son", "brother", "lord", "priest", "prince", "duke", "uncle", "gentleman", "lad"},
    "creature": {"creature", "monster", "beast", "goblin", "orc", "troll", "ogre", "dragon", "demon",
                 "giant", "undead", "skeleton", "ghoul", "spirit", "ghost", "wolf", "golem", "fiend"},
    "young": {"young", "child", "kid", "girl", "boy", "little", "lad", "youth"},
    "old": {"old", "elderly", "elder", "aged", "ancient", "crone", "hag", "grandmother", "grandfather"},
    "deep": {"gruff", "deep", "rough", "booming", "hoarse", "gravelly"},
}
DESCRIBING = set().union(*KIND_WORDS.values()) | {"a", "an", "the", "voice", "speaking", "with",
                                                   "and", "-", "–", "—", "kind", "type"}


def parse_voice_tag(arg: str) -> Tuple[str, set]:
    """'[VOICE Old Tom, old man]' -> ('Old Tom', {'old', 'male'}). Describing words come last."""
    arg = arg.strip().strip(".")
    if re.search(r"[,|:;]", arg):
        name, _, desc = re.split(r"([,|:;])", arg, maxsplit=1)
        words = desc.lower().split()
    else:
        words = arg.split()
        cut = len(words)
        while cut > 1 and re.sub(r"[^a-z\-–—]", "", words[cut - 1].lower()) in DESCRIBING:
            cut -= 1
        name, words = " ".join(words[:cut]), [w.lower() for w in words[cut:]]
    words = {re.sub(r"[^a-z]", "", w) for w in words}
    kinds = {k for k, vocab in KIND_WORDS.items() if words & vocab}
    return name.strip(" \"'"), kinds


def speakable(text: str) -> str:
    """Markdown and stray symbols out, whitespace tidied: what Kokoro should actually read."""
    text = re.sub(r"[*_#`~>|]+", "", text)
    text = re.sub(r"[\"“”]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if re.search(r"[A-Za-z0-9]", text) else ""


def u16(text: str) -> int:
    """Length as the browser counts it (UTF-16 units)."""
    return len(text.encode("utf-16-le")) // 2


def tidy_spans(text: str, pieces: List[dict]) -> Tuple[str, List[dict]]:
    """The reply as the log keeps it (no runs of blank lines, no space around it), with each
    spoken piece's place in it ("at") moved to match."""
    drop = [False] * len(text)
    for m in re.finditer(r"\n{3,}", text):
        for i in range(m.start() + 2, m.end()):
            drop[i] = True
    i = 0
    while i < len(text) and text[i].isspace():
        drop[i], i = True, i + 1
    j = len(text) - 1
    while j >= i and text[j].isspace():
        drop[j], j = True, j - 1
    where, old, new, out = {}, 0, 0, []
    for ch, gone in zip(text, drop):
        where[old] = new
        width = 2 if ord(ch) > 0xFFFF else 1
        old += width
        if not gone:
            out.append(ch)
            new += width
    where[old] = new
    moved = []
    for piece in pieces:
        if "at" in piece:
            a, b = piece["at"]
            piece = dict(piece, at=[where.get(a, 0), where.get(b, new)])
        moved.append(piece)
    return "".join(out), moved


class Speech:
    """Splits the DM's reply into spoken pieces while it streams.

    Narration goes to the narrator. Words in double quotes go to whoever a [VOICE ...] tag named
    just before them; if there was no tag, the nearest known character name decides, otherwise the
    narrator reads them. Pieces are sentence-sized so speaking can start before the reply ends.
    """

    OPEN, CLOSE = '"“', '"”'
    ENDS = ".!?…"

    def __init__(self, emit: Callable[[Optional[str], str, Tuple[int, int]], None],
                 known_names: Callable[[], List[str]]):
        self.emit = emit                        # emit(who, text, (start, end) in the shown text)
        self.known_names = known_names
        self.buf: List[str] = []
        self.in_quote = False
        self.next_speaker: Optional[str] = None
        self.quote_who: Optional[str] = None
        self.recent = ""                        # the last bit of narration, to spot a name
        self.pending: Optional[Tuple[str, str]] = None   # untagged quote awaiting its speaker
        self.after = ""                         # narration since that quote
        self.ended = False                      # last character ended a sentence
        self.last_who: Optional[str] = None     # who spoke last in this paragraph
        # Where pieces are in the text on screen, counted in UTF-16 units as the browser counts,
        # so the page can show each sentence as it is read.
        self.pos = 0                            # start of the character being read
        self.cur_end = 0                        # end of the character being read
        self.buf_start = 0                      # where the narration in buf starts
        self.q_start = 0                        # where the quote being read starts (its quote mark)

    # ---- input

    def tag(self, name: str, arg: str) -> None:
        if name == "VOICE":
            speaker, _ = parse_voice_tag(arg)
            self.next_speaker = speaker or None

    def text(self, s: str) -> None:
        for ch in s:
            self.cur_end = self.pos + (2 if ord(ch) > 0xFFFF else 1)
            if self.in_quote:
                self._quoted(ch)
            else:
                self._narrated(ch)
            self.pos = self.cur_end

    def flush(self) -> None:
        self.cur_end = self.pos
        if self.in_quote:
            self._close_quote()
        self._narration_out()
        self._resolve(force=True)

    # ---- inside quotes

    def _quoted(self, ch: str) -> None:
        if ch in self.CLOSE:
            self._close_quote()
            return
        self.buf.append(ch)
        # a long speech from a known speaker is spoken a sentence at a time
        if self.quote_who and self.ended and ch.isspace() and len(self.buf) > 240:
            self.emit(self.quote_who, "".join(self.buf), (self.q_start, self.pos))
            self.buf, self.q_start = [], self.cur_end
        self.ended = ch in self.ENDS

    def _close_quote(self) -> None:
        said, self.buf, self.in_quote = "".join(self.buf), [], False
        if not speakable(said):
            return
        span = (self.q_start, self.cur_end)
        if self.quote_who:
            self.last_who = self.quote_who
            self.emit(self.quote_who, said, span)
        else:
            self.pending, self.after = (said, self.recent, span), ""

    # ---- outside quotes

    def _narrated(self, ch: str) -> None:
        if ch in self.OPEN:
            self._narration_out()
            self._resolve(force=True)
            self.in_quote, self.quote_who, self.next_speaker = True, self.next_speaker, None
            self.ended = False
            self.q_start = self.pos
            return
        if not self.buf:
            self.buf_start = self.pos
        self.buf.append(ch)
        self.recent = (self.recent + ch)[-160:]
        if self.pending:
            self.after += ch
            if len(self.after) >= 90 or ch == "\n":
                self._resolve(force=True)
        if ch == "\n" and len(self.buf) > 1 and self.buf[-2] == "\n":
            self._narration_out()
            self.last_who = None  # a new paragraph: the last speaker no longer carries over
        elif ch.isspace() and self.ended and len("".join(self.buf).strip()) >= 60:
            self._narration_out()
        self.ended = ch in self.ENDS or (self.ended and ch in "\"')”’")

    def _narration_out(self) -> None:
        if self.pending:
            self._resolve(force=True)  # the quote came first, so it's spoken first
        text, self.buf = "".join(self.buf), []
        if speakable(text):
            start = self.buf_start + u16(text) - u16(text.lstrip())
            self.emit(None, text, (start, start + u16(text.strip())))

    def _resolve(self, force: bool = False) -> None:
        if not self.pending:
            return
        said, before, span = self.pending
        self.pending = None
        who = self._guess_speaker(before, self.after)
        if not who and self.last_who and not self._other_speaker(self.after[:60]):
            who = self.last_who  # '"...," he mutters. "...": the same speaker carries on
        if who:
            self.last_who = who
        self.emit(who, said, span)

    def _other_speaker(self, text: str) -> bool:
        """Does the text name someone else speaking ("a voice calls", "the guard says")?"""
        return bool(re.search(r"\b(a|an|the|another|someone|somebody)\s+\w+\s+(says?|calls?|shouts?|whispers?|"
                              r"cries|cry|mutters?|growls?|answers?|replies|reply|asks?)\b", text, re.I))

    def _guess_speaker(self, before: str, after: str) -> Optional[str]:
        """Who said an untagged quote: a known name just after it ("...," Mara says), else just before."""
        names = [n for n in self.known_names() if n]
        if not names:
            return None

        def keys(name: str) -> List[str]:  # "Captain Mara Vell" also answers to "Mara" and "Vell"
            return [name] + [w for w in name.split() if len(w) >= 3 and w[0].isupper()
                             and w.lower() not in {"the", "old", "young", "captain", "sir", "lady", "lord"}]

        def first_hit(text: str, last: bool) -> Optional[str]:
            best = None
            for name in names:
                for key in keys(name):
                    for m in re.finditer(r"\b" + re.escape(key) + r"\b", text):
                        pos = m.start()
                        if best is None or (pos > best[0] if last else pos < best[0]):
                            best = (pos, name)
            return best[1] if best else None

        # Before the quote, only the same paragraph's last sentence counts ("Mara leans in: ...").
        same_para = before.split("\n\n")[-1].rstrip()
        sentences = re.split(r"(?<=[.!?…])\s+", same_para)
        return first_hit(after[:90], last=False) or first_hit(sentences[-1] if sentences else "", last=True)


# --------------------------------------------------------------------------- listening

NAME_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]{2,}")


def fix_names(text: str, names: List[str]) -> str:
    """Speech recognition mishears made-up names ("Cobb" for "Hobb"). Put the story's own names back.

    Only capitalized words are touched, and not the first word of a sentence (unless a comma
    follows, as in "Hobb, where's the mill?"), so ordinary words like "Mark the map" stay as they are."""
    vocab = {}
    for name in names:
        for w in NAME_WORD.findall(name or ""):
            if w[0].isupper() and w.lower() not in {"the", "and", "old", "you", "your"}:
                vocab.setdefault(w.lower(), w)
    if not vocab:
        return text

    def fix(m: "re.Match") -> str:
        word = m.group(0)
        if not word[0].isupper():
            return word            # "the old mill" stays lowercase even with a place called Mill Gate
        if word.lower() in vocab:
            return vocab[word.lower()]
        before = text[:m.start()].rstrip()
        starts_sentence = not before or before[-1] in ".!?\"“"
        if starts_sentence and not text[m.end():].startswith(","):
            return word
        best = difflib.get_close_matches(word.lower(), list(vocab), n=1, cutoff=0.75)
        if best and abs(len(best[0]) - len(word)) <= 1:
            return vocab[best[0]]
        return word

    return NAME_WORD.sub(fix, text)


# --------------------------------------------------------------------------- prompts

DM_PERSONA = """You are the Dungeon Master, running a solo tabletop fantasy roleplaying game for one player.

STYLE
- Narrate in second person ("you") and present tense. 1-3 short paragraphs per turn: vivid, tight, using the senses.
- Give NPCs distinct voices, wants and secrets. Let the world react to what the player does.
- End every turn with the situation open, so the player knows it is their move. No numbered option lists unless asked.
- Never decide what the player character says, thinks, feels or does.
- Be fair: danger is real, clever ideas deserve to work, and failure should make the story more interesting, not end it.
- Mix exploration, conversation, puzzles and combat. Plant hooks and pay them off later.
- Stay consistent with the story so far, the character sheet and everything already said.
- Put everything a character says in double quotes."""

ENGINE_RULES = """THE GAME ENGINE
A game engine tracks the character sheet and rolls the dice. You talk to it with tags in square brackets. The player never sees the tags; the engine applies them and shows the effect. Write a tag every time something changes. Never print the character sheet yourself.

Tags that change things:
[HP -5]  the player takes 5 damage        [HP +4]  the player heals 4
[GOLD +20]  [GOLD -5]
[XP +50]  after the player overcomes a challenge (25-75 minor, 100-300 major)
[ITEM + Silver dagger]  [ITEM - Healing potion]  whenever something is gained, used up, lost or given away
[QUEST + Find the missing miller]  a new goal        [QUEST - Find the missing miller]  goal completed
[LOCATION Ruined Watchtower]  whenever the player arrives somewhere new
[VOICE Hobb man]  put this right before a character's words in quotes, every time a character speaks, so the player hears that character's own voice. Write the character's name, then a few words from: man, woman, boy, girl, old, young, gruff, creature. Use the same name each time that character speaks.
[END victory]  the story is over. Only when the engine state says the story is in its finale: after the final scene and a short epilogue. Write victory, defeat or bittersweet.
[SCENE forest night rain]  what the place looks like, for the player's screen. Write it with every LOCATION tag and whenever the time of day or weather changes. Use only these words: tavern, room, cave, dungeon, temple, castle, ruins, town, city, ship, sea, lake, swamp, desert, mountains, forest, plains / dawn, day, dusk, night / clear, rain, snow, fog, storm

Tags that ask the player to roll. When the player tries something with an uncertain outcome, put ONE of these at the very end of your turn and stop. Do not narrate the result yet:
[CHECK DEX DC12 sneak past the guard]  ability checks and saving throws: STR, DEX, CON, INT, WIS or CHA. DC 10 easy, 13 medium, 16 hard, 19 very hard.
[ATTACK AC13 goblin]  the player attacks something with Armor Class 13. The engine rolls to-hit and damage.
[ROLL 2d6 what it is for]  any other roll the player makes.

The engine answers with a line like: (Engine) DEX check, sneak past the guard: rolled 13 +2 = 15 vs DC 12 -> SUCCESS
Then narrate what happens, following that result.

Enemies and the world: never invent numbers. Use the dice tray from the engine state, in order, for enemy attacks, enemy damage and random events. An enemy hits if its d20 plus its attack bonus (usually +3 to +5) is at least the player's AC; then write [HP -n] with the damage. Track enemy hit points yourself (goblin 7, wolf 11, bandit 11, orc 15, ogre 59).

At 0 HP the player falls unconscious. Continue the story with a rescue, capture or a desperate last chance rather than a flat game over.

MESSAGES YOU RECEIVE
The newest message starts with an [ENGINE STATE] block for you only; never repeat it. "PLAYER:" lines are what the player says or does. "(Engine)" lines are reports from the game engine.

EXAMPLES
"""

PLAIN_EXAMPLES = """PLAYER: I ask the barkeep about the miller.
You: The barkeep sets down a mug and leans close. [VOICE Hobb man] "Tam? Went up the hill road three days back. Never came down." He glances at the door.

PLAYER: I head down into the old mine.
You: Cold air rises from the shaft. Your lantern catches rusted rails and, deeper in, a scratching sound.
[LOCATION Old Mine] [SCENE cave]

PLAYER: I kick the door open and charge the goblin.
You: The rotten door bursts off its hinges. The goblin squeals, drops a half-eaten rat and snatches up a rusty spear.
[ATTACK AC13 goblin]"""

# Only when the browser can draw pictures (Story Pictures is set up): the DM describes how people
# and places look, once, and says what each picture shows. No second AI call is needed.
PICTURE_RULES = """PICTURES
The player's screen shows a picture of each moment. It is drawn from tags you write at the very START of your reply, before any narration. The player never sees them.
[SHOT wide: {name} pushes open the tavern door; Hobb looks up from the bar]  every reply, exactly one: what the picture shows. Begin with wide, medium or close, then who is in view, by name ({name} too, whenever {name} is in view), what they are doing, and where. Under 30 words.
[LOOK Hobb: stout old man, bald, bushy grey beard, ruddy face, stained leather apron]  the first time any character or creature appears: how they look (age, build, face, hair, clothes), under 25 words. Write it once; it is kept for the whole story. Only if their look really changes later (new clothes, a wound), write [LOOK Hobb: now ...] with the whole new description.
[LOOK Old Mine: narrow timber-propped shaft, rusted cart rails, dripping black rock]  the first time the player arrives somewhere, right after its LOCATION tag: how the place looks.
Order: LOCATION and SCENE tags first, then any LOOK tags, then the SHOT, then the narration."""

PICTURE_EXAMPLES = """PLAYER: I head down into the old mine.
You: [LOCATION Old Mine] [SCENE cave] [LOOK Old Mine: narrow timber-propped shaft, rusted cart rails, dripping black rock] [SHOT wide: {name} climbs down into the dark shaft, lantern raised]
Cold air rises from the shaft. Your lantern catches rusted rails and, deeper in, a scratching sound.

PLAYER: I ask the barkeep about the miller.
You: [LOOK Hobb: stout old man, bald, bushy grey beard, ruddy face, stained leather apron] [SHOT close: Hobb leans across the bar toward {name}, glancing at the door]
The barkeep sets down a mug and leans close. [VOICE Hobb man] "Tam? Went up the hill road three days back. Never came down."

PLAYER: I kick the door open and charge the goblin.
You: [LOOK goblin: wiry green-skinned goblin, yellow eyes, ragged leather, rusty spear] [SHOT medium: {name} bursts through a rotten door as the goblin snatches up its spear]
The rotten door bursts off its hinges. The goblin squeals, drops a half-eaten rat and snatches up a rusty spear.
[ATTACK AC13 goblin]"""

OPENING = ("(Engine) A new adventure begins. Introduce the setting in two or three vivid sentences, "
           "then open the first scene with {name} already in the middle of something interesting, "
           "with a clear hook. Write a [LOCATION ...] tag for where they are, and a [QUEST + ...] tag "
           "once a goal appears.")

OPENING_PICTURES = (" Start the reply with the picture tags: {look}a [LOOK ...] for the starting place, "
                    "and a [SHOT ...] of {name} there.")
PICTURES_NOW_ON = ("Pictures are on now. Start this reply with [LOOK {name}: ...] describing how {name} "
                   "looks, a [LOOK ...] for {place}, then a [SHOT ...].")

SUMMARY_PROMPT = """Story summary so far:
{summary}

What happened next:
{events}

Rewrite the story summary so it includes what happened next. Keep it under 250 words, in past tense, with no headings. Keep the names of people and places, promises and debts, enemies, unsolved mysteries and the player's important choices. Drop small details."""

HELP = """
  HOW TO PLAY
    Type what your character does or says:  I search the altar  /  "Who sent you?"
    When the DM calls for a roll, press Enter and the engine rolls real dice.

  COMMANDS
    /sheet          character sheet            /inv        inventory
    /quests         quest journal              /recap      the story so far
    /attack goblin  attack right away          /roll 2d6+1 roll any dice
    /undo           take back your last turn   /retry      have the DM rewrite its last reply
    /save [name]    make a save point          /points     list save points, go back to one
    /end            bring the story to its ending soon
    /quit           save and exit (it also saves after every turn)
"""


# --------------------------------------------------------------------------- scenes

# Words that tell the screen what a place looks like. Earlier entries win ties,
# so "Ruined Watchtower" is ruins, not a castle.
SCENE_TERRAINS = [
    ("tavern", "tavern inn alehouse taproom pub saloon"),
    ("ship", "ship deck galleon boat vessel raft sloop frigate"),
    ("dungeon", "dungeon crypt tomb catacomb catacombs vault sewer sewers cellar prison cell jail "
                "labyrinth undercroft barrow ossuary"),
    ("cave", "cave cavern caverns grotto tunnel tunnels mine mines burrow lair den"),
    ("temple", "temple shrine chapel church cathedral monastery abbey sanctum sanctuary altar"),
    ("ruins", "ruin ruins ruined rubble remains"),
    ("castle", "castle keep fortress citadel tower palace fort stronghold bastion"),
    ("room", "house home cottage room chamber shop study library manor mansion hall cabin hut "
             "attic office bedroom kitchen guildhall"),
    ("city", "city capital metropolis"),
    ("town", "town village hamlet market square street streets alley plaza settlement gate "
             "gatehouse"),
    ("sea", "sea ocean coast shore beach bay harbor harbour port dock docks pier lighthouse "
            "island cove"),
    ("lake", "lake river stream bridge ford pond waterfall riverbank"),
    ("swamp", "swamp marsh bog fen mire bayou wetland wetlands"),
    ("desert", "desert dune dunes sands wasteland badlands oasis"),
    ("mountains", "mountain mountains peak peaks pass cliff cliffs crag ridge highland highlands "
                  "summit glacier"),
    ("forest", "forest wood woods woodland grove thicket glade jungle copse"),
    ("plains", "plain plains field fields meadow road path farm farmstead hill hills valley "
               "crossroads camp campsite moor heath steppe countryside mill windmill orchard"),
]
TERRAIN_WORD = {w: t for t, words in SCENE_TERRAINS for w in words.split()}
NAME_ENDINGS = [("wood", "forest"), ("woods", "forest"), ("mere", "lake"), ("water", "lake"),
                ("fen", "swamp"), ("marsh", "swamp"), ("moor", "plains"), ("vale", "plains"),
                ("dale", "plains"), ("field", "plains"), ("fell", "mountains"), ("peak", "mountains"),
                ("crag", "mountains"), ("hold", "castle"), ("keep", "castle"), ("haven", "sea"),
                ("port", "sea"), ("brook", "town"), ("ton", "town"), ("ham", "town"),
                ("bury", "town"), ("wick", "town")]
TERRAIN_ORDER = [t for t, _ in SCENE_TERRAINS]
INSIDE = {"tavern", "room", "dungeon", "cave"}
# Too common as ordinary words to trust in narration (fine in place names).
VAGUE_WORDS = {"pass", "square", "home", "path", "port", "hall", "den", "fort", "deck",
               "remains", "cell", "vessel", "study", "camp"}

TIME_WORDS = [
    ("night", r"night|midnight|moonlight|moonlit|moon|starlight|starlit|stars"),
    ("dawn", r"dawn|sunrise|daybreak|first light"),
    ("dusk", r"dusk|sunset|twilight|evening|gloaming|nightfall"),
    ("day", r"morning|noon|midday|afternoon|sunlight|sunlit|sunshine|daylight"),
]
WEATHER_WORDS = [
    ("storm", r"storm|stormy|thunder|lightning|tempest|gale"),
    ("snow", r"snow|snowy|snowfall|blizzard|sleet"),
    ("rain", r"rain|raining|rainy|drizzle|downpour|rainwater"),
    ("fog", r"fog|foggy|mist|misty|haze"),
    ("clear", r"cloudless|clear sky|clear skies|the rain stops|the rain eases"),
]
MOOD_WORDS = {
    "danger": r"attacks?|blood|bloody|screams?|ambush|monster|fangs|claws|blade|charges|snarls?|"
              r"growls?|kill|dies|corpse|flames|arrows?|enemy|enemies|beast|lunges?",
    "mystery": r"whispers?|strange|eerie|shadows?|ancient|runes?|glow|glows|glowing|silence|"
               r"hollow|ghost|ghostly|forgotten|secret|hidden|symbols?|chill",
    "wonder": r"gleam|gleaming|shimmer|shimmering|magnificent|golden|wonder|beautiful|radiant|"
              r"sparkle|sparkling|majestic|breathtaking",
}
SCENE_TIMES = {"dawn", "day", "dusk", "night"}
SCENE_WEATHER = {"clear", "rain", "snow", "fog", "storm"}
SCENE_MOODS = {"calm", "tense", "danger", "mystery", "wonder"}


def count_words(pattern: str, text: str) -> int:
    return len(re.findall(r"\b(?:" + pattern + r")\b", text, re.I))


def best_of(table: List[Tuple[str, str]], text: str) -> Optional[str]:
    """The entry whose words appear most often in the text (earlier entries win ties)."""
    scores = [(count_words(words, text), -i, name) for i, (name, words) in enumerate(table)]
    top = max(scores)
    return top[2] if top[0] > 0 else None


def terrain_of(text: str, trust_vague: bool) -> Optional[str]:
    counts: dict = {}
    for word in re.findall(r"[a-z]+", text.lower()):
        if word.endswith("s") and word not in TERRAIN_WORD:
            word = word[:-1]
        t = TERRAIN_WORD.get(word)
        if t and (trust_vague or word not in VAGUE_WORDS):
            counts[t] = counts.get(t, 0) + 1
    if not counts and trust_vague:  # fantasy names: Thornwood, Glasswater, Ravenhold, Ashton
        for word in re.findall(r"[a-z]+", text.lower()):
            for end, t in NAME_ENDINGS:
                if word.endswith(end) and len(word) > len(end) + 2:
                    counts[t] = counts.get(t, 0) + 1
                    break
    if not counts:
        return None
    return max(counts, key=lambda t: (counts[t], -TERRAIN_ORDER.index(t)))


def starting_scene(setting: str) -> dict:
    terrain = terrain_of(setting, True) or "plains"
    weather = best_of(WEATHER_WORDS, setting) or "clear"
    return {"terrain": terrain, "time": "dusk", "weather": weather, "mood": "calm",
            "inside": terrain in INSIDE}


# --------------------------------------------------------------------------- screens

class TerminalUI:
    """Shows the game in the terminal. The browser screen (web.py) has the same methods."""

    STYLE = {"hp-": (RED, BOLD), "down": (RED, BOLD), "hp+": (GREEN, BOLD), "gold": (YELLOW,),
             "xp": (MAGENTA,), "level": (MAGENTA, BOLD), "item+": (GREEN,), "item-": (DIM,),
             "quest+": (BLUE, BOLD), "quest-": (BLUE, BOLD), "place": (CYAN, BOLD),
             "end": (YELLOW, BOLD)}

    def __init__(self):
        self.out: Optional[Printer] = None
        self.waiting = False
        self.gap = False

    def begin_reply(self, reply_id: str = "") -> None:
        print()
        self.out = Printer(term_width())
        self.waiting = COLOR
        if COLOR:
            sys.stdout.write(paint("  ...", DIM))
            sys.stdout.flush()

    def reply_text(self, text: str) -> None:
        if not text:
            return
        if self.waiting:
            sys.stdout.write("\r\033[K")
            self.waiting = False
        if self.out:
            self.out.write(text)

    def end_reply(self) -> None:
        if self.waiting:
            sys.stdout.write("\r\033[K")
            self.waiting = False
        if self.out:
            self.out.finish()
            self.out = None
        self.gap = True

    abort_reply = end_reply

    def effect(self, kind: str, text: str) -> None:
        if self.gap:
            print()
            self.gap = False
        print(paint("  " + (">> " if kind == "place" else "") + text, *self.STYLE.get(kind, ())))

    def roll(self, r: dict) -> None:
        good = r.get("outcome") in ("hit", "crit")
        print(paint(f"  {r['label']}", YELLOW, BOLD)
              + paint(f"  {r['summary']}", *((GREEN, BOLD) if good else (YELLOW,))))

    def info(self, text: str) -> None:
        print(paint(f"  {text}", DIM))

    def error(self, text: str) -> None:
        print(paint(f"  {text}", RED))

    def scene(self, scene: dict) -> None:
        pass  # the terminal leaves the scenery to your imagination

    def speech(self, piece: dict) -> None:
        pass  # narration is spoken by the browser version


# --------------------------------------------------------------------------- the look book
#
# How people and places look, for pictures (1.8.0+). Saved with the adventure as g["looks"]:
#   {"style": "storybook", "people": {"Hobb": {"look": "...", "ref": "person-hobb-1a2b3c.jpg", ...}},
#    "places": {"Old Mine": {"look": "...", "ref": ...}}}
# The same format Story Pictures uses (its README describes the fields). Reference pictures and
# scenes are files in saves/pictures/<adventure>/.

KIND_LOOKS = [("old", "old"), ("young", "young"), ("female", "woman"), ("male", "man"),
              ("creature", "creature")]  # a voice's kinds -> a rough look ("old woman")


def new_looks(style: str = "storybook") -> dict:
    return {"style": style, "people": {}, "places": {}}


def find_name(entries: dict, name: str) -> Optional[str]:
    """The key in entries for name, ignoring case, spacing and a leading "the"."""
    def key(text: str) -> str:
        return re.sub(r"^the\s+", "", " ".join(str(text).lower().split()))
    want = key(name)
    return next((k for k in entries if key(k) == want), None) if want else None


def starting_looks(name: str, looks: str, style: str = "storybook") -> dict:
    book = new_looks(style)
    looks = " ".join(str(looks or "").split())[:400]
    if looks:
        book["people"][name] = {"look": looks, "player": True}
    return book


# Words that only describe a person or creature. A [LOOK] without any, for a name like
# "Village Square" or a description of paving and houses, is a place.
PERSON_LOOK = re.compile(r"\b(man|woman|men|women|boy|girl|child|lad|lass|beard|bearded|hair|haired|"
                         r"eyes|eyed|face|faced|skin|skinned|wearing|wears|dressed|he|she|his|her|elf|"
                         r"elven|dwarf|dwarven|halfling|orc|goblin|troll|creature|beast|muscular|wiry|"
                         r"scarred|robed|cloaked|armou?red)\b", re.I)


def looks_like_place(name: str, look: str) -> bool:
    if PERSON_LOOK.search(look or ""):
        return False
    return bool(terrain_of(name, True) or terrain_of(look or "", False))


def first_sentences(text: str, words: int = 45) -> str:
    """The start of a reply, for a picture when the DM wrote no [SHOT]."""
    out: List[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        out.append(sentence)
        if len(" ".join(out).split()) >= words * 0.6:
            break
    return " ".join(" ".join(out).split()[:words])


# --------------------------------------------------------------------------- saving

def write_json(path: Path, data: dict) -> None:
    """Write a whole file at once, so a crash never leaves half a save."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


POINT_FILE = re.compile(r"\d{8}-\d{6}-\d{6}\.json")


def points_dir(path: Path) -> Path:
    """The save points of the adventure saved at saves/NAME.json live in saves/points/NAME/."""
    return path.parent / "points" / path.stem


def fingerprint(g: dict) -> str:
    """Tells whether two saves are at the same moment of the story."""
    key = json.dumps([g.get("history"), g.get("character"), g.get("pending"), g.get("turn")],
                     sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def point_summary(g: dict, file: str) -> dict:
    c, p = g.get("character", {}), g.get("point", {})
    return {"file": file, "name": p.get("name") or "Save point", "auto": bool(p.get("auto")),
            "when": (p.get("when") or g.get("saved", ""))[:16].replace("T", " "),
            "turn": g.get("turn", 0), "location": g.get("location", ""),
            "level": c.get("level", 1), "hp": c.get("hp", 0), "max_hp": c.get("max_hp", 0)}


def list_points(path: Path) -> List[dict]:
    """An adventure's save points, newest first."""
    folder = points_dir(path)
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.glob("*.json"), reverse=True):  # the names are times
        if POINT_FILE.fullmatch(p.name):
            try:
                out.append(point_summary(json.loads(p.read_text(encoding="utf-8")), p.name))
            except (ValueError, OSError):
                continue
    return out


def delete_point(path: Path, file: str) -> None:
    read_point(path, file)  # checks the name, and that it's there
    (points_dir(path) / file).unlink()


def read_point(path: Path, file: str) -> dict:
    if not POINT_FILE.fullmatch(file or ""):
        raise ValueError("That isn't a save point.")
    try:
        return json.loads((points_dir(path) / file).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError("That save point is gone.") from None
    except (ValueError, OSError) as e:
        raise ValueError(f"That save point can't be read ({e}).") from None


# --------------------------------------------------------------------------- deleting adventures
#
# A deleted adventure isn't destroyed straight away: its save, save points and pictures move to
# saves/deleted/NAME/, so it can be brought back. Emptying that folder removes them for good.

DELETED = "deleted"
DELETED_NAME = re.compile(r"[\w.-]{1,120}")


def delete_adventure(path: Path) -> str:
    """Move the adventure saved at saves/NAME.json (with its save points and pictures) to
    saves/deleted/. Returns the name of its folder there, for restore_adventure()."""
    if not path.is_file():
        raise ValueError("That adventure is already gone.")
    trash = path.parent / DELETED
    name, n = path.stem, 1
    while (trash / name).exists():
        n += 1
        name = f"{path.stem}-{n}"
    dest = trash / name
    dest.mkdir(parents=True)
    os.replace(path, dest / path.name)
    if points_dir(path).is_dir():
        os.replace(points_dir(path), dest / "points")
    pictures = path.parent / "pictures" / path.stem
    if pictures.is_dir():
        os.replace(pictures, dest / "pictures")
    return name


def restore_adventure(save_dir: Path, name: str) -> str:
    """Bring a deleted adventure back. Returns its save file's name."""
    src = save_dir / DELETED / str(name or "")
    if not DELETED_NAME.fullmatch(str(name or "")) or not src.is_dir():
        raise ValueError("That deleted adventure can't be found.")
    saves = list(src.glob("*.json"))
    if len(saves) != 1:
        raise ValueError("That deleted adventure can't be found.")
    target = save_dir / saves[0].name
    pictures = save_dir / "pictures" / target.stem
    if target.exists() or points_dir(target).exists():
        raise ValueError("An adventure with that name is already there.")
    if (src / "points").is_dir():
        points_dir(target).parent.mkdir(parents=True, exist_ok=True)
        os.replace(src / "points", points_dir(target))
    if (src / "pictures").is_dir():
        if pictures.is_dir():  # a picture finished after it was deleted: put them together
            for f in (src / "pictures").iterdir():
                if not (pictures / f.name).exists():
                    os.replace(f, pictures / f.name)
            shutil.rmtree(src / "pictures")
        else:
            pictures.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src / "pictures", pictures)
    os.replace(saves[0], target)
    try:
        src.rmdir()
    except OSError:
        pass
    return target.name


def deleted_adventures(save_dir: Path) -> dict:
    """How many deleted adventures are waiting in saves/deleted/, and the space they take."""
    trash = save_dir / DELETED
    if not trash.is_dir():
        return {"count": 0, "mb": 0.0}
    folders = [d for d in trash.iterdir() if d.is_dir()]
    size = sum(f.stat().st_size for d in folders for f in d.rglob("*") if f.is_file())
    return {"count": len(folders), "mb": round(size / 1_000_000, 1)}


def empty_deleted(save_dir: Path) -> int:
    """Remove the deleted adventures for good. Returns how many there were."""
    count = deleted_adventures(save_dir)["count"]
    trash = save_dir / DELETED
    if trash.is_dir():
        shutil.rmtree(trash)
    return count


# --------------------------------------------------------------------------- the game

class Session:
    def __init__(self, game: dict, client: Ollama, path: Path, ui=None):
        self.g = game
        self.client = client
        self.path = path
        self.ui = ui or TerminalUI()
        # (game before the turn, what was sent, game just before asking the DM)
        self.undo: List[Tuple[dict, str, dict]] = []
        self._scene_tag: Optional[str] = None
        self._last_outcome: Optional[str] = None
        self._fill_in()
        self._said: List[dict] = []
        self._speech: Optional[Speech] = None
        # Pictures (browser only): an object with ready(), request(req) and collect(), set by web.py.
        self.pictures = None
        self._reply_id = ""
        self._pic_sent = False
        self._shot: Optional[str] = None
        self._stream_place = ""
        self._stream_scene = ""

    def _fill_in(self) -> None:
        """Older saves lack some keys; give them their starting values."""
        for key, default in (("pending", []), ("log", []), ("trail", []), ("places", {}),
                             ("quests", []), ("summary", ""), ("turn", 0)):
            self.g.setdefault(key, default)
        self.g.setdefault("scene", starting_scene(self.g.get("setting", "")))
        self.g.setdefault("cast", {})               # character name -> their voice
        self.g.setdefault("narrator", DEFAULT_NARRATOR)
        if self.g.get("length") not in LENGTHS:
            self.g["length"] = "endless"            # stories from before 1.7.0 had no ending
        self.g.setdefault("hardcore", False)
        self.g.setdefault("main_quest", "")
        self.g.setdefault("done_quests", [])
        self.g.setdefault("ended", None)            # {"outcome", "turn", "when"} once it's over
        looks = self.g.setdefault("looks", new_looks())  # how people and places look (1.8.0+)
        looks.setdefault("people", {})
        looks.setdefault("places", {})
        looks.setdefault("style", "storybook")
        for name in list(looks["people"]):  # 1.0.0 could file a described place as a person
            e = looks["people"][name]
            if (not e.get("player") and not e.get("guessed") and name not in self.g.get("cast", {})
                    and looks_like_place(name, e.get("look", "")) and not find_name(looks["places"], name)):
                looks["places"][name] = {"look": e.get("look", "")}  # its portrait was wrong: redrawn
                del looks["people"][name]

    # ---- persistence

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.g["saved"] = datetime.now().isoformat(timespec="seconds")
        self.g["app_version"] = __version__  # which version of the game last saved it
        write_json(self.path, self.g)

    # ---- save points

    def save_point(self, name: str = "", auto: bool = False) -> dict:
        """Keep a copy of the adventure as it is now, to come back to later."""
        self.save()
        name = " ".join(str(name or "").split())[:60] or self.default_point_name()
        now = datetime.now()
        game = copy.deepcopy(self.g)
        game["point"] = {"name": name, "when": now.isoformat(timespec="seconds"), "auto": auto,
                         "fp": fingerprint(self.g)}
        path = points_dir(self.path) / f"{now:%Y%m%d-%H%M%S-%f}.json"
        write_json(path, game)
        return point_summary(game, path.name)

    def default_point_name(self) -> str:
        return f"{self.g.get('location') or 'The beginning'}, turn {self.g.get('turn', 0)}"

    def go_back(self, file: str) -> Tuple[str, bool]:
        """Return the adventure to a save point. Where it is now becomes a save point first,
        unless it already is one, so going back never loses anything.
        Returns the point's name, and whether a save point was made of where you were."""
        game = read_point(self.path, file)
        name = game.pop("point", {}).get("name") or "a save point"
        here = fingerprint(self.g)
        kept = bool(self.g.get("history")) and all(
            read_point(self.path, p["file"]).get("point", {}).get("fp") != here
            for p in list_points(self.path))
        if kept:
            self.save_point(f"Before going back to {name}"[:60], auto=True)
        self.g = game
        self._fill_in()
        self.undo = []
        self.save()
        return name, kept


    # ---- views

    @property
    def ch(self) -> dict:
        return self.g["character"]

    def next_level_xp(self) -> Optional[int]:
        lvl = self.ch["level"]
        return XP_TABLE[lvl] if lvl < len(XP_TABLE) else None

    def attack_bonus(self) -> int:
        return mod(self.ch["stats"][self.ch["attack"]["stat"]]) + prof_bonus(self.ch["level"])

    def status_line(self) -> str:
        c = self.ch
        nxt = self.next_level_xp()
        hp_color = RED if c["hp"] <= c["max_hp"] // 3 else GREEN
        parts = [
            paint(f"HP {c['hp']}/{c['max_hp']}", hp_color, BOLD),
            f"AC {c['ac']}",
            paint(f"{c['gold']} gp", YELLOW),
            f"Lv {c['level']}" + (f" ({c['xp']}/{nxt} XP)" if nxt else ""),
        ]
        if self.g.get("location"):
            parts.append(paint(self.g["location"], CYAN))
        progress = self.story_progress()
        if progress:
            parts.append(paint(progress + (" · hardcore" if self.g["hardcore"] else ""), MAGENTA))
        return "  " + paint(" | ", DIM).join(parts)

    def sheet(self) -> str:
        c = self.ch
        stats = "   ".join(f"{s} {c['stats'][s]} ({fmt_mod(mod(c['stats'][s]))})" for s in STATS)
        atk = c["attack"]
        lines = [
            "",
            paint(f"  {c['name']}, level {c['level']} {c['class']}", BOLD),
            f"  HP {c['hp']}/{c['max_hp']}   AC {c['ac']}   XP {c['xp']}   Gold {c['gold']}",
            f"  {stats}",
            f"  Attack: {atk['name']} {fmt_mod(self.attack_bonus())} to hit, "
            f"{atk['damage']}{fmt_mod(mod(c['stats'][atk['stat']]))} damage",
        ]
        lines += [f"  {f}" for f in c["features"]]
        if c.get("backstory"):
            lines.append(paint(f"  Backstory: {c['backstory']}", DIM))
        return "\n".join(lines)

    def show_last(self) -> None:
        for msg in reversed(self.g["history"]):
            if msg["role"] == "assistant":
                print()
                out = Printer(term_width())
                out.write(strip_tags(msg["content"]))
                out.finish()
                return

    # ---- what the model sees

    def system_prompt(self) -> str:
        c = self.ch
        stats = ", ".join(f"{s} {c['stats'][s]} ({fmt_mod(mod(c['stats'][s]))})" for s in STATS)
        pictures = self.pictures_on()
        rules = ENGINE_RULES + PLAIN_EXAMPLES
        if pictures:
            head = ENGINE_RULES[:ENGINE_RULES.index("EXAMPLES")]
            rules = (head + PICTURE_RULES.format(name=c["name"]) + "\n\nEXAMPLES\n"
                     + PICTURE_EXAMPLES.format(name=c["name"]))
        lines = [
            DM_PERSONA, "", rules, "", "THE CAMPAIGN",
            f"Setting: {self.g['setting']}",
            f"Player character: {c['name']}, a {c['class']}.",
            f"Stats: {stats}",
            f"Main attack: {c['attack']['name']} ({c['attack']['damage']} damage)",
        ]
        lines += [f"Ability: {f}" for f in c["features"]]
        if c.get("backstory"):
            lines.append(f"Backstory: {c['backstory']}")
        me = self.player_look()
        if me:
            lines.append(f"Looks: {me}")
        if pictures:
            looks = self.g["looks"]
            known = [n for n, e in list(looks["people"].items()) + list(looks["places"].items())
                     if e.get("look") and not e.get("guessed")]
            if known:
                lines.append("Already described with LOOK (don't describe them again): "
                             + ", ".join(known[-40:]))
        lines += ["", "STORY SO FAR", self.g.get("summary") or "The adventure has just begun."]
        return "\n".join(lines)

    # ---- the shape of the story

    def story_total(self) -> int:
        return LENGTHS[self.g["length"]]["turns"]

    def story_stage(self) -> Optional[str]:
        """beginning, middle, climax, finale, overdue or last; None for an endless story."""
        total = self.story_total()
        if self.g.get("finale_from") is not None:  # the player asked to wrap up, or the main quest is done
            since = self.g["turn"] - self.g["finale_from"]
            return "finale" if since < 3 else "overdue" if since < 6 else "last"
        if not total:
            return None
        part = self.g["turn"] / total
        for stage, until in STAGES:
            if part < until:
                return stage
        return "last"

    def story_line(self) -> str:
        stage, total, turn = self.story_stage(), self.story_total(), self.g["turn"] + 1
        if stage is None:
            return "Story: this adventure has no set ending. Never write [END]."
        where = f"Story: turn {turn} of about {total}. " if total else f"Story: turn {turn}. "
        text = STAGE_TEXT["overdue" if stage == "last" else stage].format(name=self.ch["name"])
        if self.g.get("hardcore"):
            text += " This is a hardcore game: death is real."
        return where + text

    def wrap_up(self) -> bool:
        """The player wants the story to end soon: go straight to the finale."""
        if self.g["ended"] or self.story_stage() in ("finale", "overdue", "last"):
            return False
        self.g["finale_from"] = self.g["turn"]
        self.note("The player wants the story to come to its end. Head for the final confrontation "
                  "of the main quest now, and end the story within the next few turns.")
        self.save()
        return True

    def keep_playing(self) -> None:
        """Carry on after the ending, as an endless story."""
        ended = self.g["ended"]
        if not ended or ended["outcome"] == "death":
            return
        self.g.setdefault("endings", []).append(ended)
        self.g["ended"], self.g["length"], self.g["main_quest"] = None, "endless", ""
        self.g.pop("finale_from", None)
        self.note("The player keeps playing after the ending. Some time has passed: open a new "
                  "chapter with a fresh hook and a new main quest ([QUEST + ...]).")
        self.save()

    def story_view(self) -> dict:
        stage, total = self.story_stage(), self.story_total()
        ended = self.g["ended"]
        return {"length": self.g["length"], "label": LENGTHS[self.g["length"]]["label"],
                "total": total, "turn": self.g["turn"], "stage": stage,
                "main_quest": self.g["main_quest"], "hardcore": self.g["hardcore"],
                "can_wrap": not ended and stage not in ("finale", "overdue", "last") and bool(self.g["history"]),
                "ended": dict(ended, title=OUTCOMES[ended["outcome"]], stats=self.end_stats()) if ended else None}

    def story_progress(self) -> str:
        """Short label for the status line: "Act 2 · turn 12/30"."""
        stage = self.story_stage()
        if self.g["ended"]:
            return OUTCOMES[self.g["ended"]["outcome"]]
        if stage is None:
            return ""
        act = {"beginning": "Act 1", "middle": "Act 2", "climax": "Act 3"}.get(stage, "Finale")
        total = self.story_total()
        return f"{act} · turn {self.g['turn']}" + (f"/{total}" if total and act != "Finale" else "")

    def end_stats(self) -> dict:
        c = self.ch
        done = self.g["done_quests"] or [e["s"] for e in self.g["log"]
                                         if e.get("k") == "fx" and e.get("kind") == "quest-"]
        return {"turns": self.g["turn"], "level": c["level"], "xp": c["xp"], "gold": c["gold"],
                "quests": len(done), "places": len(self.g["places"]), "items": len(c["inventory"])}

    def end_story(self, outcome: str) -> None:
        if self.g["ended"]:
            return
        self.g["ended"] = {"outcome": outcome, "turn": self.g["turn"],
                           "when": datetime.now().isoformat(timespec="seconds")}
        self.g.pop("finale_from", None)
        self.fx("end", OUTCOMES[outcome])

    def state_block(self) -> str:
        c = self.ch
        nxt = self.next_level_xp()
        return "\n".join([
            "[ENGINE STATE - for the DM only]",
            f"{c['name']}: level {c['level']} {c['class']}, HP {c['hp']}/{c['max_hp']}, AC {c['ac']}, "
            f"attack {fmt_mod(self.attack_bonus())} to hit, XP {c['xp']}"
            + (f"/{nxt}" if nxt else "") + f", gold {c['gold']}",
            f"Location: {self.g.get('location') or 'not set yet'}",
            f"Inventory: {', '.join(group_items(c['inventory'])) or 'nothing'}",
            f"Quests: {'; '.join(self.g['quests']) or 'none yet'}",
            f"Main quest: {self.g['main_quest'] or 'not set yet'}",
            self.story_line(),
            f"Dice tray: {dice_tray()}",
            "[END ENGINE STATE]",
        ])

    def summarize_if_needed(self) -> None:
        """Fold old turns into the story summary so the model's memory never overflows."""
        history = self.g["history"]
        budget = int(self.client.ctx * 2.2)  # characters, about half the context window
        total = sum(len(m["content"]) for m in history)
        if total <= budget or len(history) <= 8:
            return
        cut, removed = 0, 0
        while cut < len(history) - 6 and removed < total // 2:
            removed += len(history[cut]["content"])
            cut += 1
        while cut < len(history) - 6 and history[cut]["role"] != "user":
            cut += 1

        def told(m: dict) -> str:
            text = strip_tags(m["content"])
            if text.startswith("(Engine) A new adventure begins"):
                text = "(The adventure begins.)"
            return ("PLAYER" if m["role"] == "user" else "DM") + ": " + text

        events = "\n\n".join(told(m) for m in history[:cut])
        self.ui.info("(The DM jots down notes about the story so far...)")
        try:
            summary = self.client.chat([
                {"role": "system", "content": "You keep precise campaign notes for a tabletop RPG."},
                {"role": "user", "content": SUMMARY_PROMPT.format(
                    summary=self.g.get("summary") or "(nothing yet)", events=events)},
            ], max_tokens=500)
        except OllamaError:
            return  # try again next turn
        summary = strip_tags(summary)
        if summary:
            self.g["summary"] = summary
            del history[:cut]

    # ---- a turn

    def log(self, entry: dict) -> None:
        """The story as the player saw it, for screens that show the whole adventure."""
        self.g["log"] = (self.g["log"] + [entry])[-400:]

    def dm_turn(self, content: str, before: Optional[dict] = None) -> bool:
        """Send a message to the DM, stream the reply, apply its tags. False if it failed.

        `before` is the game as it was when the player started this turn; /undo goes back to it."""
        start = copy.deepcopy(self.g)
        before = before if before is not None else start
        last = self.story_stage() == "last"  # far past its length: this reply ends the story
        if last:
            self.note("This is the final turn. Whatever the player does, the story ends with this "
                      "reply: resolve the main quest, write the final scene and a short epilogue, "
                      "then [END victory], [END defeat] or [END bittersweet].")
        pictures = self.pictures_on()
        if pictures and self.g["history"] and not self.player_look() and not self.g["looks"].get("asked"):
            # An adventure from before pictures: ask once for how the hero and this place look.
            self.g["looks"]["asked"] = True
            self.note(PICTURES_NOW_ON.format(name=self.ch["name"],
                                             place=self.g.get("location") or "where they are"))
        notes = self.g.pop("notes", [])
        sent = "\n".join(notes + [content])
        for line in content.splitlines():
            if line.startswith("PLAYER: "):
                self.log({"k": "you", "s": line[len("PLAYER: "):]})
        self.g["history"].append({"role": "user", "content": sent})
        self.summarize_if_needed()
        messages = ([{"role": "system", "content": self.system_prompt()}]
                    + self.g["history"][:-1]
                    + [{"role": "user", "content": self.state_block() + "\n\n" + sent}])

        self._said = []
        speech = self._speech = Speech(self._speak, lambda: list(self.g["cast"]))
        self._reply_id = uuid.uuid4().hex[:10]
        self._pic_sent, self._shot, self._stream_place, self._stream_scene = False, None, "", ""

        def heard(kind: str, a: str, b: str = "") -> None:
            if kind == "text":
                speech.text(a)
            else:
                if a == "VOICE":
                    name, kinds = parse_voice_tag(b)
                    if name:
                        self.cast_voice(name, kinds, speech.recent)
                elif a == "LOCATION":
                    self._stream_place = b.lstrip(":= ").strip(" .")
                elif a == "SCENE":
                    self._stream_scene += " " + b
                elif a == "LOOK":
                    stored = self.remember_look(b.lstrip(":= "))  # now, so the picture can use it
                    if stored and pictures:
                        self.prepare_picture(*stored)
                elif a == "SHOT" and pictures:
                    self._shot = b.lstrip(":= ").strip()
                    self.request_picture(self._shot)  # draws while the DM is still writing
                speech.tag(a, b)

        filt = StreamFilter(on_event=heard)
        shown: List[str] = []  # the text exactly as the screen got it

        def show(text: str) -> None:
            shown.append(text)
            self.ui.reply_text(text)

        self.ui.begin_reply(self._reply_id)
        try:
            reply = self.client.chat(messages, lambda piece: show(filt.feed(piece)))
            show(filt.flush())
            speech.flush()
            self.ui.end_reply()
        except (KeyboardInterrupt, OllamaError) as e:
            self.ui.abort_reply()
            self.g = before
            if isinstance(e, OllamaError):
                self.ui.error(str(e))
            else:
                self.ui.info("(Stopped. Nothing happened; your turn again.)")
            return False

        reply = THINK_RE.sub("", reply).strip()
        if not strip_tags(reply) and not filt.tags:
            self.g = before
            self.ui.info("(The DM had nothing to say. Try again or rephrase.)")
            return False
        self.g["history"].append({"role": "assistant", "content": reply})
        text, said = tidy_spans("".join(shown), self._said)
        self.log({"k": "dm", "s": text, "say": said, "id": self._reply_id})
        self.undo = (self.undo + [(before, content, start)])[-20:]
        self.g["pending"] = []
        hp_before, place_before = self.ch["hp"], self.g.get("location")
        self.apply_tags(filt.tags)
        self.update_scene(strip_tags(reply), moved=self.g.get("location") != place_before,
                          hurt=self.ch["hp"] < hp_before)
        if pictures and not self._pic_sent:  # the DM wrote no [SHOT]: picture the start of the reply
            self.request_picture(first_sentences(text), whole=strip_tags(reply))
        self.merge_pictures()
        self.g["turn"] = self.g.get("turn", 0) + 1
        if self.g.pop("died", False):
            self.end_story("death")
        elif last:
            self.end_story(self._last_outcome or "bittersweet")
        if self.g.pop("dying", False) and not self.g["ended"] and self.ch["hp"] == 0:
            self.g["pending"] = [{"type": "death"}]
        if self.g["ended"]:
            self.g["pending"] = []
        self.save()
        return True

    # ---- voices

    def set_narrator(self, voice: str) -> None:
        if valid_voice(voice) and "+" not in voice:
            self.g["narrator"] = voice

    def cast_voice(self, name: str, kinds: set, context: str = "") -> dict:
        """The character's voice: picked once, then kept for the whole story."""
        cast = self.g["cast"]
        for known, info in cast.items():
            if known.lower() == name.lower():
                return info
        if not kinds & {"female", "male", "creature"}:
            # No hint in the tag: go by the pronouns just before it ("his breath", "she turns").
            he = len(re.findall(r"\b(he|him|his)\b", context, re.I))
            she = len(re.findall(r"\b(she|her|hers)\b", context, re.I))
            if he != she:
                kinds = kinds | {"male" if he > she else "female"}
        if "creature" in kinds:
            pool = DEEP_VOICES + [v for v in MALE_VOICES if v not in DEEP_VOICES]
        elif "female" in kinds:
            pool = FEMALE_VOICES
        elif "male" in kinds:
            pool = MALE_VOICES
        else:
            pool = [v for pair in zip(MALE_VOICES, FEMALE_VOICES) for v in pair]
        used = {info["voice"] for info in cast.values()} | {self.g.get("narrator", DEFAULT_NARRATOR)}
        free = [v for v in pool if v not in used]
        if free:
            voice = free[0]
        else:  # everyone has a voice already: blend two into a new one
            rng = random.Random(name)
            choices = [v for v in pool if v != self.g.get("narrator")]
            voice = "+".join(sorted(rng.sample(choices, 2)))
            tries = 0
            while voice in used and tries < 20:
                voice, tries = "+".join(sorted(rng.sample(choices, 2))), tries + 1
        speed = 1.0
        if "old" in kinds:
            speed = 0.9
        if "young" in kinds:
            speed = 1.08
        if kinds & {"creature", "deep"}:
            speed = 0.88
        cast[name] = {"voice": voice, "speed": speed, "kinds": sorted(kinds)}
        return cast[name]

    def _speak(self, who: Optional[str], text: str, span: Optional[Tuple[int, int]] = None) -> None:
        """One spoken piece: the narrator's (voice None: the screen uses its narrator) or a character's.
        span is where it is in the text on screen."""
        text = speakable(text)
        if not text:
            return
        if who:
            info = self.cast_voice(who, set(), self._speech.recent if self._speech else "")
            piece = {"who": who, "voice": info["voice"], "speed": info["speed"], "text": text}
        else:
            piece = {"who": None, "voice": None, "speed": 1.0, "text": text}
        if span and span[1] > span[0]:
            piece["at"] = [span[0], span[1]]
        self._said.append(piece)
        self.ui.speech(piece)

    def known_names(self) -> List[str]:
        """Names a player might say: characters, places, and names the DM used lately."""
        names = list(self.g.get("cast", {})) + list(self.g.get("places", {})) + [self.ch["name"]]
        if self.g.get("location"):
            names.append(self.g["location"])
        for entry in self.g.get("log", [])[-8:]:
            if entry.get("k") == "dm":
                # capitalized words in the middle of a sentence are almost always names
                names += re.findall(r"(?<=[a-z,;] )[A-Z][a-z]{2,}(?: [A-Z][a-z]{2,})*", entry.get("s", ""))
        return names

    # ---- the look book and pictures

    def pictures_on(self) -> bool:
        try:
            return bool(self.pictures and self.pictures.ready())
        except Exception:  # pictures are extra: never let them stop the story
            return False

    def picture_dir(self) -> Path:
        """Pictures of the adventure saved at saves/NAME.json live in saves/pictures/NAME/."""
        return self.path.parent / "pictures" / self.path.stem

    def player_look(self) -> str:
        k = find_name(self.g["looks"]["people"], self.ch["name"])
        entry = self.g["looks"]["people"].get(k) if k else None
        return entry.get("look", "") if entry and not entry.get("guessed") else ""

    def is_place(self, name: str) -> bool:
        places = ([self.g.get("location", ""), self._stream_place] + list(self.g.get("places", {}))
                  + list(self.g["looks"]["places"]) + list(self.g.get("trail", []))[-30:])
        return find_name({p: 1 for p in places if p}, name) is not None

    def remember_look(self, arg: str) -> Optional[Tuple[str, str]]:
        """[LOOK Name: how they look]. The first description is kept for the whole story, unless
        a later one starts with "now" (a real change: new clothes, a scar).
        Returns (kind, name) when a look was stored, so its picture can start straight away."""
        m = re.match(r"\s*([^:]{1,60}?)\s*[:\u2013\u2014]\s*(.+)", arg) or \
            re.match(r"\s*([^:]{1,60}?)\s+-\s+(.+)", arg)
        if not m:
            return None
        name = m.group(1).strip(" .\"'*")
        look = " ".join(m.group(2).split()).strip(" .")[:400]
        if not name or not look:
            return None
        player = find_name({self.ch["name"]: 1}, name) is not None
        known_person = (find_name(self.g["looks"]["people"], name) is not None
                        or find_name(self.g.get("cast", {}), name) is not None)
        if player or (known_person and not self.is_place(name)):
            kind = "people"
        elif self.is_place(name) or looks_like_place(name, look):
            kind = "places"
        else:
            kind = "people"
        entries = self.g["looks"][kind]
        changed = re.match(r"now\b[\s,:]*", look, re.I)
        if changed:
            look = look[changed.end():].strip() or look
        k = find_name(entries, name)
        if k is None:
            k = self.ch["name"] if player else name
            entries[k] = {"look": look}
        elif entries[k].get("look") and not entries[k].get("guessed") and not changed:
            return None  # already described: keep the first look, so pictures stay the same
        else:
            entries[k]["look"] = look
            entries[k].pop("guessed", None)
        if player:
            entries[k]["player"] = True
        return kind, k

    def prepare_picture(self, kind: str, name: str) -> None:
        """Start drawing a reference picture as soon as its [LOOK] arrives (or the hero is made),
        so the scene that follows waits less."""
        if not self.pictures_on() or not hasattr(self.pictures, "prepare"):
            return
        book = copy.deepcopy(self.g["looks"])
        book.pop("asked", None)
        try:
            self.pictures.prepare({"folder": str(self.picture_dir()), "book": book, "kind": kind, "name": name})
        except Exception:
            pass

    def guess_looks(self, book: dict, text: str) -> None:
        """Someone with a voice but no [LOOK]: a rough look from their voice ("old man"), so they
        still get a reference picture. A real [LOOK] later replaces it."""
        for name, info in self.g.get("cast", {}).items():
            if find_name(book["people"], name) or not re.search(r"\b" + re.escape(name) + r"\b", text):
                continue
            if any(w in DESCRIBING for w in name.lower().split()):
                continue  # "Old", "Elara woman": a voice tag misread as a name
            kinds = set(info.get("kinds", []))
            words = [w for k, w in KIND_LOOKS if k in kinds]
            if not {"man", "woman", "creature"} & set(words):
                words.append("person")
            book["people"][name] = {"look": " ".join(dict.fromkeys(words)), "guessed": True}
        me = find_name(book["people"], self.ch["name"])
        if me is None or not book["people"][me].get("look"):
            c = self.ch
            book["people"][me or c["name"]] = {"look": f"{c['class'].lower()} adventurer, {c['attack']['name'].lower()}",
                                               "guessed": True, "player": True}

    def request_picture(self, shot: str, whole: str = "") -> None:
        """Ask for a picture of this reply. Drawn in the background; the result is merged into the
        adventure later (merge_pictures), so a slow picture never holds up the story."""
        if self._pic_sent or not shot.strip():
            return
        self._pic_sent = True
        book = copy.deepcopy(self.g["looks"])
        book.pop("asked", None)
        self.guess_looks(book, shot + " " + whole)
        sc = dict(self.g.get("scene") or {})
        for word in re.findall(r"[a-z]+", self._stream_scene.lower()):
            if word in SCENE_TIMES:
                sc["time"] = word
            elif word in SCENE_WEATHER:
                sc["weather"] = word
            elif word in TERRAIN_WORD:
                sc["terrain"] = TERRAIN_WORD[word]
        context = {"dawn": "at dawn", "day": "by day", "dusk": "at dusk", "night": "at night"}.get(sc.get("time", ""), "")
        if sc.get("weather") not in (None, "clear") and sc.get("terrain") not in INSIDE:
            context += f", {sc['weather']}"
        place = self._stream_place or self.g.get("location", "")
        if place and not find_name(book["places"], place):
            book["places"][place] = {"look": f"{sc.get('terrain', '')}".strip(), "guessed": True}
        people = [n for n in book["people"] if whole and re.search(r"\b" + re.escape(n) + r"\b", whole)]
        req = {"id": self._reply_id, "save": self.path.name, "folder": str(self.picture_dir()),
               "book": book, "shot": shot[:400], "place": place, "people": people,
               "context": context.strip(", "), "turn": self.g.get("turn", 0)}
        self.g["last_shot"] = {k: req[k] for k in ("id", "shot", "place", "people", "context")}
        try:
            self.pictures.request(req)
        except Exception:
            pass

    def merge_pictures(self) -> bool:
        """Keep finished pictures: each scene with its reply in the log, and new reference
        pictures in the look book (unless that look changed again meanwhile)."""
        if self.pictures is None:
            return False
        try:
            done = self.pictures.collect(self.path.name)
        except Exception:
            return False
        changed = False
        for result in done:
            looks = self.g["looks"]
            for kind in ("people", "places"):
                for name, fields in (result.get("refs") or {}).get(kind, {}).items():
                    k = find_name(looks[kind], name)
                    if k is None:
                        guessed = (result.get("book") or {}).get(kind, {}).get(name, {})
                        if not guessed.get("guessed"):
                            continue
                        k = name
                        looks[kind][k] = {"look": fields.get("ref_look", ""), "guessed": True}
                        if guessed.get("player"):
                            looks[kind][k]["player"] = True
                    entry = looks[kind][k]
                    if entry.get("look", "") == fields.get("ref_look", "") or not entry.get("ref"):
                        entry.update({f: fields[f] for f in ("ref", "ref_look", "ref_style") if f in fields})
                        changed = True
            if result.get("file"):
                for entry in reversed(self.g["log"]):
                    if entry.get("id") == result.get("id"):
                        entry["pic"] = result["file"]
                        changed = True
                        break
        return changed

    def redraw_picture(self) -> bool:
        """Draw the latest picture again (a new try, same moment)."""
        last = next((e for e in reversed(self.g.get("log", [])) if e.get("k") == "dm"), None)
        if not self.pictures_on() or last is None:
            return False
        shot = self.g.get("last_shot") or {}
        same = shot.get("id") == last.get("id")
        self._reply_id = last.get("id") or uuid.uuid4().hex[:10]
        if not last.get("id"):
            last["id"] = self._reply_id
        self._pic_sent, self._stream_place, self._stream_scene = False, "", ""
        if same and shot.get("place"):
            self._stream_place = shot["place"]
        self.request_picture(shot.get("shot") if same else first_sentences(last.get("s", "")),
                             whole=last.get("s", ""))
        return True

    def latest_picture(self) -> Optional[dict]:
        for entry in reversed(self.g.get("log", [])):
            if entry.get("pic"):
                return {"file": entry["pic"], "id": entry.get("id", "")}
        return None

    # ---- the scenery

    def update_scene(self, text: str, moved: bool, hurt: bool) -> None:
        old = self.g["scene"]
        scene = dict(old)
        if moved:
            place = self.g.get("location", "")
            found = terrain_of(place, True) or terrain_of(text, False)
            if not found and old["terrain"] in INSIDE:
                # Left a building for somewhere unnamed: assume the outdoors of this world.
                outdoors = terrain_of(self.g.get("setting", ""), True)
                found = outdoors if outdoors and outdoors not in INSIDE else "plains"
            scene["terrain"] = found or old["terrain"]
        scene["time"] = best_of(TIME_WORDS, text) or old["time"]
        scene["weather"] = best_of(WEATHER_WORDS, text) or old["weather"]

        danger = count_words(MOOD_WORDS["danger"], text)
        attack_coming = any(p["type"] == "attack" for p in self.g["pending"])
        if hurt or attack_coming or danger >= 3:
            scene["mood"] = "danger"
        elif count_words(MOOD_WORDS["mystery"], text) >= 2:
            scene["mood"] = "mystery"
        elif count_words(MOOD_WORDS["wonder"], text) >= 2:
            scene["mood"] = "wonder"
        elif danger or self.g["pending"]:
            scene["mood"] = "tense"
        else:
            scene["mood"] = "calm"

        if self._scene_tag:  # the DM said exactly what it looks like
            for word in re.findall(r"[a-z]+", self._scene_tag.lower()):
                if word in TERRAIN_WORD:
                    scene["terrain"] = TERRAIN_WORD[word]
                elif word in SCENE_TIMES:
                    scene["time"] = word
                elif word in SCENE_WEATHER:
                    scene["weather"] = word
                elif word in SCENE_MOODS:
                    scene["mood"] = word
        scene["inside"] = scene["terrain"] in INSIDE
        self.g["scene"] = scene

        place = self.g.get("location")
        if place:
            if moved or not self.g["trail"]:
                self.g["trail"] = (self.g["trail"] + [place])[-200:]
            self.g["places"][place] = scene["terrain"]
        self.ui.scene(scene)

    # ---- applying the DM's tags

    def note(self, text: str) -> None:
        self.g.setdefault("notes", []).append("(Engine) " + text)

    def fx(self, kind: str, text: str) -> None:
        self.log({"k": "fx", "kind": kind, "s": text})
        self.ui.effect(kind, text)

    def apply_tags(self, tags: List[Tuple[str, str]]) -> None:
        self._scene_tag = None
        self._last_outcome = None
        for name, arg in tags:
            arg = arg.lstrip(":= ").strip()
            try:
                getattr(self, "tag_" + name.lower())(arg)
            except (ValueError, KeyError, IndexError):
                continue  # a garbled tag is ignored rather than crashing the game

    def _delta(self, arg: str) -> Optional[int]:
        m = re.match(r"([+-])\s*(\d+)", arg)
        if not m:
            return None
        return int(m.group(2)) * (-1 if m.group(1) == "-" else 1)

    def tag_hp(self, arg: str) -> None:
        c = self.ch
        delta = c["max_hp"] - c["hp"] if arg.lower() in ("full", "max") else self._delta(arg)
        if delta is None or delta == 0:
            return
        before = c["hp"]
        c["hp"] = max(0, min(c["max_hp"], c["hp"] + delta))
        if delta < 0:
            self.fx("hp-", f"-{-delta} HP  ({c['hp']}/{c['max_hp']})")
            if c["hp"] == 0 and before > 0:
                if self.g.get("hardcore"):
                    self.fx("down", "You fall, dying! Roll a death saving throw.")
                    self.g["dying"] = True
                else:
                    self.fx("down", "You collapse, unconscious!")
                    self.note(f"{c['name']} is at 0 HP and unconscious.")
        elif c["hp"] > before:
            self.fx("hp+", f"+{c['hp'] - before} HP  ({c['hp']}/{c['max_hp']})")

    def tag_gold(self, arg: str) -> None:
        delta = self._delta(arg)
        if not delta:
            return
        self.ch["gold"] = max(0, self.ch["gold"] + delta)
        self.fx("gold", f"{delta:+d} gold  ({self.ch['gold']} gp)")

    def tag_xp(self, arg: str) -> None:
        c = self.ch
        delta = self._delta(arg)
        if not delta:
            return
        c["xp"] = max(0, c["xp"] + delta)
        self.fx("xp", f"{delta:+d} XP")
        while c["level"] < len(XP_TABLE) and c["xp"] >= XP_TABLE[c["level"]]:
            c["level"] += 1
            gain = max(1, CLASSES[c["class"]]["hit_die"] // 2 + 1 + mod(c["stats"]["CON"]))
            c["max_hp"] += gain
            c["hp"] = c["max_hp"]
            self.fx("level", f"LEVEL UP! {c['name']} is now level {c['level']}. "
                             f"Max HP +{gain} ({c['max_hp']}), fully healed.")
            self.note(f"{c['name']} reached level {c['level']} (max HP {c['max_hp']}). "
                      "Mention it briefly in the story.")

    def tag_item(self, arg: str) -> None:
        m = re.match(r"([+-])\s*(.+)", arg)
        if not m:
            return
        sign, item = m.group(1), m.group(2).strip(" .")
        inv = self.ch["inventory"]
        if sign == "+":
            qty = re.match(r"(\d+)\s*x?\s+(.+)", item)
            n, item = (min(int(qty.group(1)), 20), qty.group(2)) if qty else (1, item)
            same = [it for it in inv if norm(it) == norm(item)]
            item = same[0] if same else item  # "Torches" joins the existing "Torch" stack
            inv.extend([item] * n)
            self.fx("item+", f"+ {item}" + (f" x{n}" if n > 1 else ""))
        else:
            i = find_match(inv, item)
            if i is not None:
                self.fx("item-", f"- {inv.pop(i)}")

    def tag_quest(self, arg: str) -> None:
        m = re.match(r"(\+|-|done\b|completed?\b)\s*:?\s*(.+)", arg, re.I)
        if not m:
            return
        quests, text = self.g["quests"], m.group(2).strip(" .")
        if m.group(1) == "+":
            if find_match(quests, text) is None:
                quests.append(text)
                if not self.g["main_quest"] and not self.g["ended"]:
                    self.g["main_quest"] = text
                    self.fx("quest+", f"Main quest: {text}")
                else:
                    self.fx("quest+", f"New quest: {text}")
            return
        i = find_match(quests, text)
        done = quests.pop(i) if i is not None else text
        self.g["done_quests"].append(done)
        main = self.g["main_quest"] and find_match([self.g["main_quest"]], done) is not None
        if not main:
            self.fx("quest-", f"Quest complete: {done}")
            return
        self.fx("quest-", f"Main quest complete: {done}")
        self.g["main_quest"] = ""
        stage = self.story_stage()
        if stage in ("beginning", "middle"):
            self.note("The main quest is done, but the story is not over yet. Reveal what was really "
                      "behind it, a bigger threat, and give a new main quest with [QUEST + ...].")
        elif stage in ("climax", "finale", "overdue", "last") and self.g.get("finale_from") is None:
            self.g["finale_from"] = self.g["turn"]
            self.note("The main quest is complete: the story is at its end. In your next reply, "
                      "write the final scene and a short epilogue, then [END victory] (or "
                      "[END bittersweet]).")

    def tag_location(self, arg: str) -> None:
        place = arg.strip(" .")
        if place and place != self.g.get("location"):
            self.g["location"] = place
            self.fx("place", place)

    def tag_end(self, arg: str) -> None:
        word = (re.findall(r"[a-z]+", arg.lower()) or ["victory"])[0]
        outcome = OUTCOME_WORDS.get(word, "victory")
        if outcome == "death" and self.ch["hp"] > 0:
            outcome = "defeat"
        stage = self.story_stage()
        if stage == "last":
            self._last_outcome = outcome  # the engine ends it after this reply anyway
        elif stage in ("finale", "overdue") or (outcome == "death" and self.g.get("hardcore")):
            self.end_story(outcome)
        elif stage is not None:
            self.note(f"Not the end yet: it is only turn {self.g['turn'] + 1} of about "
                      f"{self.story_total()}. Carry on with the story.")

    def tag_voice(self, arg: str) -> None:
        pass  # handled while the reply streams, so the right words get the right voice

    def tag_look(self, arg: str) -> None:
        pass  # kept as soon as it streams in (remember_look), so the picture can use it

    def tag_shot(self, arg: str) -> None:
        pass  # the picture is asked for as soon as it streams in

    def tag_scene(self, arg: str) -> None:
        self._scene_tag = (self._scene_tag or "") + " " + arg

    def tag_check(self, arg: str) -> None:
        dc = None
        m = re.search(r"\bDC\s*:?\s*(\d+)", arg, re.I)
        if m:
            dc = int(m.group(1))
            arg = (arg[:m.start()] + " " + arg[m.end():]).strip()
        words = arg.split()
        stat = None
        if words:
            first = re.sub(r"[^a-z]", "", words[0].lower())
            if first[:3].upper() in STATS and STAT_NAMES[first[:3].upper()].lower().startswith(first):
                stat = first[:3].upper()
                words = words[1:]
        if stat is None:
            for w in words:
                key = re.sub(r"[^a-z]", "", w.lower())
                if key in SKILLS:
                    stat = SKILLS[key]
                    break
        stat = stat or self.ch["attack"]["stat"]
        reason = " ".join(words).strip(" ,:;-()")
        self.g["pending"].append({"type": "check", "stat": stat, "dc": dc, "reason": reason})

    def tag_attack(self, arg: str) -> None:
        ac = None
        m = re.search(r"\bAC\s*:?\s*(\d+)", arg, re.I)
        if m:
            ac = int(m.group(1))
            arg = (arg[:m.start()] + " " + arg[m.end():]).strip()
        self.g["pending"].append({"type": "attack", "ac": ac, "target": arg.strip(" ,:;-()")})

    def tag_roll(self, arg: str) -> None:
        m = re.search(r"\d*\s*d\s*\d+(?:\s*[+-]\s*\d+)?", arg, re.I)
        if not m:
            return
        reason = (arg[:m.start()] + " " + arg[m.end():]).strip(" ,:;-()")
        self.g["pending"].append({"type": "roll", "dice": m.group(0).replace(" ", ""),
                                  "reason": reason})

    # ---- the player's rolls

    def pending_labels(self) -> List[str]:
        labels = []
        for p in self.g["pending"]:
            if p["type"] == "death":
                labels.append("Death saving throw (10 or more to live)")
            elif p["type"] == "check":
                labels.append(f"{STAT_NAMES[p['stat']]} check" + (f" ({p['reason']})" if p["reason"] else ""))
            elif p["type"] == "attack":
                labels.append("Attack" + (f" on {p['target']}" if p["target"] else ""))
            else:
                labels.append(f"Roll {p['dice']}" + (f" ({p['reason']})" if p["reason"] else ""))
        return labels

    def pending_text(self) -> str:
        return ", then ".join(self.pending_labels())

    def rolled(self, r: dict) -> None:
        self.log({"k": "roll", "label": r["label"], "s": r["summary"], "outcome": r.get("outcome")})
        self.ui.roll(r)

    def resolve_pending(self) -> List[str]:
        """Roll everything the DM asked for. Shows the results, returns lines for the DM."""
        c, lines = self.ch, []
        for p in self.g["pending"]:
            if p["type"] == "death":
                lines.append(self.death_save())
                break  # nothing else matters now
            if p["type"] == "check":
                m, r = mod(c["stats"][p["stat"]]), die(20)
                total = r + m
                label = f"{p['stat']} check" + (f", {p['reason']}" if p["reason"] else "")
                summary = f"d20: {r} {fmt_mod(m)} = {total}"
                line = f"(Engine) {label}: rolled {r} {fmt_mod(m)} = {total}"
                outcome = None
                if p["dc"] is not None:
                    outcome = "success" if total >= p["dc"] else "failure"
                    summary += "  -> success!" if outcome == "success" else "  -> failure."
                    line += f" vs DC {p['dc']} -> {outcome.upper()}"
                if r in (1, 20):
                    summary += f"  (natural {r}!)"
                    line += f" (natural {r}!)"
                self.rolled({"kind": "check", "label": f"{STAT_NAMES[p['stat']]} check",
                             "reason": p["reason"], "die": 20, "natural": r, "bonus": m,
                             "total": total, "outcome": outcome, "summary": summary})
            elif p["type"] == "attack":
                result, line = self.roll_attack(p["target"], p["ac"])
                self.rolled(result)
            else:
                try:
                    total, detail = roll_dice(p["dice"])
                except ValueError:
                    continue
                sides = int(re.search(r"d(\d+)", p["dice"]).group(1))
                self.rolled({"kind": "dice", "label": p["dice"], "reason": p["reason"],
                             "die": sides, "natural": None, "bonus": 0, "total": total,
                             "outcome": None, "summary": f"{detail} = {total}"})
                line = (f"(Engine) Roll {p['dice']}" + (f" for {p['reason']}" if p["reason"] else "")
                        + f": {detail} = {total}")
            lines.append(line)
        self.g["pending"] = []
        return lines

    def death_save(self) -> str:
        """Hardcore: at 0 HP one d20 decides. 10 or more and you live with 1 HP; less and you die."""
        c, r = self.ch, die(20)
        lives = r >= 10
        if lives:
            c["hp"] = 1
            summary = f"d20: {r}  -> you live!" + ("  (natural 20!)" if r == 20 else "") + " 1 HP"
            line = (f"(Engine) Death saving throw: rolled {r} -> SUCCESS. {c['name']} clings to life "
                    "with 1 HP. Narrate a desperate survival.")
        else:
            self.g["died"] = True
            summary = f"d20: {r}  -> you die." + ("  (natural 1)" if r == 1 else "")
            line = (f"(Engine) Death saving throw: rolled {r} -> FAILURE. {c['name']} dies. This is "
                    "the end of the story: narrate the death as the final scene, then a short "
                    "epilogue of how they are remembered, then [END death].")
        self.rolled({"kind": "check", "label": "Death saving throw", "reason": "", "die": 20,
                     "natural": r, "bonus": 0, "total": r, "outcome": "success" if lives else "failure",
                     "summary": summary})
        return line

    def roll_attack(self, target: str, ac: Optional[int]) -> Tuple[dict, str]:
        c = self.ch
        atk = c["attack"]
        bonus, r = self.attack_bonus(), die(20)
        to_hit = r + bonus
        crit = r == 20
        hit = None if ac is None else (crit or (r != 1 and to_hit >= ac))
        dm = re.match(r"(\d*)d(\d+)", atk["damage"])
        count, sides = int(dm.group(1) or 1), int(dm.group(2))
        dmg = max(1, sum(die(sides) for _ in range(count * (2 if crit else 1)))
                  + mod(c["stats"][atk["stat"]]))
        who = target or "the target"
        summary = f"d20: {r} {fmt_mod(bonus)} = {to_hit}"
        line = f"(Engine) Attack on {who} with {atk['name']}: rolled {r} {fmt_mod(bonus)} = {to_hit}"
        if hit is None:
            outcome = None
            summary += f"  ({dmg} damage if it hits)"
            line += (f"; {dmg} damage if it hits. Decide whether {to_hit} beats {who}'s AC"
                     + (" (natural 20: critical hit!)" if crit else "") + ".")
        elif hit:
            outcome = "crit" if crit else "hit"
            summary += f"  -> {'CRITICAL HIT' if crit else 'hit'}! {dmg} damage"
            line += f" vs AC {ac} -> {'CRITICAL HIT' if crit else 'HIT'} for {dmg} damage"
        else:
            outcome = "miss"
            summary += "  -> miss."
            line += f" vs AC {ac} -> MISS"
        result = {"kind": "attack", "label": f"{atk['name']} vs {who}", "reason": "",
                  "die": 20, "natural": r, "bonus": bonus, "total": to_hit, "outcome": outcome,
                  "damage": dmg, "summary": summary}
        return result, line

    # ---- commands (terminal)

    def command(self, line: str) -> bool:
        """Handle a /command. Returns False when the player wants to quit."""
        cmd, _, arg = line.partition(" ")
        cmd, arg = cmd.lower(), arg.strip()
        if cmd in ("/help", "/h", "/?"):
            print(HELP)
        elif cmd in ("/sheet", "/s", "/stats", "/char"):
            print(self.sheet())
        elif cmd in ("/inv", "/i", "/inventory"):
            items = group_items(self.ch["inventory"])
            print("\n  " + ("\n  ".join(items) if items else "Your pack is empty.")
                  + paint(f"\n  {self.ch['gold']} gold", YELLOW))
        elif cmd in ("/quests", "/journal", "/j"):
            qs = self.g["quests"]
            print("\n  " + ("\n  ".join("- " + q for q in qs) if qs else "No quests yet."))
        elif cmd in ("/recap", "/story"):
            print()
            out = Printer(term_width())
            out.write(self.g.get("summary") or "The story so far is still fresh in the DM's mind. "
                                               "A summary appears here as the adventure grows.")
            out.finish()
        elif cmd == "/roll":
            try:
                total, detail = roll_dice(arg or "1d20")
            except ValueError as e:
                print(paint(f"  {e}", RED))
                return True
            print(paint(f"  {arg or '1d20'}: {detail} = {total}", YELLOW, BOLD))
            self.note(f"The player rolled {arg or '1d20'}: {detail} = {total}.")
        elif cmd == "/attack":
            self.attack(arg)
        elif cmd == "/undo":
            if not self.undo_turn():
                print(paint("  Nothing to undo.", DIM))
                return True
            print(paint("  Rewound one turn.", DIM))
            self.show_last()
        elif cmd == "/retry":
            if not self.undo:
                print(paint("  Nothing to retry yet.", DIM))
                return True
            print(paint("  The DM tries that again...", DIM))
            self.retry()
        elif cmd == "/save":
            point = self.save_point(arg)
            print(paint(f"  Save point made: {point['name']}. Type /points to go back to it later.", DIM))
        elif cmd in ("/points", "/load"):
            self.choose_point()
        elif cmd in ("/end", "/wrap"):
            if self.wrap_up():
                print(paint("  The DM will now steer the story to its ending.", DIM))
            else:
                print(paint("  The story is already heading for its ending.", DIM))
        elif cmd in ("/quit", "/exit", "/q"):
            return False
        else:
            print(paint("  Unknown command. Type /help for the list.", DIM))
        return True

    def show_ending(self) -> str:
        """THE END, with how it went. Returns what the player wants next: k, p or q."""
        e, st = self.g["ended"], self.end_stats()
        c = self.ch
        color = RED if e["outcome"] in ("death", "defeat") else YELLOW
        print()
        print(paint("  " + "─" * 44, DIM))
        print(paint("  THE END", BOLD) + "   " + paint(OUTCOMES[e["outcome"]], color, BOLD))
        print(f"  {c['name']}, level {c['level']} {c['class']}")
        many = lambda n, word: f"{n} {word}" + ("" if n == 1 else "s")
        print(paint(f"  {many(st['turns'], 'turn')} · {many(st['quests'], 'quest')} done · "
                    f"{many(st['places'], 'place')} · {st['gold']} gold · {st['xp']} XP", DIM))
        print(paint("  " + "─" * 44, DIM))
        options = (["k) keep playing"] if e["outcome"] != "death" else []) + \
            ["p) go back to a save point", "q) quit"]
        pick = ask("  " + "   ".join(options) + "\n  > ", "q").lower()[:1]
        return pick if pick in ("k", "p") and (pick != "k" or e["outcome"] != "death") else "q"

    def choose_point(self) -> None:
        points = list_points(self.path)
        if not points:
            print(paint("  No save points yet. Type /save to make one.", DIM))
            return
        print(paint("\n  Save points:", BOLD))
        for i, p in enumerate(points[:20], 1):
            where = f"turn {p['turn']}, HP {p['hp']}/{p['max_hp']}"
            print(f"  {i}) {p['name']}  " + paint(f"{where}  {p['when']}", DIM))
        pick = ask("  Go back to which? (Enter to stay here) > ")
        if not (pick.isdigit() and 1 <= int(pick) <= min(20, len(points))):
            return
        name, kept = self.go_back(points[int(pick) - 1]["file"])
        print(paint(f"  Back to {name}." + (" Where you were is kept as a save point." if kept else ""), DIM))
        print(self.status_line())
        self.show_last()

    # ---- actions shared by every screen

    def begin(self) -> bool:
        opening = OPENING.format(name=self.ch["name"])
        if self.pictures_on():
            name = self.ch["name"]
            look = "" if self.player_look() else f"a [LOOK {name}: ...] describing how {name} looks, "
            opening += OPENING_PICTURES.format(name=name, look=look)
        return self.dm_turn(opening)

    def over(self) -> bool:
        """True when the story has ended or the player must roll to survive first; says so."""
        if self.g["ended"]:
            self.ui.info("(The story has ended. Keep playing, go back to a save point, or start a new one.)")
            return True
        if any(p["type"] == "death" for p in self.g["pending"]):
            self.ui.info("(You are dying. Roll your death saving throw first.)")
            return True
        return False

    def act(self, text: str) -> bool:
        if self.over():
            return False
        return self.dm_turn("PLAYER: " + text)

    def roll_now(self) -> bool:
        before = copy.deepcopy(self.g)
        results = self.resolve_pending()
        return bool(results) and self.dm_turn("\n".join(results), before)

    def attack(self, target: str) -> bool:
        if self.over():
            return False
        before = copy.deepcopy(self.g)
        result, line = self.roll_attack(target, None)
        self.rolled(result)
        return self.dm_turn(f"PLAYER: I attack {target or 'my target'}.\n{line}", before)

    def undo_turn(self) -> bool:
        if not self.undo or self.g.get("hardcore"):  # hardcore: no taking things back
            return False
        self.g = self.undo.pop()[0]
        self.save()
        return True

    def can_retry(self) -> bool:
        """Retry rewrites the DM's last reply. In a hardcore game, not once a life is on the line."""
        if not self.undo:
            return False
        if self.g.get("hardcore") and (any(p["type"] == "death" for p in self.g["pending"])
                                       or (self.g["ended"] or {}).get("outcome") == "death"):
            return False
        return True

    def retry(self) -> bool:
        if not self.can_retry():
            return False
        before, content, start = self.undo.pop()
        self.g = start  # same dice, same moment: only the DM's words change
        return self.dm_turn(content, before)

    # ---- main loop (terminal)

    def play(self) -> None:
        if self.g["history"]:
            print(paint(f"\n  Welcome back, {self.ch['name']}. Where we left off:", DIM))
            self.show_last()
        while True:
            if self.g["ended"]:
                pick = self.show_ending()
                if pick == "k":
                    self.keep_playing()
                    print(paint("  The story goes on. Say what you do next.", DIM))
                elif pick == "p":
                    self.choose_point()
                    if self.g["ended"]:
                        continue
                else:
                    break
            if not self.g["history"]:
                if not self.begin():
                    if ask(paint("  Press Enter to try again, or type q to quit. ", DIM)).lower() == "q":
                        break
                    continue
            print()
            print(self.status_line())
            if self.g["pending"]:
                print(paint(f"  Roll needed: {self.pending_text()}. Press Enter to roll.", YELLOW, BOLD))
            try:
                line = input(prompt_text()).strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if self.g["pending"] and line.lower() in ("", "r", "roll"):
                self.roll_now()
                continue
            if not line:
                continue
            if line.startswith("/"):
                if not self.command(line):
                    break
                continue
            self.act(line)
        self.save()
        print(paint(f"  Game saved. Farewell, {self.ch['name']}.", DIM))


# --------------------------------------------------------------------------- setup screens

def banner(client: Ollama) -> None:
    print()
    print(paint("  ⚔  DUNGEON MASTER ARTIST  ⚔", BOLD, MAGENTA) + paint(f"  v{__version__}", DIM))
    print(paint(f"  model: {client.model}, running on this computer", DIM))
    print(paint("  tip: python3 dm.py --web plays it in your browser, with pictures, scenery and dice", DIM))


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "hero"


def new_game(save_dir: Path) -> Tuple[dict, Path]:
    print(paint("\n  A new adventure.", BOLD))
    name = ask("\n  Your character's name? > ", "Wren")

    names = list(CLASSES)
    print()
    for i, cls in enumerate(names, 1):
        print(f"  {i}) {paint(cls, BOLD)}: {CLASSES[cls]['blurb']}")
    pick = ask("  Choose a class [1] > ", "1").lower()
    by_name = [n for n in names if n.lower().startswith(pick)]
    cls = (names[int(pick) - 1] if pick.isdigit() and 1 <= int(pick) <= len(names)
           else by_name[0] if by_name else names[0])

    while True:
        stats = roll_stats(cls)
        print(paint("\n  Rolling 4d6 (drop the lowest) for each stat...", DIM))
        print("  " + "   ".join(f"{s} {paint(str(stats[s]), BOLD)} ({fmt_mod(mod(stats[s]))})"
                                for s in STATS))
        if ask("  Keep these? [Y/n] > ", "y").lower().startswith("y"):
            break

    print()
    for i, (label, _) in enumerate(SETTINGS, 1):
        print(f"  {i}) {label}")
    print(f"  {len(SETTINGS) + 1}) Describe your own")
    pick = ask("  Choose a world [1] > ", "1")
    if pick.isdigit() and 1 <= int(pick) <= len(SETTINGS):
        setting = SETTINGS[int(pick) - 1][1]
    elif pick.isdigit() and int(pick) == len(SETTINGS) + 1:
        setting = ask("  Describe the world > ", SETTINGS[0][1])
    else:
        setting = pick if not pick.isdigit() else SETTINGS[0][1]

    backstory = ask("\n  Anything about your character's past? (Enter to skip) > ")
    looks = ask(f"  How does {name} look? For pictures in the browser (Enter to let the DM decide) > ")

    keys = list(LENGTHS)
    print()
    for i, key in enumerate(keys, 1):
        print(f"  {i}) {paint(LENGTHS[key]['label'], BOLD)}: {LENGTHS[key]['blurb']}")
    pick = ask("  How long a story? [1] > ", "1")
    length = keys[int(pick) - 1] if pick.isdigit() and 1 <= int(pick) <= len(keys) else DEFAULT_LENGTH
    hardcore = ask("  Hardcore? No undo, and at 0 HP you roll to survive; fail and the story ends. "
                   "[y/N] > ", "n").lower().startswith("y")

    character = make_character(name, cls, stats, backstory)
    now = datetime.now()
    game = {
        "version": 1, "created": now.isoformat(timespec="seconds"),
        "setting": setting, "character": character, "location": "",
        "quests": [], "summary": "", "history": [], "pending": [], "turn": 0,
        "length": length, "hardcore": hardcore, "looks": starting_looks(name, looks),
    }
    path = save_dir / f"{slug(name)}-{now:%Y%m%d-%H%M%S}.json"
    print(paint(f"\n  {name} the {cls} sets out. Type /help any time for commands.", DIM))
    return game, path


def choose_game(save_dir: Path, force_new: bool) -> Tuple[dict, Path]:
    while True:
        saves = sorted(save_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) \
            if save_dir.exists() else []
        if not saves or force_new:
            return new_game(save_dir)
        print(paint("\n  Saved adventures:", BOLD))
        loaded = []
        for p in saves[:9]:
            try:
                g = json.loads(p.read_text(encoding="utf-8"))
                c = g["character"]
                label = (f"{c['name']} the {c['class']}, level {c['level']}"
                         + (f", {g['location']}" if g.get("location") else ""))
                when = g.get("saved", "")[:16].replace("T", " ")
                loaded.append((g, p, label))
                print(f"  {len(loaded)}) {label}  " + paint(when, DIM))
            except (ValueError, KeyError, OSError):
                continue
        print("  n) New adventure")
        print(paint("  d and a number, like d1) delete that adventure (it goes to saves/deleted, so it "
                    "can be brought back)", DIM))
        pick = ask("  > ", "1").lower().replace(" ", "")
        if pick.isdigit() and 1 <= int(pick) <= len(loaded):
            game, path, _ = loaded[int(pick) - 1]
            game.setdefault("pending", [])
            return game, path
        if pick.startswith("d") and pick[1:].isdigit() and 1 <= int(pick[1:]) <= len(loaded):
            _, path, label = loaded[int(pick[1:]) - 1]
            if ask(f"  Delete {label}, with its save points and pictures? [y/N] ", "n").lower().startswith("y"):
                delete_adventure(path)
                print(paint(f"  Deleted. It's in {save_dir / DELETED} if you want it back.", DIM))
            continue
        return new_game(save_dir)


def main() -> None:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="A solo tabletop RPG run by a local AI model.")
    parser.add_argument("--model", default=os.environ.get("DM_MODEL", "dungeon-master"),
                        help="Ollama model to use (default: dungeon-master)")
    parser.add_argument("--host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
                        help="where Ollama is running (default: http://localhost:11434)")
    parser.add_argument("--ctx", type=int, default=8192,
                        help="context window in tokens (default 8192; try 16384 with 24 GB+ of memory)")
    parser.add_argument("--version", action="version",
                        version=f"Dungeon Master Artist {__version__}")
    parser.add_argument("--new", action="store_true", help="start a new adventure straight away")
    parser.add_argument("--saves", default=str(here / "saves"), help="folder for saved games")
    parser.add_argument("--web", action="store_true",
                        help="play in your browser, with scenery, a map and dice")
    parser.add_argument("--port", type=int, default=8766, help="port for --web (default 8766)")
    parser.add_argument("--no-browser", action="store_true",
                        help="with --web, don't open the browser automatically")
    args = parser.parse_args()

    client = Ollama(args.host, args.model, args.ctx)
    if args.web:
        import web  # the browser screen lives next to this file
        web.serve(client, Path(args.saves), args.port, not args.no_browser)
        return
    banner(client)
    try:
        models = client.list_models()
    except OllamaError as e:
        print(paint(f"\n  {e}", RED))
        sys.exit(1)
    if not client.has_model(models):
        print(paint(f"\n  Ollama doesn't have the '{args.model}' model yet.", RED))
        if args.model == "dungeon-master":
            print("  Run ./setup.sh once to build it.")
        if models:
            print("  Models you do have: " + ", ".join(models))
            print("  Use one with:  python3 dm.py --model NAME")
        sys.exit(1)

    game, path = choose_game(Path(args.saves), args.new)
    Session(game, client, path).play()


if __name__ == "__main__":
    main()
