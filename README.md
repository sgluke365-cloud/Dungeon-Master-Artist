# Dungeon Master Artist

A solo tabletop RPG run by an AI Dungeon Master on your own Mac, with **a picture of every moment**, drawn while the DM narrates. The people and places you meet look the same in every picture.

The story is told by a model on your Mac (Ollama), as in Local Dungeon Master. Only the pictures are made online, by Cloudflare's free tier (about 100 pictures a day at no cost). Without them the game still plays, with its silhouette scenes.

On your Mac it lives in `AI PROJECTS/Dungeon Master Artist`: the game in `game/` (play from here; your saves and pictures stay in it) and every version's zip in `releases/`.

This is a separate game from **Local Dungeon Master**, with its own versions (it started at 1.0.0 from Local Dungeon Master 1.7.0). The two can be installed and run side by side: this one uses http://127.0.0.1:8766, the other 8765.

You can play it two ways:

- **In your browser** (`python3 dm.py --web`): the pictures, a map of your journey, a d20 you can watch roll, and your character card.
- **In Terminal** (`python3 dm.py`), as pure text (no pictures).

## Setup (once)

1. Install Ollama from https://ollama.com/download (or `brew install ollama`) and open it.
2. In Terminal, from this folder:
   ```bash
   chmod +x setup.sh
   ./setup.sh
   ```
   This checks how much memory your Mac has, downloads a suitable model (about 3 to 18 GB), and builds the `dungeon-master` model.
3. For the pictures: make a free Cloudflare account and double-click **Set up Cloudflare** (see [Pictures](#pictures) below). You can skip this and add it later.
4. Play: double-click **Play Dungeon Master Artist** in this folder. It opens the game in your browser.

   Or from Terminal:
   ```bash
   python3 dm.py --web     # in your browser
   python3 dm.py           # in Terminal
   ```

## Double-click to play

**Play Dungeon Master Artist** (`Play Dungeon Master Artist.command`) does everything for you. It starts Ollama if it isn't running, builds the AI model the first time (it asks first, because that's a big download), offers once to connect the pictures to Cloudflare, and opens the game in your browser. A small Terminal window opens alongside to show what's happening. Leave it open while you play.

To stop, click **Quit** in the game. Closing the Terminal window also stops it, and the game saves after every turn either way.

**The first time only**, macOS blocks it because it came from a download. Click **Done**, then open **System Settings → Privacy & Security**, scroll down to Security, click **Open Anyway** next to "Play Dungeon Master Artist" (and the same for "Set up Cloudflare"), and enter your login password. After that it opens with a double-click.

For a shortcut, hold **Option+Command** and drag the file to your Desktop. That makes an alias you can double-click from there.

Needs Python 3.9+ (already on your Mac if you have the Xcode Command Line Tools). No `pip install` needed.

## Playing in the browser

Double-click **Play Dungeon Master Artist**, or run `python3 dm.py --web`. Either starts a small server and opens http://127.0.0.1:8766 in your browser. Only your Mac can open it. Leave the Terminal window open while you play. To stop, click **Quit**, or press **Ctrl+C** in Terminal.

- Type what your character does and press **Enter**.
- When the DM calls for a roll, a **Roll the dice** bar appears. Press **Enter** or click it.
- **Undo** takes back your last turn. **Retry** has the DM rewrite its last reply, with the same dice.
- **Save** makes a save point you can come back to (see below).
- **Leave** saves and goes back to the title screen, where you can start a new tale or continue an old one.

### How a story ends

When you create a character, choose how long the tale is:

- **Short story**: one evening, about 30 turns.
- **Campaign**: several evenings, about 100 turns.
- **Endless**: no set ending, as long as you like (how every story worked before 1.7.0).

The DM paces the story in three acts and a finale, and **The tale** in the sidebar shows where you are. The first quest is the **main quest**, marked ★ in your journal. Finish it near the end and the story comes to its ending; finish it early and a bigger threat turns up behind it.

The DM's last reply is the final scene and a short epilogue. Then the ending screen shows how it went (**Victory**, **Defeat** or **A bittersweet ending**) with your final numbers. From there you can **keep playing** (the story carries on with no set length), **go back to a save point**, or start a **new adventure**. If the DM runs long, the game makes sure the story ends by about one and a half times its length.

Want it to end sooner? Click **Bring the story to its end** under The tale, and the DM heads for the finale over the next few turns. This is also how you finish an endless story, or one from an older version.

**Hardcore** (a box when you create a character): there's no Undo, and when your health hits 0 you roll a death saving throw. Roll 10 or more on a d20 and you cling to life with 1 HP; roll less and your character dies and the story ends. Retry is off while your life is on the line. Save points still work, if you made one.

### Saving

The game saves itself after every turn, so **Continue a tale** on the title screen always picks up where you stopped.

**Save points** let you go back to an earlier moment, such as just before a risky fight:

- Click **Save** under the text box, give the save point a name (or keep the suggested one, like "Mill Gate, turn 12") and press **Enter**.
- To go back, click **Save** and choose **Go back** next to a save point. On the title screen, click **N save points** under an adventure to see its save points.
- Going back never loses anything: where you were becomes a save point too, marked *automatic*, so you can return to it.
- Click **×** next to a save point to delete it, in the game or on the title screen. It asks first.

Save points are kept in `saves/points/`, one folder per adventure.

### Deleting an adventure

On the title screen, click **Delete** under an adventure and confirm. Its save, save points and pictures all go together.

- A deleted adventure isn't gone yet: it's moved to `saves/deleted/`. Click **Undo** in the message that appears to bring it straight back. Later, move its folder from `saves/deleted/` back by hand if you need it.
- To free the space for good, click **Remove for good** under the list ("N deleted adventures kept in saves/deleted"). That can't be undone.
- In Terminal, type `d` and the adventure's number in the list (like `d2`) when the game starts.

## Pictures

Each time the DM replies, a picture of that moment is drawn online by **FLUX.2 [klein] 4B on Cloudflare Workers AI**. It starts while the DM is still writing, so it's usually there a few seconds into the narration. A small "Painting the scene…" sign shows at the top right of the scene until it arrives.

### Connecting Cloudflare (once, about 5 minutes)

1. Make a free account at https://dash.cloudflare.com/sign-up. The free plan is all you need.
2. Open the Workers AI page, https://dash.cloudflare.com/?to=/:account/ai/workers-ai, and click **Use REST API**.
3. Click **Create a Workers AI API Token**, check it, click **Create API Token**, then **Copy API Token**.
4. On the same page, copy your **Account ID**.
5. Double-click **Set up Cloudflare** in this folder and paste the two when it asks (the token stays hidden as you paste). It draws a small test picture to check they work, and can draw a three-picture demo story.

The token is saved only on this Mac, in `~/.config/story-pictures/settings.json`, which only your account can read. It is never put in the game folder, its zips or GitHub. To remove it, run `python3 storypictures.py forget`.

**What it costs:** nothing on the free tier. Cloudflare gives 10,000 "neurons" a day; a scene with its reference pictures uses about 75, so roughly 100 to 130 pictures a day. The Pictures menu shows today's count. If you run out, the game says so and goes on with silhouettes until the allowance comes back (midnight UTC, 8:00 in Singapore). Nothing is charged unless you move to a paid plan yourself.

### Keeping people and places the same

- **The look book.** The first time someone appears, the DM writes how they look in a hidden tag, like `[LOOK Hobb: stout old man, bald, bushy grey beard, stained leather apron]`, and the same for each new place. That description is kept for the whole adventure. When someone's look really changes (new clothes, a scar), the DM writes `[LOOK Hobb: now ...]`.
- **Reference pictures.** Each person gets a portrait and each place an establishing shot, drawn once, the first time they're in a picture.
- **Every scene is drawn from them.** The DM starts each reply with `[SHOT close: Hobb leans across the bar toward Wren]`. The scene is drawn from up to four reference pictures (the place and three people), so faces and clothes carry over. Anyone else in it is drawn from their description.
- When a look changes, the new reference is drawn from the old one, so the face stays the same.

Your own hero's look can be written on the new-character screen (**Looks**). Leave it empty and the DM describes them in the opening.

### The Pictures menu

Click **Pictures** under the text box to:

- turn pictures on or off (off saves your daily allowance; the silhouette scenes come back),
- change the adventure's **style**: painted storybook, dark oil painting, ink and watercolour, anime, or cinematic film still (portraits are redrawn in the new style as people come up),
- **Draw this picture again** if one came out wrong,
- **See all the pictures** of the adventure (also: click the picture), with ← and → to page through,
- see the **look book**: everyone and everywhere so far, with their reference pictures.

Pictures are saved with the adventure, in `saves/pictures/<adventure>/`, so they come back when you continue, go back to a save point or undo. `drawn.jsonl` in that folder lists how each one was drawn (its prompt and time).

### Adventures from Local Dungeon Master

Saves from Local Dungeon Master open here too: copy the `.json` files from its `saves` folder into this game's `saves` folder. On the first turn the DM is asked to describe your hero and where you are; until then your hero is drawn from their class.

### The silhouette scenes

When pictures are off or not set up, the scene is drawn the way Local Dungeon Master draws it. As it narrates, the local model also writes a few hidden words like `[SCENE forest night rain]`. The page turns those into a picture straight away, with no image model and no waiting. There are 17 kinds of place:

tavern · room · cave · dungeon · temple · castle · ruins · town · city · ship · sea · lake · swamp · desert · mountains · forest · plains

Each can be at dawn, day, dusk or night, in clear weather, rain, snow, fog or storm. The mood (calm, tense, danger, mystery or wonder) tints the picture. If the model forgets the scene words, the engine guesses them from the place name and the story text. "Thornwood" becomes a forest and "Ravenhold" a castle.

The pictures are deliberately simple silhouettes, so most of the detail is still yours to imagine. Each place is drawn from its name, so it looks the same every time you come back.

Opening `ui.html` directly (double-click it) shows a **preview** with sample scenes, so you can see the look without the game running.

## Voice: narration and listening

The Dungeon Master can read the story aloud, and listen when you say what you do. Both run on your Mac: nothing you say leaves it.

### Narration

The Dungeon Master can read the story aloud using [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M), a natural-sounding voice model that runs on your Mac. Each character who speaks gets their own voice, and keeps it for the whole story.

**Setting it up (once):** if Local Dungeon Master is in `AI PROJECTS/local-dm` or `AI PROJECTS/Dungeon Master AI/game` with its voice set up, **Play Dungeon Master Artist** shares that voice (a link called `voice`), so nothing is downloaded twice. Otherwise the first time you double-click it, it asks whether to set up the voice. Or run this from the game folder:
```bash
./setup-voice.sh              # narration and listening
./setup-voice.sh narration    # only narration
./setup-voice.sh listening    # only listening
```
It makes a private Python just for the voice (in `voice/`, using `uv`) and downloads the models: about 1 GB for both (narration about 500 MB, listening about 500 MB). No admin password is needed. Running it again skips what's already there. To remove it all, delete the `voice` folder.

**In the game:** click **Voice** under the text box to turn narration on or off, pick the narrator's voice, change the speed, or see which voice each character has. Hover over any DM message and click the speaker icon to hear it again. Press **Escape** to stop reading.

**The text follows the voice.** With narration on, each sentence appears when the voice reaches it, and the sentence being read is highlighted. News from the reply (damage, a new quest, a roll to make) shows up once the voice has read that far. Press **Escape** to show the rest at once, or turn narration off to see each reply straight away.

Narration works in the browser version only.

Kokoro has 28 English voices. It can't copy a particular person's voice. When a story has more characters than voices, it blends two voices into a new one.

### Listening

Click the **microphone** next to the text box and say what you do, like "I ask Hobb about the old mill". It stops listening when you pause, writes down what you said and sends it. Click the microphone again to stop early.

- **Rolling:** when a roll is waiting, just say "roll" or "roll the dice".
- **Hands-free:** in the **Voice** menu, turn on *Hands-free*. Once the DM has finished (and finished reading aloud), it starts listening by itself, so you can play without touching the keyboard.
- **Check before sending:** turn off *Send what I say right away* in the Voice menu, and what you said goes into the text box for you to fix first.
- Press **Escape**, or start typing, to stop listening.

Speech recognition is [Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) (English), run by sherpa-onnx. It can mishear made-up names, so the game puts the story's own names back ("Cobb" becomes "Hobb").

**The first time**, the browser asks to use the microphone: click **Allow**. macOS may also ask whether your browser can use the microphone. If the mic says it isn't allowed, open **System Settings → Privacy & Security → Microphone** and switch your browser on, then reload the game.

Listening works in the browser version only. Use a headset if the DM's narration is loud, or turn on Hands-free, which only listens once the reading has stopped.

## Playing in Terminal

Type what your character does or says: `I search the altar` or `"Who sent you?"`. When the DM asks for a roll, press **Enter** and real dice are rolled.

| Command | What it does |
|---|---|
| `/sheet` | character sheet |
| `/inv` | inventory and gold |
| `/quests` | quest journal |
| `/recap` | the story so far |
| `/attack goblin` | attack straight away |
| `/roll 2d6+1` | roll any dice |
| `/undo` | take back your last turn |
| `/retry` | have the DM rewrite its last reply (same dice) |
| `/save` | make a save point; `/save Before the ogre` names it (the game also saves after every turn) |
| `/points` | list save points and go back to one |
| `/end` | have the DM bring the story to its ending soon |
| `/quit` | save and exit (Ctrl+D works too) |

Press **Ctrl+C** while the DM is talking to stop that reply.

Saved games and save points live in `saves/` and work in both versions. When the game starts, the list of saved adventures also takes `d` and a number (like `d2`) to delete one; it goes to `saves/deleted/`.

## Choosing a model

`setup.sh` picks one for you:

| Your Mac's memory | Model | Download |
|---|---|---|
| 8 GB | `qwen3.5:4b` | ~3.4 GB |
| 16 to 24 GB | `gemma4:12b` | ~8 GB |
| 32 GB+ | `gemma4:26b` | ~16 to 19 GB |

To try another, rebuild with it (`./setup.sh gemma4:31b`), or skip the custom model with `python3 dm.py --web --model llama3.1:8b`. Bigger models tell better stories and follow the rules more reliably. Smaller ones reply faster.

With 24 GB+ of memory, give the DM a longer memory: `--ctx 16384`.

## How it works

- `Modelfile` builds your `dungeon-master` model: an open model with a DM personality.
- `dm.py` is the game engine. It does the things models are bad at: real dice, the character sheet, HP, XP and level-ups, inventory, quests, saving, and summarising the story once it outgrows the model's memory.
- `web.py` serves the browser screen and streams the DM's words to it as they're written.
- `ui.html` is the browser screen: the pictures, the silhouette scene painter, map, dice, character card and narration player.
- `storypictures.py` draws the pictures with Cloudflare: the look book, reference pictures and scenes. Standard library only. `python3 storypictures.py setup | test | demo | status | forget`.
- `tests/` checks the game with a fake Ollama and a fake Cloudflare (no model, account or internet needed): `python3 -m unittest discover -s tests`. `tests/browser_check.py` plays it in Chrome (needs Playwright).
- `voice.py` turns text into speech with Kokoro, and `listen.py` turns your speech into text with Parakeet. Both run in their own Python (`voice/env`), made by `setup-voice.sh`.

The DM controls the game with hidden tags: `[HP -5]`, `[ITEM + Silver dagger]`, `[CHECK DEX DC12 sneak past the guard]`, `[ATTACK AC13 goblin]`, `[SCENE cave]`, and for pictures `[LOOK ...]` and `[SHOT ...]`. The engine strips them out, applies them, and shows you the result. Your rolls happen in the engine, so the dice can't fudge. Monster rolls come from a "dice tray" of real random numbers the engine hands the DM every turn.

## Versions

Run `python3 dm.py --version` to see which version you have. It also shows when the game starts, and under the title in the browser. `CHANGELOG.md` lists what changed in each version.

Each release comes as `dungeon-master-artist-vX.Y.Z.zip`. Keep the old zips if you might want to go back. The folder also has a git history with a tag per version:

```bash
git tag                 # list the versions
git checkout v1.1.0     # switch to an older version (your saves are left alone)
git checkout main       # back to the latest
```

To make a release yourself: raise `__version__` in `dm.py`, add an entry to `CHANGELOG.md`, then run `./release.sh`.

## Quick mode

To just chat with the DM, without the engine:
```bash
ollama run dungeon-master
```

## Troubleshooting

- **"Can't reach Ollama"**: open the Ollama app, or run `ollama serve` in another Terminal tab.
- **"doesn't have the 'dungeon-master' model"**: run `./setup.sh`.
- **The DM forgets to ask for rolls, or the picture doesn't match**: try Retry, or use a bigger model.
- **Slow replies**: the first reply loads the model (10 to 30 s). After that it should be quick.
- **No pictures**: open **Pictures** under the text box. It says what's wrong: not connected yet (double-click **Set up Cloudflare**), today's free pictures used up, or no internet. **Check again** after fixing it.
- **A picture doesn't match**: **Draw this picture again** in the Pictures menu, or Retry the reply. A bigger local model writes better picture tags.
- **The microphone doesn't work**: allow it for the page in the browser (the icon by the address bar), and for your browser in System Settings → Privacy & Security → Microphone. Then reload the game.
- **The browser didn't open**: go to http://127.0.0.1:8766 yourself. If that port is busy, the Terminal window shows the address it used instead.
