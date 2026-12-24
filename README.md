# Meloa skins

The community catalogue of [Meloa](https://bensown.itch.io/meloa) skins listed on
the Meloa fan site. Each folder in `packs/` is one skin. When a change is merged
into `main`, CI rebuilds the skins and publishes them to the
[`catalog` release](../../releases/tag/catalog). The website reads that release.

## Install a skin in the game

1. Download the skin's `.zip` from the website.
2. In Meloa, open **Settings › Visual › Skin** and click **Open skins folder**.
3. Drop the `.zip` in that folder (no need to unzip it) and click **Reload**.
4. Pick the skin in the list.

To update a skin, delete its old folder from the skins folder first: the game
does not unzip a skin again over an existing folder.

## Add a skin

Open a pull request that adds one folder to `packs/`:

```
packs/
  my-skin/            # the skin's id: 2-40 characters of a-z, 0-9, - or _
    My Skin.zip       # the skin's zip, exactly as you would share it
    pack.json         # required, read by the website
    preview.png       # optional, the thumbnail shown on the website
```

The zip holds the skin as the game reads it: `skin.json`, textures and
animations (`.png`), hitsounds (`sfx/*.wav` or `.mp3`). It can have its files at
the root or inside one folder (`My Skin/skin.json`). The game's example skin,
NEON SUNSET, comes with a README that documents every key of `skin.json` and
every texture and sound.

CI does not publish your zip as it is. It rebuilds it from the files it checked,
names it `<id>.zip` (the game uses that name for the skin's folder), and drops
archiver junk such as `__MACOSX/` and `.DS_Store`.

`skin.json` must have a `name` and an `author`. `pack.json` adds what the
website shows:

```json
{
  "description": "One or two sentences about the skin.",
  "version": "1.0",
  "tags": ["hd", "flat"],
  "name": "Optional: the name shown on the website, if not the one in skin.json",
  "author": "Optional: the credited author, if not the one in skin.json"
}
```

`pack.json` and `preview.png` are only for the website.

### Preview

Without a `preview.png`, CI renders a gameplay preview of the skin
(`scripts/preview.py`): one frame of a run on the game's 1280×720 field, with
lane notes, a held note, click circles, a slider followed by the cursor, a
PERFECT hit and the HUD. It uses the skin's colours and textures wherever the
game would use them: animations, background and scene images included.

It is a faithful reconstruction, not a capture of the game. The map's own
background and lane effects are not there, and the glow is an approximation.
For an exact picture, add a 16:9 in-game screenshot (960×540 is plenty, 2 MB at
most) as `preview.png`.

### Rules checked by CI

- One `.zip` per skin folder, next to `pack.json` and an optional `preview.png`.
- In the zip, only `.png`, `.wav`, `.mp3`, `.json`, `.md` and `.txt` files, and
  `skin.json` at the skin's root. No hidden files, links, encrypted entries or
  paths that leave the skin's folder.
- Each file really is what its extension says. For example, an Ogg file renamed
  `.wav` is rejected, because the game cannot play it.
- At most 8 MB per file and 25 MB per skin, zipped or unzipped.
- Colours use a format the game reads: `"#rrggbb"`, `"#rrggbbaa"`, `[r, g, b]`
  or `[r, g, b, a]`.
- An image named in `skin.json` but missing from the skin is only a warning,
  because the game just skips it.

Check a skin locally before opening the pull request:

```bash
python scripts/build.py check
python -m unittest
```

To see the gameplay previews (needs `pip install -r requirements.txt`):

```bash
python scripts/preview.py --out dist           # skins without a preview.png
python scripts/preview.py --out dist --force   # every skin, to compare
```

Only submit skins you made, or that you have the author's permission to share.

The font used in the previews, [Fredoka](https://github.com/hafontia/Fredoka-One),
is under the SIL Open Font License (`assets/fonts/OFL.txt`).
