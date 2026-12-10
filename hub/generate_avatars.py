"""Generate 5 high-craft 90-frame Matrix AvatarSets for M5Stack StackChan
(`stackchan-mcp` Phase 4.5 `load_avatar_set`).

Styles:
  1. neon  - 霓虹星际 (deep OLED dark + glowing cyan/gold anime eyes)
  2. cat   - 萌宠小猫 (cozy cocoa + kitty ears, whiskers, pink nose, ω mouth)
  3. cyber - 赛博机甲 (tactical HUD visor eyes + digital EQ voice bars)
  4. pixel - 复古像素 (crisp native 40x30 8-bit retro Tamagotchi pixel art)
  5. cream - 奶油布丁 (bright Japanese milk-tea pastel + espresso button eyes)

Layout (matches `avatar_set.h`):
  - Dimensions: 160x120 RGB565 little-endian (38,400 bytes/frame)
  - Faces  (6): idle, happy, thinking, sad, surprised, embarrassed
  - Eyes   (3): open, half, closed
  - Mouths (5): closed, half, open, e, u
  - Matrix order: idx = face * 15 + eyes * 5 + mouth  (90 frames = 3,456,000 bytes)
"""

from __future__ import annotations

import argparse
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

OUT_DIR = Path(__file__).resolve().parent / ("avatars")
THEMES_DIR = OUT_DIR / "themes"
W, H = 640, 480  # 4x supersampled canvas for smooth anti-aliased themes
TARGET_W, TARGET_H = 160, 120

FACES = ["idle", "happy", "thinking", "sad", "surprised", "embarrassed"]
EYES = ["open", "half", "closed"]
MOUTHS = ["closed", "half", "open", "e", "u"]

THEME_META = {
    "neon":  "霓虹星际",
    "cat":   "萌宠小猫",
    "cyber": "赛博机甲",
    "pixel": "复古像素",
    "cream": "奶油布丁",
}


# ---------------------------------------------------------------------------
# Shared Helpers
# ---------------------------------------------------------------------------

def make_glow_bg(bg_rgb: tuple[int, int, int], tint: tuple[int, int, int], alpha: int = 30) -> Image.Image:
    img = Image.new("RGBA", (W, H), (*bg_rgb, 255))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(glow)
    d.ellipse((60, 30, W - 60, H - 30), fill=(*tint, alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(70))
    return Image.alpha_composite(img, glow)


def draw_blush(
    img: Image.Image,
    color: tuple[int, int, int],
    alpha: int,
    hatch: bool = False,
    y_top: int = 265,
    cx_off: int = 135,
    hatch_color: tuple[int, int, int, int] = (255, 130, 165, 220),
) -> Image.Image:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for cx in (cx_off, W - cx_off):
        d.ellipse((cx - 58, y_top, cx + 58, y_top + 60), fill=(*color, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(22))
    out = Image.alpha_composite(img, layer)
    if hatch:
        hd = ImageDraw.Draw(out)
        for cx in (cx_off, W - cx_off):
            for dx in (-26, 0, 26):
                hd.line(
                    [(cx + dx - 8, y_top + 47), (cx + dx + 10, y_top + 13)],
                    fill=hatch_color,
                    width=7,
                )
    return out


def draw_sparkle(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int, color: tuple[int, int, int, int]) -> None:
    pts = [
        (cx, cy - r),
        (cx + r * 0.28, cy - r * 0.28),
        (cx + r, cy),
        (cx + r * 0.28, cy + r * 0.28),
        (cx, cy + r),
        (cx - r * 0.28, cy + r * 0.28),
        (cx - r, cy),
        (cx - r * 0.28, cy - r * 0.28),
    ]
    d.polygon(pts, fill=color)


def draw_glow_shape(
    img: Image.Image,
    draw_fn,
    glow_color: tuple[int, int, int],
    glow_alpha: int = 120,
    blur: int = 16,
) -> Image.Image:
    glow_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(glow_layer), (*glow_color, glow_alpha))
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(blur))
    out = Image.alpha_composite(img, glow_layer)
    fg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(fg), None)
    return Image.alpha_composite(out, fg)


def draw_teardrop(d: ImageDraw.ImageDraw, tx: int, ty: int, color: tuple[int, int, int, int], scale: float = 1.0) -> None:
    r = int(16 * scale)
    d.polygon([(tx, ty - int(26 * scale)), (tx - r, ty + int(6 * scale)), (tx + r, ty + int(6 * scale))], fill=color)
    d.ellipse((tx - r, ty - int(6 * scale), tx + r, ty + int(24 * scale)), fill=color)
    d.ellipse((tx - int(7 * scale), ty + int(2 * scale), tx - int(1 * scale), ty + int(10 * scale)), fill=(255, 255, 255, 230))


# ===========================================================================
# THEME 1: NEON (霓虹星际)
# ===========================================================================

def _neon_eyes(img: Image.Image, face: str, eye_state: str) -> Image.Image:
    themes = {
        "idle":        ((232, 250, 255), (70, 225, 255)),
        "happy":       ((255, 250, 225), (255, 200, 80)),
        "thinking":    ((225, 232, 255), (130, 155, 255)),
        "sad":         ((205, 235, 255), (85, 175, 255)),
        "surprised":   ((245, 252, 255), (90, 235, 255)),
        "embarrassed": ((255, 235, 245), (255, 130, 185)),
    }
    fg_rgb, glow_rgb = themes[face]
    left_cx, right_cx = 205, W - 205
    cy = 205
    pupil_dx, pupil_dy = (14, -10) if face == "thinking" else ((0, 10) if face == "sad" else (0, 0))

    def _draw_all(d: ImageDraw.ImageDraw, override_color: tuple[int, int, int, int] | None) -> None:
        col = override_color or (*fg_rgb, 255)
        is_fg = override_color is None
        for cx in (left_cx, right_cx):
            if eye_state == "closed":
                if face in ("happy", "embarrassed"):
                    d.arc((cx - 52, cy - 22, cx + 52, cy + 52), start=200, end=340, fill=col, width=18)
                elif face == "sad":
                    d.arc((cx - 48, cy - 34, cx + 48, cy + 30), start=20, end=160, fill=col, width=16)
                else:
                    d.arc((cx - 50, cy - 10, cx + 50, cy + 44), start=200, end=340, fill=col, width=16)
                continue
            if face == "happy" and eye_state == "open":
                d.arc((cx - 56, cy - 36, cx + 56, cy + 58), start=195, end=345, fill=col, width=22)
                continue
            if face == "happy" and eye_state == "half":
                d.arc((cx - 54, cy - 26, cx + 54, cy + 54), start=200, end=340, fill=col, width=20)
                continue

            rx, ry = (56, 64) if face == "surprised" else ((46, 52) if face == "sad" else (48, 56))
            x0, y0 = cx - rx + pupil_dx, cy - ry + pupil_dy
            x1, y1 = cx + rx + pupil_dx, cy + ry + pupil_dy
            if eye_state == "half":
                d.pieslice((x0, y0, x1, y1), start=0, end=180, fill=col)
                d.rounded_rectangle((x0 - 2, cy - 6 + pupil_dy, x1 + 2, cy + 12 + pupil_dy), radius=8, fill=col)
            else:
                d.ellipse((x0, y0, x1, y1), fill=col)
                if is_fg:
                    if face == "surprised":
                        d.ellipse((cx - 20, cy - 20, cx + 20, cy + 20), fill=(18, 30, 52, 255))
                        d.ellipse((cx - 10, cy - 12, cx + 4, cy + 2), fill=(255, 255, 255, 255))
                    else:
                        d.ellipse((x0 + 18, y0 + 16, x0 + 44, y0 + 42), fill=(255, 255, 255, 255))
                        d.ellipse((x1 - 30, y1 - 34, x1 - 16, y1 - 20), fill=(255, 255, 255, 220))
                        if face == "sad":
                            d.arc((x0 + 10, y0 + 14, x1 - 10, y1 - 8), start=30, end=150, fill=(255, 255, 255, 210), width=7)

    return draw_glow_shape(img, _draw_all, glow_rgb, glow_alpha=125, blur=18)


def _neon_accents(img: Image.Image, face: str) -> Image.Image:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    left_cx, right_cx = 205, W - 205
    if face == "happy":
        draw_sparkle(d, 108, 122, 22, (255, 224, 110, 240))
        draw_sparkle(d, W - 105, 112, 28, (255, 224, 110, 240))
        draw_sparkle(d, W - 142, 152, 14, (255, 240, 175, 210))
    elif face == "thinking":
        d.line([(left_cx - 38, 114), (left_cx + 42, 120)], fill=(195, 210, 255, 235), width=12)
        d.arc((right_cx - 42, 88, right_cx + 50, 144), start=200, end=340, fill=(195, 210, 255, 235), width=12)
        d.ellipse((W - 118, 104, W - 102, 120), fill=(175, 195, 255, 200))
        d.ellipse((W - 96, 78, W - 74, 100), fill=(185, 205, 255, 220))
        d.ellipse((W - 72, 46, W - 40, 78), fill=(205, 220, 255, 240))
    elif face == "sad":
        d.line([(left_cx - 46, 136), (left_cx + 36, 114)], fill=(165, 215, 255, 235), width=12)
        d.line([(right_cx - 36, 114), (right_cx + 46, 136)], fill=(165, 215, 255, 235), width=12)
        draw_teardrop(d, right_cx + 54, 276, (120, 210, 255, 230))
    elif face == "surprised":
        d.arc((left_cx - 44, 86, left_cx + 44, 140), start=200, end=340, fill=(220, 248, 255, 240), width=12)
        d.arc((right_cx - 44, 86, right_cx + 44, 140), start=200, end=340, fill=(220, 248, 255, 240), width=12)
        d.rounded_rectangle((W - 92, 66, W - 74, 120), radius=8, fill=(255, 220, 95, 245))
        d.ellipse((W - 93, 130, W - 73, 150), fill=(255, 220, 95, 245))
    elif face == "embarrassed":
        d.line([(left_cx - 40, 134), (left_cx + 34, 118)], fill=(255, 195, 220, 230), width=11)
        d.line([(right_cx - 34, 118), (right_cx + 40, 134)], fill=(255, 195, 220, 230), width=11)
        draw_teardrop(d, W - 96, 132, (135, 220, 255, 235), scale=1.12)
    return Image.alpha_composite(img, layer)


def _neon_mouth(img: Image.Image, face: str, mouth_state: str) -> Image.Image:
    cx, cy = W // 2, 336
    line_colors = {
        "idle":        ((228, 248, 255), (70, 215, 255)),
        "happy":       ((255, 248, 225), (255, 190, 80)),
        "thinking":    ((220, 230, 255), (130, 155, 255)),
        "sad":         ((200, 232, 255), (85, 170, 255)),
        "surprised":   ((240, 252, 255), (90, 230, 255)),
        "embarrassed": ((255, 228, 240), (255, 130, 185)),
    }
    fg_rgb, glow_rgb = line_colors[face]

    def _draw_m(d: ImageDraw.ImageDraw, override_color: tuple[int, int, int, int] | None) -> None:
        col = override_color or (*fg_rgb, 255)
        is_fg = override_color is None
        cavity = override_color or (235, 92, 128, 255)
        tongue = (255, 155, 178, 255)
        if mouth_state == "closed":
            if face == "idle":
                d.arc((cx - 42, cy - 30, cx + 42, cy + 26), start=20, end=160, fill=col, width=13)
            elif face == "happy":
                d.chord((cx - 52, cy - 28, cx + 52, cy + 42), start=0, end=180, fill=cavity, outline=col, width=10)
                if is_fg:
                    d.ellipse((cx - 26, cy + 12, cx + 26, cy + 38), fill=tongue)
            elif face == "thinking":
                d.line([(cx - 28, cy + 6), (cx + 28, cy - 2)], fill=col, width=12)
            elif face == "sad":
                d.arc((cx - 34, cy - 4, cx + 34, cy + 44), start=205, end=335, fill=col, width=12)
            elif face == "surprised":
                d.ellipse((cx - 22, cy - 14, cx + 22, cy + 34), fill=cavity, outline=col, width=10)
            elif face == "embarrassed":
                d.arc((cx - 38, cy - 14, cx + 2, cy + 22), start=20, end=165, fill=col, width=11)
                d.arc((cx - 2, cy - 14, cx + 38, cy + 22), start=15, end=160, fill=col, width=11)
        elif mouth_state == "half":
            d.rounded_rectangle((cx - 36, cy - 8, cx + 36, cy + 24), radius=16, fill=cavity, outline=col, width=9)
        elif mouth_state == "open":
            d.chord((cx - 46, cy - 22, cx + 46, cy + 48), start=0, end=180, fill=cavity, outline=col, width=10)
            if is_fg:
                d.ellipse((cx - 24, cy + 16, cx + 24, cy + 42), fill=tongue)
        elif mouth_state == "e":
            d.rounded_rectangle((cx - 52, cy - 10, cx + 52, cy + 22), radius=16, fill=cavity, outline=col, width=9)
        elif mouth_state == "u":
            d.ellipse((cx - 24, cy - 14, cx + 24, cy + 34), fill=cavity, outline=col, width=10)

    return draw_glow_shape(img, _draw_m, glow_rgb, glow_alpha=95, blur=12)


def render_neon(face: str, eye_state: str, mouth_state: str) -> Image.Image:
    tints = {
        "idle":        (45, 160, 210),
        "happy":       (220, 165, 65),
        "thinking":    (105, 115, 225),
        "sad":         (55, 120, 210),
        "surprised":   (60, 195, 220),
        "embarrassed": (225, 95, 150),
    }
    img = make_glow_bg((10, 14, 24), tints[face], alpha=28)
    blush_cfg = {
        "idle":        ((255, 110, 150), 95,  False),
        "happy":       ((255, 105, 145), 145, False),
        "thinking":    ((165, 130, 240), 70,  False),
        "sad":         ((120, 150, 235), 60,  False),
        "surprised":   ((255, 135, 140), 105, False),
        "embarrassed": ((255, 85,  135), 185, True),
    }
    b_col, b_alpha, b_hatch = blush_cfg[face]
    img = draw_blush(img, b_col, b_alpha, hatch=b_hatch)
    img = _neon_eyes(img, face, eye_state)
    img = _neon_accents(img, face)
    img = _neon_mouth(img, face, mouth_state)
    return img.convert("RGB")


# ===========================================================================
# THEME 2: CAT (萌宠小猫 - Cozy Ginger Tabby)
# ===========================================================================

def render_cat(face: str, eye_state: str, mouth_state: str) -> Image.Image:
    # Warm ginger-cream fur base!
    bg_tints = {
        "idle":        (255, 200, 120),
        "happy":       (255, 215, 110),
        "thinking":    (235, 195, 145),
        "sad":         (195, 185, 215),
        "surprised":   (255, 210, 135),
        "embarrassed": (255, 175, 175),
    }
    img = make_glow_bg((42, 28, 22), bg_tints[face], alpha=48)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    fur_outer = (242, 168, 92, 255)
    fur_inner = (255, 178, 188, 255)
    stripe_col = (196, 118, 52, 185)

    # Top cute cat ears (subtle mood tilt!)
    ear_drop = 22 if face == "sad" else (-8 if face == "surprised" else 0)
    # Left ear
    d.polygon([(46, 115 + ear_drop), (78, 12 + ear_drop), (178, 76)], fill=fur_outer)
    d.polygon([(70, 98 + ear_drop), (88, 36 + ear_drop), (154, 78)], fill=fur_inner)
    # Right ear
    d.polygon([(W - 46, 115 + ear_drop), (W - 78, 12 + ear_drop), (W - 178, 76)], fill=fur_outer)
    d.polygon([(W - 70, 98 + ear_drop), (W - 88, 36 + ear_drop), (W - 154, 78)], fill=fur_inner)

    # Classic tabby forehead stripes (three little warm stripes)
    d.rounded_rectangle((W // 2 - 10, 16, W // 2 + 10, 82), radius=10, fill=stripe_col)
    d.rounded_rectangle((W // 2 - 48, 22, W // 2 - 30, 72), radius=9, fill=stripe_col)
    d.rounded_rectangle((W // 2 + 30, 22, W // 2 + 48, 72), radius=9, fill=stripe_col)

    img = Image.alpha_composite(img, layer)

    # Cheek blush (soft rosy glow, keep clear of whiskers)
    b_alpha = 205 if face == "embarrassed" else (145 if face == "happy" else 95)
    img = draw_blush(img, (255, 118, 148), b_alpha, hatch=False, y_top=274, cx_off=152)

    # Cat eyes
    eye_colors = {
        "idle":        ((255, 224, 118), (255, 185, 65)),
        "happy":       ((255, 232, 135), (255, 200, 70)),
        "thinking":    ((175, 238, 198), (95, 215, 150)),
        "sad":         ((178, 224, 255), (105, 180, 255)),
        "surprised":   ((155, 245, 185), (75, 230, 135)),
        "embarrassed": ((255, 212, 175), (255, 150, 155)),
    }
    iris_rgb, glow_rgb = eye_colors[face]
    left_cx, right_cx, cy = 198, W - 198, 218
    dx, dy = (12, -8) if face == "thinking" else ((0, 8) if face == "sad" else (0, 0))

    def _draw_cat_eyes(ed: ImageDraw.ImageDraw, override: tuple[int, int, int, int] | None) -> None:
        col = override or (*iris_rgb, 255)
        is_fg = override is None
        line_col = override or (255, 240, 220, 255)
        for cx in (left_cx, right_cx):
            if eye_state == "closed" or (face == "happy" and eye_state in ("open", "half")):
                if face == "sad" and eye_state == "closed":
                    ed.arc((cx - 50, cy - 28, cx + 50, cy + 32), start=20, end=160, fill=line_col, width=16)
                else:
                    w_arc = 20 if face == "happy" else 16
                    ed.arc((cx - 54, cy - 32, cx + 54, cy + 52), start=195, end=345, fill=line_col, width=w_arc)
                continue

            rx, ry = (58, 62) if face == "surprised" else (52, 56)
            x0, y0 = cx - rx + dx, cy - ry + dy
            x1, y1 = cx + rx + dx, cy + ry + dy
            if eye_state == "half":
                ed.pieslice((x0, y0, x1, y1), start=0, end=180, fill=col)
                ed.rounded_rectangle((x0 - 4, cy - 8 + dy, x1 + 4, cy + 12 + dy), radius=8, fill=line_col)
                if is_fg:
                    # Half-visible slit pupil
                    ed.pieslice((cx - 16 + dx, cy - 26 + dy, cx + 16 + dx, cy + 38 + dy), start=0, end=180, fill=(32, 22, 18, 255))
            else:
                ed.ellipse((x0, y0, x1, y1), fill=col)
                if is_fg:
                    # Feline dark pupil (wider round when excited/surprised, cute almond otherwise)
                    prx = 14 if face == "surprised" else 22
                    pry = 38 if face == "surprised" else 36
                    ed.ellipse((cx - prx + dx, cy - pry + dy, cx + prx + dx, cy + pry + dy), fill=(28, 20, 18, 255))
                    # Big shiny kitty catchlights
                    ed.ellipse((x0 + 18, y0 + 14, x0 + 46, y0 + 42), fill=(255, 255, 255, 255))
                    ed.ellipse((x1 - 30, y1 - 30, x1 - 16, y1 - 16), fill=(255, 255, 255, 220))

    img = draw_glow_shape(img, _draw_cat_eyes, glow_rgb, glow_alpha=95, blur=16)

    # Nose, whiskers, accents & kitty mouth
    fg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    # Cute pink triangle kitty nose
    nx, ny = W // 2, 286
    fd.polygon([(nx - 18, ny - 10), (nx + 18, ny - 10), (nx, ny + 12)], fill=(255, 148, 174, 255))
    fd.ellipse((nx - 8, ny - 9, nx - 1, ny - 2), fill=(255, 225, 232, 220))

    # Whiskers (3 each side)
    wh_col = (245, 220, 195, 210)
    for sign in (-1, 1):
        bx = W // 2 + sign * 170
        fd.line([(bx, 276), (bx + sign * 96, 260)], fill=wh_col, width=7)
        fd.line([(bx + sign * 4, 298), (bx + sign * 102, 298)], fill=wh_col, width=7)
        fd.line([(bx, 320), (bx + sign * 94, 336)], fill=wh_col, width=7)

    # Mood accents
    if face == "happy":
        draw_sparkle(fd, 128, 134, 20, (255, 228, 115, 240))
        draw_sparkle(fd, W - 122, 128, 24, (255, 228, 115, 240))
    elif face == "thinking":
        fd.ellipse((W - 115, 140, W - 98, 157), fill=(255, 235, 200, 210))
        fd.ellipse((W - 92, 112, W - 68, 136), fill=(255, 235, 200, 230))
    elif face == "sad":
        draw_teardrop(fd, right_cx + 52, 284, (125, 212, 255, 235))
    elif face == "surprised":
        fd.rounded_rectangle((W - 110, 118, W - 94, 162), radius=6, fill=(255, 225, 95, 245))
        fd.ellipse((W - 111, 170, W - 93, 188), fill=(255, 225, 95, 245))
    elif face == "embarrassed":
        draw_teardrop(fd, W - 104, 156, (140, 222, 255, 235))

    # Signature kitty mouth below nose
    mcx, mcy = W // 2, 324
    mcol = (255, 238, 220, 255)
    cavity = (232, 92, 126, 255)
    tongue = (255, 162, 184, 255)

    # Vertical philtrum stem connecting nose to mouth when closed
    if mouth_state == "closed":
        fd.line([(nx, ny + 10), (nx, mcy + 6)], fill=mcol, width=8)
        if face == "sad":
            fd.arc((mcx - 36, mcy + 4, mcx + 36, mcy + 48), start=205, end=335, fill=mcol, width=10)
        elif face == "surprised":
            fd.ellipse((mcx - 20, mcy + 2, mcx + 20, mcy + 44), fill=cavity, outline=mcol, width=9)
        elif face == "happy":
            # Joyful kitty ω + open pink smile
            fd.chord((mcx - 42, mcy + 2, mcx + 42, mcy + 64), start=0, end=180, fill=cavity, outline=mcol, width=9)
            fd.ellipse((mcx - 20, mcy + 34, mcx + 20, mcy + 58), fill=tongue)
            fd.arc((mcx - 44, mcy - 14, mcx + 2, mcy + 24), start=15, end=165, fill=mcol, width=10)
            fd.arc((mcx - 2, mcy - 14, mcx + 44, mcy + 24), start=15, end=165, fill=mcol, width=10)
        else:
            # Classic cute :3 / ω kitty smile
            fd.arc((mcx - 44, mcy - 14, mcx + 2, mcy + 24), start=15, end=165, fill=mcol, width=10)
            fd.arc((mcx - 2, mcy - 14, mcx + 44, mcy + 24), start=15, end=165, fill=mcol, width=10)
    elif mouth_state == "half":
        fd.rounded_rectangle((mcx - 34, mcy + 2, mcx + 34, mcy + 34), radius=15, fill=cavity, outline=mcol, width=8)
    elif mouth_state == "open":
        fd.chord((mcx - 44, mcy - 8, mcx + 44, mcy + 64), start=0, end=180, fill=cavity, outline=mcol, width=9)
        fd.ellipse((mcx - 22, mcy + 30, mcx + 22, mcy + 56), fill=tongue)
    elif mouth_state == "e":
        fd.rounded_rectangle((mcx - 48, mcy, mcx + 48, mcy + 32), radius=15, fill=cavity, outline=mcol, width=8)
    elif mouth_state == "u":
        fd.ellipse((mcx - 22, mcy, mcx + 22, mcy + 46), fill=cavity, outline=mcol, width=9)

    img = Image.alpha_composite(img, fg)
    return img.convert("RGB")


# ===========================================================================
# THEME 3: CYBER (赛博机甲 - Tactical Mecha HUD)
# ===========================================================================

def render_cyber(face: str, eye_state: str, mouth_state: str) -> Image.Image:
    palette = {
        "idle":        ((0, 238, 255),  (0, 165, 220)),
        "happy":       ((55, 255, 175), (20, 200, 130)),
        "thinking":    ((145, 155, 255),(95, 110, 240)),
        "sad":         ((95, 175, 255), (45, 120, 220)),
        "surprised":   ((255, 210, 55), (245, 150, 20)),
        "embarrassed": ((255, 95, 180), (220, 55, 145)),
    }
    fg_rgb, glow_rgb = palette[face]
    img = make_glow_bg((7, 11, 17), glow_rgb, alpha=26)

    # Subtle HUD scanlines + corner brackets
    hud = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hud)
    for y in range(0, H, 12):
        hd.line([(0, y), (W, y)], fill=(*fg_rgb, 14), width=2)

    # Corner tactical brackets
    bcol = (*fg_rgb, 130)
    m = 28
    bl = 46
    bw = 7
    # TL
    hd.line([(m, m + bl), (m, m), (m + bl, m)], fill=bcol, width=bw)
    # TR
    hd.line([(W - m - bl, m), (W - m, m), (W - m, m + bl)], fill=bcol, width=bw)
    # BL
    hd.line([(m, H - m - bl), (m, H - m), (m + bl, H - m)], fill=bcol, width=bw)
    # BR
    hd.line([(W - m - bl, H - m), (W - m, H - m), (W - m, H - m - bl)], fill=bcol, width=bw)

    # Top tiny telemetry bar
    hd.rounded_rectangle((W // 2 - 70, 28, W // 2 + 70, 38), radius=4, fill=(*fg_rgb, 85))
    img = Image.alpha_composite(img, hud)

    # Cyber visor eyes
    left_cx, right_cx, cy = 200, W - 200, 206

    def _draw_visor(d: ImageDraw.ImageDraw, override: tuple[int, int, int, int] | None) -> None:
        col = override or (*fg_rgb, 255)
        is_fg = override is None
        for side, cx in ((-1, left_cx), (1, right_cx)):
            if eye_state == "closed":
                d.rounded_rectangle((cx - 64, cy - 8, cx + 64, cy + 8), radius=6, fill=col)
                continue
            if face == "happy":
                # Sharp glowing neon chevrons ^ ^
                pts = [(cx - 58, cy + 28), (cx, cy - 34), (cx + 58, cy + 28)]
                d.line(pts, fill=col, width=22 if eye_state == "open" else 16, joint="curve")
                continue

            if eye_state == "half":
                # Narrow tactical squint bar
                d.rounded_rectangle((cx - 62, cy - 16, cx + 62, cy + 22), radius=12, fill=col)
                if is_fg:
                    d.rounded_rectangle((cx - 46, cy - 6, cx + 46, cy + 4), radius=4, fill=(255, 255, 255, 160))
                continue

            # Open state per mood
            if face == "surprised":
                # Hexagonal alert aperture
                r = 62
                pts = [(cx - r, cy), (cx - r // 2, cy - r + 8), (cx + r // 2, cy - r + 8),
                       (cx + r, cy), (cx + r // 2, cy + r - 8), (cx - r // 2, cy + r - 8)]
                d.polygon(pts, fill=col)
                if is_fg:
                    d.ellipse((cx - 22, cy - 22, cx + 22, cy + 22), fill=(10, 15, 24, 255))
                    d.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), fill=(255, 255, 255, 255))
            elif face == "sad":
                # Down-angled visor trapezoid
                if side == -1:
                    pts = [(cx - 62, cy - 18), (cx + 58, cy - 42), (cx + 58, cy + 36), (cx - 62, cy + 36)]
                else:
                    pts = [(cx - 58, cy - 42), (cx + 62, cy - 18), (cx + 62, cy + 36), (cx - 58, cy + 36)]
                d.polygon(pts, fill=col)
            elif face == "thinking":
                # Asymmetric analytical visor (left sleek, right tall scan)
                h_half = 26 if side == -1 else 48
                d.rounded_rectangle((cx - 60, cy - h_half, cx + 60, cy + h_half), radius=18, fill=col)
                if is_fg:
                    d.rounded_rectangle((cx - 42, cy - h_half + 10, cx + 42, cy - h_half + 20), radius=4, fill=(255, 255, 255, 180))
            else:
                # Sleek Cozmo/EVA beveled glowing rectangle
                d.rounded_rectangle((cx - 62, cy - 48, cx + 62, cy + 48), radius=24, fill=col)
                if is_fg:
                    d.rounded_rectangle((cx - 44, cy - 34, cx + 44, cy - 20), radius=6, fill=(255, 255, 255, 190))
                    # Subtle inner visor grid slice
                    d.line([(cx - 58, cy + 6), (cx + 58, cy + 6)], fill=(12, 20, 32, 95), width=5)

    img = draw_glow_shape(img, _draw_visor, glow_rgb, glow_alpha=140, blur=20)

    # Cyber blush/accents
    acc = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(acc)
    if face == "embarrassed":
        for cx in (132, W - 132):
            for dx in (-26, 0, 26):
                ad.line([(cx + dx - 8, 305), (cx + dx + 8, 272)], fill=(255, 105, 190, 235), width=8)
    elif face == "thinking":
        for idx, bx in enumerate((W - 148, W - 116, W - 84)):
            ad.rounded_rectangle((bx, 88, bx + 20, 108), radius=4, fill=(*fg_rgb, 150 + idx * 45))
    elif face == "surprised":
        # Warning triangle top-right
        ad.polygon([(W - 100, 62), (W - 132, 118), (W - 68, 118)], outline=(255, 215, 65, 245), width=7)
        ad.line([(W - 100, 80), (W - 100, 100)], fill=(255, 215, 65, 245), width=7)
        ad.ellipse((W - 104, 105, W - 96, 113), fill=(255, 215, 65, 245))
    elif face == "sad":
        # Digital blue drop bars under right eye
        ad.rounded_rectangle((right_cx + 38, 260, right_cx + 52, 294), radius=5, fill=(95, 185, 255, 230))
        ad.rounded_rectangle((right_cx + 38, 304, right_cx + 52, 318), radius=5, fill=(95, 185, 255, 175))
    img = Image.alpha_composite(img, acc)

    # Cyber digital EQ / voice visualizer mouth (7 glowing vertical segments!)
    eq_profiles = {
        "closed": [6, 6, 6, 6, 6, 6, 6],
        "half":   [10, 22, 34, 40, 34, 22, 10],
        "open":   [18, 42, 62, 74, 62, 42, 18],
        "e":      [28, 38, 30, 26, 30, 38, 28],
        "u":      [8, 16, 48, 66, 48, 16, 8],
    }
    bars = eq_profiles[mouth_state]
    mcx, mcy = W // 2, 348

    def _draw_eq(d: ImageDraw.ImageDraw, override: tuple[int, int, int, int] | None) -> None:
        col = override or (*fg_rgb, 255)
        if mouth_state == "closed":
            if face == "happy":
                d.arc((mcx - 62, mcy - 36, mcx + 62, mcy + 26), start=15, end=165, fill=col, width=13)
            elif face == "sad":
                d.arc((mcx - 52, mcy - 6, mcx + 52, mcy + 46), start=200, end=340, fill=col, width=12)
            else:
                # Sleek segmented idle baseline
                for i in range(7):
                    bx = mcx + (i - 3) * 28
                    d.rounded_rectangle((bx - 9, mcy - 6, bx + 9, mcy + 6), radius=5, fill=col)
        else:
            for i, bh in enumerate(bars):
                bx = mcx + (i - 3) * 28
                d.rounded_rectangle((bx - 9, mcy - bh // 2, bx + 9, mcy + bh // 2), radius=7, fill=col)

    img = draw_glow_shape(img, _draw_eq, glow_rgb, glow_alpha=125, blur=14)
    return img.convert("RGB")


# ===========================================================================
# THEME 4: PIXEL (复古像素 - Crisp 40x30 8-bit Handheld)
# ===========================================================================

def render_pixel(face: str, eye_state: str, mouth_state: str) -> Image.Image:
    pw, ph = 40, 30
    im = Image.new("RGB", (pw, ph), (18, 22, 44))
    px = im.load()

    def rect(x: int, y: int, w: int, h: int, col: tuple[int, int, int]) -> None:
        for yy in range(max(0, y), min(ph, y + h)):
            for xx in range(max(0, x), min(pw, x + w)):
                px[xx, yy] = col

    def plot(pts: list[tuple[int, int]], col: tuple[int, int, int]) -> None:
        for x, y in pts:
            if 0 <= x < pw and 0 <= y < ph:
                px[x, y] = col

    # Subtle 1px retro CRT border
    border = (42, 54, 96)
    rect(0, 0, pw, 1, border)
    rect(0, ph - 1, pw, 1, border)
    rect(0, 0, 1, ph, border)
    rect(pw - 1, 0, 1, ph, border)

    # Mood color themes
    eye_col = {
        "idle":        (120, 245, 255),
        "happy":       (255, 232, 92),
        "thinking":    (185, 195, 255),
        "sad":         (110, 195, 255),
        "surprised":   (255, 245, 130),
        "embarrassed": (255, 165, 210),
    }[face]
    white = (255, 255, 255)
    dark = (18, 22, 44)
    pink = (255, 115, 160)
    red_m = (235, 85, 120)

    # Pixel cheeks
    cheek_col = (255, 88, 145) if face == "embarrassed" else (235, 110, 155)
    if face != "sad":
        rect(6, 17, 4, 2, cheek_col)
        rect(30, 17, 4, 2, cheek_col)
        if face == "embarrassed":
            rect(5, 17, 6, 2, cheek_col)
            rect(29, 17, 6, 2, cheek_col)

    # Pixel eyes centered at x=12, x=27, y=12
    dx = 1 if face == "thinking" else 0
    dy = -1 if face == "thinking" else (1 if face == "sad" else 0)

    for cx in (12, 27):
        if eye_state == "closed":
            if face in ("happy", "embarrassed"):
                plot([(cx - 3, 13), (cx - 2, 12), (cx - 1, 11), (cx, 11), (cx + 1, 11), (cx + 2, 12), (cx + 3, 13)], eye_col)
            else:
                rect(cx - 3, 13, 7, 1, eye_col)
        elif face == "happy":
            # Joyful pixel ^ ^
            plot([(cx - 3, 14), (cx - 2, 13), (cx - 1, 12), (cx, 11), (cx + 1, 12), (cx + 2, 13), (cx + 3, 14)], eye_col)
            if eye_state == "open":
                plot([(cx - 2, 12), (cx - 1, 11), (cx, 10), (cx + 1, 11), (cx + 2, 12)], white)
        elif eye_state == "half":
            rect(cx - 3 + dx, 12 + dy, 6, 3, eye_col)
            rect(cx - 3 + dx, 12 + dy, 6, 1, white)
        else:
            # Big crisp 6x7 pixel eyes
            ex, ey = cx - 3 + dx, 9 + dy
            if face == "surprised":
                rect(ex - 1, ey - 1, 8, 8, eye_col)
                rect(cx - 1, 11, 2, 3, dark)
                rect(cx - 1, 11, 1, 1, white)
            else:
                rect(ex + 1, ey, 4, 7, eye_col)
                rect(ex, ey + 1, 6, 5, eye_col)
                # Glossy pixel catchlights
                rect(ex + 1, ey + 1, 2, 2, white)
                px[ex + 4, ey + 4] = white

    # Pixel accents
    if face == "happy":
        # Cute pixel stars
        for sx, sy in ((5, 6), (34, 5)):
            plot([(sx, sy - 2), (sx, sy - 1), (sx, sy), (sx, sy + 1), (sx, sy + 2),
                  (sx - 2, sy), (sx - 1, sy), (sx + 1, sy), (sx + 2, sy)], (255, 232, 92))
    elif face == "thinking":
        # Pixel ?
        plot([(33, 5), (34, 4), (35, 4), (36, 5), (36, 6), (35, 7), (34, 8), (34, 10)], (200, 215, 255))
    elif face == "sad":
        # Droopy pixel brows + pixel tear
        plot([(9, 8), (10, 8), (11, 7), (12, 7)], (145, 210, 255))
        plot([(27, 7), (28, 7), (29, 8), (30, 8)], (145, 210, 255))
        plot([(31, 17), (30, 18), (31, 18), (32, 18), (30, 19), (31, 19), (32, 19), (31, 20)], (95, 215, 255))
        px[30, 18] = white
    elif face == "surprised":
        # Pixel !
        rect(34, 4, 2, 5, (255, 220, 70))
        rect(34, 10, 2, 2, (255, 220, 70))
    elif face == "embarrassed":
        # Pixel sweat drop
        plot([(34, 6), (33, 7), (34, 7), (35, 7), (33, 8), (34, 8), (35, 8), (34, 9)], (115, 225, 255))
        px[33, 7] = white

    # Pixel mouths around x=17..23, y=20..24
    if mouth_state == "closed":
        if face == "idle":
            plot([(17, 20), (18, 21), (19, 21), (20, 21), (21, 21), (22, 20)], eye_col)
        elif face == "happy":
            rect(17, 20, 6, 3, red_m)
            rect(18, 22, 4, 1, pink)
            rect(16, 20, 8, 1, eye_col)
        elif face == "thinking":
            rect(18, 21, 4, 1, eye_col)
        elif face == "sad":
            plot([(17, 22), (18, 21), (19, 21), (20, 21), (21, 21), (22, 22)], eye_col)
        elif face == "surprised":
            rect(18, 20, 4, 4, eye_col)
            rect(19, 21, 2, 2, red_m)
        elif face == "embarrassed":
            plot([(16, 20), (17, 21), (18, 21), (19, 20), (20, 20), (21, 21), (22, 21), (23, 20)], eye_col)
    elif mouth_state == "half":
        rect(17, 20, 6, 3, eye_col)
        rect(18, 21, 4, 1, red_m)
    elif mouth_state == "open":
        rect(16, 20, 8, 5, eye_col)
        rect(17, 21, 6, 3, red_m)
        rect(18, 23, 4, 1, pink)
    elif mouth_state == "e":
        rect(15, 20, 10, 3, eye_col)
        rect(16, 21, 8, 1, red_m)
    elif mouth_state == "u":
        rect(18, 20, 4, 4, eye_col)
        rect(19, 21, 2, 2, red_m)

    # Upscale cleanly with NEAREST so pixels stay razor-sharp!
    return im.resize((W, H), Image.Resampling.NEAREST)


# ===========================================================================
# THEME 5: CREAM (奶油布丁 - Minimalist Japanese Pastel)
# ===========================================================================

def render_cream(face: str, eye_state: str, mouth_state: str) -> Image.Image:
    # Cozy warm pastel milk-cream backgrounds
    bgs = {
        "idle":        (255, 246, 232),
        "happy":       (255, 248, 220),
        "thinking":    (242, 240, 255),
        "sad":         (234, 245, 255),
        "surprised":   (255, 244, 226),
        "embarrassed": (255, 236, 242),
    }
    img = Image.new("RGBA", (W, H), (*bgs[face], 255))

    # Soft pastel radial vignette
    vig = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    vd = ImageDraw.Draw(vig)
    vd.ellipse((40, 20, W - 40, H - 20), fill=(255, 255, 255, 95))
    vig = vig.filter(ImageFilter.GaussianBlur(60))
    img = Image.alpha_composite(img, vig)

    # Watercolor peach cheeks
    b_alpha = 185 if face == "embarrassed" else (150 if face == "happy" else 115)
    img = draw_blush(
        img,
        (255, 148, 162),
        b_alpha,
        hatch=(face == "embarrassed"),
        y_top=264,
        cx_off=132,
        hatch_color=(242, 110, 138, 220),
    )

    fg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(fg)

    ink = (62, 42, 34, 255)      # Warm espresso chocolate ink
    mouth_in = (236, 108, 128, 255)
    tongue = (255, 168, 182, 255)

    left_cx, right_cx, cy = 206, W - 206, 214
    dx, dy = (12, -8) if face == "thinking" else ((0, 8) if face == "sad" else (0, 0))

    # Expressive round Japanese button eyes
    for cx in (left_cx, right_cx):
        if eye_state == "closed":
            if face in ("happy", "embarrassed"):
                d.arc((cx - 46, cy - 18, cx + 46, cy + 48), start=200, end=340, fill=ink, width=16)
            elif face == "sad":
                d.arc((cx - 42, cy - 26, cx + 42, cy + 28), start=20, end=160, fill=ink, width=15)
            else:
                d.arc((cx - 42, cy - 6, cx + 42, cy + 40), start=200, end=340, fill=ink, width=14)
            continue

        if face == "happy":
            d.arc((cx - 50, cy - 30, cx + 50, cy + 52), start=195, end=345, fill=ink, width=19 if eye_state == "open" else 16)
            continue

        rx, ry = (46, 52) if face == "surprised" else (38, 44)
        x0, y0 = cx - rx + dx, cy - ry + dy
        x1, y1 = cx + rx + dx, cy + ry + dy
        if eye_state == "half":
            d.pieslice((x0, y0, x1, y1), start=0, end=180, fill=ink)
            d.rounded_rectangle((x0 - 4, cy - 6 + dy, x1 + 4, cy + 10 + dy), radius=7, fill=ink)
        else:
            d.ellipse((x0, y0, x1, y1), fill=ink)
            # Crisp glossy kawaii white sparkles
            d.ellipse((x0 + 13, y0 + 12, x0 + 34, y0 + 33), fill=(255, 255, 255, 255))
            d.ellipse((x1 - 24, y1 - 26, x1 - 13, y1 - 15), fill=(255, 255, 255, 235))
            if face == "sad":
                d.arc((x0 + 10, y0 + 14, x1 - 10, y1 - 6), start=30, end=150, fill=(255, 255, 255, 210), width=6)

    # Cute pastel accents
    if face == "happy":
        draw_sparkle(d, 112, 128, 22, (255, 196, 62, 245))
        draw_sparkle(d, W - 108, 118, 26, (255, 196, 62, 245))
        draw_sparkle(d, W - 144, 158, 13, (255, 148, 162, 230))
    elif face == "thinking":
        d.line([(left_cx - 34, 130), (left_cx + 34, 134)], fill=ink, width=10)
        d.arc((right_cx - 34, 108, right_cx + 38, 152), start=200, end=340, fill=ink, width=10)
        # Cute thought cloud dots
        d.ellipse((W - 118, 116, W - 102, 132), fill=(158, 148, 215, 220))
        d.ellipse((W - 96, 88, W - 74, 110), fill=(158, 148, 215, 235))
        d.ellipse((W - 72, 54, W - 40, 86), fill=(158, 148, 215, 245))
    elif face == "sad":
        d.line([(left_cx - 40, 148), (left_cx + 28, 128)], fill=ink, width=10)
        d.line([(right_cx - 28, 128), (right_cx + 40, 148)], fill=ink, width=10)
        draw_teardrop(d, right_cx + 46, 276, (105, 192, 248, 240))
    elif face == "surprised":
        d.arc((left_cx - 36, 102, left_cx + 36, 148), start=200, end=340, fill=ink, width=10)
        d.arc((right_cx - 36, 102, right_cx + 36, 148), start=200, end=340, fill=ink, width=10)
        d.rounded_rectangle((W - 96, 74, W - 78, 126), radius=8, fill=(248, 118, 105, 245))
        d.ellipse((W - 97, 136, W - 77, 156), fill=(248, 118, 105, 245))
    elif face == "embarrassed":
        d.line([(left_cx - 36, 146), (left_cx + 28, 132)], fill=ink, width=9)
        d.line([(right_cx - 28, 132), (right_cx + 36, 146)], fill=ink, width=9)
        draw_teardrop(d, W - 98, 136, (112, 200, 248, 240))

    # Minimalist kawaii mouths
    mcx, mcy = W // 2, 326
    if mouth_state == "closed":
        if face == "idle":
            d.arc((mcx - 34, mcy - 22, mcx + 34, mcy + 24), start=20, end=160, fill=ink, width=11)
        elif face == "happy":
            d.chord((mcx - 46, mcy - 22, mcx + 46, mcy + 40), start=0, end=180, fill=mouth_in, outline=ink, width=9)
            d.ellipse((mcx - 22, mcy + 14, mcx + 22, mcy + 36), fill=tongue)
        elif face == "thinking":
            d.line([(mcx - 24, mcy + 6), (mcx + 24, mcy - 2)], fill=ink, width=10)
        elif face == "sad":
            d.arc((mcx - 30, mcy - 2, mcx + 30, mcy + 40), start=205, end=335, fill=ink, width=10)
        elif face == "surprised":
            d.ellipse((mcx - 20, mcy - 10, mcx + 20, mcy + 32), fill=mouth_in, outline=ink, width=9)
        elif face == "embarrassed":
            d.arc((mcx - 34, mcy - 12, mcx + 2, mcy + 20), start=20, end=165, fill=ink, width=10)
            d.arc((mcx - 2, mcy - 12, mcx + 34, mcy + 20), start=15, end=160, fill=ink, width=10)
    elif mouth_state == "half":
        d.rounded_rectangle((mcx - 32, mcy - 6, mcx + 32, mcy + 22), radius=14, fill=mouth_in, outline=ink, width=8)
    elif mouth_state == "open":
        d.chord((mcx - 42, mcy - 18, mcx + 42, mcy + 44), start=0, end=180, fill=mouth_in, outline=ink, width=9)
        d.ellipse((mcx - 20, mcy + 16, mcx + 20, mcy + 38), fill=tongue)
    elif mouth_state == "e":
        d.rounded_rectangle((mcx - 46, mcy - 8, mcx + 46, mcy + 20), radius=14, fill=mouth_in, outline=ink, width=8)
    elif mouth_state == "u":
        d.ellipse((mcx - 22, mcy - 12, mcx + 22, mcy + 32), fill=mouth_in, outline=ink, width=9)

    img = Image.alpha_composite(img, fg)
    return img.convert("RGB")


# ===========================================================================
# Encoding & Pack Builder
# ===========================================================================

RENDERERS = {
    "neon":  render_neon,
    "cat":   render_cat,
    "cyber": render_cyber,
    "pixel": render_pixel,
    "cream": render_cream,
}


def rgb888_to_rgb565_le(im: Image.Image, nearest: bool = False) -> bytes:
    if im.size != (TARGET_W, TARGET_H):
        resample = Image.Resampling.NEAREST if nearest else Image.Resampling.LANCZOS
        im = im.resize((TARGET_W, TARGET_H), resample)
    if im.mode != "RGB":
        im = im.convert("RGB")
    pixels = im.tobytes()
    out = bytearray(len(pixels) // 3 * 2)
    j = 0
    for i in range(0, len(pixels), 3):
        r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
        v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        out[j] = v & 0xFF
        out[j + 1] = (v >> 8) & 0xFF
        j += 2
    return bytes(out)


def build_theme(theme: str) -> dict[str, Image.Image]:
    render_fn = RENDERERS[theme]
    nearest = theme == "pixel"
    THEMES_DIR.mkdir(parents=True, exist_ok=True)

    matrix_buf = bytearray()
    key_previews: dict[tuple[str, str, str], Image.Image] = {}

    for face in FACES:
        for eye in EYES:
            for mouth in MOUTHS:
                im = render_fn(face, eye, mouth)
                matrix_buf.extend(rgb888_to_rgb565_le(im, nearest=nearest))
                if (eye == "open" and mouth == "closed") or (
                    face == "idle" and (eye != "open" or mouth != "closed")
                ):
                    key_previews[(face, eye, mouth)] = im

    assert len(matrix_buf) == 90 * TARGET_W * TARGET_H * 2, len(matrix_buf)
    out_bin = THEMES_DIR / f"{theme}.rgb565"
    out_bin.write_bytes(matrix_buf)

    # Keep backwards-compatible default file for neon
    if theme == "neon":
        (OUT_DIR / "stackchan_matrix.rgb565").write_bytes(matrix_buf)

    # Individual 3x4 preview sheet
    tiles = [
        ("idle",          key_previews[("idle", "open", "closed")]),
        ("happy",         key_previews[("happy", "open", "closed")]),
        ("thinking",      key_previews[("thinking", "open", "closed")]),
        ("sad",           key_previews[("sad", "open", "closed")]),
        ("surprised",     key_previews[("surprised", "open", "closed")]),
        ("embarrassed",   key_previews[("embarrassed", "open", "closed")]),
        ("blink: half",   key_previews[("idle", "half", "closed")]),
        ("blink: closed", key_previews[("idle", "closed", "closed")]),
        ("mouth: half",   key_previews[("idle", "open", "half")]),
        ("mouth: open",   key_previews[("idle", "open", "open")]),
        ("mouth: e",      key_previews[("idle", "open", "e")]),
        ("mouth: u",      key_previews[("idle", "open", "u")]),
    ]
    tw, th, pad = 240, 180, 12
    sheet = Image.new("RGB", (3 * tw + 4 * pad, 4 * th + 5 * pad), (24, 28, 38))
    sd = ImageDraw.Draw(sheet)
    resample = Image.Resampling.NEAREST if nearest else Image.Resampling.LANCZOS
    for idx, (label, im) in enumerate(tiles):
        r, c = divmod(idx, 3)
        x = pad + c * (tw + pad)
        y = pad + r * (th + pad)
        sheet.paste(im.resize((tw, th), resample), (x, y))
        sd.rectangle((x + 6, y + 6, x + 126, y + 26), fill=(0, 0, 0))
        sd.text((x + 12, y + 10), f"{theme}: {label}", fill=(220, 240, 255))

    sheet.save(THEMES_DIR / f"{theme}_preview.png")
    print(f"[{theme}] wrote {out_bin} ({len(matrix_buf):,} B)")

    return {face: key_previews[(face, "open", "closed")] for face in FACES}


def build_gallery(all_faces: dict[str, dict[str, Image.Image]]) -> Path:
    """Build a 5-row x 6-col gallery comparing all 5 themes across all 6 expressions."""
    themes = list(all_faces.keys())
    tw, th, pad = 200, 150, 10
    header_h = 34
    label_w = 100
    gw = label_w + len(FACES) * (tw + pad) + pad
    gh = header_h + len(themes) * (th + pad) + pad
    gallery = Image.new("RGB", (gw, gh), (20, 24, 34))
    gd = ImageDraw.Draw(gallery)

    for c, face in enumerate(FACES):
        x = label_w + pad + c * (tw + pad)
        gd.text((x + 8, 10), face.upper(), fill=(210, 225, 245))

    for r, theme in enumerate(themes):
        y = header_h + pad + r * (th + pad)
        gd.text((14, y + th // 2 - 8), theme.upper(), fill=(255, 230, 140))
        resample = Image.Resampling.NEAREST if theme == "pixel" else Image.Resampling.LANCZOS
        for c, face in enumerate(FACES):
            x = label_w + pad + c * (tw + pad)
            gallery.paste(all_faces[theme][face].resize((tw, th), resample), (x, y))

    out = OUT_DIR / "all_styles_gallery.png"
    gallery.save(out)
    print(f"Saved gallery: {out}")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate StackChan 90-frame avatar theme packs")
    parser.add_argument("themes", nargs="*", choices=list(RENDERERS.keys()), help="Specific themes to build (default: all)")
    args = parser.parse_args()
    targets = args.themes or list(RENDERERS.keys())

    all_faces: dict[str, dict[str, Image.Image]] = {}
    for theme in targets:
        all_faces[theme] = build_theme(theme)

    if len(all_faces) > 1:
        build_gallery(all_faces)


if __name__ == "__main__":
    main()
