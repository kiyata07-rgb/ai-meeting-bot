"""
card_generator.py
High-Aesthetic Visual Card Generator for Meeting Bot.
Generates glassmorphism-styled 1080x1350 infographic cards for:
1. 🌆 Evening Wrap-Up Card (18:00 Sunset Summary)
2. 🌅 On-Demand Daily Agenda Card (/card)
Uses Pillow (PIL) with bundled Prompt Google Fonts for crystal-clear Thai typography.
"""

import os
import math
from PIL import Image, ImageDraw, ImageFont

WORKSPACE_DIR = os.path.dirname(os.path.abspath(__file__))
FONTS_DIR = os.path.join(WORKSPACE_DIR, "static", "fonts")
CARDS_DIR = os.path.join(WORKSPACE_DIR, "static", "cards")
os.makedirs(CARDS_DIR, exist_ok=True)

PROMPT_REGULAR = os.path.join(FONTS_DIR, "Prompt-Regular.ttf")
PROMPT_BOLD = os.path.join(FONTS_DIR, "Prompt-Bold.ttf")

def get_font(size=24, bold=False):
    """Load bundled Prompt font or fallback to system font."""
    target_font = PROMPT_BOLD if bold else PROMPT_REGULAR
    if os.path.exists(target_font):
        try:
            return ImageFont.truetype(target_font, size)
        except Exception:
            pass

    # Windows fallback
    win_font = "C:/Windows/Fonts/tahoma.ttf"
    if os.path.exists(win_font):
        try:
            return ImageFont.truetype(win_font, size)
        except Exception:
            pass

    return ImageFont.load_default()

def draw_vertical_gradient(draw, width, height, start_color, end_color):
    """Draw a smooth 2-stop vertical gradient background."""
    r1, g1, b1 = start_color
    r2, g2, b2 = end_color
    for y in range(height):
        p = y / float(height)
        r = int(r1 + (r2 - r1) * p)
        g = int(g1 + (g2 - g1) * p)
        b = int(b1 + (b2 - b1) * p)
        draw.line([(0, y), (width, y)], fill=(r, g, b, 255))

def draw_glass_card(image, xy, fill=(255, 255, 255, 18), border=(255, 255, 255, 45), radius=24):
    """Draw a rounded glassmorphic card on an RGBA overlay."""
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    x0, y0, x1, y1 = xy
    odraw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=fill, outline=border, width=2)
    image.alpha_composite(overlay)

def wrap_text(text, font, max_width, draw):
    """Wrap text to fit within max_width pixels."""
    if not text:
        return []
    lines = []
    paragraphs = text.split("\n")
    for para in paragraphs:
        if not para.strip():
            lines.append("")
            continue
        words = para.split(" ")
        current_line = words[0]
        for word in words[1:]:
            test_line = f"{current_line} {word}"
            bbox = draw.textbbox((0, 0), test_line, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                current_line = test_line
            else:
                lines.append(current_line)
                current_line = word
        lines.append(current_line)
    return lines

def generate_evening_wrapup_card(data, output_path=None):
    """
    Generate an ultra-sleek 1080x1350 Evening Wrap-up Card (18:00 Sunset Glassmorphism).
    data dict expects:
      - date_str: str (e.g. 'วันจันทร์ที่ 15 ก.ย. 2569')
      - total_meetings: int
      - total_hours: float
      - free_hours: float
      - pomodoro_count: int
      - efficiency_score: int (0-100)
      - completed_meetings: list of {time: str, summary: str}
      - tomorrow_meetings_count: int
      - pto_message: str
    """
    width, height = 1080, 1350
    img = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    draw = ImageDraw.Draw(img)

    # 1. Sunset Twilight Gradient Background (#150d2a -> #261447 -> #0d1322)
    # 3-stop simulation
    half_h = height // 2
    for y in range(half_h):
        p = y / float(half_h)
        r = int(24 + (48 - 24) * p)
        g = int(14 + (24 - 14) * p)
        b = int(48 + (75 - 48) * p)
        draw.line([(0, y), (width, y)], fill=(r, g, b, 255))
    for y in range(half_h, height):
        p = (y - half_h) / float(half_h)
        r = int(48 + (15 - 48) * p)
        g = int(24 + (18 - 24) * p)
        b = int(75 + (32 - 75) * p)
        draw.line([(0, y), (width, y)], fill=(r, g, b, 255))

    # Decorative ambient glowing orbs
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    # Warm amber glow top-right
    odraw.ellipse([700, -100, 1200, 400], fill=(245, 158, 11, 30))
    # Violet glow mid-left
    odraw.ellipse([-200, 500, 350, 1050], fill=(139, 92, 246, 35))
    # Indigo glow bottom-right
    odraw.ellipse([650, 950, 1150, 1450], fill=(99, 102, 241, 30))
    img.alpha_composite(overlay)

    # Re-obtain draw after composite
    draw = ImageDraw.Draw(img)

    # Fonts
    font_title = get_font(size=44, bold=True)
    font_subtitle = get_font(size=22, bold=False)
    font_badge = get_font(size=18, bold=True)
    font_stat_val = get_font(size=46, bold=True)
    font_stat_lbl = get_font(size=18, bold=False)
    font_sec_hdr = get_font(size=24, bold=True)
    font_item_bold = get_font(size=20, bold=True)
    font_item_reg = get_font(size=19, bold=False)
    font_pto = get_font(size=21, bold=False)

    # --- TOP HEADER ---
    # Tag Pill
    tag_w, tag_h = 240, 38
    draw_glass_card(img, (60, 55, 60 + tag_w, 55 + tag_h), fill=(245, 158, 11, 45), border=(245, 158, 11, 90), radius=19)
    draw.text((80, 62), "🌆 EVENING WRAP-UP", font=font_badge, fill=(254, 243, 199, 255))

    # Header Title
    draw.text((60, 105), "สรุปภารกิจและผลงานวันนี้", font=font_title, fill=(255, 255, 255, 255))
    date_str = data.get("date_str", "วันนี้")
    draw.text((60, 162), f"📅 {date_str} • เลิกงานตรงเวลา สุขภาพกายใจเบิ้มๆ", font=font_subtitle, fill=(203, 213, 225, 255))

    # --- SECTION 1: 4 KPI CARDS (2x2 Grid) ---
    kpi_y = 215
    card_w = 460
    card_h = 130
    gap_x = 40
    gap_y = 20

    stats = [
        ("🎯 ประชุมทั้งหมด", f"{data.get('total_meetings', 0)} งาน", f"รวม {data.get('total_hours', 0):.1f} ชม.", (59, 130, 246)),
        ("⚡ เวลาโฟกัส / ว่าง", f"{data.get('free_hours', 0):.1f} ชม.", "Deep Work Time", (16, 185, 129)),
        ("🍅 Pomodoro สำเร็จ", f"{data.get('pomodoro_count', 0)} รอบ", "สมาธิทรงพลัง", (239, 68, 68)),
        ("🌟 ดัชนีความฟิต", f"{data.get('efficiency_score', 95)}%", "ยอดเยี่ยมมากน้องรัก", (245, 158, 11))
    ]

    for idx, (label, val, sub, accent) in enumerate(stats):
        col = idx % 2
        row = idx // 2
        cx = 60 + col * (card_w + gap_x)
        cy = kpi_y + row * (card_h + gap_y)

        # Glass Box
        draw_glass_card(img, (cx, cy, cx + card_w, cy + card_h), fill=(255, 255, 255, 22), border=(255, 255, 255, 45), radius=20)
        
        # Color accent strip on left
        ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ov_draw = ImageDraw.Draw(ov)
        ov_draw.rounded_rectangle([cx, cy, cx + 8, cy + card_h], radius=4, fill=(*accent, 220))
        img.alpha_composite(ov)
        draw = ImageDraw.Draw(img)

        # Content
        draw.text((cx + 25, cy + 16), label, font=font_stat_lbl, fill=(203, 213, 225, 255))
        draw.text((cx + 25, cy + 42), val, font=font_stat_val, fill=(255, 255, 255, 255))
        draw.text((cx + 25, cy + 96), sub, font=get_font(size=15, bold=False), fill=(148, 163, 184, 255))

    # --- SECTION 2: COMPLETED MEETINGS TIMELINE ---
    sec2_y = 535
    sec2_h = 320
    draw_glass_card(img, (60, sec2_y, 1020, sec2_y + sec2_h), fill=(255, 255, 255, 18), border=(255, 255, 255, 40), radius=22)

    draw.text((90, sec2_y + 24), "📋 ประชุมที่พิชิตสำเร็จในวันนี้ (Meeting Highlights)", font=font_sec_hdr, fill=(254, 240, 138, 255))

    completed = data.get("completed_meetings", [])
    if not completed:
        draw.text((90, sec2_y + 80), "✨ วันนี้ไม่มีประชุมทางการ ได้โฟกัสงาน QA และเทสระบบอย่างเต็มเหนี่ยว!", font=font_item_reg, fill=(226, 232, 240, 255))
    else:
        item_y = sec2_y + 75
        for m in completed[:4]:  # Max 4 items to fit nicely
            m_time = m.get("time", "10:00")
            m_summary = m.get("summary", "ประชุมทีม")
            
            # Badge for time
            tb_w = 140
            draw_glass_card(img, (90, item_y, 90 + tb_w, item_y + 36), fill=(99, 102, 241, 50), border=(129, 140, 248, 80), radius=10)
            draw.text((105, item_y + 6), f"🕒 {m_time}", font=get_font(size=16, bold=True), fill=(224, 231, 255, 255))

            # Truncate summary if too long
            if len(m_summary) > 42:
                m_summary = m_summary[:39] + "..."
            draw.text((250, item_y + 6), m_summary, font=font_item_bold, fill=(248, 250, 252, 255))

            item_y += 54

    # Tomorrow preview pill inside or under
    tmr_count = data.get("tomorrow_meetings_count", 0)
    draw_glass_card(img, (90, sec2_y + 250, 990, sec2_y + 295), fill=(51, 65, 85, 80), border=(100, 116, 139, 70), radius=12)
    draw.text((115, sec2_y + 260), f"🔮 แอบส่องพรุ่งนี้: มีนัดหมายเบื้องต้น {tmr_count} งาน (พร้อมลุยสปรินต์ต่อไป)", font=get_font(size=17, bold=False), fill=(203, 213, 225, 255))

    # --- SECTION 3: P'TO's SIGN-OFF BANTER BOX ---
    sec3_y = 885
    sec3_h = 320
    # Gradient accent glass card for P'To
    draw_glass_card(img, (60, sec3_y, 1020, sec3_y + sec3_h), fill=(30, 27, 75, 120), border=(168, 85, 247, 90), radius=22)

    # Avatar / Icon pill
    draw_glass_card(img, (90, sec3_y + 24, 300, sec3_y + 66), fill=(168, 85, 247, 50), border=(192, 132, 252, 100), radius=15)
    draw.text((105, sec3_y + 32), "🔥 สารส่งท้ายจาก 'พรี่โต'", font=font_badge, fill=(245, 208, 254, 255))

    pto_msg = data.get("pto_message") or (
        "เลิกงานแล้วเว้ยไอ้น้อง! วันนี้ลุยมาทั้งวัน เย็นนี้วางแล็ปท็อปแล้วไปกอดลูก กอดเมีย "
        "พาน้องหมาไปวิ่งเล่นให้หนำใจ ชาร์จแบตให้เต็มกระบอกสูบ คืนนี้ห้ามเปิดสแล็ค ห้ามส่องโค้ด "
        "ระวังหลังให้ดี พรุ่งนี้พรี่โตจะมารับไม้ต่อแต่เช้า... เบิ้มๆ คือลือครับ! 💪🔥"
    )

    # Wrap P'To message nicely
    wrapped = wrap_text(pto_msg, font_pto, 880, draw)
    text_y = sec3_y + 85
    for line in wrapped[:6]:
        draw.text((90, text_y), line, font=font_pto, fill=(241, 245, 249, 255))
        text_y += 34

    # P'To signature badge
    draw.text((780, sec3_y + 270), "— พรี่โต (Senior QA Mentor)", font=get_font(size=18, bold=True), fill=(216, 180, 254, 255))

    # --- FOOTER ---
    draw.text((60, 1240), "Merudy QA Team • Daily Executive Automation • Powered by P'To AI", font=get_font(size=16, bold=False), fill=(148, 163, 184, 200))
    draw.text((820, 1240), "⚡ 100% Free Push Quota", font=get_font(size=16, bold=True), fill=(52, 211, 153, 230))

    if not output_path:
        output_path = os.path.join(CARDS_DIR, "wrapup_today.png")

    # Save as RGB PNG
    final_img = img.convert("RGB")
    final_img.save(output_path, "PNG", quality=95)
    return output_path

def generate_agenda_card(events, date_str="วันนี้", user_name="คุณปอนด์", output_path=None):
    """
    Generate an on-demand 1080x1350 Daily Agenda Card (/card command).
    Uses Deep Cyan / Emerald Glassmorphism theme.
    """
    width, height = 1080, 1350
    img = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    draw = ImageDraw.Draw(img)

    # Background gradient (#06202A -> #0B3846 -> #02121A)
    for y in range(height):
        p = y / float(height)
        r = int(6 + (10 - 6) * p)
        g = int(32 + (45 - 32) * p)
        b = int(48 + (28 - 48) * p)
        draw.line([(0, y), (width, y)], fill=(r, g, b, 255))

    # Glowing ambient light
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    odraw.ellipse([650, -50, 1150, 450], fill=(6, 182, 212, 35))
    odraw.ellipse([-150, 600, 400, 1150], fill=(16, 185, 129, 30))
    img.alpha_composite(overlay)
    draw = ImageDraw.Draw(img)

    # Fonts
    font_title = get_font(size=44, bold=True)
    font_subtitle = get_font(size=22, bold=False)
    font_badge = get_font(size=18, bold=True)
    font_time = get_font(size=20, bold=True)
    font_summary = get_font(size=22, bold=True)
    font_attendees = get_font(size=17, bold=False)

    # Header Tag
    draw_glass_card(img, (60, 55, 280, 95), fill=(6, 182, 212, 45), border=(6, 182, 212, 90), radius=19)
    draw.text((80, 63), "🌅 DAILY SCHEDULE", font=font_badge, fill=(207, 250, 254, 255))

    # Header Titles
    draw.text((60, 115), f"ตารางนัดหมายของ{user_name}", font=font_title, fill=(255, 255, 255, 255))
    draw.text((60, 175), f"📅 {date_str} • รวม {len(events)} ภารกิจตลอดวัน", font=font_subtitle, fill=(148, 163, 184, 255))

    # Events List Container
    list_y = 235
    list_h = 960
    draw_glass_card(img, (60, list_y, 1020, list_y + list_h), fill=(255, 255, 255, 14), border=(255, 255, 255, 35), radius=24)

    if not events:
        draw.text((100, list_y + 120), "🎉 ไม่มีประชุมที่บันทึกไว้ในวันนี้!", font=font_summary, fill=(52, 211, 153, 255))
        draw.text((100, list_y + 170), "วันแห่งสมาธิ (Focus Day) ลุยงานเทส หรือรีแลกซ์ได้เต็มที่เลยครับน้องรัก", font=font_subtitle, fill=(203, 213, 225, 255))
    else:
        item_y = list_y + 35
        for i, ev in enumerate(events[:7]):  # max 7
            start_str = ev.get("start", "")
            end_str = ev.get("end", "")
            summary = ev.get("summary", "นัดหมาย")
            meet_link = ev.get("meet_link", "")

            # Format time
            time_display = f"{start_str} - {end_str}" if (start_str and end_str) else "ตลอดวัน"

            # Event Item Card
            draw_glass_card(img, (90, item_y, 990, item_y + 115), fill=(15, 23, 42, 110), border=(51, 65, 85, 90), radius=16)

            # Time Badge
            draw_glass_card(img, (110, item_y + 20, 310, item_y + 65), fill=(6, 182, 212, 40), border=(34, 211, 238, 80), radius=10)
            draw.text((125, item_y + 28), f"⏰ {time_display}", font=font_time, fill=(207, 250, 254, 255))

            # Summary
            if len(summary) > 36:
                summary = summary[:33] + "..."
            draw.text((330, item_y + 26), summary, font=font_summary, fill=(255, 255, 255, 255))

            # Meet Link or Status
            status_text = "🔗 มีลิงก์ Google Meet พร้อมเข้า" if meet_link else "📍 ปฏิทินหลัก Merudy"
            draw.text((330, item_y + 70), status_text, font=font_attendees, fill=(148, 163, 184, 255))

            item_y += 130

    # Footer
    draw.text((60, 1240), "Merudy Calendar Engine • สรุปอัตโนมัติโดย พรี่โต AI", font=get_font(size=16, bold=False), fill=(148, 163, 184, 200))
    draw.text((790, 1240), "💪 อย่าหันหลังให้พรี่นะไอ้น้อง", font=get_font(size=16, bold=True), fill=(244, 114, 182, 220))

    if not output_path:
        output_path = os.path.join(CARDS_DIR, "agenda_today.png")

    final_img = img.convert("RGB")
    final_img.save(output_path, "PNG", quality=95)
    return output_path
