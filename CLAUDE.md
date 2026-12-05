# Notes for Claude

Dungeon Master Artist (called Illustrated Dungeon Master in 1.0.0): a solo tabletop RPG run by a local Ollama model, with a picture of every moment drawn online by Cloudflare. A separate game from Local Dungeon Master (sgluke365-cloud/Dungeon-Master-AI), copied from its 1.7.0 and versioned on its own from 1.0.0. Don't change Local Dungeon Master from here.

- `dm.py`: engine and terminal game. Picture tags `[LOOK Name: ...]` and `[SHOT wide|medium|close: ...]`; the look book is `g["looks"]`; `Session.request_picture()` asks for a picture as soon as the SHOT streams in; `merge_pictures()` keeps finished ones (log entry `pic`, reference fields in the look book).
- `web.py`: the local server for `--web` (port 8766). `PictureDesk` draws one picture at a time in a background thread (a newer request replaces a waiting one); the page long-polls `/api/pictures`. Pictures are served from `saves/pictures/<adventure>/`.
- `ui.html`: the browser screen. `Pics` (picture layer, badge, Pictures menu, look book) and `Viewer`.
- `storypictures.py`: draws with FLUX.2 [klein] 4B on Cloudflare Workers AI (multipart REST, up to 4 reference images, each under 512x512). Look book, reference pictures, scene prompts, usage count. Credentials live in `~/.config/story-pictures/settings.json` (0600), never in the folder.
- `Play Dungeon Master Artist.command` (launcher) and `Set up Cloudflare.command`: keep them compatible with macOS's bash 3.2.
- `voice.py` / `listen.py`: narration (Kokoro) and listening (Parakeet), run in `voice/env` (Python 3.12, `setup-voice.sh`). `voice` may be a link to Local Dungeon Master's voice folder. Never committed or zipped.
- Standard library only, Python 3.9+. Tests: `python3 -m unittest discover -s tests` (fake Ollama and fake Cloudflare); `tests/browser_check.py` with Playwright. Run them on Python 3.9 too.

## Every update gets a new version

The owner wants every update versioned. Before handing over any change:

1. Raise `__version__` in `dm.py`. Use PATCH for fixes, MINOR for new features that keep old saves working, MAJOR for anything that breaks saves or changes how the game starts.
2. Add an entry at the top of `CHANGELOG.md`: `## [X.Y.Z] - YYYY-MM-DD`, then what changed in plain words.
3. Run `./release.sh`. It checks both, commits, tags `vX.Y.Z` and writes `dungeon-master-artist-vX.Y.Z.zip` into `../releases/` (on the Mac: `~/AI PROJECTS/Dungeon Master Artist/releases/`; the game itself is in `.../game/`).
4. Add the release at the top of this game's version list doc (linked in `claude/versioning.md` in the Local AI project).
5. Push `main` to GitHub (https://github.com/sgluke365-cloud/Dungeon-Master-Artist). Tags are pushed from the Mac (`git push origin --tags`).

`storypictures.py` has its own `__version__` and `API_VERSION`; raise `API_VERSION` only when `draw()` or the look book change in a way the game must know about.

Old saves must keep loading in every release except a major one. Saved games live in `saves/` (save points in `saves/points/<adventure>/`, pictures in `saves/pictures/<adventure>/`), which git ignores.
