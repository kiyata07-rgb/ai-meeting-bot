"""
setup_rich_menus.py
Automated LINE Rich Menu Generator & Registrar for:
1. Bot P'To (Meeting Assistant): 4 segments (/today, /tomorrow, /free, Dashboard URI)
2. Bot P'M (Security Guard): 3 segments (status, quota, Dashboard URI)

Uploads directly via LINE Messaging API (Rich Menu create, upload image, set default for all users).
"""

import os
import sys
import json
import time
import requests
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFont

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(os.path.join(BASE_DIR, ".env"))

def get_font(size=56, bold=True):
    """Load suitable TTF font with multi-platform fallbacks."""
    candidates = [
        "C:/Windows/Fonts/tahomabd.ttf",
        "C:/Windows/Fonts/tahoma.ttf",
        "C:/Windows/Fonts/leelawad.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"
    ]
    for c in candidates:
        if os.path.exists(c):
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()

def draw_card(draw, x0, y0, x1, y1, radius, fill_color, border_color=None, border_width=2):
    """Draw a smooth rounded rectangle card."""
    draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=fill_color)
    if border_color:
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, outline=border_color, width=border_width)

def generate_image_pto(output_path):
    """Generate 2500x843 Rich Menu image for Bot P'To (Navy/Indigo Modern Glassmorphic)."""
    w, h = 2500, 843
    img = Image.new("RGB", (w, h), color=(15, 23, 42))  # Slate 900
    draw = ImageDraw.Draw(img)

    # Subdued background gradient simulation
    for y in range(h):
        r = int(15 + (y / h) * 15)
        g = int(23 + (y / h) * 10)
        b = int(42 + (y / h) * 35)
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    # Top Brand Header Bar
    draw.rectangle([(0, 0), (w, 110)], fill=(30, 27, 75))
    draw.line([(0, 110), (w, 110)], fill=(99, 102, 241), width=4)

    header_font = get_font(42, bold=True)
    draw.text((80, 32), "MEETING BOT · ผู้ช่วยอัจฉริยะ 'พรี่โต'", fill=(248, 250, 252), font=header_font)
    draw.text((w - 750, 36), "แตะเมนูเพื่อสั่งการทันที (ฟรี 0 บาท)", fill=(165, 180, 252), font=get_font(32))

    # 4 Columns
    col_w = w // 4
    items = [
        {"icon": "TODAY", "tag": "/today", "title": "ตารางวันนี้", "sub": "ดูสรุปประชุมวันนี้", "color": (59, 130, 246), "bg": (23, 37, 84)},
        {"icon": "TOMORROW", "tag": "/tomorrow", "title": "ตารางพรุ่งนี้", "sub": "เช็คคิวงานล่วงหน้า", "color": (16, 185, 129), "bg": (6, 78, 59)},
        {"icon": "FREE", "tag": "/free", "title": "เวลาว่างวันนี้", "sub": "ช่วงว่างสำหรับนัด", "color": (245, 158, 11), "bg": (69, 26, 3)},
        {"icon": "PORTAL", "tag": "Dashboard", "title": "Dashboard", "sub": "เปิดดูปฏิทินเต็มจอ", "color": (168, 85, 247), "bg": (59, 7, 100)},
    ]

    title_font = get_font(56, bold=True)
    sub_font = get_font(32, bold=False)
    tag_font = get_font(28, bold=True)

    pad_x = 24
    pad_y = 24
    for i, it in enumerate(items):
        x0 = i * col_w + pad_x
        y0 = 130 + pad_y
        x1 = (i + 1) * col_w - pad_x
        y1 = h - pad_y

        # Segment Card
        draw_card(draw, x0, y0, x1, y1, radius=24, fill_color=it["bg"], border_color=it["color"], border_width=3)

        # Inner highlight badge
        badge_w, badge_h = 240, 56
        bx0 = x0 + (col_w - 2 * pad_x - badge_w) // 2
        by0 = y0 + 50
        draw_card(draw, bx0, by0, bx0 + badge_w, by0 + badge_h, radius=16, fill_color=(15, 23, 42), border_color=it["color"], border_width=2)
        draw.text((bx0 + 28, by0 + 8), it["tag"], fill=it["color"], font=tag_font)

        # Title
        t_bbox = draw.textbbox((0, 0), it["title"], font=title_font)
        tw = t_bbox[2] - t_bbox[0]
        tx = x0 + (col_w - 2 * pad_x - tw) // 2
        draw.text((tx, y0 + 170), it["title"], fill=(255, 255, 255), font=title_font)

        # Subtitle
        s_bbox = draw.textbbox((0, 0), it["sub"], font=sub_font)
        sw = s_bbox[2] - s_bbox[0]
        sx = x0 + (col_w - 2 * pad_x - sw) // 2
        draw.text((sx, y0 + 260), it["sub"], fill=(203, 213, 225), font=sub_font)

        # Bottom Button Pill
        btn_w, btn_h = col_w - 2 * pad_x - 80, 80
        btn_x0 = x0 + 40
        btn_y0 = y1 - 120
        draw_card(draw, btn_x0, btn_y0, btn_x0 + btn_w, btn_y0 + btn_h, radius=20, fill_color=it["color"])
        btn_txt = "แตะเพื่อดู"
        b_bbox = draw.textbbox((0, 0), btn_txt, font=get_font(36, bold=True))
        bw = b_bbox[2] - b_bbox[0]
        draw.text((btn_x0 + (btn_w - bw) // 2, btn_y0 + 18), btn_txt, fill=(255, 255, 255), font=get_font(36, bold=True))

    img.save(output_path, "PNG", optimize=True)
    return output_path

def generate_image_pm(output_path):
    """Generate 2500x843 Rich Menu image for Bot P'M (Security Guard Theme)."""
    w, h = 2500, 843
    img = Image.new("RGB", (w, h), color=(10, 15, 25))
    draw = ImageDraw.Draw(img)

    # Emerald dark gradient simulation
    for y in range(h):
        r = int(6 + (y / h) * 12)
        g = int(30 + (y / h) * 25)
        b = int(20 + (y / h) * 15)
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    # Top Brand Header Bar
    draw.rectangle([(0, 0), (w, 110)], fill=(6, 78, 59))
    draw.line([(0, 110), (w, 110)], fill=(16, 185, 129), width=4)

    header_font = get_font(42, bold=True)
    draw.text((80, 32), "WATCHDOG BOT · ป้อม รปภ. 'พรี่เอ็ม' (24 ชม.)", fill=(248, 250, 252), font=header_font)
    draw.text((w - 780, 36), "ว.1 เรียก ว.2 สั่งการป้อมยาม (ฟรี 0 บาท)", fill=(167, 243, 208), font=get_font(32))

    # 3 Columns
    col_w = w // 3
    items = [
        {"icon": "STATUS", "tag": "status", "title": "ตรวจป้อมยาม", "sub": "เช็คสถานะระบบและ AI", "color": (16, 185, 129), "bg": (6, 78, 59)},
        {"icon": "QUOTA", "tag": "quota", "title": "เสบียงโควต้า", "sub": "เช็คโควต้า LINE & AI", "color": (245, 158, 11), "bg": (69, 26, 3)},
        {"icon": "PORTAL", "tag": "Dashboard", "title": "Dashboard ป้อม", "sub": "เปิดดูศูนย์บัญชาการ", "color": (59, 130, 246), "bg": (23, 37, 84)},
    ]

    title_font = get_font(62, bold=True)
    sub_font = get_font(34, bold=False)
    tag_font = get_font(32, bold=True)

    pad_x = 32
    pad_y = 24
    for i, it in enumerate(items):
        x0 = i * col_w + pad_x
        y0 = 130 + pad_y
        x1 = (i + 1) * col_w - pad_x
        y1 = h - pad_y

        draw_card(draw, x0, y0, x1, y1, radius=28, fill_color=it["bg"], border_color=it["color"], border_width=3)

        # Tag Badge
        badge_w, badge_h = 280, 64
        bx0 = x0 + (col_w - 2 * pad_x - badge_w) // 2
        by0 = y0 + 50
        draw_card(draw, bx0, by0, bx0 + badge_w, by0 + badge_h, radius=18, fill_color=(15, 23, 42), border_color=it["color"], border_width=2)
        draw.text((bx0 + 36, by0 + 10), it["tag"], fill=it["color"], font=tag_font)

        # Title
        t_bbox = draw.textbbox((0, 0), it["title"], font=title_font)
        tw = t_bbox[2] - t_bbox[0]
        tx = x0 + (col_w - 2 * pad_x - tw) // 2
        draw.text((tx, y0 + 175), it["title"], fill=(255, 255, 255), font=title_font)

        # Subtitle
        s_bbox = draw.textbbox((0, 0), it["sub"], font=sub_font)
        sw = s_bbox[2] - s_bbox[0]
        sx = x0 + (col_w - 2 * pad_x - sw) // 2
        draw.text((sx, y0 + 270), it["sub"], fill=(203, 213, 225), font=sub_font)

        # Bottom Button Pill
        btn_w, btn_h = col_w - 2 * pad_x - 120, 84
        btn_x0 = x0 + 60
        btn_y0 = y1 - 125
        draw_card(draw, btn_x0, btn_y0, btn_x0 + btn_w, btn_y0 + btn_h, radius=22, fill_color=it["color"])
        btn_txt = "รายงานด่วน ว.8"
        b_bbox = draw.textbbox((0, 0), btn_txt, font=get_font(38, bold=True))
        bw = b_bbox[2] - b_bbox[0]
        draw.text((btn_x0 + (btn_w - bw) // 2, btn_y0 + 18), btn_txt, fill=(255, 255, 255), font=get_font(38, bold=True))

    img.save(output_path, "PNG", optimize=True)
    return output_path

def register_rich_menu(access_token, menu_json, image_path):
    """Register Rich Menu with LINE API, upload image, and set as default."""
    if not access_token:
        print("[-] Missing access token for Rich Menu registration.")
        return None

    headers = {"Authorization": f"Bearer {access_token}"}

    # 1. Check existing rich menus and delete old ones with same name
    try:
        r_list = requests.get("https://api.line.me/v2/bot/richmenu/list", headers=headers, timeout=10)
        if r_list.status_code == 200:
            existing = r_list.json().get("richmenus", [])
            target_name = menu_json.get("name")
            for m in existing:
                if m.get("name") == target_name:
                    old_id = m["richMenuId"]
                    print(f"[*] Removing old rich menu '{target_name}' [{old_id}]...")
                    requests.delete(f"https://api.line.me/v2/bot/richmenu/{old_id}", headers=headers, timeout=5)
    except Exception as e:
        print(f"[-] Warning checking existing rich menus: {e}")

    # 2. Create rich menu
    try:
        r_create = requests.post(
            "https://api.line.me/v2/bot/richmenu",
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json=menu_json,
            timeout=10
        )
        if r_create.status_code != 200:
            print(f"[-] Failed to create rich menu [{r_create.status_code}]: {r_create.text}")
            return None
        rich_menu_id = r_create.json().get("richMenuId")
        print(f"[+] Rich menu created: {rich_menu_id}")

        # 3. Upload image
        with open(image_path, "rb") as f:
            r_img = requests.post(
                f"https://api-data.line.me/v2/bot/richmenu/{rich_menu_id}/content",
                headers={"Authorization": f"Bearer {access_token}", "Content-Type": "image/png"},
                data=f,
                timeout=15
            )
        if r_img.status_code != 200:
            print(f"[-] Failed to upload rich menu image [{r_img.status_code}]: {r_img.text}")
            return None
        print(f"[+] Rich menu image uploaded successfully.")

        # 4. Set as default rich menu for all users
        r_def = requests.post(
            f"https://api.line.me/v2/bot/user/all/richmenu/{rich_menu_id}",
            headers=headers,
            timeout=10
        )
        if r_def.status_code in (200, 201):
            print(f"[OK] Rich menu {rich_menu_id} is now ACTIVE as default for all users!")
        else:
            print(f"[-] Failed to set default rich menu [{r_def.status_code}]: {r_def.text}")

        return rich_menu_id
    except Exception as e:
        print(f"[-] Rich menu setup exception: {e}")
        return None

def setup_both_rich_menus(dashboard_url=None):
    """Generate images and register Rich Menus for both Bot P'To and Bot P'M."""
    dash_url = dashboard_url or os.getenv("PUBLIC_URL") or (f"https://{os.getenv('RAILWAY_PUBLIC_DOMAIN')}" if os.getenv("RAILWAY_PUBLIC_DOMAIN") else "https://meeting-bot-production-8774.up.railway.app")
    print(f"[*] Setting up LINE Rich Menus with Dashboard URL: {dash_url}")

    scratch_dir = os.path.join(BASE_DIR, "scratch")
    os.makedirs(scratch_dir, exist_ok=True)

    results = {}

    # ================= 1. BOT P'TO (4 COLUMNS) =================
    line_token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
    if line_token:
        asset_pto = os.path.join(BASE_DIR, "assets", "richmenu_pto.png")
        if os.path.exists(asset_pto):
            img_pto = asset_pto
            print(f"[*] Using pre-rendered high-res Rich Menu for P'To: {img_pto}")
        else:
            img_pto = os.path.join(scratch_dir, "richmenu_pto.png")
            generate_image_pto(img_pto)

        menu_json_pto = {
            "size": {"width": 2500, "height": 843},
            "selected": True,
            "name": "MeetingBot_PTo_Menu_V3",
            "chatBarText": "เมนูพรี่โต",
            "areas": [
                {"bounds": {"x": 0, "y": 0, "width": 625, "height": 843}, "action": {"type": "message", "text": "/today"}},
                {"bounds": {"x": 625, "y": 0, "width": 625, "height": 843}, "action": {"type": "message", "text": "/tomorrow"}},
                {"bounds": {"x": 1250, "y": 0, "width": 625, "height": 843}, "action": {"type": "message", "text": "/free"}},
                {"bounds": {"x": 1875, "y": 0, "width": 625, "height": 843}, "action": {"type": "uri", "uri": dash_url}}
            ]
        }
        id_pto = register_rich_menu(line_token, menu_json_pto, img_pto)
        results["pto_rich_menu_id"] = id_pto

    # ================= 2. BOT P'M (3 COLUMNS) =================
    import meeting_monitor
    watchdog_token = meeting_monitor.get_watchdog_token()
    if watchdog_token:
        asset_pm = os.path.join(BASE_DIR, "assets", "richmenu_pm.png")
        if os.path.exists(asset_pm):
            img_pm = asset_pm
            print(f"[*] Using pre-rendered high-res Rich Menu for P'M: {img_pm}")
        else:
            img_pm = os.path.join(scratch_dir, "richmenu_pm.png")
            generate_image_pm(img_pm)

        menu_json_pm = {
            "size": {"width": 2500, "height": 843},
            "selected": True,
            "name": "WatchdogBot_PM_Menu_V3",
            "chatBarText": "ป้อมพรี่เอ็ม",
            "areas": [
                {"bounds": {"x": 0, "y": 0, "width": 833, "height": 843}, "action": {"type": "message", "text": "status"}},
                {"bounds": {"x": 833, "y": 0, "width": 834, "height": 843}, "action": {"type": "message", "text": "quota"}},
                {"bounds": {"x": 1667, "y": 0, "width": 833, "height": 843}, "action": {"type": "uri", "uri": dash_url}}
            ]
        }
        id_pm = register_rich_menu(watchdog_token, menu_json_pm, img_pm)
        results["pm_rich_menu_id"] = id_pm

    return results

if __name__ == "__main__":
    res = setup_both_rich_menus()
    print("Rich menu setup results:", res)
