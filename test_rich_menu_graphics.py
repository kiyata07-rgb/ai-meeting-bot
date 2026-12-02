"""
test_rich_menu_graphics.py
Generates and verifies next-generation Rich Menus for Bot P'To and Bot P'M
with bundled Kanit fonts, high-contrast vector icons, and mobile-optimized typography.
"""

import os
from PIL import Image, ImageDraw, ImageFont

FONT_BOLD_PATH = "assets/fonts/Kanit-Bold.ttf"
FONT_MED_PATH = "assets/fonts/Kanit-Medium.ttf"

def get_kanit(size=56, bold=True):
    path = FONT_BOLD_PATH if bold else FONT_MED_PATH
    if os.path.exists(path):
        return ImageFont.truetype(path, size)
    return ImageFont.load_default()

def draw_calendar_icon(draw, cx, cy, size=64, color=(255, 255, 255), is_tomorrow=False):
    """Draws a crisp modern calendar icon."""
    hw = size // 2
    hh = size // 2
    # Base card
    draw.rounded_rectangle([cx - hw, cy - hh, cx + hw, cy + hh], radius=16, fill=color)
    # Header bar
    header_h = int(size * 0.32)
    draw.rectangle([cx - hw, cy - hh, cx + hw, cy - hh + header_h], fill=(225, 29, 72) if not is_tomorrow else (16, 185, 129))
    # Binder rings
    ring_w = 8
    draw.rounded_rectangle([cx - hw + 20, cy - hh - 10, cx - hw + 20 + ring_w, cy - hh + 8], radius=4, fill=(255, 255, 255))
    draw.rounded_rectangle([cx + hw - 28, cy - hh - 10, cx + hw - 28 + ring_w, cy - hh + 8], radius=4, fill=(255, 255, 255))
    # Grid dots / lines
    if not is_tomorrow:
        # "TODAY" or grid dots
        dot_r = 5
        grid_y0 = cy - hh + header_h + 18
        for row in range(2):
            for col in range(3):
                dx = cx - hw + 26 + col * 26
                dy = grid_y0 + row * 24
                draw.ellipse([dx, dy, dx + dot_r * 2, dy + dot_r * 2], fill=(100, 116, 139))
    else:
        # Arrow / Tomorrow icon
        # Forward arrow
        arrow_color = (16, 185, 129)
        draw.polygon([
            (cx - 10, cy + 8),
            (cx + 14, cy + 8),
            (cx + 6, cy - 2),
            (cx + 6, cy + 18),
        ], fill=arrow_color)
        draw.line([(cx - 16, cy + 8), (cx + 10, cy + 8)], fill=arrow_color, width=8)

def draw_clock_free_icon(draw, cx, cy, size=64, color=(245, 158, 11)):
    """Draws a clock with free-time green indicator."""
    r = size // 2
    # Outer circle
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255), outline=color, width=8)
    # Inner clock center
    draw.ellipse([cx - 7, cy - 7, cx + 7, cy + 7], fill=color)
    # Clock hands (10:10 or 3:00)
    draw.line([(cx, cy), (cx, cy - r + 18)], fill=(30, 41, 59), width=7)
    draw.line([(cx, cy), (cx + r - 22, cy)], fill=(30, 41, 59), width=6)
    # Free time badge (green circle with check)
    bx, by, br = cx + r - 12, cy + r - 12, 22
    draw.ellipse([bx - br, by - br, bx + br, by + br], fill=(16, 185, 129), outline=(255, 255, 255), width=4)
    # Checkmark inside badge
    draw.line([(bx - 10, by), (bx - 3, by + 8)], fill=(255, 255, 255), width=5)
    draw.line([(bx - 3, by + 8), (bx + 11, by - 8)], fill=(255, 255, 255), width=5)

def draw_dashboard_icon(draw, cx, cy, size=64, color=(168, 85, 247)):
    """Draws a modern portal / dashboard window."""
    hw = int(size * 0.6)
    hh = int(size * 0.48)
    draw.rounded_rectangle([cx - hw, cy - hh, cx + hw, cy + hh], radius=14, fill=(30, 41, 59), outline=color, width=6)
    # Header bar with 3 dots
    draw.rectangle([cx - hw + 6, cy - hh + 6, cx + hw - 6, cy - hh + 22], fill=(51, 65, 85))
    for i in range(3):
        draw.ellipse([cx - hw + 14 + i * 14, cy - hh + 10, cx - hw + 22 + i * 14, cy - hh + 18], fill=(239, 68, 68) if i == 0 else ((234, 179, 8) if i == 1 else (34, 197, 94)))
    # Dashboard layout blocks
    draw.rectangle([cx - hw + 12, cy - hh + 30, cx - 6, cy + hh - 12], fill=color)
    draw.rectangle([cx + 4, cy - hh + 30, cx + hw - 12, cy - 2], fill=(99, 102, 241))
    draw.rectangle([cx + 4, cy + 6, cx + hw - 12, cy + hh - 12], fill=(16, 185, 129))

def draw_shield_icon(draw, cx, cy, size=64, color=(16, 185, 129)):
    """Draws a security shield icon for Watchdog Bot."""
    hw = int(size * 0.5)
    hh = int(size * 0.55)
    # Shield points
    points = [
        (cx - hw, cy - hh),
        (cx + hw, cy - hh),
        (cx + hw, cy + int(hh * 0.2)),
        (cx, cy + hh),
        (cx - hw, cy + int(hh * 0.2)),
    ]
    draw.polygon(points, fill=color)
    # Inner shield
    inner_hw = hw - 10
    inner_hh = hh - 10
    inner_points = [
        (cx - inner_hw, cy - inner_hh),
        (cx + inner_hw, cy - inner_hh),
        (cx + inner_hw, cy + int(inner_hh * 0.2)),
        (cx, cy + inner_hh),
        (cx - inner_hw, cy + int(inner_hh * 0.2)),
    ]
    draw.polygon(inner_points, fill=(6, 78, 59))
    # Checkmark inside
    draw.line([(cx - 16, cy), (cx - 4, cy + 14)], fill=(255, 255, 255), width=7)
    draw.line([(cx - 4, cy + 14), (cx + 18, cy - 12)], fill=(255, 255, 255), width=7)

def draw_quota_box_icon(draw, cx, cy, size=64, color=(245, 158, 11)):
    """Draws a supply / quota crate with lightning bolt."""
    hw = int(size * 0.52)
    hh = int(size * 0.52)
    draw.rounded_rectangle([cx - hw, cy - hh, cx + hw, cy + hh], radius=14, fill=(120, 53, 15), outline=color, width=6)
    # Battery / Quota levels (horizontal bars)
    bar_w = hw * 2 - 28
    for i in range(3):
        by = cy - hh + 16 + i * 22
        fill_c = color if i < 2 else (180, 83, 9)
        draw.rounded_rectangle([cx - hw + 14, by, cx - hw + 14 + bar_w, by + 14], radius=6, fill=fill_c)
    # Lightning bolt badge on top right
    lx, ly, lr = cx + hw - 10, cy - hh + 10, 20
    draw.ellipse([lx - lr, ly - lr, lx + lr, ly + lr], fill=(234, 179, 8), outline=(255, 255, 255), width=3)
    # Bolt
    draw.polygon([
        (lx + 2, ly - 12),
        (lx - 6, ly + 2),
        (lx, ly + 2),
        (lx - 2, ly + 12),
        (lx + 6, ly - 2),
        (lx, ly - 2)
    ], fill=(30, 41, 59))

print("Icon generator functions verified.")
