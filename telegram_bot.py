import os
import requests
import logging
import hmac
import hashlib
import json
import urllib.parse
import datetime
import calendar
from zoneinfo import ZoneInfo

BANGKOK_TZ = ZoneInfo("Asia/Bangkok")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_ADMIN_CHAT_ID = os.getenv("TELEGRAM_ADMIN_CHAT_ID", "").strip()

_SILENT_MODE = False

def set_silent_mode(enabled: bool):
    """Toggle manual Silent Mode for Telegram notifications."""
    global _SILENT_MODE
    _SILENT_MODE = bool(enabled)
    logging.info(f"Telegram Silent Mode set to: {_SILENT_MODE}")
    return _SILENT_MODE

def is_silent_mode():
    """Return True if Silent Mode is active."""
    return _SILENT_MODE

class TelegramSendResult(dict):
    """
    Rich result dictionary for Telegram API responses.
    Evaluates to True in boolean contexts if successful, allowing `if send_telegram_message(...)`.
    Allows access to message_id via `.message_id` or `["message_id"]`.
    """
    def __bool__(self):
        return bool(self.get("ok", False))

    @property
    def ok(self):
        return bool(self.get("ok", False))

    @property
    def message_id(self):
        return self.get("message_id")

def is_telegram_enabled():
    """Check if Telegram bot credentials are configured."""
    return bool(os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN))

def get_admin_chat_id():
    """Return default admin chat ID."""
    return os.getenv("TELEGRAM_ADMIN_CHAT_ID", TELEGRAM_ADMIN_CHAT_ID)

def send_telegram_message(text, chat_id=None, parse_mode=None, reply_markup=None, disable_notification=None):
    """
    Send a message via Telegram Bot API with optional parse_mode and keyboard markup.
    Supports Silent Mode (auto-mutes between 22:00 and 07:00, or via manual toggle).
    Falls back gracefully to plain text if formatting tags fail.
    Returns TelegramSendResult (truthy on success, with .message_id).
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    target_chat = chat_id or get_admin_chat_id()
    if not token or not target_chat:
        return TelegramSendResult({"ok": False, "message_id": None, "error": "Missing token or chat_id"})

    # Handle tuple if passed as (text, reply_markup)
    if isinstance(text, (tuple, list)):
        if len(text) >= 2 and (isinstance(text[1], dict) or text[1] is None):
            if not reply_markup:
                reply_markup = text[1]
            text = text[0]
        else:
            text = "\n".join(str(t) for t in text)

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": str(target_chat),
        "text": str(text)[:4096]
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if reply_markup:
        payload["reply_markup"] = reply_markup

    # Determine silent notification
    if disable_notification is None:
        if is_silent_mode():
            disable_notification = True
        else:
            try:
                now_hour = datetime.datetime.now(BANGKOK_TZ).hour
                if now_hour >= 22 or now_hour < 7:
                    disable_notification = True
            except Exception:
                pass

    if disable_notification:
        payload["disable_notification"] = True

    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code == 200:
            res_json = r.json()
            msg_id = res_json.get("result", {}).get("message_id")
            return TelegramSendResult({"ok": True, "message_id": msg_id, "data": res_json.get("result")})
        else:
            logging.warning(f"Telegram sendMessage failed [{r.status_code}]: {r.text}")
            if parse_mode:
                # Retry as plain text in case HTML tags caused 400 Bad Request
                payload.pop("parse_mode", None)
                r2 = requests.post(url, json=payload, timeout=10)
                if r2.status_code == 200:
                    res_json2 = r2.json()
                    msg_id2 = res_json2.get("result", {}).get("message_id")
                    return TelegramSendResult({"ok": True, "message_id": msg_id2, "data": res_json2.get("result")})
            return TelegramSendResult({"ok": False, "message_id": None, "status_code": r.status_code, "text": r.text})
    except Exception as e:
        logging.error(f"Telegram sendMessage exception: {e}")
        return TelegramSendResult({"ok": False, "message_id": None, "error": str(e)})

def delete_telegram_message(chat_id, message_id):
    """
    Delete a message from chat via Telegram Bot API (for auto-cleanup of status/temp messages).
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not chat_id or not message_id:
        return False
    url = f"https://api.telegram.org/bot{token}/deleteMessage"
    try:
        r = requests.post(url, json={"chat_id": str(chat_id), "message_id": int(message_id)}, timeout=5)
        return r.status_code == 200 and r.json().get("ok", False)
    except Exception as e:
        logging.error(f"Telegram deleteMessage exception: {e}")
        return False

def send_telegram_photo(photo_url, caption=None, chat_id=None, reply_markup=None):
    """Send a photo via Telegram Bot API with optional caption and buttons."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    target_chat = chat_id or get_admin_chat_id()
    if not token or not target_chat:
        return False

    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    payload = {
        "chat_id": str(target_chat),
        "photo": photo_url
    }
    if caption:
        payload["caption"] = caption[:1024]
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception as e:
        logging.error(f"Telegram sendPhoto exception: {e}")
        return False

def format_meeting_for_telegram(event, reminder_type, countdown_text):
    """
    Format meeting notification into a clean, modern Telegram Card
    with HTML formatting and 1-Click Meet button.
    Returns: (text, reply_markup)
    """
    title = event.get("title", "การประชุม")
    time_str = ""
    if event.get("time"):
        if hasattr(event["time"], "strftime"):
            time_str = event["time"].strftime("%H:%M")
        else:
            time_str = str(event["time"])
    end_str = ""
    if event.get("end"):
        if hasattr(event["end"], "strftime"):
            end_str = event["end"].strftime("%H:%M")
        else:
            end_str = str(event["end"])

    meet_link = event.get("meet", "")

    emoji = "⏰" if "10m" in reminder_type else "▶️" if "0m" in reminder_type else "📅"
    if reminder_type == "cancelled":
        emoji = "❌"
    elif reminder_type == "rescheduled":
        emoji = "🕒"
    elif reminder_type == "new":
        emoji = "✨"

    lines = [
        f"{emoji} <b>{countdown_text}</b>",
        f"<b>หัวข้อ:</b> {title}",
    ]
    if time_str:
        duration_part = f" - {end_str}" if end_str else ""
        lines.append(f"<b>เวลา:</b> {time_str}{duration_part} น.")
    if meet_link:
        lines.append(f"🔗 <b>เข้าห้องประชุม:</b> {meet_link}")

    attendees = event.get("attendees", [])
    if attendees:
        att_names = []
        for a in attendees:
            if isinstance(a, dict):
                em = a.get("email", "")
                if em:
                    att_names.append(em.split("@")[0])
            elif isinstance(a, str) and "@" in a:
                att_names.append(a.split("@")[0])
        if att_names:
            lines.append(f"👥 <b>ผู้เข้าร่วม:</b> {', '.join(att_names[:5])}")

    event_id = event.get("id", "")
    keyboard = []
    if meet_link and meet_link.startswith("http"):
        keyboard.append([{"text": "📹 กดเข้าห้องประชุมทันที", "url": meet_link}])
    
    if event_id and reminder_type not in ["cancelled"]:
        keyboard.append([
            {"text": "🕒 เลื่อน +15 น.", "callback_data": f"act_resched:{event_id}:15"},
            {"text": "🕒 เลื่อน +30 น.", "callback_data": f"act_resched:{event_id}:30"}
        ])
        keyboard.append([
            {"text": "📅 เลือกวันเลื่อน", "callback_data": f"act_pick_date:{event_id}"},
            {"text": "❌ ขอยกเลิกนัด", "callback_data": f"act_cancel_ask:{event_id}"}
        ])

    markup = {"inline_keyboard": keyboard} if keyboard else None
    return "\n".join(lines), markup

def format_flex_for_telegram(flex_dict):
    """
    Intelligently translate a LINE Flex Card dictionary into a stunning Telegram Card
    with HTML typography, emojis, block separators, and interactive Inline Keyboard buttons.
    Returns: (text, reply_markup)
    """
    if not isinstance(flex_dict, dict):
        return str(flex_dict), None

    alt = flex_dict.get("altText", "")
    bubble = flex_dict.get("contents", {})
    if not isinstance(bubble, dict):
        return alt, None

    header = bubble.get("header", {})
    body = bubble.get("body", {})

    def get_all_texts(node):
        res = []
        if isinstance(node, dict):
            if node.get("type") == "text" and node.get("text"):
                res.append(str(node["text"]))
            for v in node.values():
                res.extend(get_all_texts(v))
        elif isinstance(node, list):
            for i in node:
                res.extend(get_all_texts(i))
        return res

    def get_all_buttons(node):
        btns = []
        if isinstance(node, dict):
            if node.get("type") == "button":
                act = node.get("action", {})
                if act.get("type") == "uri" and act.get("uri"):
                    label = act.get("label") or "เปิดลิงก์"
                    btns.append({"label": label, "url": act["uri"]})
            for v in node.values():
                btns.extend(get_all_buttons(v))
        elif isinstance(node, list):
            for i in node:
                btns.extend(get_all_buttons(i))
        return btns

    header_texts = get_all_texts(header)
    body_texts = get_all_texts(body)
    all_buttons = get_all_buttons(flex_dict)

    lines = []

    # 1. Header Section
    if header_texts:
        title_cand = ""
        for ht in header_texts:
            if "ตาราง" in ht or "ช่วงเวลา" in ht or "ประชุม" in ht:
                title_cand = ht
                break
        
        main_title = title_cand or (header_texts[1] if len(header_texts) > 1 else header_texts[0])
        lines.append(f"🗓️ <b>{main_title}</b>")
        
        detail_sub = [ht for ht in header_texts if ht != main_title and "SCHEDULE" not in ht and "SLOTS" not in ht]
        if detail_sub:
            lines.append(f"<i>{' | '.join(detail_sub[:2])}</i>")
    else:
        lines.append(f"🗓️ <b>{alt}</b>")

    lines.append("━━━━━━━━━━━━━━━━━━")

    # 2. Body Section
    if not body_texts:
        lines.append("<i>ไม่มีรายละเอียดเพิ่มเติม</i>")
    else:
        idx = 0
        while idx < len(body_texts):
            t = body_texts[idx]
            if "🕒" in t or "เวลา:" in t or ("-" in t and ":" in t and len(t) <= 15):
                # Meeting time block
                time_line = t
                title_line = body_texts[idx + 1] if idx + 1 < len(body_texts) else ""
                lines.append(f"🕒 <b>{time_line.replace('🕒', '').strip()}</b>")
                if title_line:
                    lines.append(f"📌 <b>{title_line}</b>\n")
                    idx += 2
                    continue
            elif "🟢" in t or "ช่วงเวลาว่าง" in t:
                lines.append("━━━━━━━━━━━━━━━━━━")
                lines.append(f"🟢 <b>{t}</b>")
            elif "⚠️" in t or "ชนกัน" in t:
                lines.append("━━━━━━━━━━━━━━━━━━")
                lines.append(f"⚠️ <b>{t}</b>")
            elif "🎉" in t or "ไม่มีนัดหมาย" in t:
                lines.append(f"🎉 <b>{t}</b>")
            elif "📍" in t or "meet.google.com" in t:
                lines.append(f"   {t}")
            else:
                lines.append(t)
            idx += 1

    # 3. Interactive Inline Buttons
    keyboard = []
    meet_row = []
    other_row = []
    meet_idx = 1

    for b in all_buttons:
        url = b.get("url", "")
        lbl = b.get("label", "เปิดลิงก์")
        if "meet.google.com" in url or "zoom.us" in url:
            meet_row.append({"text": f"📹 เข้า Meet #{meet_idx}", "url": url})
            meet_idx += 1
        elif "dashboard" in lbl.lower() or "แดชบอร์ด" in lbl:
            other_row.append({"text": "🌐 เปิด Web Dashboard", "url": url})
        else:
            other_row.append({"text": lbl, "url": url})

    if meet_row:
        for r in range(0, len(meet_row), 2):
            keyboard.append(meet_row[r:r+2])
    if other_row:
        keyboard.append(other_row)

    markup = {"inline_keyboard": keyboard} if keyboard else None
    return "\n".join(lines).strip(), markup

def set_telegram_webhook(webhook_url):
    """Register or update Telegram webhook endpoint."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token:
        return False
    url = f"https://api.telegram.org/bot{token}/setWebhook"
    try:
        r = requests.post(url, json={"url": webhook_url}, timeout=10)
        return r.status_code == 200 and r.json().get("ok", False)
    except Exception as e:
        logging.error(f"Error setting Telegram webhook: {e}")
        return False

def get_main_reply_keyboard(dashboard_url=None):
    """
    Generate Telegram Persistent ReplyKeyboardMarkup (Feature #18).
    Attaches 4 high-frequency action buttons directly below user keyboard.
    """
    dash_url = dashboard_url or os.getenv("PUBLIC_URL") or os.getenv("RAILWAY_PUBLIC_DOMAIN", "https://meeting-bot-production-8774.up.railway.app")
    if dash_url and not dash_url.startswith("http"):
        dash_url = f"https://{dash_url}"
    
    dash_btn = {"text": "🌐 เปิดแดชบอร์ด"}
    if dash_url and dash_url.startswith("https://"):
        dash_btn = {"text": "🌐 เปิดแดชบอร์ด", "web_app": {"url": dash_url}}

    return {
        "keyboard": [
            [{"text": "📅 ตารางวันนี้"}, {"text": "⏳ คิวถัดไป"}],
            [{"text": "🟢 เวลาว่างวันนี้"}, dash_btn]
        ],
        "resize_keyboard": True,
        "is_persistent": True
    }

def set_chat_menu_button(chat_id=None, web_app_url=None):
    """
    Configure native Telegram Mini App Menu Button (Feature #1).
    Replaces default Telegram command button with 1-Click Web App launcher.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token:
        return False
    url = f"https://api.telegram.org/bot{token}/setChatMenuButton"
    dash_url = web_app_url or os.getenv("PUBLIC_URL") or os.getenv("RAILWAY_PUBLIC_DOMAIN", "https://meeting-bot-production-8774.up.railway.app")
    if dash_url and not dash_url.startswith("http"):
        dash_url = f"https://{dash_url}"

    payload = {}
    if chat_id:
        try:
            payload["chat_id"] = int(chat_id)
        except Exception:
            payload["chat_id"] = chat_id

    if dash_url and dash_url.startswith("https://"):
        payload["menu_button"] = {
            "type": "web_app",
            "text": "🌐 แดชบอร์ด",
            "web_app": {"url": dash_url}
        }
    else:
        payload["menu_button"] = {"type": "default"}

    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200 and r.json().get("ok", False)
    except Exception as e:
        logging.error(f"setChatMenuButton error: {e}")
        return False

def verify_telegram_webapp_data(init_data: str, bot_token: str = None) -> dict:
    """
    Cryptographically verify Telegram WebApp initData string using HMAC-SHA256.
    Ensures safe, seamless auto-login into Web Dashboard without passcodes.
    Returns user dict if valid, else None.
    """
    token = bot_token or os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not init_data:
        return None

    try:
        parsed = urllib.parse.parse_qs(init_data)
        if "hash" not in parsed:
            return None
        received_hash = parsed["hash"][0]

        data_pairs = []
        for k in sorted(parsed.keys()):
            if k != "hash":
                data_pairs.append(f"{k}={parsed[k][0]}")
        data_check_string = "\n".join(data_pairs)

        secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

        if hmac.compare_digest(calculated_hash, received_hash):
            user_json = parsed.get("user", [None])[0]
            if user_json:
                return json.loads(user_json)
            return {"authenticated": True}
        return None
    except Exception as e:
        logging.error(f"Telegram WebApp verification failed: {e}")
        return None

def answer_callback_query(callback_query_id, text=None, show_alert=False):
    """
    Acknowledge a Telegram Inline Keyboard button press (Feature #3).
    Removes loading spinner from the tapped button, optionally displays toast message.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not callback_query_id:
        return False
    url = f"https://api.telegram.org/bot{token}/answerCallbackQuery"
    payload = {"callback_query_id": str(callback_query_id)}
    if text:
        payload["text"] = str(text)[:200]
    if show_alert:
        payload["show_alert"] = True
    try:
        r = requests.post(url, json=payload, timeout=5)
        return r.status_code == 200
    except Exception as e:
        logging.error(f"answerCallbackQuery error: {e}")
        return False

def edit_telegram_message(chat_id, message_id, text=None, parse_mode=None, reply_markup=None):
    """
    In-place update an existing message text and buttons without sending a new message.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not chat_id or not message_id or not text:
        return False
    url = f"https://api.telegram.org/bot{token}/editMessageText"
    payload = {
        "chat_id": str(chat_id),
        "message_id": int(message_id),
        "text": str(text)[:4096]
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception as e:
        logging.error(f"editMessageText error: {e}")
        return False

def edit_telegram_message_reply_markup(chat_id, message_id, reply_markup=None):
    """
    In-place update only the Inline Keyboard markup of an existing message (e.g. paging calendar).
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not chat_id or not message_id:
        return False
    url = f"https://api.telegram.org/bot{token}/editMessageReplyMarkup"
    payload = {
        "chat_id": str(chat_id),
        "message_id": int(message_id),
        "reply_markup": reply_markup or {"inline_keyboard": []}
    }
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception as e:
        logging.error(f"editMessageReplyMarkup error: {e}")
        return False

def generate_calendar_keyboard(event_id, year, month):
    """
    Generate an interactive monthly calendar inline keyboard for picking dates (Feature #15).
    Allows 2-tap date picking for rescheduling or checking schedules.
    """
    thai_months = [
        "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
        "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."
    ]
    m_name = thai_months[month - 1]

    # Calculate previous and next months
    prev_m = 12 if month == 1 else month - 1
    prev_y = year - 1 if month == 1 else year
    next_m = 1 if month == 12 else month + 1
    next_y = year + 1 if month == 12 else year

    keyboard = [
        [
            {"text": "◀️", "callback_data": f"cal_nav:{event_id}:{prev_y}:{prev_m}"},
            {"text": f"🗓️ {m_name} {year + 543}", "callback_data": "noop"},
            {"text": "▶️", "callback_data": f"cal_nav:{event_id}:{next_y}:{next_m}"}
        ],
        [
            {"text": "จ", "callback_data": "noop"},
            {"text": "อ", "callback_data": "noop"},
            {"text": "พ", "callback_data": "noop"},
            {"text": "พฤ", "callback_data": "noop"},
            {"text": "ศ", "callback_data": "noop"},
            {"text": "ส", "callback_data": "noop"},
            {"text": "อา", "callback_data": "noop"}
        ]
    ]

    cal = calendar.monthcalendar(year, month)
    today_dt = datetime.datetime.now(BANGKOK_TZ).date()

    for week in cal:
        row = []
        for day in week:
            if day == 0:
                row.append({"text": " ", "callback_data": "noop"})
            else:
                d_obj = datetime.date(year, month, day)
                is_today = (d_obj == today_dt)
                txt = f"•{day}•" if is_today else str(day)
                date_str = f"{year}-{month:02d}-{day:02d}"
                row.append({"text": txt, "callback_data": f"cal_sel:{event_id}:{date_str}"})
        keyboard.append(row)

    keyboard.append([{"text": "🔙 ยกเลิก / ปิดปฏิทิน", "callback_data": f"cal_close:{event_id}"}])
    return {"inline_keyboard": keyboard}

def download_telegram_file_bytes(file_id):
    """
    Download raw file bytes (audio/voice or image) from Telegram servers into memory.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not file_id:
        return None
    url = f"https://api.telegram.org/bot{token}/getFile"
    try:
        r = requests.get(url, params={"file_id": str(file_id)}, timeout=10)
        if r.status_code == 200:
            file_path = r.json().get("result", {}).get("file_path")
            if file_path:
                dl_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
                dl_r = requests.get(dl_url, timeout=15)
                if dl_r.status_code == 200:
                    return dl_r.content
        return None
    except Exception as e:
        logging.error(f"download_telegram_file_bytes error: {e}")
        return None

def pin_chat_message(chat_id, message_id, disable_notification=True):
    """
    Pin a message in Telegram chat (Feature #4: Live Pinned Agenda).
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not chat_id or not message_id:
        return False
    url = f"https://api.telegram.org/bot{token}/pinChatMessage"
    payload = {
        "chat_id": str(chat_id),
        "message_id": int(message_id),
        "disable_notification": bool(disable_notification)
    }
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200 and r.json().get("ok", False)
    except Exception as e:
        logging.error(f"pinChatMessage error: {e}")
        return False

def unpin_chat_message(chat_id, message_id=None):
    """Unpin message in chat."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/unpinChatMessage"
    payload = {"chat_id": str(chat_id)}
    if message_id:
        payload["message_id"] = int(message_id)
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception as e:
        logging.error(f"unpinChatMessage error: {e}")
        return False

def answer_inline_query(inline_query_id, results, cache_time=10):
    """
    Deliver inline search results to Telegram clients (Feature #6: Inline Query Mode).
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
    if not token or not inline_query_id:
        return False
    url = f"https://api.telegram.org/bot{token}/answerInlineQuery"
    payload = {
        "inline_query_id": str(inline_query_id),
        "results": results,
        "cache_time": int(cache_time)
    }
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200 and r.json().get("ok", False)
    except Exception as e:
        logging.error(f"answerInlineQuery error: {e}")
        return False

def build_pinned_agenda_text(events, free_slots=None):
    """
    Construct a clean, rich Live Pinned Agenda card in HTML for Telegram.
    """
    now = datetime.datetime.now(BANGKOK_TZ)
    thai_months = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    date_str = f"{now.day} {thai_months[now.month - 1]} {now.year + 543}"

    lines = [
        f"📌 <b>[Live Pinned Agenda] ตารางงานวันนี้: {date_str}</b>",
        "━━━━━━━━━━━━━━━━━━"
    ]

    if not events:
        lines.append("🎉 <i>วันนี้ไม่มีนัดหมายประชุม สามารถทำงานโฟกัสได้เต็มที่ครับ</i>")
    else:
        for ev in events:
            t_start = ev["time"].strftime("%H:%M") if hasattr(ev.get("time"), "strftime") else str(ev.get("time"))
            t_end = ev["end"].strftime("%H:%M") if hasattr(ev.get("end"), "strftime") else str(ev.get("end"))
            meet_icon = "📹 " if ev.get("meet") else "📌 "
            lines.append(f"🕒 <b>{t_start} - {t_end} น.</b> {meet_icon}<b>{ev.get('title', 'การประชุม')}</b>")

    if free_slots:
        lines.append("━━━━━━━━━━━━━━━━━━")
        lines.append("🟢 <b>ช่วงเวลาว่างวันนี้:</b>")
        for s in free_slots[:3]:
            fs_str = s[0].strftime("%H:%M")
            fe_str = s[1].strftime("%H:%M")
            lines.append(f"• {fs_str} - {fe_str} น.")

    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append(f"🔄 <i>อัปเดตล่าสุด: {now.strftime('%H:%M:%S')} น.</i>")
    return "\n".join(lines)

_PINNED_AGENDA_CACHE = {"date": None, "msg_id": None}

def update_live_pinned_agenda(events, free_slots=None, chat_id=None):
    """
    Update the daily pinned agenda in Telegram chat (in-place edit if exists, else pin new message).
    """
    global _PINNED_AGENDA_CACHE
    target_chat = chat_id or get_admin_chat_id()
    if not target_chat:
        return False

    now = datetime.datetime.now(BANGKOK_TZ)
    today_str = now.strftime("%Y-%m-%d")
    text = build_pinned_agenda_text(events, free_slots=free_slots)

    # If already pinned today, edit message in-place
    if _PINNED_AGENDA_CACHE.get("date") == today_str and _PINNED_AGENDA_CACHE.get("msg_id"):
        ok = edit_telegram_message(target_chat, _PINNED_AGENDA_CACHE["msg_id"], text=text, parse_mode="HTML")
        if ok:
            return True

    # Otherwise send new and pin
    res = send_telegram_message(text, chat_id=target_chat, parse_mode="HTML", disable_notification=True)
    if res and res.message_id:
        pin_ok = pin_chat_message(target_chat, res.message_id, disable_notification=True)
        if pin_ok:
            _PINNED_AGENDA_CACHE["date"] = today_str
            _PINNED_AGENDA_CACHE["msg_id"] = res.message_id
            return True
    return False



