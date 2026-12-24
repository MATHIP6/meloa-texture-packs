#!/usr/bin/env python3
"""Render a gameplay preview of every pack that does not ship `preview.png`.

The preview is one frame of a run, laid out like the game's 1280x720 field:
three lanes with notes coming down, a hold being held, a click circle closing
in, a slider being followed by the cursor, a lane note just hit (shockwave,
sparks, judgement) and the HUD. Everything is drawn the way the game draws it
(`stage_render.gd`, `playfield.gd`, `main.gd`), with the pack's colours from
`skin.json` and its textures wherever the game would use them, then a bloom
pass stands in for the game's HDR glow.

It is a faithful staging, not a capture of the game: the menus, the map's own
background and its lane effects are not reproduced. A pack author who wants an
exact screenshot ships `preview.png` instead.

Needs Pillow and numpy: `pip install pillow numpy`.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import ROOT, load_packs  # noqa: E402

FONT_PATH = ROOT / "assets" / "fonts" / "Fredoka.ttf"

# The game's design frame, the supersampling factor and the saved size.
W, H = 1280, 720
SS = 2
OUT_SIZE = (960, 540)
TAU = math.tau

Color = tuple[float, float, float, float]
Vec = tuple[float, float]

# `tuning.gd` (the values the scene needs).
SPAWN_Y = -60.0
HIT_Y = 600.0
LANE_WIDTH = 150.0
LANE_GAP = 30.0
LANE_PERSPECTIVE = 0.86
HIT_R = 58.0
CLICK_RING_START = 175.0
SLIDER_RAIL_WIDTH = 6.0
SLIDER_RAIL_TOLERANCE = 140.0
SHOCKWAVE_DURATION = 0.3
SHOCKWAVE_RADIUS_PERFECT = 240.0
PERFECT_WINDOW_MS = 50.0
GOOD_WINDOW_MS = 120.0
HP_BAR_W = 240.0


def _c(r: float, g: float, b: float, a: float = 1.0) -> Color:
    return (r, g, b, a)


# `skin.gd` DEFAULTS: what a key the pack leaves out looks like.
DEFAULTS: dict[str, Color] = {
    "lane_0": _c(0.3, 1.0, 0.85), "lane_1": _c(0.72, 0.45, 1.0), "lane_2": _c(1.0, 0.78, 0.25),
    "lane_shade": _c(0.008, 0.008, 0.02), "timing_perfect": _c(0.45, 1.0, 0.75),
    "timing_good": _c(1.0, 0.78, 0.25), "receptor_core": _c(0.03, 0.03, 0.06),
    "receptor_active": _c(1.5, 1.5, 1.5),
    "parry_glow": _c(0.72, 0.95, 0.92), "parry_trail": _c(0.75, 1.0, 0.95),
    "parry_core": _c(1.45, 1.5, 1.5), "parry_ring": _c(1.2, 1.25, 1.3),
    "dodge_glow": _c(1.0, 0.28, 0.3), "dodge_smoke": _c(0.9, 0.2, 0.22),
    "dodge_trail": _c(1.0, 0.25, 0.3), "dodge_body": _c(1.45, 0.32, 0.36),
    "dodge_core": _c(0.06, 0.05, 0.08), "dodge_center": _c(1.6, 1.2, 1.2),
    "dodge_spark": _c(1.5, 0.65, 0.3),
    "gold": _c(1.06, 0.87, 0.32), "click_core": _c(0.05, 0.045, 0.02),
    "click_inner": _c(1.35, 1.32, 1.2), "click_dot": _c(1.5, 1.45, 1.3),
    "click_flash": _c(1.5, 1.5, 1.45), "click_text": _c(1.45, 1.4, 1.2),
    "clickx_miss": _c(1.3, 0.25, 0.28), "slider_core": _c(0.035, 0.032, 0.015),
    "slider_ball_core": _c(1.5, 1.45, 1.25), "slider_break": _c(1.45, 0.5, 0.32),
    "note_outline": _c(1.0, 0.96, 0.86), "note_fill": _c(1.08, 0.86, 0.36),
    "note_text": _c(1.0, 0.97, 0.9), "slider_body": _c(0.16, 0.12, 0.04),
    "slider_ball": _c(1.0, 0.86, 0.4),
    "hold_idle": _c(0.85, 1.0, 0.95), "hold_active": _c(1.05, 1.3, 1.15),
    "hold_free": _c(0.6, 0.72, 0.68), "hold_broken": _c(0.5, 0.45, 0.48),
    "hold_core": _c(0.04, 0.06, 0.06), "beam_idle": _c(0.75, 1.0, 0.95),
    "beam_active": _c(0.95, 1.25, 1.15), "beam_broken": _c(0.55, 0.45, 0.5),
    "cursor": _c(0.45, 1.0, 0.75), "cursor_hot": _c(1.0, 0.7, 0.32),
    "cursor_auto": _c(1.0, 0.55, 0.85), "ember_born": _c(1.6, 1.25, 0.5),
    "ember_die": _c(1.0, 0.35, 0.15), "player": _c(0.45, 1.0, 0.75),
    "player_hot": _c(1.0, 0.86, 0.42),
    "hp_full": _c(0.3, 1.0, 0.85), "hp_mid": _c(1.0, 0.82, 0.3), "hp_low": _c(1.0, 0.35, 0.4),
    "hp_track": _c(1, 1, 1, 0.08),
    "judge_perfect": _c(0.5, 0.78, 1.38, 0.88), "judge_good": _c(0.55, 1.32, 0.78, 0.85),
    "judge_meh": _c(1.25, 1.05, 0.45, 0.82), "judge_miss": _c(1.38, 0.42, 0.45, 0.9),
    "judge_dodge": _c(1.3, 0.85, 0.45, 0.82),
    "fx_perfect": _c(0.45, 0.82, 1.0), "wave_perfect": _c(0.4, 0.8, 1.0),
    "wave_dodge": _c(1.0, 0.35, 0.35), "flash_dodge": _c(1.0, 0.45, 0.45),
    "fx_gold": _c(1.0, 0.82, 0.3), "fx_miss": _c(1.0, 0.35, 0.4),
    "combo_10": _c(1.0, 0.88, 0.45), "combo_25": _c(1.0, 0.68, 0.25),
    "combo_50": _c(1.0, 0.45, 0.25),
}

WHITE = _c(1, 1, 1)


def neon(c: Color, k: float = 1.45) -> Color:
    """`main.gd` `neon`: pushes a colour into HDR so the bloom picks it up."""
    return (c[0] * k, c[1] * k, c[2] * k, c[3])


def scaled(c: Color, k: float, a: float | None = None) -> Color:
    return (c[0] * k, c[1] * k, c[2] * k, c[3] if a is None else a)


def with_alpha(c: Color, a: float) -> Color:
    return (c[0], c[1], c[2], a)


def mix(a: Color, b: Color, u: float) -> Color:
    return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u,
            a[2] + (b[2] - a[2]) * u, a[3] + (b[3] - a[3]) * u)


def lerp(a: float, b: float, u: float) -> float:
    return a + (b - a) * u


def clamp(v: float, lo: float, hi: float) -> float:
    return min(max(v, lo), hi)


# ------------------------------------------------------------------- skin


class Skin:
    """A pack's skin.json and textures, read like `skin.gd` does."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        try:
            data = json.loads(files["skin.json"].decode("utf-8-sig"))
        except (KeyError, ValueError):
            data = {}
        self.data = data if isinstance(data, dict) else {}
        colors = self.data.get("colors")
        self.colors = colors if isinstance(colors, dict) else {}
        self.flat = self.data.get("style") == "flat"
        self._images: dict[str, Image.Image | None] = {}

    def col(self, key: str) -> Color:
        fallback = DEFAULTS.get(key, WHITE)
        value = self.colors.get(key)
        if isinstance(value, str) and value.startswith("#") and len(value) in (7, 9):
            try:
                rgb = [int(value[i : i + 2], 16) / 255 for i in range(1, len(value), 2)]
            except ValueError:
                return fallback
            return (rgb[0], rgb[1], rgb[2], rgb[3] if len(rgb) == 4 else fallback[3])
        if isinstance(value, list) and len(value) in (3, 4):
            try:
                v = [float(x) for x in value]
            except (TypeError, ValueError):
                return fallback
            # Without an alpha the key keeps its own (skin README).
            return (v[0], v[1], v[2], v[3] if len(v) == 4 else fallback[3])
        return fallback

    def image(self, rel: str) -> Image.Image | None:
        if rel not in self._images:
            data = self.files.get(rel)
            try:
                self._images[rel] = Image.open(io.BytesIO(data)).convert("RGBA") if data else None
            except OSError:
                self._images[rel] = None
        return self._images[rel]

    def tex(self, key: str) -> Image.Image | None:
        return self.image(f"{key}.png")

    def anim(self, event: str) -> dict | None:
        """`_load_extras`: an `anim_<event>.png` wins over skin.json's image."""
        entries = self.data.get("animations")
        raw = entries.get(event) if isinstance(entries, dict) else None
        entry = dict(raw) if isinstance(raw, dict) else {}
        own = self.image(f"anim_{event}.png")
        sheet = own or self.image(str(entry.get("image", "")))
        if sheet is None:
            return None
        if own is not None and not entry:
            n = max(1, round(sheet.width / max(sheet.height, 1)))
            entry = {"frames": n, "columns": n, "fps": 16, "size": 200, "blend": "mix"}
        entry["sheet"] = sheet
        return entry


# ----------------------------------------------------------------- canvas


def _to8(c: Color, a: float | None = None) -> tuple[int, int, int, int]:
    alpha = c[3] if a is None else a
    return (
        int(clamp(c[0], 0, 1) * 255 + 0.5),
        int(clamp(c[1], 0, 1) * 255 + 0.5),
        int(clamp(c[2], 0, 1) * 255 + 0.5),
        int(clamp(alpha, 0, 1) * 255 + 0.5),
    )


def tint(image: Image.Image, c: Color) -> Image.Image:
    """Godot's `modulate`: every channel multiplied, HDR clipped."""
    arr = np.asarray(image, dtype=np.float32) * np.array(c, dtype=np.float32)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")


def default_glow(size: int = 256) -> Image.Image:
    """The game's soft halo: white, its alpha fading out from the centre."""
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    d = np.hypot(x - size / 2 + 0.5, y - size / 2 + 0.5) / (size * 0.48)
    alpha = np.interp(d, [0, 0.3, 0.62, 1.0], [1.0, 0.5, 0.14, 0.0])
    arr = np.zeros((size, size, 4), np.uint8)
    arr[..., :3] = 255
    arr[..., 3] = (np.clip(alpha, 0, 1) * 255).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


class Canvas:
    """Godot-like drawing in game coordinates, alpha-blended and supersampled."""

    def __init__(self, glow: Image.Image) -> None:
        self.img = Image.new("RGBA", (W * SS, H * SS), (0, 0, 0, 255))
        self.glow_tex = glow
        self._fonts: dict[tuple[int, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    # A layer covering only the shape's bounding box keeps blending cheap.
    def _layer(self, x0: float, y0: float, x1: float, y1: float, pad: float = 2):
        px0 = max(int(math.floor((x0 - pad) * SS)), 0)
        py0 = max(int(math.floor((y0 - pad) * SS)), 0)
        px1 = min(int(math.ceil((x1 + pad) * SS)), W * SS)
        py1 = min(int(math.ceil((y1 + pad) * SS)), H * SS)
        if px1 <= px0 or py1 <= py0:
            return None
        layer = Image.new("RGBA", (px1 - px0, py1 - py0), (0, 0, 0, 0))
        return layer, ImageDraw.Draw(layer), px0, py0

    def _commit(self, layer: Image.Image, px: int, py: int) -> None:
        self.img.alpha_composite(layer, (px, py))

    @staticmethod
    def _pt(p: Vec, px: int, py: int) -> tuple[float, float]:
        return (p[0] * SS - px, p[1] * SS - py)

    def paste(self, image: Image.Image, x: float, y: float) -> None:
        """Composite a supersampled image whose top-left corner is at (x, y)."""
        px, py = int(round(x * SS)), int(round(y * SS))
        left, top = max(-px, 0), max(-py, 0)
        right, bottom = min(image.width, W * SS - px), min(image.height, H * SS - py)
        if right <= left or bottom <= top:
            return
        self.img.alpha_composite(image.crop((left, top, right, bottom)), (px + left, py + top))

    def disc(self, x: float, y: float, r: float, c: Color, a: float | None = None) -> None:
        alpha = c[3] if a is None else a
        if r <= 0 or alpha <= 0.002:
            return
        lay = self._layer(x - r, y - r, x + r, y + r)
        if not lay:
            return
        layer, draw, px, py = lay
        cx, cy = self._pt((x, y), px, py)
        draw.ellipse([cx - r * SS, cy - r * SS, cx + r * SS, cy + r * SS], fill=_to8(c, alpha))
        self._commit(layer, px, py)

    def ring(
        self, x: float, y: float, r: float, c: Color, a: float, width: float,
        a0: float = 0.0, a1: float = TAU,
    ) -> None:
        if r <= 0 or a <= 0.002 or width <= 0:
            return
        ro = r + width / 2
        lay = self._layer(x - ro, y - ro, x + ro, y + ro)
        if not lay:
            return
        layer, draw, px, py = lay
        cx, cy = self._pt((x, y), px, py)
        box = [cx - ro * SS, cy - ro * SS, cx + ro * SS, cy + ro * SS]
        w = max(int(round(width * SS)), 1)
        if a1 - a0 >= TAU - 1e-6:
            draw.ellipse(box, outline=_to8(c, a), width=w)
        else:
            draw.arc(box, math.degrees(a0), math.degrees(a1), fill=_to8(c, a), width=w)
        self._commit(layer, px, py)

    def polyline(self, pts: Sequence[Vec], c: Color, a: float, width: float) -> None:
        if len(pts) < 2 or a <= 0.002:
            return
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        hw = width / 2
        lay = self._layer(min(xs) - hw, min(ys) - hw, max(xs) + hw, max(ys) + hw)
        if not lay:
            return
        layer, draw, px, py = lay
        spts = [self._pt(p, px, py) for p in pts]
        fill = _to8(c, a)
        r = width * SS / 2
        if r <= 3:
            draw.line(spts, fill=fill, width=max(int(round(width * SS)), 1), joint="curve")
        else:
            # Pillow's wide lines leave gaps at joints: draw each segment as a
            # quad and round every joint, all in one layer so nothing doubles.
            for (x0, y0), (x1, y1) in zip(spts, spts[1:]):
                d = math.hypot(x1 - x0, y1 - y0)
                if d < 1e-6:
                    continue
                nx, ny = -(y1 - y0) / d * r, (x1 - x0) / d * r
                draw.polygon([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny),
                              (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], fill=fill)
        if r > 1:  # round caps and joints
            for q in spts if r > 3 else (spts[0], spts[-1]):
                draw.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r], fill=fill)
        self._commit(layer, px, py)

    def seg(self, x0: float, y0: float, x1: float, y1: float, c: Color, a: float, width: float) -> None:
        self.polyline([(x0, y0), (x1, y1)], c, a, width)

    def poly(self, pts: Sequence[Vec], c: Color, a: float | None = None) -> None:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        lay = self._layer(min(xs), min(ys), max(xs), max(ys))
        if not lay:
            return
        layer, draw, px, py = lay
        draw.polygon([self._pt(p, px, py) for p in pts], fill=_to8(c, a))
        self._commit(layer, px, py)

    def rect(self, x: float, y: float, w: float, h: float, c: Color, a: float | None = None) -> None:
        self.poly([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], c, a)

    def diamond(self, x: float, y: float, r: float, c: Color) -> None:
        self.poly([(x, y - r), (x + r, y), (x, y + r), (x - r, y)], c)

    def gradient_poly(self, pts: Sequence[Vec], c0: Color, c1: Color, horizontal: bool = False) -> None:
        """A polygon shaded from one edge to the opposite one (Godot vertex colours)."""
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        lay = self._layer(min(xs), min(ys), max(xs), max(ys), pad=0)
        if not lay:
            return
        layer, _, px, py = lay
        mask = Image.new("L", layer.size, 0)
        ImageDraw.Draw(mask).polygon([self._pt(p, px, py) for p in pts], fill=255)
        a8, b8 = np.array(_to8(c0), np.float32), np.array(_to8(c1), np.float32)
        h, w = layer.height, layer.width
        if horizontal:
            u = np.linspace(0, 1, w, dtype=np.float32)[:, None]
            arr = np.repeat((a8 + (b8 - a8) * u)[None, :, :], h, axis=0)
        else:
            u = np.linspace(0, 1, h, dtype=np.float32)[:, None]
            arr = np.repeat((a8 + (b8 - a8) * u)[:, None, :], w, axis=1)
        arr[..., 3] *= np.asarray(mask, np.float32) / 255
        self._commit(Image.fromarray(arr.astype(np.uint8), "RGBA"), px, py)

    def texture(
        self, image: Image.Image, cx: float, cy: float, w: float, h: float,
        modulate: Color = WHITE, angle: float = 0.0,
    ) -> None:
        """`draw_texture_rect` centred on (cx, cy), optionally rotated (radians)."""
        if w <= 0 or h <= 0 or modulate[3] <= 0.002:
            return
        img = image.resize((max(int(w * SS), 1), max(int(h * SS), 1)), Image.LANCZOS)
        if angle:
            img = img.rotate(-math.degrees(angle), resample=Image.BICUBIC, expand=True)
        img = tint(img, modulate)
        self.paste(img, cx - img.width / SS / 2, cy - img.height / SS / 2)

    def glow(self, x: float, y: float, size: float, c: Color, a: float, h: float | None = None) -> None:
        if a <= 0.002 or size <= 0:
            return
        self.texture(self.glow_tex, x, y, size, size if h is None else h, with_alpha(c, a))

    def textured_quad(self, image: Image.Image, quad: Sequence[Vec], modulate: Color) -> None:
        """`draw_polygon` with UVs, on a trapezoid whose top and bottom are horizontal."""
        tl, tr, br, bl = quad
        y0, y1 = tl[1], bl[1]
        lay = self._layer(min(tl[0], bl[0]), y0, max(tr[0], br[0]), y1, pad=0)
        if not lay:
            return
        layer, _, px, py = lay
        tex = np.asarray(image, np.float32)
        th, tw = tex.shape[:2]
        ys = (np.arange(layer.height, dtype=np.float32) + py + 0.5) / SS
        xs = (np.arange(layer.width, dtype=np.float32) + px + 0.5) / SS
        v = np.clip((ys - y0) / max(y1 - y0, 1e-6), 0, 1)
        left = tl[0] + (bl[0] - tl[0]) * v
        right = tr[0] + (br[0] - tr[0]) * v
        u = (xs[None, :] - left[:, None]) / np.maximum(right - left, 1e-6)[:, None]
        inside = (u >= 0) & (u <= 1)
        ui = np.clip((u * tw).astype(np.int32), 0, tw - 1)
        vi = np.clip((v * th).astype(np.int32), 0, th - 1)
        arr = tex[vi[:, None], ui] * np.array(modulate, np.float32)
        arr[..., 3] *= inside
        self._commit(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA"), px, py)

    def _font(self, size: float, weight: int):
        key = (max(int(size * SS), 1), weight)
        if key not in self._fonts:
            if FONT_PATH.is_file():
                font = ImageFont.truetype(str(FONT_PATH), key[0])
                try:
                    font.set_variation_by_axes([weight, 100])  # weight, width
                except (OSError, ValueError):
                    pass
                self._fonts[key] = font
            else:
                self._fonts[key] = ImageFont.load_default(key[0])
        return self._fonts[key]

    def text(
        self, x: float, y: float, txt: str, size: float, c: Color, anchor: str = "la",
        outline: float = 0.0, outline_color: Color = _c(0, 0, 0, 0.5), weight: int = 700,
    ) -> None:
        font = self._font(size, weight)
        sw = int(round(outline * SS))
        bbox = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox(
            (x * SS, y * SS), txt, font=font, anchor=anchor, stroke_width=sw
        )
        lay = self._layer(bbox[0] / SS, bbox[1] / SS, bbox[2] / SS, bbox[3] / SS)
        if not lay:
            return
        layer, draw, px, py = lay
        draw.text(
            (x * SS - px, y * SS - py), txt, font=font, anchor=anchor, fill=_to8(c),
            stroke_width=sw, stroke_fill=_to8(outline_color),
        )
        self._commit(layer, px, py)


# ------------------------------------------------------------------ scene


@dataclass
class Field:
    """The lanes' geometry (`main.gd` `lane_x`, `lane_x_at`)."""

    center: float = W / 2

    def lane_x(self, i: int) -> float:
        return self.center + (i - 1) * (LANE_WIDTH + LANE_GAP)

    def lane_x_at(self, i: int, y: float) -> float:
        k = lerp(LANE_PERSPECTIVE, 1, clamp(y / HIT_Y, 0, 1))
        return self.center + (self.lane_x(i) - self.center) * k

    @staticmethod
    def y_at(progress: float) -> float:
        return lerp(SPAWN_Y, HIT_Y, progress)


# The frame's song time and beat pulse: fixed, so a pack's preview never changes.
SONG_T = 42.37
PULSE = 0.55
ACTIVE_LANE = 0
HIT_AGE = 0.07  # the lane-0 parry was hit this long ago


def _draw_background(cv: Canvas, skin: Skin) -> None:
    yy, xx = np.mgrid[0 : H * SS, 0 : W * SS].astype(np.float32)
    v = yy / (H * SS)
    top, bottom = np.array([11, 9, 30], np.float32), np.array([20, 14, 44], np.float32)
    arr = np.empty((H * SS, W * SS, 4), np.float32)
    arr[..., :3] = top + (bottom - top) * v[..., None]
    # A softly lit centre and a vignette, like a dimmed map background.
    d = np.hypot((xx / (W * SS) - 0.5) * 1.6, v - 0.42)
    arr[..., :3] *= (1.25 - 0.55 * np.clip(d, 0, 1))[..., None]
    arr[..., 3] = 255
    cv.img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")

    bg = skin.data.get("background")
    image = skin.image(str(bg.get("image", ""))) if isinstance(bg, dict) else None
    if image is None:
        return
    opacity = clamp(float(bg.get("opacity", 1.0)), 0, 1)
    dim = clamp(float(bg.get("dim", 0.0)), 0, 1)
    scale = max(W / image.width, H / image.height)  # cover the screen
    cv.texture(image, W / 2, H / 2, image.width * scale, image.height * scale, with_alpha(WHITE, opacity))
    if dim > 0:
        cv.rect(0, 0, W, H, _c(0, 0, 0), dim)


def _draw_foreground(cv: Canvas, skin: Skin, front: bool) -> None:
    """skin.json `foreground`: scene images (characters, decor)."""
    entries = skin.data.get("foreground")
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict) or (str(e.get("layer", "front")) != "back") != front:
            continue
        image = skin.image(str(e.get("image", "")))
        if image is None:
            continue
        try:
            frames = max(int(e.get("frames", 1)), 1)
            columns = max(int(e.get("columns", frames)), 1)
            h = clamp(float(e.get("scale", 0.5)), 0.01, 2) * H
            x, y = float(e.get("x", 0.5)) * W, float(e.get("y", 1.0)) * H
            opacity = clamp(float(e.get("opacity", 1)), 0, 1)
        except (TypeError, ValueError):
            continue
        if frames > 1:  # an animated sprite sheet: its first frame
            fw = image.width // columns
            fh = image.height // math.ceil(frames / columns)
            image = image.crop((0, 0, fw, fh))
        w = h * image.width / max(image.height, 1)
        anchor = str(e.get("anchor", "bottom"))
        cx = x + {"bottom_left": w / 2, "bottom_right": -w / 2}.get(anchor, 0)
        cy = y + {"top": h / 2, "center": 0.0}.get(anchor, -h / 2)
        cv.texture(image, cx, cy, w, h, with_alpha(WHITE, opacity))


def _draw_lane(cv: Canvas, skin: Skin, f: Field, i: int) -> None:
    """`Playfield._draw_lane`."""
    col = skin.col(f"lane_{i}")
    active = i == ACTIVE_LANE
    xb, xt = f.lane_x(i), f.lane_x_at(i, 0)
    lh = LANE_WIDTH / 2
    lh_top = lh * LANE_PERSPECTIVE
    quad = [(xt - lh_top, 0.0), (xt + lh_top, 0.0), (xb + lh, HIT_Y), (xb - lh, HIT_Y)]
    shade = skin.col("lane_shade")
    cv.gradient_poly(quad, with_alpha(shade, 0.3), with_alpha(shade, 0.48))
    lane_tex = skin.tex("lane_fill")
    if lane_tex is not None:
        cv.textured_quad(lane_tex, quad, with_alpha(col, 0.85 if active else 0.65))
    else:
        fill_a = 0.075 + 0.025 * PULSE if active else 0.02
        cv.gradient_poly(quad, with_alpha(col, fill_a), with_alpha(col, fill_a * 0.25))
    gw = LANE_WIDTH * 2.6
    cv.glow(xt, -gw * 0.02, gw, col, (0.16 if active else 0.09) + 0.05 * PULSE, h=gw * 0.8)

    for k in range(3):
        cy = (SONG_T * 55 + k * HIT_Y / 3) % (HIT_Y - 40) + 20
        cx = f.lane_x_at(i, cy)
        ca = (0.1 if active else 0.05) * (1 - cy / HIT_Y)
        cv.polyline([(cx - 20, cy - 9), (cx, cy + 4), (cx + 20, cy - 9)], col, ca, 2)

    edge = neon(col, 1.9 if active else 1.3)
    edge_a = 1.0 if active else 0.45
    cv.seg(xt - lh_top, 0, xb - lh, HIT_Y, edge, edge_a, 2)
    cv.seg(xt + lh_top, 0, xb + lh, HIT_Y, edge, edge_a, 2)

    rr = 15 + 3 * PULSE
    cv.glow(xb, HIT_Y, 90 + 26 * PULSE, col, (0.3 if active else 0.16) + 0.1 * PULSE)
    receptor = skin.tex("receptor")
    if receptor is not None:
        ts = rr * 1.6
        cv.texture(receptor, xb, HIT_Y, ts * 2, ts * 2, neon(col, 1.7 if active else 1.25))
    elif active:
        cv.diamond(xb, HIT_Y, rr + 5, with_alpha(col, 0.22))
        cv.diamond(xb, HIT_Y, rr, neon(col, 1.7))
        cv.diamond(xb, HIT_Y, rr * 0.62, skin.col("receptor_core"))
        cv.diamond(xb, HIT_Y, rr * 0.3, skin.col("receptor_active"))
    else:
        cv.diamond(xb, HIT_Y, rr, neon(col, 1.25))
        cv.diamond(xb, HIT_Y, rr * 0.62, skin.col("receptor_core"))


def _draw_hit_line(cv: Canvas, skin: Skin, f: Field, flash: float, flash_col: Color) -> None:
    """`Playfield._draw`: the hit line, then the timing bar under it."""
    la = 0.85 + 0.15 * PULSE
    line_tex = skin.tex("impact_line")
    if line_tex is not None:
        lh = max(W * line_tex.height / max(line_tex.width, 1), 4)
        modulate = mix(with_alpha(WHITE, la), with_alpha(flash_col, 1), flash * 0.8)
        cv.texture(line_tex, W / 2, HIT_Y, W, lh, modulate)
    else:
        gk = 1.35 + 0.25 * PULSE
        cl, cm, cr = (mix(neon(skin.col(f"lane_{i}"), gk), flash_col, flash * 0.8) for i in range(3))
        th = 2 + 1.2 * PULSE + 2.6 * flash
        x0, x1 = f.lane_x(0) - LANE_WIDTH / 2 - 30, f.lane_x(2) + LANE_WIDTH / 2 + 30
        for a, b, ca, aa, cb, ab in (
            (0.0, x0, cl, la * 0.22, cl, la), (x0, W / 2, cl, la, cm, la),
            (W / 2, x1, cm, la, cr, la), (x1, float(W), cr, la, cr, la * 0.22),
        ):
            cv.gradient_poly([(a, HIT_Y - th), (b, HIT_Y - th), (b, HIT_Y + th), (a, HIT_Y + th)],
                             with_alpha(ca, aa), with_alpha(cb, ab), horizontal=True)

    bx, by = W / 2, HIT_Y + 84
    cv.seg(bx - 150, by, bx + 150, by, WHITE, 0.12, 2)
    pw = 150 * PERFECT_WINDOW_MS / GOOD_WINDOW_MS
    cv.seg(bx - pw, by, bx + pw, by, skin.col("timing_perfect"), 0.22, 4)
    cv.seg(bx, by - 7, bx, by + 7, WHITE, 0.5, 2)
    cv.seg(bx + 3, by - 6, bx + 3, by + 6, skin.col("timing_perfect"), 0.8, 2)


def _trail(cv: Canvas, x: float, y: float, c: Color, length: float, width: float) -> None:
    """`StageRender.trail`: a tapering streak behind a lane note."""
    cv.gradient_poly(
        [(x - width, y), (x + width, y), (x + width * 0.35, y - length), (x - width * 0.35, y - length)],
        with_alpha(c, 0), with_alpha(c, 0.5),
    )


def _draw_parry(cv: Canvas, skin: Skin, x: float, y: float, alpha: float) -> None:
    """`StageRender.parry`."""
    cv.glow(x, y, 165, skin.col("parry_glow"), 0.26 * alpha)
    _trail(cv, x, y, skin.col("parry_trail"), 110, 5)
    tex = skin.tex("note_parry")
    if tex is not None:
        cv.texture(tex, x, y, 72, 72, with_alpha(WHITE, alpha))
        return
    cv.disc(x, y, 15, skin.col("parry_core"), alpha)
    rot = SONG_T * 2.2
    for s in range(6):
        a0 = rot + s * TAU / 6
        cv.ring(x, y, 23, skin.col("parry_ring"), 0.9 * alpha, 2.5, a0, a0 + TAU / 6 * 0.62)


def _draw_dodge(cv: Canvas, skin: Skin, x: float, y: float, alpha: float) -> None:
    """`StageRender.dodge`."""
    instab = clamp(0.72 + 0.22 * math.sin(SONG_T * 29) + 0.16 * math.sin(SONG_T * 47.3), 0.4, 1.1)
    cv.glow(x, y, 175, skin.col("dodge_glow"), 0.32 * instab * alpha)
    for i in range(2):
        sy = -30 - (SONG_T * 34 + i * 26) % 52
        sx = math.sin(SONG_T * 1.7 + i * 2.6) * 10
        cv.glow(x + sx, y + sy, 52, skin.col("dodge_smoke"), 0.1 * alpha)
    _trail(cv, x, y, skin.col("dodge_trail"), 120, 5)
    tex = skin.tex("note_dodge")
    if tex is not None:
        cv.texture(tex, x, y, 72, 72, (instab, instab, instab, alpha))
    else:
        body = skin.col("dodge_body")
        cv.diamond(x, y, 26, (body[0] * instab, body[1], body[2], alpha))
        cv.diamond(x, y, 13, with_alpha(skin.col("dodge_core"), alpha))
        cv.diamond(x, y, 5, with_alpha(skin.col("dodge_center"), alpha))
    spark = skin.col("dodge_spark")
    for k in range(4):
        ph = SONG_T * 9 + k * 1.9
        sx = math.sin(ph * 1.31) * (20 + 14 * math.sin(ph * 0.7))
        sy = math.cos(ph * 1.13) * (20 + 10 * math.cos(ph))
        cv.rect(x + sx - 1.6, y + sy - 1.6, 3.2, 3.2, spark, (0.5 + 0.4 * math.sin(ph * 3)) * alpha)


def _lane_note(cv: Canvas, skin: Skin, f: Field, lane: int, progress: float, kind: str) -> None:
    y = f.y_at(progress)
    x = f.lane_x_at(lane, y)
    alpha = clamp(0.4 + 0.7 * progress, 0, 1)
    (_draw_parry if kind == "parry" else _draw_dodge)(cv, skin, x, y, alpha)


def _draw_hold(cv: Canvas, skin: Skin, f: Field, lane: int, tail_progress: float) -> None:
    """`slider_mania.gd`: a hold caught at the hit line, its tail further up."""
    col = skin.col("hold_active")
    w = SLIDER_RAIL_WIDTH
    pts = [(f.lane_x_at(lane, float(y)), float(y)) for y in np.linspace(HIT_Y, f.y_at(tail_progress), 24)]
    rail = skin.tex("hold_rail")
    if rail is not None:
        # One quad from head to tail, the texture repeated along it.
        (x0, y0), (x1, y1) = pts[0], pts[-1]
        length = math.hypot(x1 - x0, y1 - y0)
        strip_w = max(int(2 * w * SS), 1)
        tile_h = max(int(rail.height * strip_w / max(rail.width, 1)), 1)
        tile = tint(rail.resize((strip_w, tile_h), Image.LANCZOS), scaled(col, 1.2, 0.95))
        strip = Image.new("RGBA", (strip_w, max(int(length * SS), 1)), (0, 0, 0, 0))
        for top in range(0, strip.height, tile_h):
            strip.alpha_composite(tile, (0, top))
        angle = math.atan2(x1 - x0, y0 - y1)
        strip = strip.rotate(-math.degrees(angle), resample=Image.BICUBIC, expand=True)
        cv.paste(strip, (x0 + x1) / 2 - strip.width / SS / 2, (y0 + y1) / 2 - strip.height / SS / 2)
    else:
        cv.polyline(pts, col, 0.2, w * 2)
        cv.polyline(pts, scaled(col, 1.3), 0.9, w * 0.45)
        cv.polyline(pts, scaled(col, 1.5), 0.55 + 0.35 * math.sin(SONG_T * 12), w * 0.9)
    hx, hy = pts[0]
    head = skin.tex("hold_head")
    if head is not None:
        cv.texture(head, hx, hy, 52, 52, with_alpha(col, 1))
    else:
        cv.glow(hx, hy, 130, col, 0.38)
        cv.disc(hx, hy, 16, (col[0] * 1.4, col[1] * 1.45, col[2] * 1.4, 1))
        cv.disc(hx, hy, 6, skin.col("hold_core"))
    tx, ty = pts[-1]
    cv.ring(tx, ty, 13, col, 0.5, 2.5)


def _aim_ring(cv: Canvas, skin: Skin, x: float, y: float, ring_r: float, a: float) -> None:
    """`aim_ring_legacy`: the approach ring."""
    if ring_r <= HIT_R + 1:
        return
    tex = skin.tex("approach_ring")
    if tex is not None:
        cv.texture(tex, x, y, ring_r * 2, ring_r * 2, with_alpha(WHITE, 0.9 * a))
        return
    g = skin.col("gold")
    close = clamp(1 - (ring_r - HIT_R) / (HIT_R * 1.6), 0, 1)
    c = (g[0] * (1.1 + 0.35 * close), g[1] * (1.1 + 0.35 * close), g[2] * (1.1 + 0.3 * close), 1.0)
    cv.ring(x, y, ring_r, c, (0.62 + 0.33 * close) * a, 3.2 + 2.4 * close)


def _aim_circle(cv: Canvas, skin: Skin, x: float, y: float, ring_r: float, a: float, number: int) -> None:
    """`aim_circle` (texture, flat or classic look) with its approach ring."""
    g = skin.col("gold")
    cv.glow(x, y, HIT_R * 4.2, g, 0.26 * a)
    tex = skin.tex("click_circle")
    if tex is not None:
        cv.texture(tex, x, y, HIT_R * 2, HIT_R * 2, with_alpha(WHITE, a))
    elif skin.flat:
        cv.disc(x, y, HIT_R, skin.col("note_fill"), 0.35 * a)
        cv.ring(x, y, HIT_R - 4, skin.col("note_outline"), a, 8)
        cv.text(x, y, str(number), HIT_R * 0.85, with_alpha(skin.col("note_text"), a), anchor="mm")
    else:
        cv.disc(x, y, HIT_R, skin.col("click_core"), 0.88 * a)
        cv.ring(x, y, HIT_R - 3, scaled(g, 1.25), a, 6)
        cv.ring(x, y, HIT_R * 0.6, skin.col("click_inner"), 0.85 * a, 2)
        cv.disc(x, y, 3.5, skin.col("click_dot"), a)
    _aim_ring(cv, skin, x, y, ring_r, a)


def _aim_path(cv: Canvas, skin: Skin, a_pos: Vec, b_pos: Vec, a: float) -> None:
    """`aim_path`: the dashed guide from a circle to the next one."""
    dx, dy = b_pos[0] - a_pos[0], b_pos[1] - a_pos[1]
    d = math.hypot(dx, dy)
    ux, uy = dx / d, dy / d
    start, stop = HIT_R + 12, d - HIT_R * 0.9 - 8
    n = int(clamp((stop - start) // 17, 2, 14))
    for i in range(n):
        u = i / (n - 1)
        at = lerp(start, stop, u)
        half = 1.3 + 1.5 * u
        px, py = a_pos[0] + ux * at, a_pos[1] + uy * at
        cv.seg(px - ux * half, py - uy * half, px + ux * half, py + uy * half,
               skin.col("gold"), a * (0.18 + 0.34 * u), 3.4)


def _bezier(p0: Vec, p1: Vec, p2: Vec, n: int = 64) -> list[Vec]:
    return [
        ((1 - u) ** 2 * p0[0] + 2 * (1 - u) * u * p1[0] + u * u * p2[0],
         (1 - u) ** 2 * p0[1] + 2 * (1 - u) * u * p1[1] + u * u * p2[1])
        for u in (i / (n - 1) for i in range(n))
    ]


def _draw_slider(cv: Canvas, skin: Skin, path: list[Vec], cut: float) -> Vec:
    """A followed slider (`sliderg`): the body ahead of the ball, its end, the ball."""
    g = skin.col("gold")
    i_ball = int(cut * (len(path) - 1))
    ahead = path[i_ball:]
    for p in ahead[::6]:
        cv.glow(p[0], p[1], HIT_R * 2.6, g, 0.05)
    if skin.flat:
        cv.polyline(ahead, skin.col("note_outline"), 0.95, HIT_R * 2)
        cv.polyline(ahead, skin.col("slider_body"), 0.9, (HIT_R - 8) * 2)
    else:
        cv.polyline(ahead, (g[0] * 1.14, g[1] * 1.14, g[2] * 1.1, 1.0), 0.92, HIT_R * 2)
        cv.polyline(ahead, skin.col("slider_core"), 0.86, (HIT_R - SLIDER_RAIL_WIDTH) * 2)

    # The end of a repeating slider: its tail and the reverse arrow.
    end, before = path[-1], path[-4]
    tail = skin.tex("slider_tail")
    if tail is not None:
        cv.texture(tail, end[0], end[1], HIT_R * 0.9, HIT_R * 0.9)
    else:
        cv.ring(end[0], end[1], HIT_R * 0.38, g, 0.6, 2.5)
    dx, dy = before[0] - end[0], before[1] - end[1]
    dl = math.hypot(dx, dy)
    dirx, diry = dx / dl, dy / dl
    arrow = skin.tex("reverse_arrow")
    if arrow is not None:
        s = HIT_R * 0.9
        cv.texture(arrow, end[0], end[1], s, s, angle=math.atan2(diry, dirx))
    else:
        tip = (end[0] + dirx * HIT_R * 0.32, end[1] + diry * HIT_R * 0.32)
        base = (tip[0] - dirx * HIT_R * 0.5, tip[1] - diry * HIT_R * 0.5)
        wing = (-diry * HIT_R * 0.38, dirx * HIT_R * 0.38)
        arrow_col = skin.col("note_outline") if skin.flat else _c(1.6, 1.6, 1.55)
        cv.seg(base[0] + wing[0], base[1] + wing[1], tip[0], tip[1], arrow_col, 1, 6)
        cv.seg(base[0] - wing[0], base[1] - wing[1], tip[0], tip[1], arrow_col, 1, 6)

    # The ball, held: its follow ring is fully open.
    bx, by = path[i_ball]
    br = HIT_R * 0.88
    cv.glow(bx, by, HIT_R * 2.6, g, 0.26)
    ball = skin.tex("slider_ball")
    if ball is not None:
        ts = br * 1.15
        cv.texture(ball, bx, by, ts * 2, ts * 2)
    else:
        cv.disc(bx, by, br, scaled(skin.col("slider_ball") if skin.flat else g, 1.06, 1))
        cv.disc(bx, by, br * 0.45, skin.col("slider_ball_core"))
    cv.ring(bx, by, SLIDER_RAIL_TOLERANCE, (g[0] * 1.25, g[1] * 1.25, g[2] * 1.15, 1.0), 0.55, 2.5)
    return (bx, by)


def _draw_anim(cv: Canvas, skin: Skin, event: str, x: float, y: float, age: float) -> None:
    """One frame of the skin's hit animation for `event`, if it has one."""
    anim = skin.anim(event)
    if anim is None:
        return
    sheet: Image.Image = anim["sheet"]
    try:
        frames = max(int(anim.get("frames", 1)), 1)
        columns = max(int(anim.get("columns", frames)), 1)
        fps, size = float(anim.get("fps", 16)), float(anim.get("size", 200))
    except (TypeError, ValueError):
        return
    rows = math.ceil(frames / columns)
    frame = min(int(age * fps), frames - 1)
    fw, fh = sheet.width // columns, sheet.height // rows
    if fw <= 0 or fh <= 0:
        return
    col, row = frame % columns, frame // columns
    cell = sheet.crop((col * fw, row * fh, (col + 1) * fw, (row + 1) * fh))
    cv.texture(cell, x, y, size, size * fh / fw)


def _hash(n: float) -> float:
    return (math.sin(n * 12.9898) * 43758.5453) % 1


def _draw_hit(cv: Canvas, skin: Skin, f: Field) -> None:
    """The lane-0 parry hit `HIT_AGE` ago: shockwave, sparks and animation."""
    x, y = f.lane_x(ACTIVE_LANE), HIT_Y
    u = HIT_AGE / SHOCKWAVE_DURATION
    r = 20 + (1 - (1 - u) ** 2) * (SHOCKWAVE_RADIUS_PERFECT - 20)
    wave = neon(skin.col("wave_perfect"))
    cv.ring(x, y, r, wave, (1 - u) * wave[3], 2 + 8 * (1 - u))
    cv.ring(x, y, r * 0.8, WHITE, (1 - u) * 0.4, 2)
    # `HitBurst`, in closed form: sparks under friction and gravity.
    spark = skin.col("fx_perfect")
    life, k, grav = 0.45, 2.2, 640.0
    decay = (1 - math.exp(-k * HIT_AGE)) / k
    fade = 1 - HIT_AGE / life
    for i in range(14):
        ang = _hash(i * 1.31 + 7) * TAU
        sp = 360 * lerp(0.45, 1, _hash(i * 2.77 + 3))
        sx = x + math.cos(ang) * sp * decay
        sy = y + math.sin(ang) * sp * decay + grav / k * (HIT_AGE - decay)
        cv.disc(sx, sy, lerp(2, 4.5, _hash(i * 5.19 + 1)) * fade, spark, fade)
    _draw_anim(cv, skin, "parry_hit", x, y, HIT_AGE)


def _draw_player(cv: Canvas, skin: Skin, f: Field) -> None:
    """`player.gd` on the active lane, flashing from the hit."""
    x = f.lane_x(ACTIVE_LANE)
    flash = max(0.0, 1 - HIT_AGE / 0.18)
    fever = 0.6
    cv.disc(x, HIT_Y, 28 + 18 * (1 - flash), _c(1.4, 1.4, 1.4), flash * 0.5)
    body = mix(skin.col("player"), skin.col("player_hot"), fever * 0.85)
    tex = skin.tex("player")
    if tex is not None:
        ps = 64 + 10 * flash
        cv.texture(tex, x, HIT_Y, ps, ps, with_alpha(body, 1))
    cv.glow(x, HIT_Y, 170 + 70 * flash + 55 * fever, body, 0.3 + 0.25 * flash + 0.14 * fever)


def _draw_cursor(cv: Canvas, skin: Skin, history: list[Vec]) -> None:
    """`crosshair.gd`: the trail of the last frames, then the cursor."""
    col = skin.col("cursor")
    for i in range(1, len(history)):
        k = i / len(history)
        a, b = history[i - 1], history[i]
        cv.seg(a[0], a[1], b[0], b[1], col, 0.6 * k * k, 1.5 + 7 * k)
    x, y = history[-1]
    cv.glow(x, y, 150, col, 0.4)
    r = 12 + 3 * PULSE
    tex = skin.tex("cursor")
    if tex is not None:
        ts = (r + 9) * 1.15
        cv.texture(tex, x, y, ts * 2, ts * 2)
    else:
        cv.ring(x, y, r, scaled(col, 1.4), 0.95, 3)
        cv.disc(x, y, 2.5, scaled(col, 1.5, 1))


def _draw_judgement(cv: Canvas, skin: Skin) -> None:
    """`_show_judgement("PERFECT")`: the pack's texture if it has one, else the text."""
    scale = lerp(1.45, 1.0, clamp(HIT_AGE / 0.12, 0, 1))
    cx, cy = W / 2, 616 + 32
    tex = skin.tex("judge_perfect")
    if tex is not None:
        k = min(520 * scale / tex.width, 64 * scale / tex.height)
        cv.texture(tex, cx, cy, tex.width * k, tex.height * k, _c(1.35, 1.35, 1.35), angle=0.03)
    else:
        cv.text(cx, cy, "PERFECT", 52 * scale, skin.col("judge_perfect"), anchor="mm",
                outline=5, outline_color=_c(0, 0, 0, 0.35))
    cv.text(cx, 706, "+3 ms", 14, with_alpha(WHITE, 0.55), anchor="mm", weight=500)


def _rounded_bar(cv: Canvas, x: float, y: float, w: float, h: float, c: Color, a: float) -> None:
    r = h / 2
    cv.rect(x + r, y, w - 2 * r, h, c, a)
    cv.disc(x + r, y + r, r, c, a)
    cv.disc(x + w - r, y + r, r, c, a)


def _draw_hud(cv: Canvas, skin: Skin) -> None:
    """Score and combo top left, HP and accuracy top right (`main.gd`)."""
    caption = with_alpha(WHITE, 0.55)
    shadow = _c(0, 0, 0, 0.4)
    cv.text(26, 16, "SCORE", 13, caption, weight=600)
    cv.text(24, 34, "0412850", 38, WHITE, outline=3, outline_color=shadow)
    cv.text(26, 86, "86x   ×4", 22, neon(skin.col("combo_50"), 1.3), outline=4)

    x0 = W - 24 - HP_BAR_W
    cv.text(x0 + 2, 16, "HP", 13, caption, weight=600)
    track = skin.col("hp_track")
    _rounded_bar(cv, x0, 38, HP_BAR_W, 12, track, track[3])
    frac = 0.82
    hp_tex = skin.tex("hp_fill")
    if hp_tex is not None:
        cv.texture(hp_tex, x0 + HP_BAR_W * frac / 2, 44, HP_BAR_W * frac, 12)
    else:
        fill = skin.col("hp_full")
        cv.glow(x0 + HP_BAR_W * frac / 2, 44, HP_BAR_W * frac + 30, fill, 0.35, h=40)
        _rounded_bar(cv, x0, 38, HP_BAR_W * frac, 12, fill, 1)
    cv.text(W - 24, 60, "99.21%", 20, WHITE, anchor="ra", outline=3, outline_color=shadow)


def _bloom(img: Image.Image) -> Image.Image:
    """Stands in for the game's HDR glow: bright pixels bleed light around them."""
    arr = np.asarray(img.convert("RGB"), np.float32) / 255
    bright = np.clip((arr.max(axis=2, keepdims=True) - 0.6) / 0.4, 0, 1) * arr
    src = Image.fromarray((bright * 255).astype(np.uint8), "RGB")
    glow = np.zeros_like(arr)
    for radius, weight in ((3, 0.5), (10, 0.45), (28, 0.35)):
        glow += np.asarray(src.filter(ImageFilter.GaussianBlur(radius)), np.float32) / 255 * weight
    out = 1 - (1 - arr) * (1 - np.clip(glow, 0, 1))  # screen blend
    return Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8), "RGB")


def render(files: dict[str, bytes]) -> Image.Image:
    """The gameplay preview of a skin, from its files (as read by `build.read_archive`)."""
    skin = Skin(files)
    cv = Canvas(skin.tex("glow") or default_glow())
    f = Field()

    _draw_background(cv, skin)
    _draw_foreground(cv, skin, front=False)
    for i in range(3):
        _draw_lane(cv, skin, f, i)
    flash = max(0.0, 1 - HIT_AGE * 4.5)
    _draw_hit_line(cv, skin, f, flash, neon(skin.col("fx_perfect"), 1.25))

    # Lane notes on their way down, a hold being held on the middle lane.
    _draw_hold(cv, skin, f, 1, tail_progress=0.62)
    _lane_note(cv, skin, f, 1, 0.22, "parry")
    _lane_note(cv, skin, f, 0, 0.52, "parry")
    _lane_note(cv, skin, f, 2, 0.30, "parry")
    _lane_note(cv, skin, f, 2, 0.74, "dodge")

    # A click circle closing in on the left, the next one fading in.
    first, second = (205.0, 250.0), (300.0, 105.0)
    _aim_path(cv, skin, first, second, 0.9)
    _aim_circle(cv, skin, *second, HIT_R + 0.85 * (CLICK_RING_START - HIT_R), 0.35, 2)
    _aim_circle(cv, skin, *first, HIT_R + 0.32 * (CLICK_RING_START - HIT_R), 1.0, 1)

    # A slider on the right, the cursor following its ball.
    path = _bezier((1000.0, 140.0), (1215.0, 175.0), (1120.0, 420.0))
    cut = 0.42
    ball = _draw_slider(cv, skin, path, cut)

    _draw_hit(cv, skin, f)
    _draw_player(cv, skin, f)
    _draw_foreground(cv, skin, front=True)
    _draw_judgement(cv, skin)
    _draw_hud(cv, skin)
    start = int((cut - 0.2) * (len(path) - 1))
    _draw_cursor(cv, skin, path[start : int(cut * (len(path) - 1))] + [ball])

    return _bloom(cv.img.resize(OUT_SIZE, Image.LANCZOS))


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument(
        "--force", action="store_true",
        help="also render packs that ship their own preview.png (to compare)",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    packs, errors = load_packs()
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    for pack in packs:
        if pack.preview and not args.force:
            continue
        dest = args.out / f"{pack.id}.preview.png"
        render(pack.files).save(dest, optimize=True)
        print(f"Rendered {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
