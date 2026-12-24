"""Tests for scripts/build.py. Run with `python -m unittest`."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import build  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
WAV = b"RIFF\0\0\0\0WAVEfmt " + b"\0" * 16
OGG = b"OggS" + b"\0" * 16


class PackTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.packs = Path(self._tmp.name) / "packs"
        self.packs.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_pack(
        self,
        pack_id: str = "neon",
        skin=None,
        meta=None,
        files=None,
        root: str = "",
        extra=None,
    ) -> Path:
        """A pack folder: its zip (entries under `root`), pack.json and `extra` files."""
        path = self.packs / pack_id
        path.mkdir()
        skin = {"name": "Neon", "author": "someone"} if skin is None else skin
        meta = {"description": "A pack.", "version": "1.0"} if meta is None else meta
        entries = {"skin.json": json.dumps(skin).encode(), **(files or {})}
        with zipfile.ZipFile(path / "Neon Pack.zip", "w") as archive:
            for name, data in entries.items():
                archive.writestr(root + name, data)
        (path / "pack.json").write_text(json.dumps(meta))
        for name, data in (extra or {}).items():
            (path / name).write_bytes(data)
        return path

    def assert_rejected(self, path: Path, message: str) -> None:
        with self.assertRaises(build.PackError) as ctx:
            build.load_pack(path)
        self.assertIn(message, str(ctx.exception))


class LoadPackTests(PackTestCase):
    def test_a_valid_pack_loads(self) -> None:
        pack = build.load_pack(
            self.make_pack(
                files={"cursor.png": PNG, "sfx/miss.wav": WAV}, extra={"preview.png": PNG}
            )
        )
        self.assertEqual(sorted(pack.files), ["cursor.png", "sfx/miss.wav", "skin.json"])
        self.assertIsNotNone(pack.preview)
        self.assertEqual(pack.warnings, [])

    def test_a_folder_wrapping_the_skin_in_the_zip_is_its_root(self) -> None:
        pack = build.load_pack(self.make_pack(files={"cursor.png": PNG}, root="Neon Pack/"))
        self.assertEqual(sorted(pack.files), ["cursor.png", "skin.json"])

    def test_archiver_junk_is_dropped(self) -> None:
        pack = build.load_pack(
            self.make_pack(files={"__MACOSX/._cursor.png": b"x", ".DS_Store": b"x"})
        )
        self.assertEqual(sorted(pack.files), ["skin.json"])

    def test_the_folder_holds_exactly_one_zip(self) -> None:
        path = self.make_pack()
        (path / "Neon Pack.zip").rename(path / "neon.txt.zip")
        (path / "other.zip").write_bytes((path / "neon.txt.zip").read_bytes())
        self.assert_rejected(path, "exactly one .zip, found 2")

    def test_loose_skin_files_are_rejected(self) -> None:
        self.assert_rejected(self.make_pack(extra={"cursor.png": PNG}), "put the skin's files in its zip")

    def test_a_broken_zip_is_rejected(self) -> None:
        path = self.make_pack()
        (path / "Neon Pack.zip").write_bytes(b"not a zip")
        self.assert_rejected(path, "not a valid zip")

    def test_unsafe_paths_in_the_zip_are_rejected(self) -> None:
        self.assert_rejected(self.make_pack(files={"../evil.png": PNG}), "unsafe path")

    def test_a_too_big_entry_is_rejected_before_unzipping(self) -> None:
        big = b"\0" * (build.MAX_FILE_BYTES + 1)  # compresses to almost nothing
        self.assert_rejected(self.make_pack(files={"glow.png": big}), "larger than")

    def test_the_folder_name_must_be_a_safe_id(self) -> None:
        self.assert_rejected(self.make_pack("Neon Pack"), "folder name")

    def test_skin_json_is_required(self) -> None:
        path = self.packs / "neon"
        path.mkdir()
        with zipfile.ZipFile(path / "neon.zip", "w") as archive:
            archive.writestr("cursor.png", PNG)
        (path / "pack.json").write_text(json.dumps({"description": "x", "version": "1"}))
        self.assert_rejected(path, "no skin.json")

    def test_skin_json_needs_a_name_and_an_author(self) -> None:
        self.assert_rejected(self.make_pack(skin={"name": "Neon"}), "`author`")

    def test_pack_json_needs_a_description_and_a_version(self) -> None:
        self.assert_rejected(self.make_pack(meta={"description": "x"}), "`version`")

    def test_unknown_file_types_are_rejected(self) -> None:
        self.assert_rejected(self.make_pack(files={"run.exe": b"MZ"}), "only")

    def test_a_file_must_match_its_extension(self) -> None:
        # Seen in the wild: Ogg files renamed .wav, which the game cannot play.
        self.assert_rejected(self.make_pack(files={"sfx/miss.wav": OGG}), "not a WAV")

    def test_hidden_files_are_rejected(self) -> None:
        self.assert_rejected(self.make_pack(files={".DS_Store.txt": b""}), "hidden")

    def test_colours_must_use_a_format_the_game_reads(self) -> None:
        skin = {"name": "N", "author": "a", "colors": {"gold": "yellow"}}
        self.assert_rejected(self.make_pack(skin=skin), "colour `gold`")

    def test_a_missing_referenced_image_is_only_a_warning(self) -> None:
        # The game skips it silently, so a pack that does this still works.
        skin = {"name": "N", "author": "a", "background": {"image": "bg.png"}}
        pack = build.load_pack(self.make_pack(skin=skin))
        self.assertEqual(len(pack.warnings), 1)
        self.assertIn("bg.png", pack.warnings[0])


class BuildTests(PackTestCase):
    def build(self, out: Path) -> dict:
        packs, errors = build.load_packs(self.packs)
        self.assertEqual(errors, [])
        return build.build(packs, out, "https://dl.test/catalog/")

    def test_build_writes_the_zip_and_the_index(self) -> None:
        skin = {
            "name": "Neon",
            "author": "someone",
            "style": "flat",
            "colors": {"lane_0": "#FF0000", "lane_1": [2.0, 0.5, 0, 1]},
            "animations": {"click_hit": {"image": "burst.png"}, "miss": {"image": "gone.png"}},
        }
        self.make_pack(
            skin=skin,
            meta={"description": "A pack.", "version": "2", "author": "real author", "name": "Neon HD"},
            files={"cursor.png": PNG, "burst.png": PNG, "sfx/miss.wav": WAV},
            extra={"preview.png": PNG},
            root="Neon/",
        )
        out = Path(self._tmp.name) / "dist"
        index = self.build(out)

        self.assertEqual(index["schemaVersion"], 1)
        (entry,) = index["packs"]
        self.assertEqual(entry["id"], "neon")
        self.assertEqual(entry["author"], "real author")
        self.assertEqual(entry["name"], "Neon HD")
        self.assertEqual(entry["downloadUrl"], "https://dl.test/catalog/neon.zip")
        self.assertEqual(entry["previewUrl"], "https://dl.test/catalog/neon.preview.png")
        self.assertEqual(entry["style"], "flat")
        self.assertEqual(entry["palette"][:2], ["#ff0000", "#ff8000"])
        self.assertEqual(entry["textures"], 1)
        self.assertEqual(entry["sounds"], 1)
        self.assertEqual(entry["animations"], 1)  # gone.png is not shipped
        self.assertEqual(json.loads((out / "index.json").read_text()), index)

        with zipfile.ZipFile(out / "neon.zip") as archive:
            names = archive.namelist()
        self.assertEqual(names[0], "skin.json")
        self.assertNotIn("pack.json", names)
        self.assertNotIn("preview.png", names)

    def test_the_zip_is_reproducible(self) -> None:
        self.make_pack(files={"cursor.png": PNG})
        first = self.build(Path(self._tmp.name) / "a")["packs"][0]["sha256"]
        second = self.build(Path(self._tmp.name) / "b")["packs"][0]["sha256"]
        self.assertEqual(first, second)

    def test_a_pack_without_preview_uses_a_rendered_one_or_none(self) -> None:
        self.make_pack()
        out = Path(self._tmp.name) / "dist"
        self.assertIsNone(self.build(out)["packs"][0]["previewUrl"])
        (out / "neon.preview.png").write_bytes(PNG)
        self.assertIsNotNone(self.build(out)["packs"][0]["previewUrl"])


if __name__ == "__main__":
    unittest.main()
