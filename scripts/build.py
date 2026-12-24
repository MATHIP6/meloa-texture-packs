#!/usr/bin/env python3
"""Validate the texture packs and build the catalogue published by CI.

Every folder under `packs/` is one Meloa skin: the skin's own `.zip`, as its
author shares it, next to a `pack.json` for the website and an optional
`preview.png` (see the README). This script:

- `check`: validates every pack and exits non-zero if one is broken;
- `build`: validates, then writes to `--out` one `<id>.zip` per pack (what the
  player drops in their skins folder), `<id>.preview.png` (the pack's own
  `preview.png`, else the one `scripts/preview.py` rendered into `--out`), and
  `index.json`, the catalogue read by the website.

The published zip is rebuilt from the validated files rather than copied, so
it is always laid out the way the game's importer reads it and holds nothing
the checks did not look at.

Standard library only, so CI needs nothing but Python.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import stat
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PACKS_DIR = ROOT / "packs"

INDEX_SCHEMA_VERSION = 1

# The folder name becomes the published zip's name, which the game uses as the
# skin's folder in `user://skins/`: keep it short and filesystem-safe.
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")

# What a pack folder may hold besides its one zip.
SITE_FILES = {"pack.json", "preview.png"}

ALLOWED_SUFFIXES = {".png", ".wav", ".mp3", ".json", ".md", ".txt"}
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_PACK_BYTES = 25 * 1024 * 1024
MAX_ZIP_BYTES = 25 * 1024 * 1024
MAX_ENTRIES = 500
MAX_PREVIEW_BYTES = 2 * 1024 * 1024

# Junk that archivers add on their own: dropped silently instead of failing.
_JUNK_DIRS = {"__MACOSX"}
_JUNK_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}

# Mirrors `scripts/skin.gd` in the game.
TEXTURES = {
    "glow", "note_parry", "note_dodge", "click_circle", "approach_ring",
    "receptor", "cursor", "slider_ball", "hp_fill", "slider_tail",
    "reverse_arrow", "hold_head", "hold_rail", "judge_perfect", "judge_good",
    "judge_meh", "judge_miss", "lane_fill", "impact_line", "player",
}
SOUND_EVENTS = {
    "parry_perfect", "parry_good", "click_perfect", "click_good", "dodge",
    "miss", "slider_tick", "slider_break", "ignite",
}
ANIM_EVENTS = {
    "click_hit", "click_miss", "slider_hit", "slider_tick", "slider_end",
    "slider_break", "parry_hit", "dodge", "miss", "ignite",
}
STYLES = {"classic", "flat"}

# Game defaults (`skin.gd` DEFAULTS) of the colours shown as the pack's palette
# on the website when the pack does not override them.
PALETTE_DEFAULTS: dict[str, tuple[float, float, float]] = {
    "lane_0": (0.3, 1.0, 0.85),
    "lane_1": (0.72, 0.45, 1.0),
    "lane_2": (1.0, 0.78, 0.25),
    "gold": (1.06, 0.87, 0.32),
}

_HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class PackError(Exception):
    """A pack that the game would reject or misread."""


@dataclass
class Pack:
    id: str
    path: Path
    archive: Path
    skin: dict[str, Any]
    meta: dict[str, Any]
    # The skin's files, relative to its root, as the game will see them.
    files: dict[str, bytes]
    preview: Path | None
    warnings: list[str] = field(default_factory=list)


def _is_color(value: Any) -> bool:
    if isinstance(value, str):
        return bool(_HEX_COLOR.match(value))
    return (
        isinstance(value, list)
        and len(value) in (3, 4)
        and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in value)
        and all(x >= 0 for x in value)
    )


def _check_content(name: str, data: bytes) -> None:
    head = data[:12]
    suffix = PurePosixPath(name).suffix.lower()
    if suffix == ".png" and not head.startswith(_PNG_SIGNATURE):
        raise PackError(f"{name} is not a PNG file")
    if suffix == ".wav" and not (head[:4] == b"RIFF" and head[8:12] == b"WAVE"):
        raise PackError(f"{name} is not a WAV file")
    if suffix == ".mp3" and not (
        head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
    ):
        raise PackError(f"{name} is not an MP3 file")


def _parse_json(name: str, data: bytes) -> dict[str, Any]:
    try:
        # utf-8-sig: some editors on Windows prepend a BOM.
        parsed = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackError(f"{name} is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise PackError(f"{name} must contain a JSON object")
    return parsed


def _non_empty_string(data: dict[str, Any], key: str, where: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PackError(f"{where}: `{key}` must be a non-empty string")
    return value.strip()


def _referenced_images(skin: dict[str, Any]) -> list[str]:
    """Images named in skin.json; the game silently skips a missing one."""
    images: list[str] = []
    background = skin.get("background")
    if isinstance(background, dict) and background.get("image"):
        images.append(str(background["image"]))
    for entry in skin.get("foreground") or []:
        if isinstance(entry, dict) and entry.get("image"):
            images.append(str(entry["image"]))
    animations = skin.get("animations")
    if isinstance(animations, dict):
        for entry in animations.values():
            if isinstance(entry, dict) and entry.get("image"):
                images.append(str(entry["image"]))
    return images


def _is_junk(parts: tuple[str, ...]) -> bool:
    return parts[-1] in _JUNK_FILES or any(part in _JUNK_DIRS for part in parts)


def read_archive(archive: Path) -> dict[str, bytes]:
    """The skin's files from its zip, relative to the skin's root.

    Like the game, a single top-level folder wrapping everything is the skin's
    root (`My Pack/skin.json` and `skin.json` are both fine). Sizes are checked
    from the zip's headers before anything is decompressed, so a zip bomb never
    gets inflated.
    """
    if archive.stat().st_size > MAX_ZIP_BYTES:
        raise PackError(f"{archive.name} is larger than {MAX_ZIP_BYTES // 1024 // 1024} MB")
    try:
        zf = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as exc:
        raise PackError(f"{archive.name} is not a valid zip") from exc

    with zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        if len(infos) > MAX_ENTRIES:
            raise PackError(f"{archive.name} holds more than {MAX_ENTRIES} files")

        entries: list[tuple[tuple[str, ...], zipfile.ZipInfo]] = []
        for info in infos:
            name = info.filename
            if info.flag_bits & 0x1:
                raise PackError(f"{name} is encrypted")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise PackError(f"{name} is a symbolic link")
            parts = tuple(p for p in name.replace("\\", "/").split("/") if p)
            if not parts or name.startswith(("/", "\\")) or ".." in parts or ":" in name:
                raise PackError(f"{name} has an unsafe path")
            if _is_junk(parts):
                continue
            entries.append((parts, info))

        # Strip a single folder wrapping the whole skin.
        roots = {parts[0] for parts, _ in entries if len(parts) > 1}
        wrapped = len(roots) == 1 and all(len(parts) > 1 for parts, _ in entries)
        files: dict[str, bytes] = {}
        total = 0
        for parts, info in entries:
            rel = "/".join(parts[1:] if wrapped else parts)
            if any(part.startswith(".") for part in rel.split("/")):
                raise PackError(f"{rel} is a hidden file")
            if PurePosixPath(rel).suffix.lower() not in ALLOWED_SUFFIXES:
                raise PackError(
                    f"{rel}: only {', '.join(sorted(ALLOWED_SUFFIXES))} files are allowed"
                )
            if info.file_size > MAX_FILE_BYTES:
                raise PackError(f"{rel} is larger than {MAX_FILE_BYTES // 1024 // 1024} MB")
            total += info.file_size
            if total > MAX_PACK_BYTES:
                raise PackError(
                    f"the unzipped pack is larger than {MAX_PACK_BYTES // 1024 // 1024} MB"
                )
            if rel in files:
                raise PackError(f"{rel} is in the zip twice")
            data = zf.read(info)
            _check_content(rel, data)
            files[rel] = data
    return files


def load_pack(path: Path) -> Pack:
    """Read and validate one pack folder; raises `PackError` if it is broken."""
    pack_id = path.name
    if not ID_PATTERN.match(pack_id):
        raise PackError(
            "the folder name must be 2-40 characters of a-z, 0-9, `-` or `_`, "
            "starting with a letter or digit"
        )

    archives: list[Path] = []
    for entry in sorted(path.iterdir()):
        if entry.is_symlink() or not entry.is_file():
            raise PackError(f"{entry.name}: a pack folder holds only files, no links or folders")
        if entry.suffix.lower() == ".zip":
            archives.append(entry)
        elif entry.name not in SITE_FILES:
            raise PackError(
                f"{entry.name} does not belong here: put the skin's files in its zip"
            )
    if len(archives) != 1:
        raise PackError(f"the folder must hold exactly one .zip, found {len(archives)}")
    archive = archives[0]
    files = read_archive(archive)

    if "skin.json" not in files:
        raise PackError(
            f"{archive.name} has no skin.json at its root: the game ignores it"
        )
    skin = _parse_json("skin.json", files["skin.json"])
    _non_empty_string(skin, "name", "skin.json")
    _non_empty_string(skin, "author", "skin.json")

    meta_path = path / "pack.json"
    if not meta_path.is_file():
        raise PackError("pack.json is missing")
    meta = _parse_json("pack.json", meta_path.read_bytes())
    _non_empty_string(meta, "description", "pack.json")
    _non_empty_string(meta, "version", "pack.json")
    for key in ("name", "author"):  # optional overrides of skin.json's
        if key in meta:
            _non_empty_string(meta, key, "pack.json")
    tags = meta.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        raise PackError("pack.json: `tags` must be a list of strings")

    preview = path / "preview.png"
    if preview.is_file():
        if preview.stat().st_size > MAX_PREVIEW_BYTES:
            raise PackError(f"preview.png is larger than {MAX_PREVIEW_BYTES // 1024 // 1024} MB")
        _check_content("preview.png", preview.read_bytes())

    pack = Pack(
        id=pack_id,
        path=path,
        archive=archive,
        skin=skin,
        meta=meta,
        files=files,
        preview=preview if preview.is_file() else None,
    )

    style = skin.get("style", "classic")
    if style not in STYLES:
        pack.warnings.append(
            f"style {style!r} is not one of {sorted(STYLES)}: the game uses `classic`"
        )

    colors = skin.get("colors", {})
    if not isinstance(colors, dict):
        raise PackError("skin.json: `colors` must be an object")
    for key, value in colors.items():
        if not _is_color(value):
            raise PackError(
                f"skin.json: colour `{key}` must be \"#rrggbb\", \"#rrggbbaa\", "
                "[r, g, b] or [r, g, b, a]"
            )

    for image in _referenced_images(skin):
        if image not in files:
            pack.warnings.append(f"skin.json names {image}, which is not in the pack")

    return pack


def load_packs(packs_dir: Path = PACKS_DIR) -> tuple[list[Pack], list[str]]:
    """Every pack, plus one error message per broken pack."""
    packs: list[Pack] = []
    errors: list[str] = []
    if not packs_dir.is_dir():
        return packs, errors
    for path in sorted(packs_dir.iterdir()):
        if path.name.startswith("."):
            continue
        if not path.is_dir():
            errors.append(f"packs/{path.name}: each pack goes in its own folder")
            continue
        try:
            packs.append(load_pack(path))
        except PackError as exc:
            errors.append(f"packs/{path.name}: {exc}")
    return packs, errors


def _to_hex(value: Any, fallback: tuple[float, float, float]) -> str:
    """Display colour: HDR channels above 1 glow in the game, clipped here."""
    if isinstance(value, str) and _HEX_COLOR.match(value):
        return value[:7].lower()
    rgb = value[:3] if _is_color(value) and not isinstance(value, str) else fallback
    return "#" + "".join(f"{round(min(max(float(c), 0.0), 1.0) * 255):02x}" for c in rgb)


def _summary(pack: Pack) -> dict[str, Any]:
    shipped = pack.files
    colors = pack.skin.get("colors") or {}
    animations = pack.skin.get("animations") or {}
    anim_events = {
        key
        for key, entry in animations.items()
        if key in ANIM_EVENTS and isinstance(entry, dict) and entry.get("image") in shipped
    } | {ev for ev in ANIM_EVENTS if f"anim_{ev}.png" in shipped}
    sounds = {
        ev
        for ev in SOUND_EVENTS
        for sub in ("sfx/", "")
        for ext in (".wav", ".mp3")
        if f"{sub}{ev}{ext}" in shipped
    }
    return {
        "style": pack.skin.get("style") if pack.skin.get("style") in STYLES else "classic",
        "palette": [
            _to_hex(colors.get(key), default) for key, default in PALETTE_DEFAULTS.items()
        ],
        "colors": len(colors),
        "textures": sum(1 for t in TEXTURES if f"{t}.png" in shipped),
        "sounds": len(sounds),
        "animations": len(anim_events),
        "background": isinstance(pack.skin.get("background"), dict)
        and pack.skin["background"].get("image") in shipped,
    }


def pack_zip(pack: Pack) -> bytes:
    """Deterministic zip, files at its root: what the game's importer expects.

    `skin.json` goes first so the game never mistakes a sub-folder for the
    archive's root (it looks at the first entry), and fixed timestamps keep the
    checksum stable when nothing changed.
    """
    buffer = io.BytesIO()
    order = sorted(pack.files, key=lambda rel: (rel != "skin.json", rel))
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for rel in order:
            info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, pack.files[rel])
    return buffer.getvalue()


def _last_change(path: Path) -> str | None:
    """ISO date of the last commit touching the pack (None outside git)."""
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cI", "--", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return out or None


def build(packs: list[Pack], out: Path, base_url: str) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    base_url = base_url.rstrip("/")
    entries = []
    for pack in packs:
        data = pack_zip(pack)
        (out / f"{pack.id}.zip").write_bytes(data)
        # A hand-made preview.png wins; otherwise `scripts/preview.py` may have
        # rendered one into `out` beforehand.
        preview = out / f"{pack.id}.preview.png"
        if pack.preview:
            preview.write_bytes(pack.preview.read_bytes())
        preview_url = f"{base_url}/{preview.name}" if preview.is_file() else None
        entries.append(
            {
                "id": pack.id,
                # pack.json may give a cleaner name than the one shown in game.
                "name": (pack.meta.get("name") or pack.skin["name"]).strip(),
                # pack.json may credit the real author when skin.json does not.
                "author": (pack.meta.get("author") or pack.skin["author"]).strip(),
                "description": pack.meta["description"].strip(),
                "version": pack.meta["version"].strip(),
                "tags": [t.strip() for t in pack.meta.get("tags", [])],
                "updatedAt": _last_change(pack.path),
                "downloadUrl": f"{base_url}/{pack.id}.zip",
                "previewUrl": preview_url,
                "sizeBytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                **_summary(pack),
            }
        )
    index = {
        "schemaVersion": INDEX_SCHEMA_VERSION,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "packs": entries,
    }
    (out / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n")
    return index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="validate every pack")
    build_cmd = sub.add_parser("build", help="validate, then build the catalogue")
    build_cmd.add_argument("--out", type=Path, default=ROOT / "dist")
    build_cmd.add_argument(
        "--base-url",
        required=True,
        help="URL the files of --out are served from (the release's download URL)",
    )
    args = parser.parse_args(argv)

    packs, errors = load_packs()
    for pack in packs:
        for warning in pack.warnings:
            print(f"warning: packs/{pack.id}: {warning}")
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1

    if args.command == "build":
        index = build(packs, args.out, args.base_url)
        print(f"Built {len(index['packs'])} pack(s) into {args.out}")
    else:
        print(f"{len(packs)} pack(s) OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
