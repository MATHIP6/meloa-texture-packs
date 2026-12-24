"""Smoke tests for scripts/preview.py (skipped without Pillow and numpy)."""

from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

try:
    from PIL import Image

    import preview
except ImportError:  # pragma: no cover - CI installs both
    preview = None  # type: ignore[assignment]


def png(color: tuple[int, int, int, int], size: tuple[int, int] = (64, 64)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, "PNG")
    return buffer.getvalue()


@unittest.skipIf(preview is None, "needs pillow and numpy")
class RenderTests(unittest.TestCase):
    def skin(self, **data) -> bytes:
        return json.dumps({"name": "Test", "author": "me", **data}).encode()

    def test_the_default_look_renders(self) -> None:
        image = preview.render({"skin.json": self.skin()})
        self.assertEqual(image.size, preview.OUT_SIZE)

    def test_the_render_is_deterministic(self) -> None:
        files = {"skin.json": self.skin(style="flat")}
        self.assertEqual(preview.render(files).tobytes(), preview.render(files).tobytes())

    def test_skin_colours_and_textures_change_the_picture(self) -> None:
        plain = preview.render({"skin.json": self.skin()})
        red = preview.render({"skin.json": self.skin(colors={"lane_0": "#ff0000"})})
        textured = preview.render({"skin.json": self.skin(), "click_circle.png": png((0, 255, 0, 255))})
        self.assertNotEqual(plain.tobytes(), red.tobytes())
        self.assertNotEqual(plain.tobytes(), textured.tobytes())
        # The click circle sits at (205, 250) in the 1280x720 field.
        k = preview.OUT_SIZE[0] / preview.W
        r, g, b = textured.getpixel((int(205 * k), int(250 * k)))
        self.assertGreater(g, 200)
        self.assertLess(r, 120)

    def test_broken_skin_data_falls_back_to_the_game_look(self) -> None:
        files = {
            "skin.json": self.skin(
                colors={"gold": "yellow", "lane_1": [1, "x", 0]},
                background={"image": "missing.png"},
                foreground=[{"image": "missing.png"}, "nope"],
                animations={"parry_hit": {"image": "missing.png", "frames": "eight"}},
            ),
            "anim_parry_hit.png": b"not a png",
        }
        self.assertEqual(preview.render(files).size, preview.OUT_SIZE)

    def test_animations_backgrounds_and_scene_images_are_drawn(self) -> None:
        files = {
            "skin.json": self.skin(
                background={"image": "bg.png", "mode": "replace", "opacity": 1, "dim": 0},
                foreground=[{"image": "fg.png", "x": 0.1, "y": 1.0, "scale": 0.5, "layer": "front"}],
            ),
            "bg.png": png((40, 0, 0, 255)),
            "fg.png": png((0, 0, 255, 255), (32, 64)),
            "anim_parry_hit.png": png((255, 255, 255, 255), (512, 64)),
        }
        self.assertEqual(preview.render(files).size, preview.OUT_SIZE)


if __name__ == "__main__":
    unittest.main()
