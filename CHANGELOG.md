# Changelog

Every version of Dungeon Master Artist, newest first. (Version 1.0.0 was called Illustrated Dungeon Master.)

This game started from Local Dungeon Master 1.7.0 (5 December 2026) and has its own version numbers from 1.0.0. Local Dungeon Master's own history is in its folder and on GitHub (sgluke365-cloud/Dungeon-Master-AI).

Versions are MAJOR.MINOR.PATCH. PATCH is for bug fixes and small tweaks. MINOR adds features, and your saves keep working. MAJOR means something works differently (such as the save format, or how you start the game), and the notes say what to do.

To see which version you have, run `python3 dm.py --version`.

## [1.1.0] - 2026-12-06

### Added
- Delete an adventure: click **Delete** under it on the title screen and confirm. Its save, save points and pictures go together. They move to `saves/deleted/`, and the message that follows has an **Undo** button to bring it straight back.
- **Remove for good** under the list empties `saves/deleted/` to free the space (it asks first).
- Save points can be deleted from the title screen too (the × next to each one), not only from the Save menu in the game.
- In Terminal, the list of saved adventures takes `d` and a number (like `d2`) to delete one.

## [1.0.2] - 2026-12-05

### Fixed
- A place the DM described with a LOOK tag, like "Village Square", could be taken for a person and get a portrait, so a stranger turned up in scenes. Places are now recognised by their name and description. Adventures from 1.0.0 and 1.0.1 are put right when they open, and the place gets a proper picture of its own.

### Changed
- Pictures come sooner when someone new appears. Their portrait starts the moment the DM describes them, while it is still writing, instead of when the scene is asked for. Your hero's portrait starts as soon as you begin a new tale, if you wrote how they look. (Measured on the Mac with 1.0.0: about 5 seconds for a scene with people already drawn, about 12.6 seconds for the first scene of a story.)

## [1.0.1] - 2026-12-05

### Changed
- New name: **Dungeon Master Artist** (it was Illustrated Dungeon Master), to match its GitHub repository, sgluke365-cloud/Dungeon-Master-Artist.
- Double-click **Play Dungeon Master Artist** to play (it was Play Illustrated Dungeon Master). Your saves, pictures and Cloudflare setup are unchanged.
- On your Mac the game is now in `AI PROJECTS/Dungeon Master Artist` (`game/` and `releases/`).
- Release zips are now `dungeon-master-artist-vX.Y.Z.zip`.
- The port setting for the launcher is now `DM_ARTIST_PORT` (still 8766).

## [1.0.0] - 2026-12-05

The first version: Local Dungeon Master 1.7.0 with a picture of every moment.

### Added
- A picture of each moment of the story, drawn online by FLUX.2 [klein] 4B on Cloudflare Workers AI (free tier, about 100 pictures a day). Drawing starts while the DM is still writing, and the picture fades in over the scene. "Painting the scene…" shows until it arrives.
- People and places keep their looks: the DM describes each one once (`[LOOK ...]`), each gets a reference picture drawn once (a portrait, or an establishing shot of a place), and every scene is drawn from up to four of them. A changed look (`[LOOK Name: now ...]`) is redrawn from the old picture, so the face stays the same.
- The DM says what each picture shows (`[SHOT wide|medium|close: ...]`). If it forgets, the picture shows the start of its reply.
- Characters who speak but were never described get a rough look from their voice ("old woman") until the DM describes them.
- The Pictures menu: pictures on or off, the adventure's style (painted storybook, dark oil painting, ink and watercolour, anime, cinematic film still), Draw this picture again, See all the pictures, and the look book with everyone's reference pictures. It shows how many pictures were drawn today and how many free ones are left.
- A picture viewer: click the picture to see it large and page through the adventure's pictures with ← and →.
- On the new-character screen: Looks (how your hero looks, optional) and Picture style.
- The title screen shows each adventure's latest picture.
- Pictures are saved with the adventure (`saves/pictures/<adventure>/`), so they come back after Continue, Undo and save points.
- `Set up Cloudflare` (double-click): saves your Cloudflare Account ID and API token on this Mac only (`~/.config/story-pictures`, readable only by you), checks them with a test picture, and can draw a three-picture demo.
- `storypictures.py`: the picture drawer, standard library only, with `setup`, `test`, `demo`, `status` and `forget` commands.
- Tests with a fake Ollama and a fake Cloudflare (`python3 -m unittest discover -s tests`), and a browser check (`tests/browser_check.py`).

### Changed (from Local Dungeon Master 1.7.0)
- Its own name, launcher (`Play Illustrated Dungeon Master`), version numbers and release zips (`illustrated-dungeon-master-vX.Y.Z.zip`).
- It runs at http://127.0.0.1:8766, so Local Dungeon Master (8765) can run at the same time.
- The launcher offers once to connect the pictures, and shares Local Dungeon Master's voice models if they're next door instead of downloading them again.
- Saves from Local Dungeon Master open here (copy them into `saves`). The first turn asks the DM to describe your hero and the place.
