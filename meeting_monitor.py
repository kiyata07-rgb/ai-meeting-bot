import datetime
from zoneinfo import ZoneInfo
import requests
import time
import json
import os
import re
import sys
import threading
import logging
import uuid
import urllib.request
import urllib.parse
from dotenv import load_dotenv

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

import ai_helper

# ================= CONFIG =================

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(os.path.join(BASE_DIR, ".env"))

LINE_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")
USER_ID = os.getenv("LINE_USER_ID", "")

# Watchdog Bot Security Guard Configuration
WATCHDOG_CHANNEL_ID = os.getenv("WATCHDOG_CHANNEL_ID", "")
WATCHDOG_CHANNEL_SECRET = os.getenv("WATCHDOG_CHANNEL_SECRET", "")
WATCHDOG_USER_ID = os.getenv("WATCHDOG_USER_ID", USER_ID)

_watchdog_token_cache = {
    "token": None,
    "expires_at": 0
}

TIMEZONE_STR = os.getenv("TIMEZONE", "Asia/Bangkok")
try:
    BANGKOK_TZ = ZoneInfo(TIMEZONE_STR)
except Exception:
    BANGKOK_TZ = datetime.timezone(datetime.timedelta(hours=7))

POLLING_INTERVAL = int(os.getenv("POLLING_INTERVAL_SECONDS", "10"))
DETECTION_WINDOW_DAYS = 30

SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events"
]

TOKEN_FILE = os.path.join(BASE_DIR, "token.json")
CREDS_FILE = os.path.join(BASE_DIR, "credentials.json")
STATE_FILE = os.path.join(BASE_DIR, "meeting_state.json")
LOG_FILE = os.path.join(BASE_DIR, "meeting_bot.log")

# Set console to UTF-8 if possible
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ================= LOG =================

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    encoding="utf-8"
)

def log(msg, level="info"):
    timestamp = datetime.datetime.now(BANGKOK_TZ).strftime("%H:%M:%S")
    log_text = f"[{timestamp}] {msg}"
    try:
        print(log_text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(log_text.encode(encoding, errors="replace").decode(encoding))

    if level == "error":
        logging.error(msg)
    elif level == "warning":
        logging.warning(msg)
    else:
        logging.info(msg)

# ================= LINE API =================

_user_push_timestamps = {}
ATTENDEE_PUSH_COOLDOWN_SECONDS = 180  # 3 minutes cooldown for non-admin attendees
ADMIN_PUSH_COOLDOWN_SECONDS = 3       # 3 seconds cooldown for admin bursts

_MOCK_LINE_PUSH = None

def set_mock_push(enabled=True):
    """
    Explicitly enable or disable LINE push mocking.
    When enabled, no real LINE push messages are sent (100% push quota saved).
    """
    global _MOCK_LINE_PUSH
    _MOCK_LINE_PUSH = bool(enabled)
    log(f"🛡️ LINE Push Mocking is now {'ENABLED' if _MOCK_LINE_PUSH else 'DISABLED'} (Zero Push Quota Consumption Mode).")

def is_mock_push_active():
    """
    Check if LINE push should be mocked.
    Returns True if:
    1. Explicitly toggled via set_mock_push(True)
    2. Environment variable MOCK_LINE_PUSH / LINE_DRY_RUN / TESTING is set to true
    3. Running within an automated test runner (unittest, pytest)
    """
    global _MOCK_LINE_PUSH
    if _MOCK_LINE_PUSH is not None:
        return _MOCK_LINE_PUSH

    env_val = os.getenv("MOCK_LINE_PUSH") or os.getenv("LINE_DRY_RUN") or os.getenv("TESTING")
    if env_val and env_val.strip().lower() in ("true", "1", "yes"):
        return True

    # Auto-detect test execution
    if "unittest" in sys.modules or "pytest" in sys.modules:
        main_mod = sys.modules.get("__main__")
        if main_mod:
            main_file = getattr(main_mod, "__file__", "") or ""
            if "test" in main_file.lower() or "unittest" in main_file.lower():
                return True
    return False

def push(messages, to_user_id=None, is_urgent=False):
    """Push messages to LINE user with retry mechanism, emergency silence check, and rate limiting."""
    target_id = to_user_id or USER_ID
    if not LINE_TOKEN or not target_id:
        log("LINE_TOKEN or target_id not configured", "warning")
        return False

    # 1. Emergency Silence Killswitch
    if not is_urgent and is_emergency_silence():
        log(f"🚨 SILENCE MODE ACTIVE: Outbound push to {target_id[:8]}... suppressed by Emergency Silence killswitch.", "warning")
        return False

    # 2. Per-User Blast Radius Limiter (Cooldown)
    now_ts = time.time()
    last_ts = _user_push_timestamps.get(target_id, 0)
    cooldown = ADMIN_PUSH_COOLDOWN_SECONDS if (target_id == USER_ID) else ATTENDEE_PUSH_COOLDOWN_SECONDS
    elapsed = now_ts - last_ts
    if not is_urgent and elapsed < cooldown:
        log(f"⏳ BLAST RADIUS LIMITER: Push to {target_id[:8]}... suppressed (sent {int(elapsed)}s ago < {cooldown}s cooldown).", "warning")
        return False

    # 3. Dry-Run / Test Mock Push Guard (Zero Push Quota Consumption)
    is_already_mocked = hasattr(requests.post, "assert_called") or type(requests.post).__name__ in ("MagicMock", "Mock")
    if is_mock_push_active() and not is_already_mocked:
        _user_push_timestamps[target_id] = time.time()
        msg_count = len(messages) if isinstance(messages, list) else 1
        log(f"🛡️ [MOCK PUSH] LINE push to {target_id[:8]}... simulated successfully (Saved {msg_count} Push Quota). Messages: {msg_count}")
        return True

    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Authorization": f"Bearer {LINE_TOKEN}",
        "Content-Type": "application/json"
    }
    body = {
        "to": target_id,
        "messages": messages
    }

    for attempt in range(1, 4):
        try:
            r = requests.post(url, headers=headers, json=body, timeout=10)
            if r.status_code == 200:
                _user_push_timestamps[target_id] = time.time()
                log(f"LINE push successful to {target_id[:8]}... (attempt {attempt})")
                return True
            else:
                log(f"LINE push failed [{r.status_code}] to {target_id[:8]}...: {r.text}", "warning")
                if r.status_code == 400 and messages and messages[0].get("type") == "flex":
                    log("Flex message rejected by LINE API, falling back to text", "warning")
                    alt_text = messages[0].get("altText", "Meeting Notification")
                    return push_text(alt_text, to_user_id=target_id, is_urgent=is_urgent)
        except Exception as e:
            log(f"LINE request exception (attempt {attempt}): {e}", "error")
        time.sleep(2)
    return False

def push_text(text, to_user_id=None, is_urgent=False):
    """Send a plain text message to LINE."""
    log(f"Send LINE Text to {to_user_id or USER_ID}: {text.splitlines()[0] if text else ''}")
    return push([{
        "type": "text",
        "text": text[:4900]
    }], to_user_id=to_user_id, is_urgent=is_urgent)

def notify_event_attendees(event_or_emails, messages, exclude_line_user_ids=None, is_urgent=False):
    """
    Send LINE notification messages to all registered attendees of an event.
    event_or_emails: event dict (containing 'attendees') or a list of email strings.
    messages: list of LINE message dicts (e.g. [flex_msg])
    exclude_line_user_ids: optional set or list of line_user_id strings to skip (e.g. sender or admin).
    """
    if not messages:
        return []

    # 🔒 SAFETY GUARD: Suppress push to other attendees during tests or if ONLY_NOTIFY_ADMIN is enabled
    only_admin = os.getenv("ONLY_NOTIFY_ADMIN", "false").strip().lower() in ("true", "1", "yes")
    if only_admin:
        log("🔒 SAFE MODE: ONLY_NOTIFY_ADMIN is active. Suppressing notifications to other attendees.")
        return []

    if isinstance(event_or_emails, dict):
        t_lower = str(event_or_emails.get("title", "")).lower()
        d_lower = str(event_or_emails.get("description", "")).lower()
        if any(k in t_lower or k in d_lower for k in ["test", "ทดสอบ", "mock", "debug", "demo", "#test"]):
            log(f"🔒 SAFE MODE: Test meeting detected ('{event_or_emails.get('title')}'). Suppressing push to other attendees.")
            return []

    emails = []
    if isinstance(event_or_emails, dict):
        attendees = event_or_emails.get("attendees", [])
        for a in attendees:
            if isinstance(a, dict):
                em = a.get("email")
                if em:
                    emails.append(em.strip().lower())
            elif isinstance(a, str) and "@" in a:
                emails.append(a.strip().lower())
    elif isinstance(event_or_emails, (list, set, tuple)):
        for item in event_or_emails:
            if isinstance(item, str) and "@" in item:
                emails.append(item.strip().lower())
            elif isinstance(item, dict):
                em = item.get("email")
                if em:
                    emails.append(em.strip().lower())

    if not emails:
        return []

    import db
    recipients = db.get_attendees_line_recipients(emails)
    if not recipients:
        return []

    exclude_set = set(exclude_line_user_ids or [])
    sent_to = []
    for r in recipients:
        line_uid = r["line_user_id"]
        if line_uid in exclude_set:
            continue
        log(f"Pushing notification to attendee {r['nickname']} ({r['email']}) -> {line_uid[:8]}...")
        ok = push(messages, to_user_id=line_uid, is_urgent=is_urgent)
        if ok:
            sent_to.append(r["nickname"])
            exclude_set.add(line_uid)

    return sent_to


def push_image(image_url, preview_url=None, alt_text="Image Notification"):
    """Push an image message to LINE and mirror to Telegram if enabled."""
    if not preview_url:
        preview_url = image_url
    log(f"Send LINE Image: {image_url}")
    try:
        import telegram_bot
        if telegram_bot.is_telegram_enabled():
            telegram_bot.send_telegram_photo(image_url, caption=alt_text)
    except Exception as e:
        log(f"Telegram photo mirror notice: {e}", "warning")
    return push([{
        "type": "image",
        "originalContentUrl": image_url,
        "previewImageUrl": preview_url
    }])

def build_member_alert_flex(user_data):
    """Construct a clean, high-visibility LINE Flex card for new member registration approval with 1-Click inline action buttons."""
    fn = user_data.get("full_name", "ผู้ใช้ใหม่")
    nn = user_data.get("nickname", "-")
    em = user_data.get("email", "-")
    dept = user_data.get("department", "-")
    uid = user_data.get("id", "")
    line_uid = user_data.get("line_user_id", "")
    dashboard_url = os.environ.get("PUBLIC_BASE_URL") or os.environ.get("PUBLIC_URL") or "https://meeting-bot-production-8774.up.railway.app"

    # Action Buttons: 2 columns [✅ อนุมัติ] [❌ ปฏิเสธ]
    buttons_box = {
        "type": "box",
        "layout": "horizontal",
        "spacing": "md",
        "contents": [
            {
                "type": "button",
                "style": "primary",
                "color": "#10B981",
                "height": "sm",
                "action": {
                    "type": "postback",
                    "label": "✅ อนุมัติ",
                    "data": f"action=approve_user&user_id={uid}",
                    "displayText": f"✅ อนุมัติผู้ใช้: คุณ{fn} ({nn})"
                }
            },
            {
                "type": "button",
                "style": "primary",
                "color": "#EF4444",
                "height": "sm",
                "action": {
                    "type": "postback",
                    "label": "❌ ปฏิเสธ",
                    "data": f"action=reject_user&user_id={uid}",
                    "displayText": f"❌ ปฏิเสธคำขอ: คุณ{fn} ({nn})"
                }
            }
        ]
    }

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#4F46E5",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "🔔 NEW REGISTRATION", "size": "xs", "weight": "bold", "color": "#C7D2FE"},
                {"type": "text", "text": "สมาชิกใหม่ขอลงทะเบียน", "size": "lg", "weight": "bold", "color": "#FFFFFF", "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "paddingAll": "16px",
            "contents": [
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "👤 ชื่อ", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": f"คุณ{fn} ({nn})", "size": "sm", "weight": "bold", "color": "#1E293B", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "📧 อีเมล", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": em, "size": "sm", "color": "#0284C7", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "💼 แผนก", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": dept, "size": "sm", "color": "#334155", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "💬 LINE ID", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": (line_uid[:12] + "...") if line_uid else "ยังไม่ระบุ", "size": "sm", "color": "#10B981" if line_uid else "#94A3B8", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "⏳ สถานะ", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": "รอการอนุมัติ (Pending)", "size": "sm", "weight": "bold", "color": "#D97706", "flex": 5}
                    ]
                }
            ]
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "14px",
            "contents": [
                buttons_box,
                {
                    "type": "button",
                    "style": "link",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "🌐 จัดการบน Dashboard",
                        "uri": dashboard_url
                    }
                }
            ]
        }
    }
    return {
        "type": "flex",
        "altText": f"🔔 สมาชิกใหม่ขอลงทะเบียน: คุณ{fn} ({nn})",
        "contents": bubble
    }

def build_admin_approval_result_flex(user, action, admin_name="Admin น้องปอนด์"):
    """Construct Flex card showing result of member approval action for Admin (Nong Pond)."""
    fn = user.get("full_name", "สมาชิก")
    nn = user.get("nickname", "")
    em = user.get("email", "-")
    dept = user.get("department", "-")
    now_th = datetime.datetime.now(BANGKOK_TZ).strftime("%d/%m/%Y %H:%M:%S")

    if action == "approve":
        hdr_bg = "#10B981"
        hdr_tag = "✅ APPROVED"
        hdr_title = "อนุมัติสมาชิกสำเร็จเรียบร้อย!"
        status_txt = "เปิดใช้งานระบบแล้ว (Active)"
        status_color = "#10B981"
        desc_txt = "ระบบได้เปิดสิทธิ์การใช้งานและส่งการ์ดต้อนรับให้สมาชิกแล้วครับ"
    elif action == "reject":
        hdr_bg = "#EF4444"
        hdr_tag = "❌ REJECTED"
        hdr_title = "ปฏิเสธคำขอลงทะเบียนแล้ว"
        status_txt = "ปฏิเสธการลงทะเบียน (Rejected)"
        status_color = "#EF4444"
        desc_txt = "ระบบได้บันทึกการปฏิเสธคำขอลงทะเบียนของสมาชิกท่านนี้แล้วครับ"
    elif action == "already_approved":
        hdr_bg = "#F59E0B"
        hdr_tag = "ℹ️ ALREADY ACTIVE"
        hdr_title = "สมาชิกนี้ได้รับการอนุมัติไปแล้ว"
        status_txt = "เปิดใช้งานอยู่แล้ว (Active)"
        status_color = "#10B981"
        desc_txt = "บัญชีนี้ได้รับการอนุมัติใช้งานไปแล้ว ไม่จำเป็นต้องกดซ้ำครับ"
    elif action == "already_rejected":
        hdr_bg = "#64748B"
        hdr_tag = "ℹ️ ALREADY REJECTED"
        hdr_title = "สมาชิกนี้ถูกปฏิเสธไปแล้ว"
        status_txt = "ถูกปฏิเสธแล้ว (Rejected)"
        status_color = "#EF4444"
        desc_txt = "บัญชีนี้ได้ถูกปฏิเสธไปแล้วก่อนหน้านี้ครับ"
    else:
        hdr_bg = "#6366F1"
        hdr_tag = "ℹ️ NOTIFICATION"
        hdr_title = "แจ้งผลการดำเนินการ"
        status_txt = str(action)
        status_color = "#6366F1"
        desc_txt = ""

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": hdr_bg,
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": hdr_tag, "size": "xs", "weight": "bold", "color": "#FFFFFF"},
                {"type": "text", "text": hdr_title, "size": "md", "weight": "bold", "color": "#FFFFFF", "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "16px",
            "contents": [
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "👤 สมาชิก", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": f"คุณ{fn} ({nn})" if nn else f"คุณ{fn}", "size": "sm", "weight": "bold", "color": "#1E293B", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "📧 อีเมล", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": em, "size": "sm", "color": "#0284C7", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "💼 แผนก", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": dept, "size": "sm", "color": "#334155", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "🛡️ ผู้ดำเนินการ", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": admin_name, "size": "sm", "weight": "bold", "color": "#4F46E5", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": "⏰ เวลา", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": now_th, "size": "sm", "color": "#64748B", "flex": 5}
                    ]
                },
                {
                    "type": "box",
                    "layout": "horizontal",
                    "margin": "md",
                    "contents": [
                        {"type": "text", "text": "📌 ผลลัพธ์", "size": "sm", "color": "#64748B", "flex": 2},
                        {"type": "text", "text": status_txt, "size": "sm", "weight": "bold", "color": status_color, "flex": 5}
                    ]
                },
                {"type": "separator", "margin": "md"},
                {"type": "text", "text": desc_txt, "size": "xs", "color": "#64748B", "wrap": True, "margin": "md"}
            ]
        }
    }
    return {
        "type": "flex",
        "altText": f"[{hdr_tag}] {hdr_title} - คุณ{fn}",
        "contents": bubble
    }

def build_user_welcome_flex(user):
    """Construct Flex card sent to applicant's LINE when approved."""
    fn = user.get("full_name", "สมาชิก")
    nn = user.get("nickname", "")
    dashboard_url = os.environ.get("PUBLIC_BASE_URL") or os.environ.get("PUBLIC_URL") or "https://meeting-bot-production-8774.up.railway.app"

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#10B981",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "🎉 WELCOME TO MEETING BOT", "size": "xs", "weight": "bold", "color": "#A7F3D0"},
                {"type": "text", "text": "ยินดีต้อนรับ! บัญชีของคุณพร้อมใช้งานแล้ว", "size": "md", "weight": "bold", "color": "#FFFFFF", "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": f"สวัสดีครับคุณ{fn} ({nn}) 👋" if nn else f"สวัสดีครับคุณ{fn} 👋", "size": "md", "weight": "bold", "color": "#1E293B"},
                {"type": "text", "text": "ผู้ดูแลระบบได้อนุมัติการสมัครสมาชิกของคุณเรียบร้อยแล้ว คุณสามารถใช้งานผู้ช่วยประชุมอัจฉริยะ 'พรี่โต' ได้ทันทีครับ!", "size": "sm", "color": "#475569", "wrap": True, "margin": "sm"},
                {"type": "separator", "margin": "md"},
                {"type": "text", "text": "💡 วิธีเริ่มต้นใช้งาน:", "size": "sm", "weight": "bold", "color": "#1E293B", "margin": "md"},
                {"type": "text", "text": "• พิมพ์ /today หรือแตะเมนูด้านล่าง เพื่อดูประชุมวันนี้\n• พิมพ์ /free เพื่อค้นหาช่วงเวลาว่างสำหรับนัดหมาย\n• บอทจะแจ้งเตือนการประชุมล่วงหน้าให้อัตโนมัติ", "size": "xs", "color": "#334155", "wrap": True, "margin": "xs"}
            ]
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "14px",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#10B981",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "🌐 เข้าสู่ระบบ Meeting Dashboard",
                        "uri": dashboard_url
                    }
                }
            ]
        }
    }
    return {
        "type": "flex",
        "altText": f"🎉 ยินดีต้อนรับคุณ{fn}! บัญชีของคุณได้รับการอนุมัติใช้งานแล้ว",
        "contents": bubble
    }

def build_user_rejection_flex(user):
    """Construct polite Flex card sent to applicant if rejected."""
    fn = user.get("full_name", "ผู้สมัคร")
    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#64748B",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "📢 REGISTRATION STATUS", "size": "xs", "weight": "bold", "color": "#E2E8F0"},
                {"type": "text", "text": "แจ้งผลการสมัครสมาชิก Meeting Bot", "size": "md", "weight": "bold", "color": "#FFFFFF", "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": f"เรียนคุณ{fn}", "size": "md", "weight": "bold", "color": "#1E293B"},
                {"type": "text", "text": "คำขอลงทะเบียนเข้าใช้งานระบบของคุณไม่ได้รับการอนุมัติในครั้งนี้\n\nหากคุณคิดว่าเป็นข้อผิดพลาดหรือต้องการสอบถามเพิ่มเติม กรุณาติดต่อฝ่ายผู้ดูแลระบบ (Admin) โดยตรงครับ", "size": "sm", "color": "#475569", "wrap": True, "margin": "sm"}
            ]
        }
    }
    return {
        "type": "flex",
        "altText": "📢 แจ้งผลการลงทะเบียน Meeting Bot",
        "contents": bubble
    }

def handle_postback(postback_data, sender_id=None):
    """
    Handle LINE postback events (e.g. 1-Click approval/rejection of new user registrations).
    Strictly verifies sender_id matches Admin (USER_ID).
    Returns a Flex message dict to reply to Admin via LINE Reply API (free 0 baht).
    """
    import db
    import urllib.parse

    admin_line_id = USER_ID or os.getenv("LINE_USER_ID", "")
    if sender_id and sender_id != admin_line_id:
        log(f"Security Alert: Unauthorized postback attempt from {sender_id}", "warning")
        return {
            "type": "text",
            "text": "⛔ สิทธิ์ไม่เพียงพอ: เฉพาะผู้ดูแลระบบ (Admin) เท่านั้นที่สามารถอนุมัติได้ครับ"
        }

    parsed = urllib.parse.parse_qs(postback_data)
    action = parsed.get("action", [""])[0]
    user_id_str = parsed.get("user_id", [""])[0]

    if not action or not user_id_str:
        return {"type": "text", "text": "⚠️ ข้อมูลคำขอไม่ถูกต้อง (Missing action or user_id)"}

    try:
        uid = int(user_id_str)
    except ValueError:
        return {"type": "text", "text": "⚠️ รหัสผู้ใช้ไม่ถูกต้อง"}

    user = db.get_user_by_id(uid)
    if not user:
        return {"type": "text", "text": f"❌ ไม่พบผู้ใช้งาน ID #{uid} ในระบบ"}

    curr_status = user.get("status", "pending")

    if action == "approve_user":
        if curr_status in ("active", "approved"):
            return build_admin_approval_result_flex(user, "already_approved", admin_name="Admin น้องปอนด์")

        db.update_user_status(uid, "active", approved_by="Admin น้องปอนด์")
        user["status"] = "active"
        log(f"Admin approved user #{uid} ({user.get('email')})")

        # Link line_user_id if not linked yet
        applicant_line_id = user.get("line_user_id")
        if not applicant_line_id:
            attendees = db.get_attendees_line_recipients([user.get("email")])
            if attendees:
                applicant_line_id = attendees[0].get("line_user_id")
                if applicant_line_id:
                    db.link_user_line_id(uid, applicant_line_id)

        if applicant_line_id:
            try:
                welcome_card = build_user_welcome_flex(user)
                push([welcome_card], to_user_id=applicant_line_id)
                log(f"Pushed welcome flex card to newly approved user {applicant_line_id[:8]}...")
            except Exception as e:
                log(f"Failed to push welcome card to user {applicant_line_id}: {e}", "warning")

        return build_admin_approval_result_flex(user, "approve", admin_name="Admin น้องปอนด์")

    elif action == "reject_user":
        if curr_status == "rejected":
            return build_admin_approval_result_flex(user, "already_rejected", admin_name="Admin น้องปอนด์")

        db.update_user_status(uid, "rejected", approved_by="Admin น้องปอนด์")
        user["status"] = "rejected"
        log(f"Admin rejected user #{uid} ({user.get('email')})")

        applicant_line_id = user.get("line_user_id")
        if applicant_line_id:
            try:
                reject_card = build_user_rejection_flex(user)
                push([reject_card], to_user_id=applicant_line_id)
                log(f"Pushed rejection flex card to user {applicant_line_id[:8]}...")
            except Exception as e:
                log(f"Failed to push rejection card to user {applicant_line_id}: {e}", "warning")

        return build_admin_approval_result_flex(user, "reject", admin_name="Admin น้องปอนด์")

    return {"type": "text", "text": f"❓ ไม่รู้จักคำสั่ง: {action}"}

def notify_admin_new_user_registration(user_data):
    """
    Send a LINE notification to Admin (Nong Pond) when a new user registers.
    Attempts rich Flex card first, falls back to text.
    """
    try:
        flex_msg = build_member_alert_flex(user_data)
        if push([flex_msg]):
            return True
    except Exception as e:
        log(f"Failed to push member flex alert: {e}", "warning")

    fn = user_data.get("full_name", "ผู้ใช้ใหม่")
    nn = user_data.get("nickname", "-")
    em = user_data.get("email", "-")
    dept = user_data.get("department", "-")

    msg = (
        "🔔 แจ้งเตือน: สมาชิกใหม่ขอลงทะเบียนใช้งาน!\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"👤 ชื่อ: คุณ{fn} ({nn})\n"
        f"📧 อีเมล: {em}\n"
        f"💼 แผนก: {dept}\n"
        "⏳ สถานะ: รอการอนุมัติ (Pending)\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "👉 น้องปอนด์สามารถเข้าไปกด [อนุมัติ] ได้ที่เมนู Admin บนหน้า Dashboard ได้เลยครับ!"
    )
    return push_text(msg)


def reply_line(reply_token, messages):
    """Reply to a user message via LINE Reply API."""
    if not LINE_TOKEN or not reply_token:
        log("LINE_TOKEN or reply_token missing for reply", "warning")
        return False

    if is_mock_push_active() and (reply_token.startswith("test") or reply_token.startswith("dummy")):
        log(f"🛡️ [MOCK REPLY] LINE reply simulated (token: {reply_token})")
        return True

    url = "https://api.line.me/v2/bot/message/reply"
    headers = {
        "Authorization": f"Bearer {LINE_TOKEN}",
        "Content-Type": "application/json"
    }
    body = {
        "replyToken": reply_token,
        "messages": messages
    }

    try:
        r = requests.post(url, headers=headers, json=body, timeout=10)
        if r.status_code == 200:
            log("LINE reply sent successfully")
            return True
        else:
            log(f"LINE reply failed [{r.status_code}]: {r.text}", "warning")
            if r.status_code == 400 and messages and messages[0].get("type") == "flex":
                alt_text = messages[0].get("altText", "Command Response")
                return reply_line(reply_token, [{"type": "text", "text": alt_text}])
    except Exception as e:
        log(f"LINE reply error: {e}", "error")
    return False

# ================= WATCHDOG BOT (พรี่เอ็ม - SECURITY GUARD) =================

def get_watchdog_token():
    """Retrieve and cache OAuth 2.0 access token for Watchdog Bot (P'M)."""
    now = time.time()
    if _watchdog_token_cache["token"] and now < _watchdog_token_cache["expires_at"] - 300:
        return _watchdog_token_cache["token"]

    cid = os.getenv("WATCHDOG_CHANNEL_ID", WATCHDOG_CHANNEL_ID)
    csecret = os.getenv("WATCHDOG_CHANNEL_SECRET", WATCHDOG_CHANNEL_SECRET)
    if not cid or not csecret:
        return None

    try:
        data = urllib.parse.urlencode({
            "grant_type": "client_credentials",
            "client_id": cid,
            "client_secret": csecret
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://api.line.me/v2/oauth/accessToken",
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            token = res.get("access_token")
            expires_in = res.get("expires_in", 2592000)
            _watchdog_token_cache["token"] = token
            _watchdog_token_cache["expires_at"] = now + expires_in
            return token
    except Exception as e:
        log(f"Failed to obtain Watchdog OAuth token: {e}", "error")
        return None

def get_watchdog_line_quota():
    """Fetch current month LINE Messaging API push quota and consumption for Watchdog Bot (P'M)."""
    w_token = get_watchdog_token()
    if not w_token:
        return {
            "status": "error",
            "message": "WATCHDOG token not available",
            "quota": 300,
            "total": 300,
            "used": 0,
            "remaining": 300,
            "pct_used": 0.0,
            "percent_used": 0.0
        }

    headers = {"Authorization": f"Bearer {w_token}"}
    try:
        r_quota = requests.get("https://api.line.me/v2/bot/message/quota", headers=headers, timeout=8)
        q_val = 300
        q_type = "limited"
        if r_quota.status_code == 200:
            q_data = r_quota.json()
            q_val = q_data.get("value", 300)
            q_type = q_data.get("type", "limited")

        r_cons = requests.get("https://api.line.me/v2/bot/message/quota/consumption", headers=headers, timeout=8)
        u_val = 0
        if r_cons.status_code == 200:
            c_data = r_cons.json()
            u_val = c_data.get("totalUsage", 0)

        rem_val = max(0, q_val - u_val)
        pct_used = round((u_val / q_val * 100), 1) if q_val > 0 else 0.0

        return {
            "status": "ok",
            "type": q_type,
            "quota": q_val,
            "total": q_val,
            "used": u_val,
            "remaining": rem_val,
            "pct_used": pct_used,
            "percent_used": pct_used
        }
    except Exception as e:
        log(f"Error querying watchdog line quota: {e}", "warning")
        return {
            "status": "error",
            "message": str(e),
            "quota": 300,
            "total": 300,
            "used": 0,
            "remaining": 300,
            "pct_used": 0.0,
            "percent_used": 0.0
        }

def build_watchdog_flex_card(title, speech, details=None, level="info", action_url=None, action_label=None):
    """
    Construct a premium LINE Flex message representing 'พรี่เอ็ม' (Security Guard persona).
    Medium cheekiness, precise telemetry metrics, concise security report.
    levels: 'success', 'warning', 'danger', 'info'
    """
    theme_map = {
        "success": {
            "bg": "#064E3B",
            "tag": "🟢 ป้อม รปภ. พรี่เอ็ม · ว.2 ว.8 รายงานตัว",
            "tag_color": "#A7F3D0",
            "border": "#059669",
            "btn": "#059669"
        },
        "warning": {
            "bg": "#78350F",
            "tag": "⚠️ ป้อม รปภ. พรี่เอ็ม · ว.1 แจ้งระวังภัย",
            "tag_color": "#FDE68A",
            "border": "#D97706",
            "btn": "#D97706"
        },
        "danger": {
            "bg": "#7F1D1D",
            "tag": "🚨 ป้อม รปภ. พรี่เอ็ม · สัญญาณเตือนภัยระดับแดง!",
            "tag_color": "#FECACA",
            "border": "#DC2626",
            "btn": "#DC2626"
        },
        "info": {
            "bg": "#1E1B4B",
            "tag": "🛡️ ป้อม รปภ. พรี่เอ็ม · รายงานเวรยาม 24 ชม.",
            "tag_color": "#C7D2FE",
            "border": "#4F46E5",
            "btn": "#4F46E5"
        }
    }
    t = theme_map.get(level, theme_map["info"])

    body_contents = [
        {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#F8FAFC",
            "cornerRadius": "md",
            "paddingAll": "12px",
            "borderColor": t["border"],
            "borderWidth": "semi-bold",
            "contents": [
                {
                    "type": "box",
                    "layout": "horizontal",
                    "spacing": "xs",
                    "contents": [
                        {"type": "text", "text": "📻", "size": "sm", "flex": 0},
                        {"type": "text", "text": "วิทยุสื่อสารจาก รปภ. พรี่เอ็ม:", "size": "xs", "weight": "bold", "color": "#475569"}
                    ]
                },
                {
                    "type": "text",
                    "text": str(speech),
                    "size": "sm",
                    "color": "#1E293B",
                    "wrap": True,
                    "margin": "sm"
                }
            ]
        }
    ]

    if details and isinstance(details, dict):
        detail_rows = []
        for k, v in details.items():
            if v is not None:
                detail_rows.append({
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {"type": "text", "text": str(k), "size": "xs", "color": "#64748B", "flex": 5},
                        {"type": "text", "text": str(v), "size": "xs", "color": "#0F172A", "weight": "bold", "flex": 5, "align": "end", "wrap": True}
                    ]
                })
        if detail_rows:
            body_contents.append({
                "type": "box",
                "layout": "vertical",
                "margin": "md",
                "spacing": "sm",
                "contents": detail_rows
            })

    dashboard_url = action_url or os.getenv("PUBLIC_URL") or (f"https://{os.getenv('RAILWAY_PUBLIC_DOMAIN')}" if os.getenv("RAILWAY_PUBLIC_DOMAIN") else "https://meeting-bot-production-8774.up.railway.app")
    btn_label = action_label or "🛡️ ตรวจป้อมยาม Dashboard"

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": t["bg"],
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": t["tag"], "size": "xs", "weight": "bold", "color": t["tag_color"]},
                {"type": "text", "text": str(title), "size": "lg", "weight": "bold", "color": "#FFFFFF", "margin": "xs", "wrap": True}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "16px",
            "contents": body_contents
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "12px",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": t["btn"],
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": btn_label,
                        "uri": dashboard_url
                    }
                }
            ]
        }
    }
    return {
        "type": "flex",
        "altText": f"[{t['tag']}] {title}",
        "contents": bubble
    }

def send_watchdog_flex(flex_card, to_user_id=None):
    """Push a LINE Flex message from Watchdog Bot (P'M)."""
    target_id = to_user_id or os.getenv("WATCHDOG_USER_ID") or USER_ID

    # Dry-Run / Test Mock Push Guard (Zero Push Quota Consumption)
    is_already_mocked = hasattr(requests.post, "assert_called") or type(requests.post).__name__ in ("MagicMock", "Mock")
    if is_mock_push_active() and not is_already_mocked:
        log(f"🛡️ [MOCK WATCHDOG PUSH] Watchdog P'M push to {target_id[:8]}... simulated successfully (Saved 1 Push Quota).")
        return True

    token = get_watchdog_token()
    if not token:
        log("No Watchdog token available, skip sending watchdog push", "warning")
        return False

    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    body = {
        "to": target_id,
        "messages": [flex_card]
    }
    try:
        r = requests.post(url, headers=headers, json=body, timeout=10)
        if r.status_code == 200:
            log(f"Watchdog P'M push successful to {target_id[:8]}...")
            return True
        else:
            log(f"Watchdog P'M push failed [{r.status_code}]: {r.text}", "warning")
            return False
    except Exception as e:
        log(f"Watchdog P'M push error: {e}", "error")
        return False

def reply_watchdog_line(reply_token, messages):
    """Reply to messages sent to Watchdog Bot (FREE, does not consume push quota)."""
    if not reply_token:
        return False

    if is_mock_push_active() and (reply_token.startswith("test") or reply_token.startswith("dummy")):
        log(f"🛡️ [MOCK WATCHDOG REPLY] Watchdog reply simulated (token: {reply_token})")
        return True

    token = get_watchdog_token()
    if not token:
        return False

    url = "https://api.line.me/v2/bot/message/reply"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    body = {
        "replyToken": reply_token,
        "messages": messages
    }
    try:
        r = requests.post(url, headers=headers, json=body, timeout=10)
        return r.status_code == 200
    except Exception as e:
        log(f"Watchdog P'M reply error: {e}", "error")
        return False

def notify_deploy_success():
    """
    Send a Deploy Success Flex Card to Admin via Watchdog Bot (P'M).
    Only runs when deployed in Cloud / Railway environment.
    """
    is_cloud = bool(os.getenv("RAILWAY_PUBLIC_DOMAIN") or os.getenv("PUBLIC_URL") or os.getenv("DYNO"))
    if not is_cloud:
        log("Local environment detected, skipping deploy success alert to preserve quota")
        return False

    state = load_state()
    watchdog_state = state.setdefault("watchdog_alerts", {})
    deploy_commit = os.getenv("RAILWAY_GIT_COMMIT_SHA", os.getenv("GIT_COMMIT", "latest"))[:7]
    deploy_key = f"deploy_{deploy_commit}_{datetime.datetime.now(BANGKOK_TZ).strftime('%Y%m%d_%H%M')}"

    if watchdog_state.get(deploy_key):
        return True

    now_str = datetime.datetime.now(BANGKOK_TZ).strftime("%d/%m/%Y %H:%M:%S")
    speech = (
        "ว.1 เรียก ว.2! พรี่เอ็ม รปภ. ประจำป้อมรายงานตัวครับหัวหน้า! "
        "ระบบเวอร์ชันใหม่ขึ้นตึกเรียบร้อย ประตูล็อคแน่นหนา ตรวจสอบทุกจุดแล้วพร้อมใช้งาน 100% "
        "ผมนั่งควงไฟฉายเฝ้าให้แล้ว ปลอดภัยหายห่วงครับ!"
    )
    details = {
        "🏢 จุดประจำการ": "Railway Cloud Production",
        "⏱️ เวลาเข้าเวร": now_str,
        "🛡️ รปภ. เฝ้าป้อม": "พรี่เอ็ม (Watchdog Bot)",
        "🟢 สถานะภาพรวม": "ระบบออนไลน์สมบูรณ์ ว.8"
    }
    card = build_watchdog_flex_card(
        title="🚀 ประจำการเรียบร้อย! ระบบออนไลน์แล้ว",
        speech=speech,
        details=details,
        level="success"
    )
    ok = send_watchdog_flex(card)
    if ok:
        watchdog_state[deploy_key] = True
        save_state(state)
    return ok

def test_watchdog_card(card_type="deploy"):
    """
    Test-fire any Watchdog Bot (P'M) alert card.
    🔒 STRICT SECURITY: Guarantees delivery ONLY to Admin (Nong Pond's LINE ID),
    never to any other users or attendees.
    """
    now_str = datetime.datetime.now(BANGKOK_TZ).strftime("%d/%m/%Y %H:%M:%S")
    target_admin_id = os.getenv("WATCHDOG_USER_ID") or USER_ID

    if card_type == "quota_80":
        card = build_watchdog_flex_card(
            title="⚠️ [ทดสอบยิง] โควต้า LINE พรี่โต วิ่งแตะ 80% แล้ว",
            speech="ว.8 รายงานทดสอบครับหัวหน้า: โควต้าข้อความ LINE พรี่โตแตะ 80% แล้วนะ (240/300) ยังเหลือ 60 ข้อความ ใช้แบบระวังๆ หน่อยนะ เดี๋ยวไม่มีตั๋วแจกสิ้นเดือน!",
            details={"💬 โควต้าจำลอง": "240 / 300 ข้อความ (80%)", "📦 คงเหลือ": "60 ข้อความ", "⏱️ เวลาทดสอบ": now_str},
            level="warning"
        )
    elif card_type == "quota_90":
        card = build_watchdog_flex_card(
            title="🚨 [ทดสอบยิง] โควต้า LINE พรี่โต วิ่งแตะ 90% แล้ว!",
            speech="หัวหน้าครับ! วิ่งมาเคาะห้องแจ้งเลย โควต้า LINE พรี่โตวิ่งแตะ 90% แล้ว (270/300) เหลืออีกแค่ 30 ข้อความจะหมดเกลี้ยงป้อมแล้ว เพลาๆ ข้อความหน่อยครับหัวหน้า!",
            details={"💬 โควต้าจำลอง": "270 / 300 ข้อความ (90%)", "📦 คงเหลือ": "30 ข้อความ", "⏱️ เวลาทดสอบ": now_str},
            level="danger"
        )
    elif card_type == "quota_100":
        card = build_watchdog_flex_card(
            title="🛑 [ทดสอบยิง] โควต้า LINE พรี่โต แห้งสนิท 100% แล้ว!",
            speech="ว.1 เรียก ว.2 ด่วนที่สุด! โควต้าข้อความ LINE พรี่โตแห้งสนิท 100% แล้วครับหัวหน้า! ตอนนี้พรี่โตส่งแจ้งเตือน push ไม่ได้แล้ว ต้องรอขึ้นเดือนใหม่ พรี่เอ็มมารายงานฉุกเฉินให้แล้วครับ!",
            details={"💬 โควต้าจำลอง": "300 / 300 ข้อความ (100%)", "📦 คงเหลือ": "0 ข้อความ (Push ถูกบล็อก)", "🔄 รอบรีเซ็ต": "วันแรกของเดือนหน้า", "⏱️ เวลาทดสอบ": now_str},
            level="danger"
        )
    elif card_type == "ai_cooldown":
        card = build_watchdog_flex_card(
            title="🔥 [ทดสอบยิง] AI พรี่โต ติด Cooldown / Rate Limit",
            speech="ว.8 แจ้งเหตุฉุกเฉิน! AI พรี่โตตอบเร็วเกินจนโดน Google แจกใบเหลือง Rate Limit (HTTP 429) ต้องพักเหนื่อย 60 วินาที พรี่เอ็มสับคัตเอาต์ไปใช้โมเดลสำรองให้เรียบร้อย ไม่ต้องตกใจครับหัวหน้า!",
            details={"🤖 สถานะจำลอง": "Cooldown (พัก 60 วินาที)", "🔄 โมเดลสลับใช้": "gemini-3.5-flash-lite", "⏱️ เวลาทดสอบ": now_str},
            level="warning"
        )
    elif card_type == "ai_recovered":
        card = build_watchdog_flex_card(
            title="✅ [ทดสอบยิง] AI พรี่โต ฟื้นตัวสู่สภาพปกติแล้ว!",
            speech="ว.2 แจ้งป้อม: AI พรี่โตหายเหนื่อยแล้ว ฟื้นตัวกลับมาพร้อมรับคำสั่งหัวหน้าได้ 100% ปลอดภัย ไร้กังวล ลุยงานต่อได้เลยครับ!",
            details={"🤖 สถานะจำลอง": "HEALTHY (พร้อมใช้งาน)", "🧠 โมเดลปัจจุบัน": "gemini-flash-lite-latest", "⏱️ เวลาทดสอบ": now_str},
            level="success"
        )
    elif card_type == "dash_down":
        card = build_watchdog_flex_card(
            title="🚨 [ทดสอบยิง] หน้าเว็บ Dashboard ดับ! ตรวจไม่พบสัญญาณ",
            speech="หัวหน้าครับ! พรี่เอ็มเดินตรวจตึกแล้วพบว่าหน้าเว็บ Dashboard ไม่หือไม่อือ 2 รอบติดแล้ว ปิงไม่ตอบสนอง หลับในหรือเปล่าไม่รู้ ไปดูเดี๋ยวนี้เลยครับ!",
            details={"🔌 ตรวจสอบพอร์ต": "Port 5000", "⚠️ ตรวจสอบล้มเหลว": "2 ครั้งต่อเนื่อง", "⏱️ เวลาทดสอบ": now_str},
            level="danger"
        )
    elif card_type == "dash_recovered":
        card = build_watchdog_flex_card(
            title="✅ [ทดสอบยิง] หน้าเว็บ Dashboard กลับมาออนไลน์แล้ว!",
            speech="ว.2 เคลียร์พื้นที่! หน้าเว็บ Dashboard กลับมาฟื้นตื่นแล้ว ปิงตอบสนองปกติ เข้าใช้งานได้ตามเดิมครับหัวหน้า โล่งอกไปที!",
            details={"🔌 ตรวจสอบพอร์ต": "Port 5000", "🟢 สถานะ": "ปกติ (HTTP 200 OK)", "⏱️ เวลาทดสอบ": now_str},
            level="success"
        )
    elif card_type == "cal_renew":
        card = build_watchdog_flex_card(
            title="🔄 [ทดสอบยิง] ต่ออายุ Google Watch สำเร็จ (7 วัน)",
            speech="บัตรเฝ้าปฏิทิน Google ใกล้หมดอายุ พรี่เอ็มไปแสตมป์ต่ออายุ Watch Channel ให้อีก 7 วันเรียบร้อยแล้ว นัดหมายไม่มีหลุดรอดสายตายามแน่นอนครับ!",
            details={"📅 บริการ": "Google Calendar Push Webhook", "🔄 สถานะ": "ต่ออายุสำเร็จ (+7 วัน)", "⏱️ เวลาทดสอบ": now_str},
            level="success"
        )
    elif card_type == "morning_guard":
        card = build_watchdog_flex_card(
            title="🌅 [ทดสอบยิง] รายงานเวรเช้า 08:00 น. จาก รปภ. พรี่เอ็ม",
            speech="ว.1 เรียก ว.2! อรุณสวัสดิ์ครับหัวหน้า! พรี่เอ็มเดินตรวจความเรียบร้อยรอบป้อมช่วงเช้าแล้ว ระบบพร้อมทำงาน 100%, ปฏิทินเชื่อมต่อแน่นหนา, AI พรี่โตตื่นเต็มตา วันนี้ผมสแตนด์บายเฝ้าป้อมให้ตลอดวัน มีอะไรผิดปกติวิทยุเรียกได้ทันทีครับ!",
            details={"🛡️ สถานะป้อมยาม": "พร้อมปฏิบัติหน้าที่ 24 ชม.", "📅 ภารกิจวันนี้": "พร้อมดูแลทุกนัดหมาย", "📦 เสบียงโควต้า": "ตรวจเช็คเรียบร้อย", "⏱️ เวลาส่งเวร": now_str},
            level="info"
        )
    elif card_type == "db_down":
        card = build_watchdog_flex_card(
            title="🚨 [ทดสอบยิง] การเชื่อมต่อ Supabase Database หลุด!",
            speech="หัวหน้าครับ! สายแลนห้องดาต้าเบสหลุดหรือเซิร์ฟเวอร์ Supabase สะอึก ปิงฐานข้อมูลไม่ตอบสนอง 2 รอบติดแล้ว รีบมาดูหน่อยครับ เดี๋ยวข้อมูลสมาชิกจะเปิดไม่ได้!",
            details={"🗄️ ฐานข้อมูล": "Supabase PostgreSQL", "⚠️ ตรวจสอบล้มเหลว": "2 ครั้งต่อเนื่อง", "💥 ปัญหา": "Connection Timeout / Network Issue", "⏱️ เวลาตรวจพบ": now_str},
            level="danger"
        )
    elif card_type == "db_recovered":
        card = build_watchdog_flex_card(
            title="✅ [ทดสอบยิง] การเชื่อมต่อ Supabase Database คืนสู่ภาวะปกติ!",
            speech="ว.2 เคลียร์ห้องดาต้าเบส! การเชื่อมต่อ Supabase PostgreSQL กลับมาเป็นปกติแล้ว วัดค่า Latency ได้ 15ms บันทึกข้อมูลได้ฉลุยครับหัวหน้า!",
            details={"🗄️ ฐานข้อมูล": "Supabase PostgreSQL", "⚡ Latency": "15 ms", "🟢 สถานะ": "ONLINE (Ping OK)", "⏱️ เวลาฟื้นตัว": now_str},
            level="success"
        )
    elif card_type == "failed_login":
        card = build_watchdog_flex_card(
            title="🚨 [ทดสอบยิง] ตรวจพบความพยายามล็อกอินผิดปกติ!",
            speech="ว.1 เรียกหัวหน้าด่วน! พรี่เอ็มจับตามองหน้าป้อมพบความผิดปกติ มีคนพยายามล็อกอินใส่รหัสผ่านผิดติดต่อกัน 3 ครั้ง ที่อีเมล 'target@merudy.com' จาก IP: 192.168.1.50 ผมจดหมายเลข IP ไว้แล้ว รีบมาตรวจสอบครับ!",
            details={"🌐 IP Address": "192.168.1.50 (Simulated)", "📧 บัญชีเป้าหมาย": "target@merudy.com", "⚠️ รหัสผ่านผิด": "3 ครั้งติดต่อกัน", "⏱️ เวลาที่ตรวจพบ": now_str},
            level="danger"
        )
    else: # "deploy"
        card = build_watchdog_flex_card(
            title="🚀 [ทดสอบยิง] ประจำการเรียบร้อย! ระบบออนไลน์แล้ว",
            speech="ว.1 เรียก ว.2! พรี่เอ็ม รปภ. ประจำป้อมรายงานตัวครับหัวหน้า! ระบบเวอร์ชันใหม่ขึ้นตึกเรียบร้อย ประตูล็อคแน่นหนา ตรวจสอบทุกจุดแล้วพร้อมใช้งาน 100% ผมนั่งควงไฟฉายเฝ้าให้แล้ว ปลอดภัยหายห่วงครับ!",
            details={"🏢 จุดประจำการ": "Railway Cloud Production", "⏱️ เวลาทดสอบ": now_str, "🛡️ รปภ. เฝ้าป้อม": "พรี่เอ็ม (Watchdog Bot)", "🟢 สถานะ": "ออนไลน์สมบูรณ์ ว.8"},
            level="success"
        )

    return send_watchdog_flex(card, to_user_id=target_admin_id)

def send_failed_login_alert(ip, attempts=3, email=""):
    """Send an urgent security alert card to Admin when someone fails login repeatedly."""
    now_str = datetime.datetime.now(BANGKOK_TZ).strftime("%d/%m/%Y %H:%M:%S")
    speech = (
        f"ว.1 เรียกหัวหน้าด่วน! พรี่เอ็มจับตามองหน้าป้อมพบความผิดปกติ มีคนพยายามล็อกอินใส่รหัสผ่านผิด "
        f"ติดต่อกัน {attempts} ครั้ง ที่อีเมล '{email}' จาก IP: {ip} ผมจดหมายเลข IP ไว้แล้ว รีบมาตรวจสอบความปลอดภัยครับ!"
    )
    card = build_watchdog_flex_card(
        title="🚨 ตรวจพบความพยายามล็อกอินผิดปกติ!",
        speech=speech,
        details={
            "🌐 IP Address": str(ip),
            "📧 บัญชีเป้าหมาย": str(email)[:30] if email else "Admin / Dashboard",
            "⚠️ รหัสผ่านผิด": f"{attempts} ครั้งติดต่อกัน",
            "⏱️ เวลาที่ตรวจพบ": now_str
        },
        level="danger"
    )
    return send_watchdog_flex(card)

def dispatch_watchdog_command(text, sender_id=None):
    """
    Process incoming messages to Watchdog Bot (P'M).
    Returns a Flex card message or text message.
    """
    t = text.strip().lower()
    now_str = datetime.datetime.now(BANGKOK_TZ).strftime("%d/%m/%Y %H:%M:%S")

    if any(k in t for k in ["status", "สถานะ", "ตรวจ", "ป้อม"]):
        lq = get_line_quota()
        wq = get_watchdog_line_quota()
        ai_st = ai_helper.get_ai_health_status()
        used_q = lq.get("used", 0)
        total_q = lq.get("total", lq.get("quota", 300))
        pct_q = lq.get("percent_used", lq.get("pct_used", 0.0))

        w_used = wq.get("used", 0)
        w_total = wq.get("total", wq.get("quota", 300))
        w_pct = wq.get("percent_used", wq.get("pct_used", 0.0))

        speech = (
            "ว.2 รับทราบครับหัวหน้า! เดินตรวจรอบตึกให้แล้ว ระบบทุกตัวยังอยู่ดี "
            "ไม่มีใครแอบหลับใน โควต้าของทั้งสองบอทและสมองกล AI ทำงานได้ตามปกติครับผม!"
        )
        details = {
            "💬 โควต้า LINE พรี่โต": f"{used_q}/{total_q} ({pct_q}%)",
            "🛡️ โควต้า LINE พรี่เอ็ม": f"{w_used}/{w_total} ({w_pct}%)",
            "🤖 สถานะ Gemini AI": f"{ai_st.get('status', 'HEALTHY').upper()} ({ai_st.get('daily_calls', 0)}/{ai_st.get('daily_limit', 1500)})",
            "⏱️ เวลาตรวจป้อม": now_str,
            "🛡️ ความปลอดภัย": "100% ปลอดภัย ว.8"
        }
        return build_watchdog_flex_card(
            title="📋 รายงานผลการตรวจป้อม รปภ. พรี่เอ็ม",
            speech=speech,
            details=details,
            level="info"
        )

    elif any(k in t for k in ["quota", "โควต้า", "เสบียง"]):
        lq = get_line_quota()
        wq = get_watchdog_line_quota()
        ai_st = ai_helper.get_ai_health_status()

        used_q = lq.get("used", 0)
        total_q = lq.get("total", lq.get("quota", 300))
        rem_q = lq.get("remaining", max(0, total_q - used_q))
        pct_q = lq.get("percent_used", lq.get("pct_used", 0.0))

        w_used = wq.get("used", 0)
        w_total = wq.get("total", wq.get("quota", 300))
        w_rem = wq.get("remaining", max(0, w_total - w_used))
        w_pct = wq.get("percent_used", wq.get("pct_used", 0.0))

        speech = (
            f"เช็คเสบียงให้เรียบร้อยครับหัวหน้า!\n"
            f"• LINE พรี่โต: ใช้ {used_q}/{total_q} (เหลือ {rem_q})\n"
            f"• LINE พรี่เอ็ม: ใช้ {w_used}/{w_total} (เหลือ {w_rem})\n"
            f"• Gemini AI: วันนี้คุยไป {ai_st.get('daily_calls', 0)}/{ai_st.get('daily_limit', 1500)} ครั้ง\n"
            "ประหยัดๆ หน่อยนะ เดี๋ยวสิ้นเดือนพรี่เอ็มต้องเดินส่งจดหมายแทน!"
        )
        details = {
            "💬 โควต้า LINE พรี่โต": f"{used_q} / {total_q} ({pct_q}%)",
            "🛡️ โควต้า LINE พรี่เอ็ม": f"{w_used} / {w_total} ({w_pct}%)",
            "⚡ Gemini รายวัน": f"{ai_st.get('daily_calls', 0)} / {ai_st.get('daily_limit', 1500)} ครั้ง",
            "🧠 โมเดล AI หลัก": ai_st.get("active_model", "gemini-flash-lite-latest")
        }
        return build_watchdog_flex_card(
            title="📊 สรุปเสบียงโควต้าประจำวัน",
            speech=speech,
            details=details,
            level="info"
        )

    else:
        speech = (
            "ป้อม รปภ. พรี่เอ็ม รับทราบ ว.8! กำลังควงไฟฉายเดินตรวจตึกอยู่ครับหัวหน้า "
            "มีคำสั่งให้รับใช้ พิมพ์มาได้เลย:\n"
            "• 'status' หรือ 'สถานะ' - ดูรายงานตรวจป้อมยาม\n"
            "• 'quota' หรือ 'โควต้า' - เช็คเสบียงข้อความและ AI\n"
            "• 'help' - แนะนำตัวและคู่มือป้อมยาม\n"
            "ว.2 ว.8 ทำงานต่อได้เลยครับ!"
        )
        return build_watchdog_flex_card(
            title="👮‍♂️ คู่มือป้อมยาม รปภ. พรี่เอ็ม",
            speech=speech,
            details={
                "🛡️ เจ้าหน้าที่": "พรี่เอ็ม (Watchdog Guard)",
                "📡 สัญญาณสื่อสาร": "ว.1 ว.2 ว.8 พร้อมตอบกลับฟรี 24 ชม."
            },
            level="info"
        )

def build_meeting_flex_message(event, reminder_type, countdown_text):
    """
    Construct a modern, responsive LINE Flex Message for meeting reminders.
    Supported types: '20m', '5m', '0m', 'new', 'changed', 'cancelled'
    """
    title = event.get("title", "Meeting")
    start_dt = event.get("time")
    end_dt = event.get("end")

    now_date = datetime.datetime.now(BANGKOK_TZ).date()

    if isinstance(start_dt, datetime.datetime):
        start_str = start_dt.astimezone(BANGKOK_TZ).strftime("%H:%M")
        event_date = start_dt.astimezone(BANGKOK_TZ).date()
    else:
        start_str = "--:--"
        event_date = now_date

    if isinstance(end_dt, datetime.datetime):
        end_str = end_dt.astimezone(BANGKOK_TZ).strftime("%H:%M")
    else:
        end_str = "--:--"

    time_range = f"{start_str} - {end_str}"
    if event.get("is_all_day"):
        time_range = "ตลอดทั้งวัน (All Day)"

    meet_link = event.get("meet", "")
    location = event.get("location", "")

    # Theme config based on notification type
    theme_map = {
        "10m": {
            "badge": "⏰ เตรียมตัวประชุม (อีก 10 นาที)",
            "badge_color": "#2563EB",
            "header_bg": "#1E40AF",
            "header_fg": "#FFFFFF",
            "time_color": "#2563EB",
            "btn_label": "🎥 เข้าห้องประชุม (Google Meet)",
            "btn_color": "#2563EB"
        },
        "20m": {
            "badge": "⏰ แจ้งเตือนการประชุม (อีก 20 นาที)",
            "badge_color": "#EA580C",
            "header_bg": "#C2410C",
            "header_fg": "#FFFFFF",
            "time_color": "#EA580C",
            "btn_label": "🎥 เข้าห้องประชุม (Google Meet)",
            "btn_color": "#2563EB"
        },
        "5m": {
            "badge": "🚨 ประชุมด่วน (อีก 5 นาที)",
            "badge_color": "#DC2626",
            "header_bg": "#DC2626",
            "header_fg": "#FFFFFF",
            "time_color": "#DC2626",
            "btn_label": "🎥 เตรียมเข้าห้องประชุมทันที",
            "btn_color": "#DC2626"
        },
        "0m": {
            "badge": "▶️ เริ่มประชุมแล้วตอนนี้ (JOIN NOW)",
            "badge_color": "#16A34A",
            "header_bg": "#15803D",
            "header_fg": "#FFFFFF",
            "time_color": "#16A34A",
            "btn_label": "🎥 กดเข้าห้องประชุมทันที (Google Meet)",
            "btn_color": "#16A34A"
        },
        "new": {
            "badge": "🆕 มีการนัดหมายใหม่",
            "badge_color": "#2563EB",
            "header_bg": "#2563EB",
            "header_fg": "#FFFFFF",
            "time_color": "#2563EB",
            "btn_label": "🎥 เข้าร่วม Google Meet",
            "btn_color": "#2563EB"
        },
        "changed": {
            "badge": "🔄 เปลี่ยนเวลาประชุม",
            "badge_color": "#7C3AED",
            "header_bg": "#7C3AED",
            "header_fg": "#FFFFFF",
            "time_color": "#7C3AED",
            "btn_label": "🎥 เข้าห้องประชุม (Google Meet)",
            "btn_color": "#7C3AED"
        },
        "cancelled": {
            "badge": "❌ ยกเลิกการประชุม",
            "badge_color": "#475569",
            "header_bg": "#475569",
            "header_fg": "#FFFFFF",
            "time_color": "#64748B",
            "btn_label": "",
            "btn_color": ""
        },
        "conflict": {
            "badge": "⚠️ ตรวจพบการประชุมชนกัน",
            "badge_color": "#DC2626",
            "header_bg": "#B91C1C",
            "header_fg": "#FFFFFF",
            "time_color": "#DC2626",
            "btn_label": "📊 ตรวจสอบบนแดชบอร์ด",
            "btn_color": "#B91C1C"
        }
    }
    theme = theme_map.get(reminder_type, theme_map["10m"])

    body_rows = []

    # If meeting is on a different date, show Date row first
    if event_date != now_date:
        body_rows.append({
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "📅 วันที่", "size": "sm", "color": "#70757a", "flex": 2},
                {"type": "text", "text": event_date.strftime("%d/%m/%Y (%a)"), "size": "sm", "color": "#202124", "weight": "bold", "flex": 5}
            ]
        })

    body_rows.extend([
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "🕒 เวลา", "size": "sm", "color": "#70757a", "flex": 2},
                {"type": "text", "text": time_range, "size": "sm", "color": theme["time_color"], "weight": "bold", "flex": 5}
            ]
        },
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "⏳ สถานะ", "size": "sm", "color": "#70757a", "flex": 2},
                {"type": "text", "text": countdown_text, "size": "sm", "color": "#202124", "weight": "bold", "flex": 5}
            ]
        }
    ])

    # Show attendees if available
    attendees_raw = event.get("attendees", [])
    att_names = []
    for a in attendees_raw:
        if isinstance(a, dict):
            name = a.get("name") or a.get("displayName") or a.get("email", "")
            if name and not a.get("is_self") and not a.get("organizer"):
                att_names.append(name.split("@")[0])
        elif isinstance(a, str) and "@" in a:
            att_names.append(a.split("@")[0])
    if att_names:
        body_rows.append({
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "👥 ผู้เข้าร่วม", "size": "sm", "color": "#70757a", "flex": 2},
                {"type": "text", "text": ", ".join(att_names[:4]), "size": "sm", "color": "#202124", "weight": "bold", "wrap": True, "flex": 5}
            ]
        })

    if location:
        body_rows.append({
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "📍 สถานที่", "size": "sm", "color": "#70757a", "flex": 2},
                {"type": "text", "text": location[:40], "size": "sm", "color": "#202124", "wrap": True, "flex": 5}
            ]
        })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": theme["header_bg"],
            "paddingAll": "16px",
            "contents": [
                {
                    "type": "text",
                    "text": theme["badge"],
                    "weight": "bold",
                    "color": theme["header_fg"],
                    "size": "xs"
                },
                {
                    "type": "text",
                    "text": title,
                    "weight": "bold",
                    "size": "lg",
                    "color": theme["header_fg"],
                    "wrap": True,
                    "margin": "sm"
                }
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "paddingAll": "16px",
            "contents": body_rows
        }
    }

    footer_buttons = []

    # 1-Click RSVP Action Buttons for New Meetings
    event_id = event.get("id")
    if reminder_type == "new" and event_id:
        public_url = os.getenv("PUBLIC_URL") or (f"https://{os.getenv('RAILWAY_PUBLIC_DOMAIN')}" if os.getenv("RAILWAY_PUBLIC_DOMAIN") else "https://meeting-bot-production-8774.up.railway.app")
        public_url = public_url.rstrip("/")
        footer_buttons.append({
            "type": "box",
            "layout": "horizontal",
            "spacing": "md",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#16A34A",
                    "height": "sm",
                    "flex": 1,
                    "action": {
                        "type": "uri",
                        "label": "✅ ตอบรับ",
                        "uri": f"{public_url}/api/rsvp/action?event_id={event_id}&status=accepted"
                    }
                },
                {
                    "type": "button",
                    "style": "secondary",
                    "height": "sm",
                    "flex": 1,
                    "action": {
                        "type": "uri",
                        "label": "❌ ไม่สะดวก",
                        "uri": f"{public_url}/api/rsvp/action?event_id={event_id}&status=declined"
                    }
                }
            ]
        })

    btn_label = theme.get("btn_label", "🎥 เข้าห้องประชุม (Google Meet)")
    btn_color = theme.get("btn_color", "#2563EB")
    if meet_link and btn_label:
        footer_buttons.append({
            "type": "button",
            "style": "primary",
            "color": btn_color,
            "height": "sm",
            "action": {
                "type": "uri",
                "label": btn_label,
                "uri": meet_link
            }
        })

    html_link = event.get("html_link")
    if html_link and reminder_type != "cancelled":
        footer_buttons.append({
            "type": "button",
            "style": "secondary",
            "height": "sm",
            "action": {
                "type": "uri",
                "label": "📅 ดูใน Google Calendar",
                "uri": html_link
            }
        })

    if footer_buttons:
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "12px",
            "contents": footer_buttons
        }

    return {
        "type": "flex",
        "altText": f"{theme['badge']}: {title} ({time_range})",
        "contents": bubble
    }

def build_meeting_created_flex(title, start_dt, end_dt, attendees=None, meet_link="", html_link=""):
    """Construct a premium, clean LINE Flex card for newly created meetings."""
    start_str = start_dt.astimezone(BANGKOK_TZ).strftime("%H:%M")
    end_str = end_dt.astimezone(BANGKOK_TZ).strftime("%H:%M")
    date_str = start_dt.astimezone(BANGKOK_TZ).strftime("%d/%m/%Y (%a)")

    body_rows = [
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "📅 วันที่", "size": "sm", "color": "#64748b", "flex": 2},
                {"type": "text", "text": date_str, "size": "sm", "color": "#0f172a", "weight": "bold", "flex": 5}
            ]
        },
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "🕒 เวลา", "size": "sm", "color": "#64748b", "flex": 2},
                {"type": "text", "text": f"{start_str} - {end_str} น.", "size": "sm", "color": "#2563eb", "weight": "bold", "flex": 5}
            ]
        }
    ]

    if attendees:
        clean_att = []
        for a in attendees:
            if isinstance(a, str):
                clean_att.append(a.split("@")[0] if "@" in a else a)
            elif isinstance(a, dict):
                clean_att.append(a.get("name") or a.get("email", "").split("@")[0])
        if clean_att:
            body_rows.append({
                "type": "box",
                "layout": "horizontal",
                "contents": [
                    {"type": "text", "text": "👥 ผู้เข้าร่วม", "size": "sm", "color": "#64748b", "flex": 2},
                    {"type": "text", "text": ", ".join(clean_att), "size": "sm", "color": "#0f172a", "weight": "bold", "wrap": True, "flex": 5}
                ]
            })

    body_rows.append({
        "type": "box",
        "layout": "vertical",
        "backgroundColor": "#F0FDF4",
        "borderColor": "#BBF7D0",
        "borderWidth": "1px",
        "cornerRadius": "8px",
        "paddingAll": "10px",
        "margin": "md",
        "contents": [
            {"type": "text", "text": "✨ ลงตารางใน Google Calendar ให้เรียบร้อยแล้วครับน้องรัก!", "size": "xs", "color": "#15803d", "weight": "bold"}
        ]
    })

    footer_buttons = []
    if meet_link:
        footer_buttons.append({
            "type": "button",
            "style": "primary",
            "color": "#2563EB",
            "height": "sm",
            "action": {
                "type": "uri",
                "label": "🎥 เข้าร่วม Google Meet",
                "uri": meet_link
            }
        })

    if html_link:
        footer_buttons.append({
            "type": "button",
            "style": "secondary",
            "height": "sm",
            "action": {
                "type": "uri",
                "label": "📅 ดูใน Google Calendar",
                "uri": html_link
            }
        })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#2563EB",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "📅 บันทึกนัดหมายสำเร็จ ✨", "size": "xs", "weight": "bold", "color": "#BFDBFE"},
                {"type": "text", "text": title, "size": "lg", "weight": "bold", "color": "#FFFFFF", "wrap": True, "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "paddingAll": "16px",
            "contents": body_rows
        }
    }

    if footer_buttons:
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "12px",
            "contents": footer_buttons
        }

    return {
        "type": "flex",
        "altText": f"📅 บันทึกนัดหมายสำเร็จ: {title} ({start_str} - {end_str} น.)",
        "contents": bubble
    }

def build_meeting_rescheduled_flex(title, old_fmt, new_start_dt, new_end_dt, att_count=0, meet_link="", html_link=""):
    """Construct a LINE Flex card for rescheduled meetings."""
    new_fmt = new_start_dt.strftime("%d/%m/%Y เวลา %H:%M") + f" - {new_end_dt.strftime('%H:%M')} น."
    body_rows = [
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "⏰ เวลาเดิม", "size": "sm", "color": "#64748b", "flex": 2},
                {"type": "text", "text": old_fmt, "size": "sm", "color": "#dc2626", "weight": "bold", "flex": 5}
            ]
        },
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "✨ เวลาใหม่", "size": "sm", "color": "#64748b", "flex": 2},
                {"type": "text", "text": new_fmt, "size": "sm", "color": "#16a34a", "weight": "bold", "flex": 5}
            ]
        }
    ]
    if att_count > 0:
        body_rows.append({
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "👥 ผู้เข้าร่วม", "size": "sm", "color": "#64748b", "flex": 2},
                {"type": "text", "text": f"ส่งแจ้งเตือนให้ทั้ง {att_count} ท่านแล้ว", "size": "sm", "color": "#0f172a", "flex": 5}
            ]
        })

    footer_buttons = []
    if meet_link:
        footer_buttons.append({
            "type": "button",
            "style": "primary",
            "color": "#7C3AED",
            "height": "sm",
            "action": {"type": "uri", "label": "🎥 ลิงก์ห้องประชุม (Google Meet)", "uri": meet_link}
        })
    if html_link:
        footer_buttons.append({
            "type": "button",
            "style": "secondary",
            "height": "sm",
            "action": {"type": "uri", "label": "📅 ดูใน Google Calendar", "uri": html_link}
        })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#7C3AED",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "🔄 เลื่อนเวลาประชุมสำเร็จ ✨", "size": "xs", "weight": "bold", "color": "#DDD6FE"},
                {"type": "text", "text": title, "size": "lg", "weight": "bold", "color": "#FFFFFF", "wrap": True, "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "paddingAll": "16px",
            "contents": body_rows
        }
    }
    if footer_buttons:
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "12px",
            "contents": footer_buttons
        }

    return {
        "type": "flex",
        "altText": f"🔄 เลื่อนเวลาประชุม: {title} (เวลาใหม่: {new_fmt})",
        "contents": bubble
    }

def build_meeting_cancelled_flex(title, orig_fmt, att_count=0):
    """Construct a LINE Flex card for cancelled meetings."""
    body_rows = [
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "📌 หัวข้อ", "size": "sm", "color": "#64748b", "flex": 2},
                {"type": "text", "text": title, "size": "sm", "color": "#0f172a", "weight": "bold", "flex": 5}
            ]
        },
        {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "⏰ กำหนดเดิม", "size": "sm", "color": "#64748b", "flex": 2},
                {"type": "text", "text": orig_fmt, "size": "sm", "color": "#475569", "flex": 5}
            ]
        }
    ]
    if att_count > 0:
        body_rows.append({
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": "👥 ผู้เข้าร่วม", "size": "sm", "color": "#64748b", "flex": 2},
                {"type": "text", "text": f"ส่งแจ้งเตือนยกเลิกให้ {att_count} ท่านเรียบร้อยแล้ว", "size": "sm", "color": "#dc2626", "flex": 5}
            ]
        })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#475569",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "❌ ยกเลิกการประชุมสำเร็จ", "size": "xs", "weight": "bold", "color": "#E2E8F0"},
                {"type": "text", "text": title, "size": "lg", "weight": "bold", "color": "#FFFFFF", "wrap": True, "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "paddingAll": "16px",
            "contents": body_rows
        }
    }

    return {
        "type": "flex",
        "altText": f"❌ ยกเลิกการประชุม: {title} ({orig_fmt})",
        "contents": bubble
    }

def build_batch_cancelled_flex(cancelled_events):
    """
    Construct a consolidated LINE Flex card for multiple cancelled meetings.
    Saves quota by packaging multiple cancellations into a single message.
    """
    count = len(cancelled_events)
    bubble_items = []
    for ev in cancelled_events[:6]:
        t = ev.get("title", "การประชุม")
        time_str = ev.get("time_str", "")
        bubble_items.append({
            "type": "box",
            "layout": "vertical",
            "spacing": "xs",
            "margin": "md",
            "contents": [
                {
                    "type": "text",
                    "text": f"❌ {t}",
                    "weight": "bold",
                    "size": "sm",
                    "color": "#1E293B",
                    "wrap": True
                },
                {
                    "type": "text",
                    "text": f"🕒 {time_str}",
                    "size": "xs",
                    "color": "#64748B"
                }
            ]
        })
    if count > 6:
        bubble_items.append({
            "type": "text",
            "text": f"... และอีก {count - 6} นัดหมาย",
            "size": "xs",
            "color": "#94A3B8",
            "margin": "sm"
        })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#475569",
            "paddingAll": "16px",
            "contents": [
                {
                    "type": "text",
                    "text": "❌ แจ้งเตือนการยกเลิกนัดหมาย",
                    "weight": "bold",
                    "color": "#F8FAFC",
                    "size": "xs"
                },
                {
                    "type": "text",
                    "text": f"มีการยกเลิกนัดหมาย {count} รายการ",
                    "weight": "bold",
                    "size": "lg",
                    "color": "#FFFFFF",
                    "margin": "sm"
                }
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "16px",
            "contents": [
                {
                    "type": "text",
                    "text": "ระบบตรวจพบนัดหมายต่อไปนี้ถูกลบหรือยกเลิกจาก Google Calendar:",
                    "size": "xs",
                    "color": "#64748B",
                    "wrap": True
                }
            ] + bubble_items
        }
    }
    return {
        "type": "flex",
        "altText": f"❌ มีการยกเลิกนัดหมาย {count} รายการ",
        "contents": bubble
    }

def is_event_declined_by_user(event):
    """Check if the user has explicitly declined this meeting to suppress reminder push."""
    target_email = os.getenv("CALENDAR_USER_EMAIL", "").lower()
    for att in event.get("attendees", []):
        if isinstance(att, dict):
            if att.get("is_self") and att.get("response") == "declined":
                return True
            if target_email and att.get("email", "").lower() == target_email and att.get("response") == "declined":
                return True
    return False

def build_meeting_conflict_flex(e1, e2, date_str):
    """Construct a dedicated LINE Flex card for overlapping meeting conflicts."""
    t1_str = f"{e1['time'].strftime('%H:%M')} - {e1['end'].strftime('%H:%M')}"
    t2_str = f"{e2['time'].strftime('%H:%M')} - {e2['end'].strftime('%H:%M')}"
    dashboard_url = os.environ.get("PUBLIC_BASE_URL") or "https://meeting-bot-production-8774.up.railway.app"

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#DC2626",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "⚠️ ตรวจพบการประชุมชนกัน!", "size": "xs", "weight": "bold", "color": "#FECACA"},
                {"type": "text", "text": f"วันที่ {date_str}", "size": "lg", "weight": "bold", "color": "#FFFFFF", "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "paddingAll": "16px",
            "contents": [
                {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#FEF2F2",
                    "borderColor": "#FCA5A5",
                    "borderWidth": "1px",
                    "cornerRadius": "8px",
                    "paddingAll": "10px",
                    "contents": [
                        {"type": "text", "text": f"1️⃣ {e1['title']}", "weight": "bold", "size": "sm", "color": "#991B1B"},
                        {"type": "text", "text": f"🕒 {t1_str} น.", "size": "xs", "color": "#DC2626", "margin": "xs"}
                    ]
                },
                {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#FEF2F2",
                    "borderColor": "#FCA5A5",
                    "borderWidth": "1px",
                    "cornerRadius": "8px",
                    "paddingAll": "10px",
                    "contents": [
                        {"type": "text", "text": f"2️⃣ {e2['title']}", "weight": "bold", "size": "sm", "color": "#991B1B"},
                        {"type": "text", "text": f"🕒 {t2_str} น.", "size": "xs", "color": "#DC2626", "margin": "xs"}
                    ]
                },
                {
                    "type": "text",
                    "text": "💡 กรุณาตรวจสอบและปรับเปลี่ยนเวลา เพื่อไม่ให้ตารางงานทับซ้อนกันครับ",
                    "size": "xs",
                    "color": "#64748B",
                    "wrap": True,
                    "margin": "sm"
                }
            ]
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "12px",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#DC2626",
                    "height": "sm",
                    "action": {"type": "uri", "label": "📊 ดูบนแดชบอร์ด & แก้ไข", "uri": dashboard_url}
                }
            ]
        }
    }

    return {
        "type": "flex",
        "altText": f"⚠️ ประชุมชนกัน: {e1['title']} vs {e2['title']} ({date_str})",
        "contents": bubble
    }


def generate_magic_token(user_id, valid_minutes=60):
    """Generate a secure, tamper-proof, time-limited token for instant 1-click login."""
    import hmac
    import hashlib
    import time
    import base64
    secret = os.environ.get("SECRET_KEY", "meeting-intelligence-auth-key-2026").encode("utf-8")
    exp = int(time.time()) + (valid_minutes * 60)
    payload = f"{user_id}:{exp}"
    sig = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    token_str = f"{payload}:{sig}"
    return base64.urlsafe_b64encode(token_str.encode("utf-8")).decode("utf-8").rstrip("=")


def verify_magic_token(token_str):
    """Verify magic token and return user_id if valid, else None."""
    if not token_str:
        return None
    try:
        import hmac
        import hashlib
        import time
        import base64
        secret = os.environ.get("SECRET_KEY", "meeting-intelligence-auth-key-2026").encode("utf-8")
        pad = len(token_str) % 4
        if pad:
            token_str += "=" * (4 - pad)
        decoded = base64.urlsafe_b64decode(token_str.encode("utf-8")).decode("utf-8")
        parts = decoded.split(":")
        if len(parts) != 3:
            return None
        user_id_str, exp_str, sig = parts
        exp = int(exp_str)
        if time.time() > exp:
            return None  # expired
        payload = f"{user_id_str}:{exp_str}"
        expected_sig = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        if hmac.compare_digest(sig, expected_sig):
            return int(user_id_str)
    except Exception as _ex:
        return None
    return None


def build_dashboard_link_flex(user_name=None, is_admin=False, magic_token=None):
    """Construct an elegant LINE Flex card providing direct portal access with optional 1-click magic login."""
    dashboard_url = os.environ.get("PUBLIC_BASE_URL") or "https://meeting-bot-production-8774.up.railway.app"
    target_url = f"{dashboard_url}?token={magic_token}" if magic_token else dashboard_url
    manual_url = f"{dashboard_url}/manual"

    user_hint = "💡 สำหรับสมาชิกทีม: สามารถเข้าสู่ระบบหรือลงทะเบียนผ่านหน้าเว็บได้เลยครับ"
    if is_admin:
        user_hint = "👑 คุณปอนด์ (Admin): กดปุ่มด้านล่างเพื่อเข้าสู่ระบบทันทีแบบ 1-Click Magic หรือใช้ Fast Passcode"
    elif user_name:
        user_hint = f"👤 บัญชีของคุณ{user_name}: กดปุ่มด้านล่างเพื่อเข้าสู่ระบบทันทีแบบ 1-Click Magic ดูตารางงานส่วนตัว"

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#1E3A8A",
            "paddingAll": "18px",
            "contents": [
                {
                    "type": "text",
                    "text": "🌐 MERUDY INTELLIGENCE",
                    "weight": "bold",
                    "size": "xs",
                    "color": "#93C5FD"
                },
                {
                    "type": "text",
                    "text": "Meeting Bot & Dashboard",
                    "weight": "bold",
                    "size": "lg",
                    "color": "#FFFFFF",
                    "margin": "xs"
                },
                {
                    "type": "text",
                    "text": "ศูนย์กลางจัดการตารางงานและการประชุมอัจฉริยะ",
                    "size": "xs",
                    "color": "#BFDBFE",
                    "margin": "xs"
                }
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "paddingAll": "18px",
            "contents": [
                {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#F8FAFC",
                    "borderColor": "#E2E8F0",
                    "borderWidth": "1px",
                    "cornerRadius": "10px",
                    "paddingAll": "12px",
                    "contents": [
                        {
                            "type": "text",
                            "text": "🔗 ทางเข้าหน้าเว็บ Dashboard ทางการ:",
                            "size": "xs",
                            "color": "#64748B",
                            "weight": "bold"
                        },
                        {
                            "type": "text",
                            "text": "meeting-bot-production-8774.up.railway.app",
                            "size": "xs",
                            "color": "#2563EB",
                            "weight": "bold",
                            "margin": "xs"
                        }
                    ]
                },
                {
                    "type": "box",
                    "layout": "vertical",
                    "spacing": "xs",
                    "contents": [
                        {
                            "type": "text",
                            "text": "⚡ ซิงค์ปฏิทินแบบสด (Real-Time Push Webhook)",
                            "size": "xs",
                            "color": "#334155"
                        },
                        {
                            "type": "text",
                            "text": "👥 ตรวจสอบเวลาว่างส่วนตัวและของทีมงาน",
                            "size": "xs",
                            "color": "#334155"
                        },
                        {
                            "type": "text",
                            "text": "📊 สถิติภาระงาน & ตรวจจับการประชุมเวลาชนกัน",
                            "size": "xs",
                            "color": "#334155"
                        }
                    ]
                },
                {
                    "type": "separator",
                    "color": "#F1F5F9"
                },
                {
                    "type": "text",
                    "text": user_hint,
                    "size": "xs",
                    "color": "#475569",
                    "wrap": True
                }
            ]
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "16px",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#2563EB",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "🚀 เปิดแดชบอร์ด (Web App)",
                        "uri": target_url
                    }
                },
                {
                    "type": "button",
                    "style": "secondary",
                    "color": "#F1F5F9",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "📖 ดูคู่มือการใช้งาน (Manual)",
                        "uri": manual_url
                    }
                }
            ]
        }
    }

    return {
        "type": "flex",
        "altText": "🌐 ลิงก์เข้าสู่ระบบ Meeting Intelligence Dashboard",
        "contents": bubble
    }


def build_morning_briefing_flex(events, greeting_text, date_str, focus_hours=8.0, meeting_hours=1.0):
    """Construct an executive Morning Briefing LINE Flex card (08:00)."""
    dashboard_url = os.environ.get("PUBLIC_BASE_URL") or "https://meeting-bot-production-8774.up.railway.app"
    body_items = []

    # 1. P'To greeting pill
    if greeting_text:
        body_items.append({
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#FFFBEB",
            "borderColor": "#FDE68A",
            "borderWidth": "1px",
            "cornerRadius": "12px",
            "paddingAll": "12px",
            "contents": [
                {"type": "text", "text": "💬 สารเช้าวันนี้จากพรี่โต:", "size": "xs", "weight": "bold", "color": "#D97706"},
                {"type": "text", "text": greeting_text, "size": "sm", "color": "#78350F", "wrap": True, "margin": "xs"}
            ]
        })

    # 2. KPI row
    body_items.append({
        "type": "box",
        "layout": "horizontal",
        "spacing": "md",
        "margin": "md",
        "contents": [
            {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#EFF6FF",
                "cornerRadius": "10px",
                "paddingAll": "10px",
                "flex": 1,
                "contents": [
                    {"type": "text", "text": "📅 ประชุมวันนี้", "size": "xs", "color": "#3B82F6"},
                    {"type": "text", "text": f"{len(events)} งาน", "size": "md", "weight": "bold", "color": "#1D4ED8"}
                ]
            },
            {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#ECFDF5",
                "cornerRadius": "10px",
                "paddingAll": "10px",
                "flex": 1,
                "contents": [
                    {"type": "text", "text": "⚡ เวลาโฟกัส", "size": "xs", "color": "#10B981"},
                    {"type": "text", "text": f"{focus_hours:.1f} ชม.", "size": "md", "weight": "bold", "color": "#047857"}
                ]
            }
        ]
    })

    # 3. Meeting items (up to 4)
    if events:
        body_items.append({"type": "separator", "margin": "lg"})
        for e in events[:4]:
            t_str = "All Day" if e.get("is_all_day") else f"{e['time'].strftime('%H:%M')} - {e['end'].strftime('%H:%M')}"
            body_items.append({
                "type": "box",
                "layout": "horizontal",
                "margin": "md",
                "contents": [
                    {"type": "text", "text": f"🕒 {t_str}", "size": "xs", "weight": "bold", "color": "#2563EB", "flex": 3},
                    {"type": "text", "text": e["title"][:28], "size": "xs", "color": "#1E293B", "weight": "bold", "flex": 5, "wrap": True}
                ]
            })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#0284C7",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "🌅 MORNING BRIEFING", "size": "xs", "weight": "bold", "color": "#BAE6FD"},
                {"type": "text", "text": f"สรุปภารกิจประจำวัน ({date_str})", "size": "md", "weight": "bold", "color": "#FFFFFF", "margin": "xs"}
            ]
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "paddingAll": "16px",
            "contents": body_items
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "12px",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#0284C7",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "📊 เปิดแดชบอร์ดทีม & เพลง",
                        "uri": dashboard_url
                    }
                }
            ]
        }
    }
    return {
        "type": "flex",
        "altText": f"🌅 สรุปตารางงานเช้าวันนี้ ({date_str}): {len(events)} งาน",
        "contents": bubble
    }

def push_meeting_notification(event, reminder_type, countdown_text, fallback_text=None, is_urgent=False):
    """Try to push a beautiful Flex message to organizer & registered attendees; fallback to plain text if needed."""
    flex_msg = None
    try:
        flex_msg = build_meeting_flex_message(event, reminder_type, countdown_text)
    except Exception as e:
        log(f"Error building flex message: {e}", "warning")

    if not fallback_text:
        meet_info = f"\n📍 Meet: {event.get('meet')}" if event.get('meet') else ""
        fallback_text = f"📅 {countdown_text}\n{event.get('title')}{meet_info}"

    msg_payload = [flex_msg] if flex_msg else [{"type": "text", "text": fallback_text[:4900]}]

    # 1. Push to Admin / Primary User ID
    primary_success = push(msg_payload, is_urgent=is_urgent)

    # 2. Push to all registered attendees (e.g. น้องคอม)
    notify_event_attendees(event, msg_payload, exclude_line_user_ids=[USER_ID], is_urgent=is_urgent)

    # 3. Dual-Channel: Mirror notification to Telegram for Admin if enabled
    try:
        import telegram_bot
        if telegram_bot.is_telegram_enabled():
            tg_text, tg_markup = telegram_bot.format_meeting_for_telegram(event, reminder_type, countdown_text)
            telegram_bot.send_telegram_message(tg_text, parse_mode="HTML", reply_markup=tg_markup)
    except Exception as t_err:
        log(f"Telegram mirror notification error: {t_err}", "warning")

    return primary_success



# ================= GOOGLE AUTH =================

def get_service():
    """Build and return an authorized Google Calendar service resource with auto-refresh."""
    creds = None
    if os.path.exists(TOKEN_FILE):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        except Exception as e:
            log(f"Error loading token.json: {e}", "warning")
    elif os.getenv("GOOGLE_TOKEN_JSON"):
        try:
            token_info = json.loads(os.getenv("GOOGLE_TOKEN_JSON"))
            creds = Credentials.from_authorized_user_info(token_info, SCOPES)
        except Exception as e:
            log(f"Error loading GOOGLE_TOKEN_JSON environment variable: {e}", "warning")

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                log("Refreshing expired Google credentials...")
                creds.refresh(Request())
                try:
                    with open(TOKEN_FILE, "w") as token:
                        token.write(creds.to_json())
                except Exception:
                    pass
                log("Google credentials refreshed successfully")
            except Exception as e:
                log(f"Failed to refresh Google credentials: {e}", "error")
                raise
        elif os.path.exists(CREDS_FILE) or os.getenv("GOOGLE_CREDENTIALS_JSON"):
            if os.path.exists(CREDS_FILE):
                from google_auth_oauthlib.flow import InstalledAppFlow
                flow = InstalledAppFlow.from_client_secrets_file(CREDS_FILE, SCOPES)
                creds = flow.run_local_server(port=0)
            else:
                creds_info = json.loads(os.getenv("GOOGLE_CREDENTIALS_JSON"))
                from google_auth_oauthlib.flow import InstalledAppFlow
                flow = InstalledAppFlow.from_client_config(creds_info, SCOPES)
                creds = flow.run_local_server(port=0)
            try:
                with open(TOKEN_FILE, "w") as token:
                    token.write(creds.to_json())
            except Exception:
                pass
            log("New Google credentials obtained via OAuth flow")
        else:
            raise RuntimeError("No valid credentials or token found for Google Calendar API")

    return build("calendar", "v3", credentials=creds)

# ================= STATE MANAGEMENT =================

def load_state():
    """Load persistent state from meeting_state.json."""
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                data.setdefault("events", {})
                data.setdefault("alerts", [])
                data.setdefault("agenda_today", "")
                data.setdefault("agenda_tomorrow", "")
                data.setdefault("daily_summary", "")
                data.setdefault("weekly", "")
                data.setdefault("system_status", {})
                data.setdefault("pending_cancels", {})
                data.setdefault("emergency_silence", False)
                return data
        except Exception as e:
            log(f"Error loading state: {e}", "warning")

    return {
        "events": {},
        "alerts": [],
        "agenda_today": "",
        "agenda_tomorrow": "",
        "daily_summary": "",
        "weekly": "",
        "system_status": {},
        "pending_cancels": {},
        "emergency_silence": False
    }

def save_state(state):
    """Save persistent state with alert pruning to avoid unbounded file growth."""
    try:
        if len(state.get("alerts", [])) > 500:
            state["alerts"] = state["alerts"][-500:]

        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=4, ensure_ascii=False)
    except Exception as e:
        log(f"Error saving state: {e}", "error")

def is_emergency_silence():
    """Check if emergency silence mode is active."""
    try:
        state = load_state()
        return bool(state.get("emergency_silence", False))
    except Exception:
        return False

def set_emergency_silence(enabled: bool):
    """Enable or disable emergency silence mode."""
    state = load_state()
    state["emergency_silence"] = bool(enabled)
    save_state(state)
    log(f"🚨 Emergency silence mode {'ENABLED' if enabled else 'DISABLED'}")
    return state["emergency_silence"]

# ================= EVENT PARSING & MEET EXTRACTION =================

def extract_meet_link(event):
    """Extract meeting link from hangoutLink, conferenceData, location, or description."""
    if event.get("hangoutLink"):
        return event["hangoutLink"]

    conf = event.get("conferenceData", {})
    for ep in conf.get("entryPoints", []):
        if ep.get("entryPointType") == "video" and ep.get("uri"):
            return ep["uri"]
        if ep.get("uri"):
            return ep["uri"]

    text_to_search = f"{event.get('location', '')} {event.get('description', '')}"
    match = re.search(
        r"https?://(?:meet\.google\.com/[a-z0-9-]+|[\w-]+\.zoom\.us/j/\S+|teams\.microsoft\.com/\S+)",
        text_to_search,
        re.IGNORECASE
    )
    if match:
        return match.group(0)

    return ""

_EVENTS_CACHE = {}
_EVENTS_CACHE_LOCK = threading.Lock()
EVENTS_CACHE_TTL = 30  # 30 seconds TTL cache for ultra-fast dashboard & chat queries

def invalidate_events_cache():
    """Clear in-memory calendar events cache to guarantee fresh fetch upon event mutations."""
    with _EVENTS_CACHE_LOCK:
        _EVENTS_CACHE.clear()

def get_events(service, start, end, calendar_id="primary", owner_name="คุณปอนด์", raise_on_error=False, bypass_cache=False):
    """Fetch and parse events within [start, end] from specified calendar with in-memory TTL cache."""
    cache_key = (str(calendar_id), start.isoformat(), end.isoformat(), str(owner_name))
    if not bypass_cache:
        with _EVENTS_CACHE_LOCK:
            if cache_key in _EVENTS_CACHE:
                cached_time, cached_res = _EVENTS_CACHE[cache_key]
                if time.time() - cached_time < EVENTS_CACHE_TTL:
                    return [dict(e) for e in cached_res]

    try:
        events_result = service.events().list(
            calendarId=calendar_id,
            timeMin=start.isoformat(),
            timeMax=end.isoformat(),
            singleEvents=True,
            orderBy="startTime"
        ).execute()
        events = events_result.get("items", [])
    except Exception as err:
        err_str = str(err)
        if "404" in err_str and ("test" in calendar_id or "example" in calendar_id):
            log(f"Notice: Test calendar '{calendar_id}' not found (404), skipping.", "info")
        else:
            log(f"Notice: Unable to fetch calendar '{calendar_id}': {err}", "warning")
        if raise_on_error:
            raise
        return []

    result = []

    for e in events:
        if e.get("status") == "cancelled":
            continue

        start_raw = e.get("start", {})
        end_raw = e.get("end", {})

        is_all_day = False
        if "dateTime" in start_raw:
            dt = datetime.datetime.fromisoformat(
                start_raw["dateTime"].replace("Z", "+00:00")
            ).astimezone(BANGKOK_TZ)
            dt_end = datetime.datetime.fromisoformat(
                end_raw["dateTime"].replace("Z", "+00:00")
            ).astimezone(BANGKOK_TZ)
        elif "date" in start_raw:
            is_all_day = True
            date_obj = datetime.date.fromisoformat(start_raw["date"])
            dt = datetime.datetime.combine(date_obj, datetime.time.min, tzinfo=BANGKOK_TZ)
            end_date_obj = datetime.date.fromisoformat(end_raw.get("date", start_raw["date"]))
            dt_end = datetime.datetime.combine(end_date_obj, datetime.time.max, tzinfo=BANGKOK_TZ)
        else:
            continue

        meet = extract_meet_link(e)
        is_recurring = bool(e.get("recurringEventId") or e.get("recurrence"))
        recurring_id = e.get("recurringEventId", "")

        organizer = e.get("organizer", {})
        organizer_info = {
            "name": organizer.get("displayName") or organizer.get("email", "ผู้จัด (ไม่ระบุชื่อ)"),
            "email": organizer.get("email", ""),
            "is_self": organizer.get("self", False)
        }

        attendees_raw = e.get("attendees", [])
        attendees_info = []
        for att in attendees_raw:
            attendees_info.append({
                "name": att.get("displayName") or att.get("email", "ผู้เข้าร่วม"),
                "email": att.get("email", ""),
                "response": att.get("responseStatus", "needsAction"),
                "is_organizer": att.get("organizer", False),
                "is_self": att.get("self", False),
                "is_optional": att.get("optional", False)
            })

        result.append({
            "id": e["id"],
            "title": e.get("summary", "Meeting"),
            "time": dt,
            "end": dt_end,
            "meet": meet,
            "location": e.get("location", ""),
            "description": e.get("description", ""),
            "is_all_day": is_all_day,
            "is_recurring": is_recurring,
            "recurring_id": recurring_id,
            "organizer": organizer_info,
            "attendees": attendees_info,
            "html_link": e.get("htmlLink", ""),
            "calendar_id": calendar_id,
            "owner_name": owner_name
        })

    with _EVENTS_CACHE_LOCK:
        _EVENTS_CACHE[cache_key] = (time.time(), result)

    return result

def get_multi_calendar_events(service, start, end, user_id=None):
    """
    Fetch events for a specific user calendar.
    If user_id is provided, only that user's calendar is fetched.
    If user_id is None, defaults strictly to the primary user's calendar ("ของตัวเองเท่านั้น").
    If user_id is explicitly 'all', combines active team calendars.
    """
    import db
    users = db.get_active_calendar_users()
    if not users:
        return get_events(service, start, end, calendar_id="primary", owner_name="คุณปอนด์")

    if user_id and user_id != "all":
        target_u = next((u for u in users if u["id"] == user_id), None)
        if target_u:
            cal_id = target_u["calendar_id"] or "primary"
            owner = target_u.get("nickname") or target_u.get("full_name") or "คุณปอนด์"
            return get_events(service, start, end, calendar_id=cal_id, owner_name=owner)
        return get_events(service, start, end, calendar_id="primary", owner_name="คุณปอนด์")

    if user_id == "all":
        import concurrent.futures
        combined = []
        seen_keys = set()

        def fetch_user_events(u):
            cal_id = u["calendar_id"] or "primary"
            owner = u.get("nickname") or u.get("full_name") or "คุณปอนด์"
            return get_events(service, start, end, calendar_id=cal_id, owner_name=owner)

        max_workers = min(len(users), 8)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_user = {executor.submit(fetch_user_events, u): u for u in users}
            for future in concurrent.futures.as_completed(future_to_user):
                try:
                    evs = future.result()
                    for ev in evs:
                        ukey = f"{ev['id']}_{ev.get('calendar_id')}"
                        if ukey not in seen_keys:
                            seen_keys.add(ukey)
                            combined.append(ev)
                except Exception as ex:
                    log(f"Notice: Failed to fetch calendar in parallel pool: {ex}", "warning")

        combined.sort(key=lambda x: x["time"])
        return combined

    # Default strictly to primary/admin user's calendar
    primary_u = next((u for u in users if u.get("calendar_id") == "primary" or u.get("role") == "admin"), None)
    if primary_u:
        cal_id = primary_u["calendar_id"] or "primary"
        owner = primary_u.get("nickname") or primary_u.get("full_name") or "คุณปอนด์"
        return get_events(service, start, end, calendar_id=cal_id, owner_name=owner)

    return get_events(service, start, end, calendar_id="primary", owner_name="คุณปอนด์")

# ================= FREE SLOT & CONFLICT =================

def find_free_slots(events, base_date=None):
    """Find uninterrupted free time slots between 09:00 - 18:00."""
    free = []
    work_start = datetime.time(9, 0)
    work_end = datetime.time(18, 0)

    if not events:
        if base_date:
            s = datetime.datetime.combine(base_date, work_start, tzinfo=BANGKOK_TZ)
            e = datetime.datetime.combine(base_date, work_end, tzinfo=BANGKOK_TZ)
            return [(s, e)]
        return []

    timed_events = [e for e in events if not e.get("is_all_day")]
    if not timed_events:
        target_date = base_date or events[0]["time"].date()
        s = datetime.datetime.combine(target_date, work_start, tzinfo=BANGKOK_TZ)
        e = datetime.datetime.combine(target_date, work_end, tzinfo=BANGKOK_TZ)
        return [(s, e)]

    target_date = base_date or timed_events[0]["time"].date()
    current = datetime.datetime.combine(target_date, work_start, tzinfo=BANGKOK_TZ)
    end_day = datetime.datetime.combine(target_date, work_end, tzinfo=BANGKOK_TZ)

    for e in timed_events:
        start = e["time"]
        end = e["end"]

        if start > current and start <= end_day:
            slot_end = min(start, end_day)
            if slot_end > current:
                free.append((current, slot_end))

        if end > current:
            current = max(current, end)

    if current < end_day:
        free.append((current, end_day))

    return free

def detect_conflicts(events):
    """
    Detect all overlapping meetings among timed events.
    Two events e1 and e2 conflict if e1.time < e2.end and e2.time < e1.end.
    """
    conflicts = []
    timed_events = sorted([e for e in events if not e.get("is_all_day")], key=lambda x: x["time"])

    for i in range(len(timed_events)):
        for j in range(i + 1, len(timed_events)):
            e1 = timed_events[i]
            e2 = timed_events[j]
            # Since sorted by start time, if e2 starts after e1 ends, no subsequent event can overlap e1
            if e2["time"] >= e1["end"]:
                break
            conflicts.append((e1, e2))

    return conflicts

# ================= INTERACTIVE COMMAND HANDLERS =================

def format_daily_briefing(service=None):
    """Generate a rich, executive Thai daily briefing text for Today with Holiday & AI Greeting."""
    if service is None:
        service = get_service()
    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()
    start_today = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_today = start_today + datetime.timedelta(days=1)

    ctx = ai_helper.get_day_context(now)
    ai_greeting = ai_helper.generate_motivational_message(ctx["day_type"], ctx["holiday_name"])

    events = get_events(service, start_today, end_today)
    free = find_free_slots(events, today)

    total_sec = sum((e["end"] - e["time"]).total_seconds() for e in events if not e.get("is_all_day"))
    meeting_hours = total_sec / 3600
    focus_hours = max(0.0, 9.0 - meeting_hours)
    productivity = int((focus_hours / 9.0) * 100) if 9.0 > 0 else 100

    golden_window = None
    longest_free_sec = 0
    for f in free:
        dur = (f[1] - f[0]).total_seconds()
        if dur > longest_free_sec:
            longest_free_sec = dur
            golden_window = f

    day_names = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์"]
    day_th = day_names[today.weekday()]
    month_names = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    month_th = month_names[today.month - 1]

    # Dynamic header based on day context
    if ctx.get("is_user_birthday"):
        msg = f"🎂 สุขสันต์วันคล้ายวันเกิดครับ คุณปอนด์! 🎉\n"
        msg += f"📅 วัน{day_th}ที่ {today.day} {month_th} {today.year + 543}\n"
    elif ctx["is_holiday"]:
        msg = f"🏖️ สรุปวันหยุดประเพณีสำหรับคุณปอนด์: {ctx['holiday_name']}\n"
        msg += f"📅 วัน{day_th}ที่ {today.day} {month_th} {today.year + 543}\n"
    elif ctx["is_sunday"]:
        msg = f"🌿 สุขสันต์วันอาทิตย์ (Sunday Recharge) คุณปอนด์\n"
        msg += f"📅 วัน{day_th}ที่ {today.day} {month_th} {today.year + 543}\n"
    elif ctx["is_saturday"]:
        msg = f"🛋️ สุขสันต์วันเสาร์ (Weekend Rest) คุณปอนด์\n"
        msg += f"📅 วัน{day_th}ที่ {today.day} {month_th} {today.year + 543}\n"
    elif ctx["is_monday"]:
        msg = f"🔥 Monday Morning Kickoff สำหรับคุณปอนด์!\n"
        msg += f"📅 วัน{day_th}ที่ {today.day} {month_th} {today.year + 543}\n"
    else:
        msg = f"🌅 สรุปตารางงานประจำวันสำหรับคุณปอนด์ ({day_th}ที่ {today.day} {month_th} {today.year + 543})\n"

    msg += "━━━━━━━━━━━━━━━━━━\n"
    if ai_greeting:
        msg += f"{ai_greeting}\n"
        msg += "━━━━━━━━━━━━━━━━━━\n"

    if events:
        msg += f"📅 วันนี้มีนัดหมายทั้งหมด {len(events)} การประชุม (รวม {meeting_hours:.1f} ชม.):\n\n"
        for idx, e in enumerate(events, 1):
            t_str = "ทั้งวัน" if e.get("is_all_day") else f"{e['time'].strftime('%H:%M')} - {e['end'].strftime('%H:%M')}"
            rec_tag = " 🔁" if e.get("is_recurring") else ""
            msg += f"{idx}. {e['title']}{rec_tag}\n"
            msg += f"   🕒 เวลา: {t_str}\n"
            if e.get("meet"):
                msg += f"   📞 Meet: {e['meet']}\n"
            elif e.get("location"):
                msg += f"   📍 ที่: {e['location']}\n"
        msg += "\n━━━━━━━━━━━━━━━━━━\n"
        msg += f"⚡ เวลาทำงานเดี่ยว/โฟกัส (Focus Time): {focus_hours:.1f} ชม. (Focus Score: {productivity}%)\n"
        if golden_window and longest_free_sec >= 3600:
            gw_dur = longest_free_sec / 3600
            msg += f"⭐ ช่วงเวลาโฟกัสทองคำ (Golden Window): {golden_window[0].strftime('%H:%M')} - {golden_window[1].strftime('%H:%M')} ({gw_dur:.1f} ชม. ต่อเนื่อง)\n"
    else:
        if ctx["is_holiday"] or ctx["is_weekend"]:
            msg += "✨ วันนี้ไม่มีนัดหมายประชุมครับคุณปอนด์ พักผ่อนและใช้เวลากับครอบครัวได้อย่างเต็มที่!\n"
        else:
            msg += "🎉 วันนี้ไม่มีนัดหมายประชุมครับคุณปอนด์ ตารางว่างตลอดวัน มีเวลาโฟกัสงานเต็มที่!\n"
            msg += "\n━━━━━━━━━━━━━━━━━━\n"
            msg += f"⚡ เวลาทำงานเดี่ยว/โฟกัส (Focus Time): 9.0 ชม. (Focus Score: 100%)\n"
    return msg.strip()

def push_daily_briefing_now(service=None, skip_if_empty=False):
    """Trigger sending today's rich daily briefing to LINE immediately."""
    if service is None:
        service = get_service()
    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()
    start_today = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_today = start_today + datetime.timedelta(days=1)

    events = get_events(service, start_today, end_today)
    if skip_if_empty and len(events) == 0:
        log("🏖️ วันนี้ไม่มีประชุม (Empty Schedule) ข้ามการส่งสรุปเช้า 08:00 น. อัตโนมัติเพื่อประหยัดโควต้า LINE Push")
        return True

    ctx = ai_helper.get_day_context(now)
    ai_greeting = ai_helper.generate_motivational_message(ctx["day_type"], ctx["holiday_name"])

    total_sec = sum((e["end"] - e["time"]).total_seconds() for e in events if not e.get("is_all_day"))
    meeting_hours = total_sec / 3600
    focus_hours = max(0.0, 9.0 - meeting_hours)
    date_str = f"{ctx['weekday_th']}ที่ {today.strftime('%d/%m/%Y')}"

    try:
        flex_msg = build_morning_briefing_flex(events, ai_greeting, date_str, focus_hours, meeting_hours)
        if push([flex_msg]):
            return True
    except Exception as e:
        log(f"Failed to push morning briefing flex: {e}", "warning")

    briefing_text = format_daily_briefing(service)
    return push_text(briefing_text)

class FlexCommandResponse(dict):
    """A dictionary representing a LINE Flex Message that supports substring search for tests."""
    def __contains__(self, item):
        if super().__contains__(item):
            return True
        if isinstance(item, str):
            alt = self.get("altText", "")
            if item in alt:
                return True
            import json
            try:
                if item in json.dumps(self, ensure_ascii=False):
                    return True
            except Exception:
                pass
        return False

def build_today_schedule_flex(events, free_slots, conflicts=None, owner_name="น้องปอนด์", date_str=None):
    """Construct an executive, interactive LINE Flex Card for today's schedule with Google Meet 1-click actions."""
    now = datetime.datetime.now(BANGKOK_TZ)
    if not date_str:
        date_str = now.strftime('%d/%m/%Y')

    dashboard_url = os.environ.get("PUBLIC_BASE_URL") or os.environ.get("PUBLIC_URL") or "https://meeting-bot-production-8774.up.railway.app"

    header_box = {
        "type": "box",
        "layout": "vertical",
        "backgroundColor": "#1E1B4B",
        "paddingAll": "16px",
        "contents": [
            {
                "type": "box",
                "layout": "horizontal",
                "contents": [
                    {"type": "text", "text": "🗓️ TODAY'S SCHEDULE", "size": "xs", "weight": "bold", "color": "#93C5FD", "flex": 1},
                    {"type": "text", "text": f"{len(events)} นัดหมาย", "size": "xs", "weight": "bold", "color": "#60A5FA", "align": "end"}
                ]
            },
            {
                "type": "text",
                "text": f"ตารางประชุมวันนี้ของคุณ{owner_name}",
                "size": "lg",
                "weight": "bold",
                "color": "#FFFFFF",
                "margin": "xs"
            },
            {
                "type": "text",
                "text": f"ประจำวันที่ {date_str}",
                "size": "xs",
                "color": "#94A3B8",
                "margin": "xs"
            }
        ]
    }

    body_contents = []

    if not events:
        body_contents.append({
            "type": "box",
            "layout": "vertical",
            "paddingAll": "12px",
            "backgroundColor": "#F8FAFC",
            "cornerRadius": "8px",
            "contents": [
                {"type": "text", "text": "🎉 ไม่มีนัดหมายประชุมวันนี้", "size": "md", "weight": "bold", "color": "#0F172A", "align": "center"},
                {"type": "text", "text": f"วันนี้คุณ{owner_name}ไม่มีนัดหมายประชุมครับ สามารถลุยงานได้อย่างเต็มที่!", "size": "xs", "color": "#64748B", "align": "center", "margin": "xs"}
            ]
        })
    else:
        for idx, e in enumerate(events, 1):
            if idx > 1:
                body_contents.append({"type": "separator", "margin": "md", "color": "#F1F5F9"})

            time_str = "All Day" if e.get("is_all_day") else f"{e['time'].strftime('%H:%M')} - {e['end'].strftime('%H:%M')}"

            meeting_card_contents = [
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {
                            "type": "text",
                            "text": f"🕒 {time_str}",
                            "size": "xs",
                            "weight": "bold",
                            "color": "#2563EB",
                            "flex": 1
                        }
                    ]
                },
                {
                    "type": "text",
                    "text": f"{idx}. {e['title']}",
                    "size": "sm",
                    "weight": "bold",
                    "color": "#1E293B",
                    "wrap": True,
                    "margin": "xs"
                }
            ]

            if e.get("location"):
                meeting_card_contents.append({
                    "type": "text",
                    "text": f"📍 {e['location'][:40]}",
                    "size": "xs",
                    "color": "#64748B",
                    "margin": "xs"
                })

            if e.get("meet"):
                meet_url = e["meet"].strip()
                if not meet_url.startswith("http"):
                    meet_url = f"https://{meet_url}"
                meeting_card_contents.append({
                    "type": "button",
                    "style": "primary",
                    "color": "#2563EB",
                    "height": "sm",
                    "margin": "sm",
                    "action": {
                        "type": "uri",
                        "label": "📹 เข้า Google Meet",
                        "uri": meet_url
                    }
                })

            body_contents.append({
                "type": "box",
                "layout": "vertical",
                "margin": "sm" if idx > 1 else "none",
                "contents": meeting_card_contents
            })

    # Free slots
    if free_slots:
        free_rows = [
            {"type": "text", "text": "🟢 ช่วงเวลาว่างระหว่างวัน (09:00 - 18:00):", "size": "xs", "weight": "bold", "color": "#166534"}
        ]
        for f in free_slots:
            dur_h = (f[1] - f[0]).total_seconds() / 3600
            free_rows.append({
                "type": "text",
                "text": f"• {f[0].strftime('%H:%M')} - {f[1].strftime('%H:%M')} น. (ว่าง {dur_h:.1f} ชม.)",
                "size": "xs",
                "color": "#15803D",
                "margin": "xs"
            })
        body_contents.append({
            "type": "box",
            "layout": "vertical",
            "margin": "md",
            "paddingAll": "10px",
            "backgroundColor": "#F0FDF4",
            "cornerRadius": "8px",
            "contents": free_rows
        })

    # Conflicts
    if conflicts:
        conflict_rows = [
            {"type": "text", "text": "⚠️ มีการประชุมเวลาชนกันวันนี้:", "size": "xs", "weight": "bold", "color": "#991B1B"}
        ]
        for c1, c2 in conflicts:
            t1 = f"{c1['time'].strftime('%H:%M')}-{c1['end'].strftime('%H:%M')}"
            t2 = f"{c2['time'].strftime('%H:%M')}-{c2['end'].strftime('%H:%M')}"
            conflict_rows.append({
                "type": "text",
                "text": f"• {c1['title'][:20]} ({t1}) ⚡ {c2['title'][:20]} ({t2})",
                "size": "xs",
                "color": "#B91C1C",
                "wrap": True,
                "margin": "xs"
            })
        body_contents.append({
            "type": "box",
            "layout": "vertical",
            "margin": "md",
            "paddingAll": "10px",
            "backgroundColor": "#FEF2F2",
            "cornerRadius": "8px",
            "contents": conflict_rows
        })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": header_box,
        "body": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "16px",
            "contents": body_contents
        },
        "footer": {
            "type": "box",
            "layout": "horizontal",
            "spacing": "sm",
            "paddingAll": "12px",
            "contents": [
                {
                    "type": "button",
                    "style": "secondary",
                    "height": "sm",
                    "action": {
                        "type": "message",
                        "label": "⏱️ เวลาว่าง",
                        "text": "/free"
                    }
                },
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#1E293B",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "🌐 แดชบอร์ด",
                        "uri": dashboard_url
                    }
                }
            ]
        }
    }

    alt_text = f"📅 ตารางประชุมวันนี้ของคุณ{owner_name} ({date_str}) พบ {len(events)} นัดหมาย"
    return FlexCommandResponse({
        "type": "flex",
        "altText": alt_text,
        "contents": bubble
    })

def build_tomorrow_schedule_flex(events, free_slots, conflicts=None, owner_name="น้องปอนด์", date_str=None):
    """Construct an executive LINE Flex Card for tomorrow's schedule."""
    now = datetime.datetime.now(BANGKOK_TZ)
    tomorrow = now.date() + datetime.timedelta(days=1)
    if not date_str:
        date_str = tomorrow.strftime('%d/%m/%Y')

    dashboard_url = os.environ.get("PUBLIC_BASE_URL") or os.environ.get("PUBLIC_URL") or "https://meeting-bot-production-8774.up.railway.app"

    header_box = {
        "type": "box",
        "layout": "vertical",
        "backgroundColor": "#064E3B",
        "paddingAll": "16px",
        "contents": [
            {
                "type": "box",
                "layout": "horizontal",
                "contents": [
                    {"type": "text", "text": "📅 TOMORROW'S SCHEDULE", "size": "xs", "weight": "bold", "color": "#A7F3D0", "flex": 1},
                    {"type": "text", "text": f"{len(events)} นัดหมาย", "size": "xs", "weight": "bold", "color": "#34D399", "align": "end"}
                ]
            },
            {
                "type": "text",
                "text": f"ตารางประชุมพรุ่งนี้ของคุณ{owner_name}",
                "size": "lg",
                "weight": "bold",
                "color": "#FFFFFF",
                "margin": "xs"
            },
            {
                "type": "text",
                "text": f"ประจำวันที่ {date_str}",
                "size": "xs",
                "color": "#6EE7B7",
                "margin": "xs"
            }
        ]
    }

    body_contents = []

    if not events:
        body_contents.append({
            "type": "box",
            "layout": "vertical",
            "paddingAll": "12px",
            "backgroundColor": "#F8FAFC",
            "cornerRadius": "8px",
            "contents": [
                {"type": "text", "text": "🎉 พรุ่งนี้ยังไม่มีนัดหมายประชุม", "size": "md", "weight": "bold", "color": "#0F172A", "align": "center"},
                {"type": "text", "text": f"คุณ{owner_name}ยังไม่มีคิวประชุมพรุ่งนี้ ตารางว่างตลอดวันครับ", "size": "xs", "color": "#64748B", "align": "center", "margin": "xs"}
            ]
        })
    else:
        for idx, e in enumerate(events, 1):
            if idx > 1:
                body_contents.append({"type": "separator", "margin": "md", "color": "#F1F5F9"})

            time_str = "All Day" if e.get("is_all_day") else f"{e['time'].strftime('%H:%M')} - {e['end'].strftime('%H:%M')}"

            meeting_card_contents = [
                {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {
                            "type": "text",
                            "text": f"🕒 {time_str}",
                            "size": "xs",
                            "weight": "bold",
                            "color": "#059669",
                            "flex": 1
                        }
                    ]
                },
                {
                    "type": "text",
                    "text": f"{idx}. {e['title']}",
                    "size": "sm",
                    "weight": "bold",
                    "color": "#1E293B",
                    "wrap": True,
                    "margin": "xs"
                }
            ]

            if e.get("location"):
                meeting_card_contents.append({
                    "type": "text",
                    "text": f"📍 {e['location'][:40]}",
                    "size": "xs",
                    "color": "#64748B",
                    "margin": "xs"
                })

            if e.get("meet"):
                meet_url = e["meet"].strip()
                if not meet_url.startswith("http"):
                    meet_url = f"https://{meet_url}"
                meeting_card_contents.append({
                    "type": "button",
                    "style": "primary",
                    "color": "#059669",
                    "height": "sm",
                    "margin": "sm",
                    "action": {
                        "type": "uri",
                        "label": "📹 เข้า Google Meet",
                        "uri": meet_url
                    }
                })

            body_contents.append({
                "type": "box",
                "layout": "vertical",
                "margin": "sm" if idx > 1 else "none",
                "contents": meeting_card_contents
            })

    if conflicts:
        conflict_rows = [
            {"type": "text", "text": "⚠️ มีการประชุมเวลาชนกันวันพรุ่งนี้:", "size": "xs", "weight": "bold", "color": "#991B1B"}
        ]
        for c1, c2 in conflicts:
            t1 = f"{c1['time'].strftime('%H:%M')}-{c1['end'].strftime('%H:%M')}"
            t2 = f"{c2['time'].strftime('%H:%M')}-{c2['end'].strftime('%H:%M')}"
            conflict_rows.append({
                "type": "text",
                "text": f"• {c1['title'][:20]} ({t1}) ⚡ {c2['title'][:20]} ({t2})",
                "size": "xs",
                "color": "#B91C1C",
                "wrap": True,
                "margin": "xs"
            })
        body_contents.append({
            "type": "box",
            "layout": "vertical",
            "margin": "md",
            "paddingAll": "10px",
            "backgroundColor": "#FEF2F2",
            "cornerRadius": "8px",
            "contents": conflict_rows
        })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": header_box,
        "body": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "16px",
            "contents": body_contents
        },
        "footer": {
            "type": "box",
            "layout": "horizontal",
            "spacing": "sm",
            "paddingAll": "12px",
            "contents": [
                {
                    "type": "button",
                    "style": "secondary",
                    "height": "sm",
                    "action": {
                        "type": "message",
                        "label": "📅 ตารางวันนี้",
                        "text": "/today"
                    }
                },
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#064E3B",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "🌐 แดชบอร์ด",
                        "uri": dashboard_url
                    }
                }
            ]
        }
    }

    alt_text = f"📅 ตารางประชุมพรุ่งนี้ของคุณ{owner_name} ({date_str}) พบ {len(events)} นัดหมาย"
    return FlexCommandResponse({
        "type": "flex",
        "altText": alt_text,
        "contents": bubble
    })

def build_free_slots_flex(free_slots, total_free_hours=None, owner_name="น้องปอนด์", date_str=None):
    """Construct an executive LINE Flex Card summarizing available free focus slots."""
    now = datetime.datetime.now(BANGKOK_TZ)
    if not date_str:
        date_str = now.strftime('%d/%m/%Y')

    if total_free_hours is None:
        total_free_hours = sum((f[1] - f[0]).total_seconds() / 3600 for f in free_slots) if free_slots else 0.0

    dashboard_url = os.environ.get("PUBLIC_BASE_URL") or os.environ.get("PUBLIC_URL") or "https://meeting-bot-production-8774.up.railway.app"

    header_box = {
        "type": "box",
        "layout": "vertical",
        "backgroundColor": "#78350F",
        "paddingAll": "16px",
        "contents": [
            {
                "type": "box",
                "layout": "horizontal",
                "contents": [
                    {"type": "text", "text": "⚡ FOCUS & FREE SLOTS", "size": "xs", "weight": "bold", "color": "#FDE68A", "flex": 1},
                    {"type": "text", "text": f"ว่าง {total_free_hours:.1f} ชม.", "size": "xs", "weight": "bold", "color": "#FBBF24", "align": "end"}
                ]
            },
            {
                "type": "text",
                "text": f"ช่วงเวลาว่างของคุณ{owner_name}",
                "size": "lg",
                "weight": "bold",
                "color": "#FFFFFF",
                "margin": "xs"
            },
            {
                "type": "text",
                "text": f"ประจำวันที่ {date_str} (ช่วง 09:00 - 18:00 น.)",
                "size": "xs",
                "color": "#FCD34D",
                "margin": "xs"
            }
        ]
    }

    body_contents = []

    if not free_slots:
        body_contents.append({
            "type": "box",
            "layout": "vertical",
            "paddingAll": "12px",
            "backgroundColor": "#FEF2F2",
            "cornerRadius": "8px",
            "contents": [
                {"type": "text", "text": "⚠️ วันนี้ไม่มีช่วงเวลาว่างเลยครับ", "size": "md", "weight": "bold", "color": "#991B1B", "align": "center"},
                {"type": "text", "text": f"ตารางนัดหมายของคุณ{owner_name}เต็มตลอดช่วงเวลา 09:00 - 18:00 น.", "size": "xs", "color": "#B91C1C", "align": "center", "margin": "xs"}
            ]
        })
    else:
        # Find longest slot (Golden Window)
        longest_idx = 0
        longest_dur = 0.0
        for i, f in enumerate(free_slots):
            dur = (f[1] - f[0]).total_seconds() / 3600
            if dur > longest_dur:
                longest_dur = dur
                longest_idx = i

        for idx, f in enumerate(free_slots):
            dur_h = (f[1] - f[0]).total_seconds() / 3600
            is_golden = (idx == longest_idx and dur_h >= 1.5)

            slot_box = {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "10px",
                "backgroundColor": "#FEF3C7" if is_golden else "#F8FAFC",
                "cornerRadius": "8px",
                "borderColor": "#F59E0B" if is_golden else "#E2E8F0",
                "borderWidth": "1px",
                "margin": "sm" if idx > 0 else "none",
                "contents": [
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "contents": [
                            {"type": "text", "text": f"🕒 {f[0].strftime('%H:%M')} - {f[1].strftime('%H:%M')} น.", "size": "sm", "weight": "bold", "color": "#92400E" if is_golden else "#1E293B", "flex": 1},
                            {"type": "text", "text": f"ว่าง {dur_h:.1f} ชม.", "size": "xs", "weight": "bold", "color": "#D97706" if is_golden else "#059669", "align": "end"}
                        ]
                    }
                ]
            }

            if is_golden:
                slot_box["contents"].append({
                    "type": "text",
                    "text": "⭐ Golden Focus Window (เหมาะสำหรับงานสมาธิสูง)",
                    "size": "xxs",
                    "color": "#B45309",
                    "margin": "xs"
                })

            body_contents.append(slot_box)

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": header_box,
        "body": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "16px",
            "contents": body_contents
        },
        "footer": {
            "type": "box",
            "layout": "horizontal",
            "spacing": "sm",
            "paddingAll": "12px",
            "contents": [
                {
                    "type": "button",
                    "style": "secondary",
                    "height": "sm",
                    "action": {
                        "type": "message",
                        "label": "📅 ตารางวันนี้",
                        "text": "/today"
                    }
                },
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#78350F",
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": "🌐 แดชบอร์ด",
                        "uri": dashboard_url
                    }
                }
            ]
        }
    }

    alt_text = f"🟢 ช่วงเวลาว่างวันนี้ของคุณ{owner_name} ({date_str}) ว่างรวม {total_free_hours:.1f} ชม."
    return FlexCommandResponse({
        "type": "flex",
        "altText": alt_text,
        "contents": bubble
    })

def handle_command_today(service=None, calendar_id="primary", owner_name="น้องปอนด์"):
    """Return formatted Flex Card summary of today's schedule for specified calendar."""
    if service is None:
        service = get_service()
    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()
    start_today = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_today = start_today + datetime.timedelta(days=1)

    events = get_events(service, start_today, end_today, calendar_id=calendar_id, owner_name=owner_name)
    free = find_free_slots(events, today)
    conflicts = detect_conflicts(events)
    date_str = today.strftime('%d/%m/%Y')

    return build_today_schedule_flex(events, free, conflicts, owner_name=owner_name, date_str=date_str)

def handle_command_tomorrow(service=None, calendar_id="primary", owner_name="น้องปอนด์"):
    """Return formatted Flex Card summary of tomorrow's schedule for specified calendar."""
    if service is None:
        service = get_service()
    now = datetime.datetime.now(BANGKOK_TZ)
    tomorrow = now.date() + datetime.timedelta(days=1)
    start_tomorrow = datetime.datetime.combine(tomorrow, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_tomorrow = start_tomorrow + datetime.timedelta(days=1)

    events = get_events(service, start_tomorrow, end_tomorrow, calendar_id=calendar_id, owner_name=owner_name)
    free = find_free_slots(events, tomorrow)
    conflicts = detect_conflicts(events)
    date_str = tomorrow.strftime('%d/%m/%Y')

    return build_tomorrow_schedule_flex(events, free, conflicts, owner_name=owner_name, date_str=date_str)

def handle_command_next(service=None, calendar_id="primary", owner_name="น้องปอนด์"):
    """Return details of the next upcoming meeting for specified calendar."""
    if service is None:
        service = get_service()
    now = datetime.datetime.now(BANGKOK_TZ)
    start_check = now
    end_check = now + datetime.timedelta(days=7)

    events = get_events(service, start_check, end_check, calendar_id=calendar_id, owner_name=owner_name)
    upcoming = [e for e in events if e["time"] > now and not e.get("is_all_day")]

    if not upcoming:
        return f"ℹ️ คุณ{owner_name}ไม่มีประชุมที่กำลังจะมาถึงใน 7 วันข้างหน้านี้ครับ"

    nxt = upcoming[0]
    diff_min = int((nxt["time"] - now).total_seconds() // 60)
    countdown = f"เริ่มในอีก {diff_min} นาที" if diff_min < 120 else f"เริ่มวันที่ {nxt['time'].strftime('%d/%m เวลา %H:%M')}"

    msg = f"▶ การประชุมถัดไปของคุณ{owner_name}:\n"
    msg += f"📌 {nxt['title']}\n"
    msg += f"🕒 เวลา: {nxt['time'].strftime('%H:%M')} - {nxt['end'].strftime('%H:%M')} ({countdown})\n"
    if nxt.get("meet"):
        msg += f"🔗 ลิงก์เข้าประชุม: {nxt['meet']}\n"
    if nxt.get("location"):
        msg += f"📍 สถานที่: {nxt['location']}\n"
    return msg.strip()

def handle_command_free(service=None, calendar_id="primary", owner_name="น้องปอนด์"):
    """Return free slot availability Flex Card for today for specified calendar."""
    if service is None:
        service = get_service()
    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()
    start_today = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_today = start_today + datetime.timedelta(days=1)

    events = get_events(service, start_today, end_today, calendar_id=calendar_id, owner_name=owner_name)
    free = find_free_slots(events, today)
    date_str = today.strftime('%d/%m/%Y')
    total_free_h = sum((f[1] - f[0]).total_seconds() / 3600 for f in free) if free else 0.0

    return build_free_slots_flex(free, total_free_h, owner_name=owner_name, date_str=date_str)

def handle_command_cross_free(cmd_text, service=None):
    """Find mutual free slots between multiple active team members."""
    if service is None:
        service = get_service()
    import db
    users = db.get_active_calendar_users()
    if not users:
        return "⚠️ ยังไม่มีสมาชิกในระบบที่เปิดใช้งานปฏิทินครับ"

    now = datetime.datetime.now(BANGKOK_TZ)
    target_date = now.date()
    if "พรุ่งนี้" in cmd_text or "tomorrow" in cmd_text.lower():
        target_date = target_date + datetime.timedelta(days=1)

    start_dt = datetime.datetime.combine(target_date, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_dt = start_dt + datetime.timedelta(days=1)

    all_user_events = []
    user_names = []
    for u in users:
        cal_id = u["calendar_id"] or "primary"
        u_name = u.get("nickname") or u.get("full_name") or "คุณปอนด์"
        user_names.append(u_name)
        evs = get_events(service, start_dt, end_dt, calendar_id=cal_id, owner_name=u_name)
        all_user_events.extend(evs)

    mutual_free = find_free_slots(all_user_events, target_date)
    date_str = target_date.strftime('%d/%m/%Y')
    members_str = ", ".join(user_names)

    if not mutual_free:
        return f"⚠️ ไม่พบช่วงเวลาว่างที่ตรงกันระหว่าง [{members_str}] ในวันที่ {date_str} (09:00 - 18:00 น.) ครับ"

    msg = f"🤝 ช่วงเวลาว่างที่ตรงกันทุกคน ({members_str})\n"
    msg += f"📅 วันที่ {date_str} (09:00 - 18:00 น.):\n"
    msg += "━━━━━━━━━━━━━━━━━━\n"
    for f in mutual_free:
        dur_h = (f[1] - f[0]).total_seconds() / 3600
        msg += f"• 🕒 {f[0].strftime('%H:%M')} - {f[1].strftime('%H:%M')} น. (ว่างพร้อมกัน {dur_h:.1f} ชม.)\n"
    msg += "━━━━━━━━━━━━━━━━━━\n"
    msg += "💡 สามารถพิมพ์บอกพรี่โต เช่น 'นัดคุยกับน้องคอม พรุ่งนี้ 14:00' เพื่อสร้างนัดหมายร่วมกันได้เลยครับ!"
    return msg.strip()

def handle_command_status():
    """Return system connection and health status."""
    state = load_state()
    sys_st = state.get("system_status", {})
    last_sync = sys_st.get("last_sync", "Never")
    if "T" in last_sync:
        try:
            last_sync = datetime.datetime.fromisoformat(last_sync).strftime("%H:%M:%S")
        except Exception:
            pass

    trigger_active = (sys_st.get("event_trigger") == "active")
    trigger_text = "⚡ ACTIVE (Google Push Webhook)" if trigger_active else f"⏳ Polling ({POLLING_INTERVAL}s Heartbeat)"

    silence_active = state.get("emergency_silence", False)
    silence_text = "🚨 ENABLED (Muted All Pushes)" if silence_active else "Normal (Active)"

    msg = "🤖 สถานะระบบ Meeting Bot & Dashboard:\n"
    msg += "---------------------------------\n"
    msg += f"• Bot Engine: {sys_st.get('bot_status', 'Online').upper()}\n"
    msg += f"• Emergency Silence: {silence_text}\n"
    msg += f"• Real-time Trigger: {trigger_text}\n"
    msg += f"• Google Calendar: {sys_st.get('calendar_status', 'Connected')}\n"
    msg += f"• LINE Messaging: {sys_st.get('line_status', 'Ready')}\n"
    msg += f"• Last Sync: {last_sync}\n"
    msg += f"• Total Meetings Today: {sys_st.get('events_today_count', 0)}\n"
    msg += f"• Tracked Future Events: {len(state.get('events', {}))}\n"
    msg += f"• Pending Cancels: {len(state.get('pending_cancels', {}))}\n"
    port_str = os.getenv("PORT", os.getenv("DASHBOARD_PORT", "5000"))
    msg += f"• Dashboard Port: {port_str}\n"
    return msg.strip()

def handle_command_conflicts(service=None, calendar_id="primary", owner_name="น้องปอนด์"):
    """Check and return all conflicting/overlapping meetings in the next 30 days for specified calendar."""
    if service is None:
        service = get_service()
    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()
    start_dt = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_dt = start_dt + datetime.timedelta(days=DETECTION_WINDOW_DAYS)

    upcoming_events = get_events(service, start_dt, end_dt, calendar_id=calendar_id, owner_name=owner_name)
    conflicts = detect_conflicts(upcoming_events)

    if not conflicts:
        return f"🎉 ไม่พบการประชุมที่เวลาชนกันใน {DETECTION_WINDOW_DAYS} วันข้างหน้าของคุณ{owner_name}ครับ ตารางเวลาเรียบร้อยดี!"

    msg = f"⚠️ ตรวจพบการประชุมที่เวลาชนกันทั้งหมด {len(conflicts)} คู่ ({DETECTION_WINDOW_DAYS} วันข้างหน้าของคุณ{owner_name}):\n"
    msg += "---------------------------------\n"
    for idx, (c1, c2) in enumerate(conflicts, 1):
        d_str = e1["time"].strftime("%d/%m/%Y") if (e1 := c1) else ""
        t1 = f"{c1['time'].strftime('%H:%M')} - {c1['end'].strftime('%H:%M')}"
        t2 = f"{c2['time'].strftime('%H:%M')} - {c2['end'].strftime('%H:%M')}"
        msg += f"{idx}. วันที่ {d_str}\n"
        msg += f"   • {c1['title']} ({t1})\n"
        msg += f"   • {c2['title']} ({t2})\n"
    msg += "---------------------------------\n"
    msg += "💡 แนะนำให้เลื่อนหรือประสานงานปรับเวลาเพื่อไม่ให้กระทบการเข้าประชุมครับ"
    return msg.strip()

def _get_quick_calendar_summary(service=None, calendar_id="primary", owner_name="น้องปอนด์"):
    """Summarize today and tomorrow's calendar for AI conversational context."""
    try:
        if service is None:
            service = get_service()
        now = datetime.datetime.now(BANGKOK_TZ)
        today = now.date()
        start_today = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
        end_2d = start_today + datetime.timedelta(days=2)
        events = get_events(service, start_today, end_2d, calendar_id=calendar_id, owner_name=owner_name)

        today_events = [e for e in events if e["time"].date() == today]
        tom_events = [e for e in events if e["time"].date() == (today + datetime.timedelta(days=1))]

        lines = [f"วันที่ปัจจุบัน: {today.strftime('%d/%m/%Y')} (เจ้าของปฏิทิน: {owner_name})"]
        if today_events:
            lines.append(f"การประชุมวันนี้ ({len(today_events)} นัดหมาย):")
            for e in today_events:
                t = "ทั้งวัน" if e.get("is_all_day") else f"{e['time'].strftime('%H:%M')} - {e['end'].strftime('%H:%M')}"
                lines.append(f"  - {t}: {e['title']}")
        else:
            lines.append("วันนี้ไม่มีการประชุมที่กำหนดไว้")

        if tom_events:
            lines.append(f"การประชุมพรุ่งนี้ ({len(tom_events)} นัดหมาย):")
            for e in tom_events:
                t = "ทั้งวัน" if e.get("is_all_day") else f"{e['time'].strftime('%H:%M')} - {e['end'].strftime('%H:%M')}"
                lines.append(f"  - {t}: {e['title']}")
        else:
            lines.append("พรุ่งนี้ไม่มีการประชุมที่กำหนดไว้")

        return "\n".join(lines)
    except Exception as e:
        return f"ไม่สามารถดึงข้อมูลปฏิทินล่าสุดได้ ({e})"

def get_line_quota():
    """Fetch current month LINE Messaging API push quota and consumption."""
    if not LINE_TOKEN:
        return {"status": "error", "message": "LINE_CHANNEL_ACCESS_TOKEN not configured"}

    headers = {"Authorization": f"Bearer {LINE_TOKEN}"}

    try:
        # 1. Total quota
        r_quota = requests.get("https://api.line.me/v2/bot/message/quota", headers=headers, timeout=8)
        if r_quota.status_code != 200:
            return {"status": "error", "message": f"Quota API error [{r_quota.status_code}]: {r_quota.text}"}
        q_data = r_quota.json()
        quota_type = q_data.get("type", "none")
        quota_value = q_data.get("value", 0)

        # 2. Consumption
        r_cons = requests.get("https://api.line.me/v2/bot/message/quota/consumption", headers=headers, timeout=8)
        if r_cons.status_code != 200:
            return {"status": "error", "message": f"Consumption API error [{r_cons.status_code}]: {r_cons.text}"}
        c_data = r_cons.json()
        total_usage = c_data.get("totalUsage", 0)

        remaining = max(0, quota_value - total_usage) if quota_type == "limited" else "ไม่จำกัด"
        pct_used = (total_usage / quota_value * 100) if (quota_type == "limited" and quota_value > 0) else 0.0

        return {
            "status": "ok",
            "type": quota_type,
            "quota": quota_value,
            "total": quota_value,
            "used": total_usage,
            "remaining": remaining,
            "pct_used": round(pct_used, 1),
            "percent_used": round(pct_used, 1)
        }
    except Exception as e:
        return {"status": "error", "message": str(e), "total": 300, "quota": 300, "used": 0, "remaining": 300, "pct_used": 0.0, "percent_used": 0.0}

def handle_command_quota():
    """Return formatted summary of LINE push quota and monthly usage for both bots."""
    data = get_line_quota()
    w_data = get_watchdog_line_quota()

    quota_val = data.get("quota", 300)
    used_val = data.get("used", 0)
    rem_val = data.get("remaining", 300)
    pct = data.get("pct_used", 0.0)

    w_quota = w_data.get("quota", 300)
    w_used = w_data.get("used", 0)
    w_rem = w_data.get("remaining", 300)
    w_pct = w_data.get("pct_used", 0.0)

    bars_count = 10
    filled_pto = int(round((pct / 100.0) * bars_count)) if quota_val > 0 else 0
    bar_pto = "█" * filled_pto + "░" * (bars_count - filled_pto)

    filled_pm = int(round((w_pct / 100.0) * bars_count)) if w_quota > 0 else 0
    bar_pm = "█" * filled_pm + "░" * (bars_count - filled_pm)

    now = datetime.datetime.now(BANGKOK_TZ)
    month_names = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    m_str = f"{month_names[now.month - 1]} {now.year + 543}"

    msg = f"📊 ข้อมูลโควต้าข้อความ LINE (Push Limit) ประจำเดือน {m_str}\n"
    msg += "━━━━━━━━━━━━━━━━━━\n"
    msg += f"💬 บอทพรี่โต (Meeting Assistant):\n"
    msg += f"  • ใช้ไป: {used_val:,}/{quota_val:,} ข้อความ ({pct:.1f}%)\n"
    msg += f"  • คงเหลือ: {rem_val:,} ข้อความ | [{bar_pto}]\n\n"
    msg += f"🛡️ บอทพรี่เอ็ม (Watchdog Guard):\n"
    msg += f"  • ใช้ไป: {w_used:,}/{w_quota:,} ข้อความ ({w_pct:.1f}%)\n"
    msg += f"  • คงเหลือ: {w_rem:,} ข้อความ | [{bar_pm}]\n"
    msg += "━━━━━━━━━━━━━━━━━━\n"
    msg += "💡 การคิดโควต้า (แยกบอทละ 300 ข้อความ):\n"
    msg += "1. 📢 Push Message (แจ้งเตือนเตือนด่วน/ตรวจป้อม): หักจากโควต้า\n"
    msg += "2. 💬 Reply Message (ถาม-ตอบในแชท): ฟรี 100% ไม่ถูกหักโควต้า"

    return msg.strip()

def handle_command_contacts():
    """List loaded contact aliases from contacts.json."""
    contacts = ai_helper.load_contacts()
    if not contacts:
        return "📖 ขณะนี้ยังไม่มีรายชื่อคนสนิทหรือกลุ่มทีมใน contacts.json ครับ"

    msg = "📖 สมุดรายชื่อคนสนิท & ทีมงาน (Smart Contacts):\n"
    msg += "━━━━━━━━━━━━━━━━━━\n"
    for name, email_or_list in contacts.items():
        if isinstance(email_or_list, list):
            emails_str = ", ".join(email_or_list)
            msg += f"• 👥 {name}: {emails_str}\n"
        else:
            msg += f"• 👤 {name}: {email_or_list}\n"
    msg += "━━━━━━━━━━━━━━━━━━\n"
    msg += "💡 พิมพ์บอกพรี่โตได้เลย เช่น 'นัดคุยสเปก พรุ่งนี้ 14:00 ชวนพี่นัทด้วย' พรี่โตจะส่งการ์ดเชิญให้อัตโนมัติครับ!"
    return msg.strip()

def create_calendar_event(title, start_dt, end_dt, attendees=None, create_meet=True, service=None):
    """
    Create a new event in Google Calendar with optional attendees and Google Meet link.
    attendees: list of raw emails or aliases (resolved via ai_helper.resolve_attendees)
    """
    if service is None:
        try:
            service = get_service()
        except Exception as e:
            return f"❌ ไม่สามารถเชื่อมต่อ Google Calendar ได้: {e}"

    if isinstance(start_dt, str):
        start_dt = datetime.datetime.fromisoformat(start_dt)
    if isinstance(end_dt, str):
        end_dt = datetime.datetime.fromisoformat(end_dt)

    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=BANGKOK_TZ)
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=BANGKOK_TZ)

    resolved_emails = ai_helper.resolve_attendees(attendees or [])

    body = {
        "summary": title,
        "description": "นัดหมายสร้างโดย พรี่โต AI Assistant",
        "start": {
            "dateTime": start_dt.isoformat(),
            "timeZone": TIMEZONE_STR
        },
        "end": {
            "dateTime": end_dt.isoformat(),
            "timeZone": TIMEZONE_STR
        }
    }

    if resolved_emails:
        body["attendees"] = [{"email": email} for email in resolved_emails]

    if create_meet:
        import uuid
        body["conferenceData"] = {
            "createRequest": {
                "requestId": f"meet_{int(time.time())}_{uuid.uuid4().hex[:6]}",
                "conferenceSolutionKey": {"type": "hangoutsMeet"}
            }
        }

    try:
        req = service.events().insert(
            calendarId="primary",
            body=body,
            conferenceDataVersion=1 if create_meet else 0,
            sendUpdates="all" if resolved_emails else "none"
        )
        created = req.execute()
        invalidate_events_cache()

        start_fmt = start_dt.strftime("%d/%m/%Y เวลา %H:%M")
        end_fmt = end_dt.strftime("%H:%M")
        meet_link = created.get("hangoutLink") or ""
        html_link = created.get("htmlLink") or ""

        flex_card = build_meeting_created_flex(
            title=title,
            start_dt=start_dt,
            end_dt=end_dt,
            attendees=resolved_emails,
            meet_link=meet_link,
            html_link=html_link
        )

        # Notify attendees registered in DB via LINE immediately!
        if resolved_emails:
            notify_event_attendees(resolved_emails, [flex_card], exclude_line_user_ids=[USER_ID])

        return flex_card

    except Exception as e:
        err_str = str(e)
        log(f"Error creating calendar event: {err_str}", "error")
        if "insufficient" in err_str.lower() or "403" in err_str:
            return (
                "⚠️ น้องปอนด์ครับ พรี่โตยังไม่มีสิทธิ์สร้างนัดหมายลง Google Calendar "
                "เนื่องจาก Token ปัจจุบันได้รับอนุญาตแบบอ่านอย่างเดียว (calendar.readonly)\n\n"
                "💡 วิธีแก้: ให้ลบไฟล์ token.json แล้วรันระบบใหม่ 1 ครั้ง เพื่อกดยืนยันสิทธิ์ calendar.events บนเบราว์เซอร์ครับ"
            )
        return f"❌ เกิดข้อผิดพลาดในการสร้างนัดหมาย: {err_str}"

def check_freebusy_availability(targets, date_str=None, service=None):
    """
    Check free/busy availability of specified colleagues/emails using Google Calendar FreeBusy API.
    targets: list of strings (names, emails, aliases)
    date_str: 'YYYY-MM-DD'
    """
    if service is None:
        try:
            service = get_service()
        except Exception as e:
            return f"❌ ไม่สามารถเชื่อมต่อ Google Calendar ได้: {e}"

    if not date_str:
        date_str = datetime.datetime.now(BANGKOK_TZ).strftime("%Y-%m-%d")

    resolved_emails = ai_helper.resolve_attendees(targets)
    if not resolved_emails:
        raw_emails = [t for t in targets if "@" in t]
        if raw_emails:
            resolved_emails = raw_emails
        else:
            return (
                f"❓ พรี่โตไม่พบอีเมลของ '{', '.join(targets)}' ในระบบเลยครับน้องปอนด์\n"
                "ลองระบุเป็นอีเมลตรงๆ หรือพิมพ์ /contacts เพื่อดูรายชื่อที่บันทึกไว้ได้เลยครับ"
            )

    try:
        target_date = datetime.date.fromisoformat(date_str)
        time_min = datetime.datetime.combine(target_date, datetime.time(9, 0), tzinfo=BANGKOK_TZ)
        time_max = datetime.datetime.combine(target_date, datetime.time(18, 0), tzinfo=BANGKOK_TZ)

        query_body = {
            "timeMin": time_min.isoformat(),
            "timeMax": time_max.isoformat(),
            "timeZone": TIMEZONE_STR,
            "items": [{"id": email} for email in resolved_emails]
        }

        res = service.freebusy().query(body=query_body).execute()
        calendars = res.get("calendars", {})

        date_th = target_date.strftime("%d/%m/%Y")
        msg = f"🔍 ผลการเช็คคิวว่าง วันที่ {date_th} (ช่วง 09:00 - 18:00 น.):\n"
        msg += "━━━━━━━━━━━━━━━━━━\n"

        for email in resolved_emails:
            cal_info = calendars.get(email, {})
            errors = cal_info.get("errors", [])
            busy_slots = cal_info.get("busy", [])

            contacts = ai_helper.load_contacts()
            display_name = email
            for k, v in contacts.items():
                if (isinstance(v, str) and v.lower() == email.lower()) or (isinstance(v, list) and email.lower() in [x.lower() for x in v]):
                    display_name = f"{k} ({email})"
                    break

            msg += f"👤 {display_name}:\n"
            if errors:
                msg += "  ⚠️ ไม่สามารถดูข้อมูลได้ (อาจเป็นอีเมลนอกองค์กร หรือยังไม่ได้เปิดแชร์ปฏิทิน)\n"
            elif not busy_slots:
                msg += "  ✅ ว่างตลอดทั้งวัน (09:00 - 18:00 น.) พร้อมนัดหมายได้เลย!\n"
            else:
                msg += "  🔴 ติดนัดหมายช่วง:\n"
                for slot in busy_slots:
                    s_str = slot.get("start", "")
                    e_str = slot.get("end", "")
                    try:
                        s_dt = datetime.datetime.fromisoformat(s_str).astimezone(BANGKOK_TZ)
                        e_dt = datetime.datetime.fromisoformat(e_str).astimezone(BANGKOK_TZ)
                        msg += f"    • {s_dt.strftime('%H:%M')} - {e_dt.strftime('%H:%M')} น.\n"
                    except Exception:
                        msg += f"    • {s_str[11:16]} - {e_str[11:16]} น.\n"

        msg += "━━━━━━━━━━━━━━━━━━\n"
        msg += "💡 หากต้องการให้พรี่โตช่วยลงนัดช่วงไหน บอกเวลามาได้เลยครับน้องปอนด์!"
        return msg.strip()

    except Exception as e:
        log(f"Error checking freebusy: {e}", "error")
        return f"❌ เกิดข้อผิดพลาดในการตรวจสอบเวลาว่าง: {e}"

def cancel_calendar_event(query, date_str=None, service=None):
    """
    Cancel an existing meeting in Google Calendar.
    query: search term for event title or attendee
    date_str: optional date 'YYYY-MM-DD' (defaults to searching today to 14 days ahead)
    sendUpdates='all' sends automated cancellation emails to all invited attendees.
    """
    if service is None:
        try:
            service = get_service()
        except Exception as e:
            return f"❌ ไม่สามารถเชื่อมต่อ Google Calendar ได้: {e}"

    clean_query = query.strip().lower() if query else ""
    if not clean_query:
        return "❓ น้องปอนด์อยากให้พรี่โตช่วยยกเลิกการประชุมไหนครับ? ช่วยระบุชื่องาน หรือชื่อคน เช่น `/cancel นัดตรวจระบบ` ได้เลยครับ"

    try:
        if date_str:
            target_date = datetime.date.fromisoformat(date_str)
            time_min = datetime.datetime.combine(target_date, datetime.time(0, 0), tzinfo=BANGKOK_TZ)
            time_max = datetime.datetime.combine(target_date, datetime.time(23, 59, 59), tzinfo=BANGKOK_TZ)
        else:
            today = datetime.date.today()
            time_min = datetime.datetime.combine(today, datetime.time(0, 0), tzinfo=BANGKOK_TZ)
            time_max = datetime.datetime.combine(today + datetime.timedelta(days=14), datetime.time(23, 59, 59), tzinfo=BANGKOK_TZ)

        events_result = service.events().list(
            calendarId="primary",
            timeMin=time_min.isoformat(),
            timeMax=time_max.isoformat(),
            singleEvents=True,
            orderBy="startTime"
        ).execute()
        items = events_result.get("items", [])
    except Exception as e:
        log(f"Error listing events for cancellation: {e}", "error")
        return f"❌ ไม่สามารถค้นหาการประชุมได้: {e}"

    matched_events = []
    for ev in items:
        summary = ev.get("summary", "").strip()
        desc = ev.get("description", "").strip()
        attendees = [a.get("email", "").lower() for a in ev.get("attendees", [])]

        if (clean_query in summary.lower() or 
            clean_query in desc.lower() or 
            any(clean_query in att for att in attendees)):
            matched_events.append(ev)

    if not matched_events:
        search_range_text = f"วันที่ {date_str}" if date_str else "14 วันข้างหน้า"
        return f"🔍 พรี่โตไม่พบการประชุมที่ตรงกับ '{query}' ในช่วง {search_range_text} เลยครับน้องปอนด์ ลองตรวจดูชื่องานหรือพิมพ์ /today ดูก่อนได้นะ"

    if len(matched_events) > 1:
        msg = f"⚠️ พรี่โตพบการประชุมที่ตรงกับ '{query}' มากกว่า 1 รายการครับน้องปอนด์:\n"
        msg += "━━━━━━━━━━━━━━━━━━\n"
        for i, ev in enumerate(matched_events[:5], 1):
            s_str = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date")
            try:
                s_dt = datetime.datetime.fromisoformat(s_str).astimezone(BANGKOK_TZ)
                time_fmt = s_dt.strftime("%d/%m/%Y เวลา %H:%M น.")
            except Exception:
                time_fmt = s_str
            msg += f"{i}. 📌 {ev.get('summary', 'ไม่มีชื่อ')} ({time_fmt})\n"
        msg += "━━━━━━━━━━━━━━━━━━\n"
        msg += "💡 ช่วยระบุชื่อการประชุมให้ชัดเจนขึ้น หรือระบุวันที่ เช่น `/cancel [ชื่องานเต็ม] | วันที่` ได้เลยครับ"
        return msg

    target_event = matched_events[0]
    event_id = target_event["id"]
    event_title = target_event.get("summary", "การประชุม")
    attendee_count = len(target_event.get("attendees", []))

    try:
        service.events().delete(
            calendarId="primary",
            eventId=event_id,
            sendUpdates="all"
        ).execute()

        # Clean up local meeting state if present
        try:
            state = load_state()
            if "events" in state and event_id in state["events"]:
                del state["events"][event_id]
                save_state(state)
        except Exception:
            pass

        s_str = target_event.get("start", {}).get("dateTime") or target_event.get("start", {}).get("date")
        try:
            s_dt = datetime.datetime.fromisoformat(s_str).astimezone(BANGKOK_TZ)
            orig_fmt = s_dt.strftime('%d/%m/%Y เวลา %H:%M น.')
        except Exception:
            orig_fmt = s_str or "ไม่ระบุเวลา"

        flex_card = build_meeting_cancelled_flex(event_title, orig_fmt, att_count=attendee_count)

        # Notify attendees registered in DB via LINE
        target_attendees = target_event.get("attendees", [])
        if target_attendees:
            notify_event_attendees(target_attendees, [flex_card], exclude_line_user_ids=[USER_ID])

        return flex_card
    except Exception as e:
        log(f"Error deleting event {event_id}: {e}", "error")
        return f"❌ เกิดข้อผิดพลาดในการยกเลิกการประชุม: {e}"

def cancel_calendar_event_by_id(event_id, service=None):
    """
    Directly cancel / delete a calendar event by exact Google Event ID (Feature #3).
    Guarantees deterministic execution without search ambiguity.
    """
    if service is None:
        service = get_service()
    target_event = service.events().get(calendarId="primary", eventId=event_id).execute()
    event_title = target_event.get("summary", "การประชุม")
    service.events().delete(calendarId="primary", eventId=event_id, sendUpdates="all").execute()
    invalidate_events_cache()
    try:
        state = load_state()
        if "events" in state and event_id in state["events"]:
            del state["events"][event_id]
            save_state(state)
    except Exception:
        pass
    return event_title

def reschedule_calendar_event_by_id(event_id, delta_minutes=None, new_start_dt=None, new_end_dt=None, service=None):
    """
    Directly reschedule an event by exact Google Event ID (Feature #3 & #15).
    Can shift forward by delta_minutes, or assign explicit new_start_dt and new_end_dt.
    """
    if service is None:
        service = get_service()
    target_event = service.events().get(calendarId="primary", eventId=event_id).execute()
    
    if delta_minutes:
        s_str = target_event.get("start", {}).get("dateTime") or target_event.get("start", {}).get("date")
        e_str = target_event.get("end", {}).get("dateTime") or target_event.get("end", {}).get("date")
        s_dt = datetime.datetime.fromisoformat(s_str).astimezone(BANGKOK_TZ)
        e_dt = datetime.datetime.fromisoformat(e_str).astimezone(BANGKOK_TZ)
        new_start_dt = s_dt + datetime.timedelta(minutes=delta_minutes)
        new_end_dt = e_dt + datetime.timedelta(minutes=delta_minutes)

    patch_body = {
        "start": {
            "dateTime": new_start_dt.isoformat(),
            "timeZone": TIMEZONE_STR
        },
        "end": {
            "dateTime": new_end_dt.isoformat(),
            "timeZone": TIMEZONE_STR
        }
    }
    updated = service.events().patch(calendarId="primary", eventId=event_id, body=patch_body, sendUpdates="all").execute()
    invalidate_events_cache()
    return updated

def reschedule_calendar_event(query, new_start_str, new_end_str, new_date_str=None, service=None):
    """
    Reschedule / move an existing meeting to a new date/time in Google Calendar.
    query: search term for event
    new_start_str: 'HH:MM'
    new_end_str: 'HH:MM'
    new_date_str: optional 'YYYY-MM-DD' (defaults to original event date or today)
    sendUpdates='all' sends automated rescheduling update emails to attendees.
    """
    if service is None:
        try:
            service = get_service()
        except Exception as e:
            return f"❌ ไม่สามารถเชื่อมต่อ Google Calendar ได้: {e}"

    clean_query = query.strip().lower() if query else ""
    if not clean_query:
        return "❓ น้องปอนด์ต้องการเลื่อนการประชุมไหนครับ? ตัวอย่าง: `/reschedule นัดตรวจระบบ | 15:00-16:00`"

    today = datetime.date.today()
    time_min = datetime.datetime.combine(today, datetime.time(0, 0), tzinfo=BANGKOK_TZ)
    time_max = datetime.datetime.combine(today + datetime.timedelta(days=14), datetime.time(23, 59, 59), tzinfo=BANGKOK_TZ)

    try:
        events_result = service.events().list(
            calendarId="primary",
            timeMin=time_min.isoformat(),
            timeMax=time_max.isoformat(),
            singleEvents=True,
            orderBy="startTime"
        ).execute()
        items = events_result.get("items", [])
    except Exception as e:
        log(f"Error listing events for reschedule: {e}", "error")
        return f"❌ ไม่สามารถค้นหาการประชุมได้: {e}"

    matched_events = [ev for ev in items if clean_query in ev.get("summary", "").lower() or clean_query in ev.get("description", "").lower()]

    if not matched_events:
        return f"🔍 พรี่โตไม่พบการประชุมที่ตรงกับ '{query}' ในรอบ 14 วันเลยครับน้องปอนด์ ลองตรวจดูชื่องานอีกทีนะ"

    if len(matched_events) > 1:
        msg = f"⚠️ พรี่โตพบการประชุมที่ตรงกับ '{query}' มากกว่า 1 รายการครับ:\n"
        for i, ev in enumerate(matched_events[:5], 1):
            s_str = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date")
            try:
                s_dt = datetime.datetime.fromisoformat(s_str).astimezone(BANGKOK_TZ)
                time_fmt = s_dt.strftime("%d/%m/%Y %H:%M")
            except Exception:
                time_fmt = s_str
            msg += f"{i}. 📌 {ev.get('summary', 'ไม่มีชื่อ')} ({time_fmt})\n"
        msg += "💡 ช่วยระบุชื่อให้ชัดเจนขึ้นอีกนิดนะครับ"
        return msg

    target_event = matched_events[0]
    event_id = target_event["id"]
    event_title = target_event.get("summary", "การประชุม")

    orig_start_str = target_event.get("start", {}).get("dateTime") or target_event.get("start", {}).get("date")
    try:
        orig_dt = datetime.datetime.fromisoformat(orig_start_str).astimezone(BANGKOK_TZ)
    except Exception:
        orig_dt = datetime.datetime.now(BANGKOK_TZ)

    if new_date_str:
        try:
            target_date = datetime.date.fromisoformat(new_date_str)
        except Exception:
            target_date = orig_dt.date()
    else:
        target_date = orig_dt.date()

    try:
        sh, sm = [int(x) for x in new_start_str.replace(".", ":").split(":")[:2]]
        eh, em = [int(x) for x in new_end_str.replace(".", ":").split(":")[:2]]
        new_start_dt = datetime.datetime.combine(target_date, datetime.time(sh, sm), tzinfo=BANGKOK_TZ)
        new_end_dt = datetime.datetime.combine(target_date, datetime.time(eh, em), tzinfo=BANGKOK_TZ)
    except Exception:
        return f"⚠️ รูปแบบเวลาไม่ถูกต้องครับ ({new_start_str}-{new_end_str}) กรุณาระบุ เช่น '14:00' ถึง '15:00'"

    patch_body = {
        "start": {
            "dateTime": new_start_dt.isoformat(),
            "timeZone": TIMEZONE_STR
        },
        "end": {
            "dateTime": new_end_dt.isoformat(),
            "timeZone": TIMEZONE_STR
        }
    }

    try:
        updated = service.events().patch(
            calendarId="primary",
            eventId=event_id,
            body=patch_body,
            sendUpdates="all"
        ).execute()

        old_fmt = orig_dt.strftime("%d/%m/%Y เวลา %H:%M น.")
        att_count = len(updated.get("attendees", []))

        flex_card = build_meeting_rescheduled_flex(
            title=event_title,
            old_fmt=old_fmt,
            new_start_dt=new_start_dt,
            new_end_dt=new_end_dt,
            att_count=att_count,
            meet_link=updated.get("hangoutLink") or "",
            html_link=updated.get("htmlLink") or ""
        )

        # Notify attendees registered in DB via LINE
        up_attendees = updated.get("attendees", [])
        if up_attendees:
            notify_event_attendees(up_attendees, [flex_card], exclude_line_user_ids=[USER_ID])

        return flex_card
    except Exception as e:
        log(f"Error rescheduling event {event_id}: {e}", "error")
        return f"❌ เกิดข้อผิดพลาดในการเลื่อนนัดหมาย: {e}"

def book_focus_time(duration_hours=1, preferred_time=None, service=None):
    """
    Book a '🎯 Focus Time (งดนัดประชุม - พรี่โตจองให้)' slot on primary Google Calendar.
    Finds a suitable free gap during business hours (09:00 - 18:00) today.
    """
    if service is None:
        try:
            service = get_service()
        except Exception as e:
            return f"❌ ไม่สามารถเชื่อมต่อ Google Calendar ได้: {e}"

    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()

    # Find candidate start time
    if preferred_time == "afternoon" or now.hour >= 12:
        start_hour = max(now.hour + 1 if now.minute > 30 else now.hour, 13)
        if start_hour > 16:
            start_hour = 14
    elif preferred_time == "morning":
        start_hour = max(now.hour + 1 if now.minute > 30 else now.hour, 9)
        if start_hour > 11:
            start_hour = 10
    else:
        start_hour = now.hour + 1 if now.minute > 15 else now.hour
        if start_hour < 9:
            start_hour = 9
        elif start_hour > 16:
            start_hour = 14

    end_hour = min(start_hour + duration_hours, 18)
    if end_hour - start_hour < duration_hours:
        start_hour = max(9, 18 - duration_hours)
        end_hour = 18

    s_dt = datetime.datetime.combine(today, datetime.time(start_hour, 0), tzinfo=BANGKOK_TZ)
    e_dt = datetime.datetime.combine(today, datetime.time(end_hour, 0), tzinfo=BANGKOK_TZ)

    title = f"🎯 Focus Time ({duration_hours} ชม. - พรี่โตจองให้ งดนัดประชุม)"
    return create_calendar_event(title, s_dt, e_dt, attendees=[], create_meet=False, service=service)

def append_calendar_event_note(query, note_text, service=None):
    """
    Search matching calendar event on today's/upcoming calendar and append note to description.
    """
    if service is None:
        try:
            service = get_service()
        except Exception as e:
            return f"❌ ไม่สามารถเชื่อมต่อ Google Calendar ได้: {e}"

    clean_query = query.strip().lower() if query else ""
    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()
    time_min = datetime.datetime.combine(today, datetime.time(0, 0), tzinfo=BANGKOK_TZ)
    time_max = datetime.datetime.combine(today + datetime.timedelta(days=7), datetime.time(23, 59, 59), tzinfo=BANGKOK_TZ)

    try:
        events_result = service.events().list(
            calendarId="primary",
            timeMin=time_min.isoformat(),
            timeMax=time_max.isoformat(),
            singleEvents=True,
            orderBy="startTime"
        ).execute()
        items = events_result.get("items", [])
    except Exception as e:
        log(f"Error listing events for note: {e}", "error")
        return f"❌ ไม่สามารถค้นหาการประชุมได้: {e}"

    matched_events = []
    if clean_query:
        matched_events = [ev for ev in items if clean_query in ev.get("summary", "").lower() or clean_query in ev.get("description", "").lower()]
    else:
        matched_events = items[:1]

    if not matched_events:
        return f"🔍 พรี่โตไม่พบการประชุมที่ตรงกับ '{query}' ในช่วงนี้เลยครับน้องปอนด์ ลองระบุชื่อนัดหมายให้ชัดเจนขึ้นนะ"

    target_event = matched_events[0]
    event_id = target_event["id"]
    event_title = target_event.get("summary", "การประชุม")
    curr_desc = target_event.get("description", "") or ""

    time_now_str = now.strftime("%d/%m %H:%M")
    note_block = f"\n\n📝 Action Items / บันทึกการประชุม (โดยพรี่โต - {time_now_str}):\n• {note_text.strip()}"
    new_desc = curr_desc + note_block

    try:
        service.events().patch(
            calendarId="primary",
            eventId=event_id,
            body={"description": new_desc}
        ).execute()

        msg = f"📝 บันทึกโน้ตลงในการประชุมเรียบร้อยแล้วครับน้องปอนด์!\n"
        msg += f"━━━━━━━━━━━━━━━━━━\n"
        msg += f"📌 หัวข้อ: {event_title}\n"
        msg += f"📋 รายละเอียดที่บันทึก:\n• {note_text.strip()}\n"
        msg += f"━━━━━━━━━━━━━━━━━━\n"
        msg += "บันทึกลง Google Calendar ให้เรียบร้อย ไม่ตกหล่นแน่นอนครับ! 🚀"
        return msg
    except Exception as e:
        log(f"Error appending note to event {event_id}: {e}", "error")
        return f"❌ ไม่สามารถบันทึกโน้ตได้: {e}"

def handle_command_help():
    """Return list of available user commands in P'To's voice."""
    return (
        "🕶️ รายการคำสั่งและวิธีคุยกับ 'พรี่โต' (P'To Assistant):\n"
        "---------------------------------\n"
        "• /today หรือ 'วันนี้' : ดูตารางประชุมวันนี้\n"
        "• /tomorrow หรือ 'พรุ่งนี้' : ดูตารางประชุมพรุ่งนี้\n"
        "• /next หรือ 'ต่อไป' : ดูประชุมถัดไปพร้อมลิงก์เข้า\n"
        "• /free หรือ 'เวลาว่าง' : ดูช่วงเวลาว่างวันนี้ (09:00-18:00)\n"
        "• /conflicts หรือ 'ประชุมชน' : ตรวจสอบว่ามีนัดหมายที่เวลาชนกันหรือไม่ (30 วัน)\n"
        "• /quota หรือ 'โควต้า' : ตรวจสอบยอดส่งข้อความ Push Limit ของ LINE ประจำเดือน\n"
        "• /contacts หรือ 'รายชื่อ' : ดูสมุดรายชื่อคนสนิทและกลุ่มทีม\n"
        "• /cancel [ชื่องาน] : ยกเลิกการประชุม (แจ้งอีเมลทุกคนอัตโนมัติ)\n"
        "• /reschedule [ชื่องาน] | [เวลาใหม่] : เลื่อนเวลาการประชุม\n"
        "• /focus [ชม.] : จองเวลาโฟกัส (Focus Time) บล็อกปฏิทินกันคนแทรกนัด\n"
        "• /testcase [ฟังก์ชัน] : ช่วยออกแบบ QA Test Scenarios Checklist\n"
        "• /bug [ข้อความบั๊ก] : จัดฟอร์แมต Bug Report มาตรฐานพร้อมก๊อปปี้ไป Jira\n"
        "• /note [ชื่องาน] | [ข้อความ] : บันทึก Action Items ลง Google Calendar\n"
        "• /health หรือ 'สุขภาพ AI' : เช็คสุขภาพ, Latency, และโควต้า AI วันนี้\n"
        "• /reset_ai หรือ 'รีเซ็ต AI' : รีเซ็ตสมอง AI และเคลียร์ Quota cooldown\n"
        "• /status หรือ 'สถานะ' : ตรวจสอบสถานะของบอท\n"
        "• /silence หรือ /resume : สวิตช์ฉุกเฉินระงับ/เปิดรับการแจ้งเตือน Push (Killswitch)\n"
        "• /card หรือ 'การ์ดตาราง' : สร้างรูปภาพการ์ดตารางงานประจำวัน (Visual Infographic Card)\n"
        "• /image [คำอธิบายภาพ] : สร้างรูปภาพ AI ด้วย FLUX.1 Engine (ฟรี 100% ไม่เสียโควต้า Push)\n"
        "• /help หรือ 'คำสั่ง' : แสดงคำแนะนำการใช้งานนี้\n"
        "---------------------------------\n"
        "✨ สั่งงานด้วยภาษาพูดธรรมชาติกับพรี่โตได้เลย:\n"
        "📅 นัดหมาย: 'พรี่โต นัดประชุม Test Plan พรุ่งนี้ 14:00 - 15:00 ชวนพี่นัทด้วย'\n"
        "🎨 วาดรูป: '/image แมวน้อยใส่ชุดนักบินอวกาศ' หรือ '/draw sunset cyberpunk room'\n"
        "🎯 โฟกัส: 'จองเวลาโฟกัส 2 ชั่วโมงช่วงบ่ายนี้' หรือ '/focus 2'\n"
        "🧪 เทสเคส: '/testcase ระบบ Login ด้วย OTP' หรือ 'ช่วยคิด test case อัปโหลดไฟล์'\n"
        "🐛 รายงานบั๊ก: '/bug กดปุ่มชำระเงินแล้วจอดำบน iOS' หรือ 'ฟอร์แมตบั๊ก...'\n"
        "📝 จดโน้ต: 'จดโน้ตประชุมกับคอม: แก้ API วันพุธ' หรือ '/note นัดตรวจระบบ | ผ่านแล้ว'\n"
        "❌ ขอยกเลิก: 'ขอยกเลิกประชุม Test Plan พรุ่งนี้หน่อยครับ'\n"
        "🕒 ขอเลื่อนเวลา: 'เลื่อนประชุมกับพี่นัทเป็น 15:00 - 16:00'\n"
        "🔍 เช็คคิว: 'พรุ่งนี้พี่นัทว่างไหม' หรือ 'เช็คคิวว่างทีม QA วันศุกร์นี้'\n"
        "🏥 สุขภาพ AI: 'เช็คสุขภาพ AI หน่อย' หรือ 'สถานะ AI เป็นไงบ้าง'\n"
        "🤖 แชทคุยกับพรี่โต: ปรึกษางาน Software Testing, QA Automation, หรือคุยเล่นได้ตลอดเวลาครับ (ฟรี ไม่เสีย Push Quota)"
    )

def dispatch_command(cmd_text, service=None, sender_id=None):
    """
    Route text message to the appropriate command handler or P'To AI.
    Differentiates Admin (น้องปอนด์), Linked Team Members (e.g. น้องคอม), and Guests.
    """
    import db
    text = cmd_text.strip().lower()

    # 0.1 Image generation commands: /image <prompt> or /draw <prompt> (FLUX.1 Engine)
    if text.startswith("/image ") or text.startswith("/draw ") or text.startswith("/gen "):
        prompt = cmd_text.split(" ", 1)[1].strip()
        if not prompt:
            return "🎨 กรุณาระบุคำอธิบายภาพที่ต้องการ เช่น:\n• /image หมาเฟรนช์บูลด็อกนั่งเขียนโค้ด QA อยู่หน้าคอม\n• /draw sunset neon glassmorphism office"
        img_url, enhanced = ai_helper.generate_ai_image_url(prompt)
        caption = (
            f"🎨 พรี่โตเนรมิตภาพให้ตามสั่งแล้วครับไอ้น้อง!\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📌 คำขอ: {prompt}\n"
            f"✨ AI Prompt: {enhanced}\n"
            f"⚡ Engine: FLUX.1 (Free, 0 Push Quota)"
        )
        return [
            {
                "type": "image",
                "originalContentUrl": img_url,
                "previewImageUrl": img_url
            },
            {
                "type": "text",
                "text": caption
            }
        ]

    # 0.2 Visual Infographic Agenda Card: /card
    if text in ("/card", "card", "/agenda_card", "การ์ดตาราง", "การ์ดตารางงาน"):
        try:
            import card_generator
            now = datetime.datetime.now(BANGKOK_TZ)
            today = now.date()
            start_today = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
            end_today = start_today + datetime.timedelta(days=1)
            target_cal = "primary"
            target_name = "น้องปอนด์"
            linked_user_pre = db.get_user_by_line_id(sender_id) if sender_id else None
            if linked_user_pre:
                user_settings = db.get_user_settings(linked_user_pre["id"])
                target_cal = user_settings.get("calendar_id") or linked_user_pre["email"]
                target_name = linked_user_pre.get("nickname") or linked_user_pre.get("full_name")

            today_events = get_events(service, start_today, end_today, calendar_id=target_cal, owner_name=target_name)
            ctx = ai_helper.get_day_context(now)
            date_str = f"{ctx['weekday_th']}ที่ {now.strftime('%d/%m/%Y')}"

            card_events = [
                {
                    "start": e["time"].strftime("%H:%M") if not e.get("is_all_day") else "All Day",
                    "end": e["end"].strftime("%H:%M") if not e.get("is_all_day") else "",
                    "summary": e["title"],
                    "meet_link": e.get("meet", "")
                }
                for e in today_events
            ]
            card_generator.generate_agenda_card(card_events, date_str=date_str, user_name=target_name)
            base_url = os.environ.get("PUBLIC_BASE_URL") or "https://meeting-bot-production-8774.up.railway.app"
            card_url = f"{base_url.rstrip('/')}/static/cards/agenda_today.png?v={now.strftime('%Y%m%d%H%M%S')}"
            return [
                {
                    "type": "image",
                    "originalContentUrl": card_url,
                    "previewImageUrl": card_url
                },
                {
                    "type": "text",
                    "text": f"🌅 พรี่โตจัดส่งการ์ดตารางงานวันนี้ให้แล้วครับคุณ{target_name}!\nเบิ้มๆ คมกริบ เซฟเก็บไว้ดูได้เลยครับ 🔥"
                }
            ]
        except Exception as ex:
            log(f"Error generating agenda card: {ex}", "warning")
            return f"❌ ขออภัยครับคุณ{target_name} เกิดข้อผิดพลาดในการสร้างการ์ด: {ex}"

    # 0. Check account linking command: /link email@merudy.com
    if text.startswith("/link"):
        parts = cmd_text.split()
        if len(parts) < 2:
            return (
                "📌 วิธีการผูกบัญชี LINE กับระบบ:\n"
                "กรุณาพิมพ์: /link <อีเมลองค์กรของคุณ>\n"
                "เช่น: /link kom@merudy.com\n\n"
                "💡 หากยังไม่มีบัญชี สามารถสมัครได้ที่เว็บ Dashboard ของทีมได้เลยครับ!"
            )
        target_email = parts[1].strip().lower()
        matched_user = db.get_user_by_email(target_email)
        if not matched_user:
            return f"❌ ไม่พบบัญชีอีเมล '{target_email}' ในระบบ กรุณาลงทะเบียนที่หน้าเว็บ Dashboard ก่อนครับ"
        if matched_user["status"] != "active":
            return f"⏳ บัญชี '{target_email}' อยู่ระหว่างรอคุณปอนด์ (Admin) อนุมัติสิทธิ์ครับ เมื่อได้รับการอนุมัติแล้วจะสามารถผูกบัญชีได้ทันที"

        if sender_id:
            db.link_user_line_id(matched_user["id"], sender_id)
        nickname = matched_user.get("nickname") or matched_user.get("full_name")
        return (
            f"🎉 ผูกบัญชี LINE สำเร็จเรียบร้อยครับคุณ{nickname}!\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"👤 บัญชี: {matched_user['full_name']} ({nickname})\n"
            f"📧 อีเมล: {matched_user['email']}\n"
            f"💼 แผนก: {matched_user.get('department') or '-'}\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"ตอนนี้คุณ{nickname}สามารถพิมพ์คำสั่ง /today, /next, /free เพื่อดูตารางงานของตนเอง หรือพูดคุยกับพรี่โตได้เลยครับ! 🚀"
        )

    # Cross-team availability check: /findfree or 'เวลาว่างตรงกัน'
    if text.startswith("/findfree") or text.startswith("/crosscheck") or any(k in text for k in ["เวลาว่างตรงกัน", "คิวว่างตรงกัน", "เวลาว่างร่วม"]):
        return handle_command_cross_free(cmd_text, service)

    # Determine user identity
    linked_user = db.get_user_by_line_id(sender_id) if sender_id else None
    is_owner = (sender_id == USER_ID) or (sender_id is None) or (linked_user and linked_user.get("role") == "admin")
    is_team_member = bool(linked_user and linked_user.get("status") == "active")

    # Universal Dashboard Link Inquirer (Admin, Team Member, Guest)
    DASHBOARD_TRIGGERS = (
        "/dashboard", "/web", "/link_web", "/portal", "/app",
        "dashboard", "แดชบอร์ด", "ขอลิงก์", "ขอลิ้งก์", "ขอเว็บ", "ทางเข้าเว็บ",
        "ทางเข้าแดชบอร์ด", "เข้าเว็บยังไง", "เข้า dashboard ยังไง", "เปิดเว็บ", "ดูเว็บ",
        "ลิงก์เว็บ", "ลิ้งก์เว็บ", "เว็บแดชบอร์ด"
    )
    if text in DASHBOARD_TRIGGERS or text in ("เว็บ", "web", "ลิงก์", "ลิ้งก์") or any(k in text for k in ["ขอลิงก์", "ขอลิ้งก์", "ขอเว็บ", "ทางเข้าเว็บ", "ทางเข้าแดชบอร์ด", "เข้าเว็บยังไง", "เข้า dashboard ยังไง"]):
        user_name = None
        magic_token = None
        if is_owner:
            admin_user = db.get_user_by_email("pond@merudy.com") or linked_user
            admin_id = admin_user["id"] if admin_user else 1
            magic_token = generate_magic_token(admin_id)
            user_name = "น้องปอนด์"
        elif is_team_member and linked_user:
            magic_token = generate_magic_token(linked_user["id"])
            user_name = linked_user.get("nickname") or linked_user.get("full_name")
        return build_dashboard_link_flex(user_name=user_name, is_admin=is_owner, magic_token=magic_token)

    # Guard admin-only emergency silence command from unauthorized users
    if text in ("/silence", "/mute", "/killswitch", "/resume", "/unsilence", "/unmute", "silence", "resume", "ปิดเสียง", "เปิดเสียง") and not is_owner:
        return "⛔ ขออภัยครับ คำสั่ง Emergency Silence สงวนสิทธิ์เฉพาะผู้ดูแลระบบ (Admin) เท่านั้นครับ"

    # 1. LINKED TEAM MEMBER ACCESS (e.g. น้องคอม)
    if is_team_member and not is_owner:
        user_settings = db.get_user_settings(linked_user["id"])
        user_cal_id = user_settings.get("calendar_id") or linked_user["email"]
        user_name = linked_user.get("nickname") or linked_user.get("full_name")

        HEALTH_TRIGGERS = (
            "/health", "/ai_health", "/health_ai", "health",
            "ตรวจสุขภาพ ai", "เช็คสุขภาพ ai", "สุขภาพ ai", "สถานะ ai",
            "เช็คสถานะ ai", "สถานะเป็นไง", "สุขภาพเป็นไง", "ai เป็นไง", "สมอง ai",
            "สถานะบอท", "สุขภาพบอท"
        )
        if any(k in text for k in HEALTH_TRIGGERS):
            return ai_helper.format_ai_health_line()

        if text in ("/today", "today", "วันนี้", "ประชุมวันนี้", "ตารางวันนี้"):
            return handle_command_today(service, calendar_id=user_cal_id, owner_name=user_name)
        elif text in ("/tomorrow", "tomorrow", "พรุ่งนี้", "ประชุมพรุ่งนี้", "ตารางพรุ่งนี้"):
            return handle_command_tomorrow(service, calendar_id=user_cal_id, owner_name=user_name)
        elif text in ("/next", "next", "ต่อไป", "ประชุมต่อไป", "ประชุมถัดไป"):
            return handle_command_next(service, calendar_id=user_cal_id, owner_name=user_name)
        elif text in ("/free", "free", "ว่าง", "เวลาว่าง", "ช่องว่าง"):
            return handle_command_free(service, calendar_id=user_cal_id, owner_name=user_name)
        elif text in ("/conflict", "/conflicts", "conflict", "conflicts", "ชน", "ประชุมชน", "ประชุมชนกัน", "มีประชุมชนไหม", "ชนกัน"):
            return handle_command_conflicts(service, calendar_id=user_cal_id, owner_name=user_name)
        elif text in ("/contacts", "contacts", "รายชื่อ", "สมุดรายชื่อ"):
            return handle_command_contacts()
        elif text in ("/help", "help", "คำสั่ง", "วิธีใช้", "เมนู", "?"):
            return (
                f"🤖 พรี่โต ยินดีรับใช้ครับคุณ{user_name}!\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"📅 คำสั่งปฏิทินส่วนตัวของคุณ{user_name}:\n"
                f"• /today หรือ 'วันนี้' : ตารางงานวันนี้ของคุณ\n"
                f"• /tomorrow หรือ 'พรุ่งนี้' : ตารางงานพรุ่งนี้ของคุณ\n"
                f"• /next หรือ 'ต่อไป' : การประชุมถัดไปที่กำลังจะมาถึง\n"
                f"• /free หรือ 'เวลาว่าง' : เช็คช่วงเวลาว่างวันนี้ของคุณ\n"
                f"• /findfree : ค้นหาช่วงเวลาว่างที่ตรงกันทุกคนในทีม\n"
                f"• /conflict : ตรวจสอบการประชุมที่เวลาชนกัน\n\n"
                f"🧪 ผู้ช่วย QA & แลกเปลี่ยนงาน:\n"
                f"• /testcase [ฟีเจอร์] : ให้ออกแบบ Test Scenarios\n"
                f"• /bug [ข้อความบั๊ก] : แปลงข้อความบั๊กเป็น Template Jira\n"
                f"• พิมพ์คุยทั่วไป : ปรึกษางาน เทคนิค หรือทักทายได้เลยครับ!"
            )
        elif text.startswith("/testcase ") or text.startswith("/qa "):
            feat = cmd_text.split(" ", 1)[1].strip()
            return ai_helper.generate_qa_testcases(feat)
        elif text.startswith("/bug "):
            raw_b = cmd_text.split(" ", 1)[1].strip()
            return ai_helper.format_bug_report(raw_b)

        # Team member conversational AI
        cal_summary = _get_quick_calendar_summary(service, calendar_id=user_cal_id, owner_name=user_name)
        return ai_helper.answer_user_chat(cmd_text, calendar_context_summary=cal_summary, is_owner=True, user_name=user_name)

    # 2. GUEST ACCESS RESTRICTIONS (Unlinked or Pending users)
    if not is_owner and not is_team_member:
        calendar_keywords = (
            "/today", "today", "วันนี้", "ประชุมวันนี้", "ตารางวันนี้",
            "/tomorrow", "tomorrow", "พรุ่งนี้", "ประชุมพรุ่งนี้", "ตารางพรุ่งนี้",
            "/next", "next", "ต่อไป", "ประชุมต่อไป", "ประชุมถัดไป",
            "/free", "free", "ว่าง", "เวลาว่าง", "ช่องว่าง",
            "/conflict", "/conflicts", "conflict", "conflicts", "ชน", "ประชุมชน", "ประชุมชนกัน", "มีประชุมชนไหม", "ชนกัน",
            "/quota", "/quotas", "quota", "quotas", "/limit", "limit", "โควต้า",
            "/contacts", "contacts", "รายชื่อ",
            "/create", "/add", "/check",
            "/cancel", "/reschedule", "/reset_ai", "/focus", "/note"
        )
        if (any(text.startswith(c) for c in ["/today", "/tomorrow", "/next", "/free", "/conflict", "/quota", "/contacts", "/create", "/check", "/cancel", "/reschedule", "/reset_ai", "/focus", "/note"])
            or text in calendar_keywords
            or any(k in text for k in ["ยกเลิกประชุม", "ยกเลิกนัด", "เลื่อนประชุม", "เลื่อนนัด", "รีเซ็ต ai", "จองเวลาโฟกัส", "จดโน้ต", "โฟกัสไทม์"])):
            return (
                "ฮั่นแน่! ตารางงานและการนัดหมายนี้เป็นพื้นที่ส่วนตัวของน้องปอนด์เค้านะครับ พรี่โตเปิดเผยหรือจัดการให้ไม่ได้จริง ๆ จรรยาบรรณมันค้ำคอ 555\n\n"
                "💡 หากคุณเป็นสมาชิกทีม Merudy สามารถพิมพ์: /link อีเมลของคุณ (เช่น /link kom@merudy.com) เพื่อผูกบัญชีและดูตารางงานของตนเองได้เลยครับ!"
            )

        # Allow health check for guests
        HEALTH_TRIGGERS = (
            "/health", "/ai_health", "/health_ai", "health",
            "ตรวจสุขภาพ ai", "เช็คสุขภาพ ai", "สุขภาพ ai", "สถานะ ai",
            "เช็คสถานะ ai", "สถานะเป็นไง", "สุขภาพเป็นไง", "ai เป็นไง", "สมอง ai",
            "สถานะบอท", "สุขภาพบอท"
        )
        if any(k in text for k in HEALTH_TRIGGERS):
            return ai_helper.format_ai_health_line()

        # Allow QA tools for guests
        if text.startswith("/testcase ") or text.startswith("/qa "):
            feat = cmd_text.split(" ", 1)[1].strip()
            return ai_helper.generate_qa_testcases(feat)
        elif text.startswith("/bug "):
            raw_b = cmd_text.split(" ", 1)[1].strip()
            return ai_helper.format_bug_report(raw_b)

        # General conversation with Guest Persona
        return ai_helper.answer_user_chat(cmd_text, calendar_context_summary="", is_owner=False)

    # 2. OWNER ACCESS (คุณปอนด์)
    # Check explicit contacts command
    if text in ("/contacts", "contacts", "รายชื่อ", "สมุดรายชื่อ"):
        return handle_command_contacts()

    # Check explicit health & reset commands
    HEALTH_TRIGGERS = (
        "/health", "/ai_health", "/health_ai", "health",
        "ตรวจสุขภาพ ai", "เช็คสุขภาพ ai", "สุขภาพ ai", "สถานะ ai",
        "เช็คสถานะ ai", "สถานะเป็นไง", "สุขภาพเป็นไง", "ai เป็นไง", "สมอง ai",
        "สถานะบอท", "สุขภาพบอท"
    )
    RESET_TRIGGERS = (
        "/reset_ai", "/resetai", "/reset", "reset_ai", "รีเซ็ต ai", "แก้ ai ค้าง",
        "restart ai", "reset ai", "รีเซ็ตai"
    )
    if any(k in text for k in HEALTH_TRIGGERS):
        return ai_helper.format_ai_health_line()
    elif any(k in text for k in RESET_TRIGGERS):
        return ai_helper.reset_ai_engine()["message"]

    # Standard fast command matching (0ms latency, saves AI quota)
    if text in ("/today", "today", "วันนี้", "ประชุมวันนี้", "ตารางวันนี้"):
        return handle_command_today(service)
    elif text in ("/tomorrow", "tomorrow", "พรุ่งนี้", "ประชุมพรุ่งนี้", "ตารางพรุ่งนี้"):
        return handle_command_tomorrow(service)
    elif text in ("/next", "next", "ต่อไป", "ประชุมต่อไป", "ประชุมถัดไป"):
        return handle_command_next(service)
    elif text in ("/free", "free", "ว่าง", "เวลาว่าง", "ช่องว่าง"):
        return handle_command_free(service)
    elif text in ("/conflict", "/conflicts", "conflict", "conflicts", "ชน", "ประชุมชน", "ประชุมชนกัน", "มีประชุมชนไหม", "ชนกัน"):
        return handle_command_conflicts(service)
    elif text in ("/quota", "/quotas", "quota", "quotas", "/limit", "limit", "โควต้า", "เช็คโควต้า", "push limit", "push quota", "เช็ค push limit", "ยอดข้อความ", "ข้อความเหลือเท่าไหร่", "เหลือข้อความเท่าไหร่"):
        return handle_command_quota()
    elif text in ("/status", "status", "สถานะ", "บอท"):
        return handle_command_status()
    elif text in ("/silence", "/mute", "/killswitch", "silence", "ปิดเสียง", "หยุดเตือน", "ระงับการแจ้งเตือน"):
        set_emergency_silence(True)
        return (
            "🚨 เปิดโหมด Emergency Silence (ระงับการแจ้งเตือนอัตโนมัติทั้งหมด) เรียบร้อยแล้วครับ!\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "• บอทระงับการยิง Push ข้อความแจ้งเตือนอัตโนมัติทุกชนิดทันที (Zero Outbound Pushes)\n"
            "• ป้องกันปัญหากรณีเกิด Incident หรือ Alert Loop 100%\n"
            "• สามารถแชทคุยและสั่งงานบอทได้ตามปกติ (Reply API ไม่ถูกระงับ)\n"
            "• ปลดล็อคได้ทุกเมื่อโดยพิมพ์: /resume หรือ /unsilence หรือปลดล็อคผ่าน Dashboard"
        )
    elif text in ("/resume", "/unsilence", "/unmute", "resume", "unsilence", "เปิดเสียง", "ยกเลิกหยุดเตือน"):
        set_emergency_silence(False)
        return (
            "✅ ปิดโหมด Emergency Silence เรียบร้อยแล้วครับ!\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "• ระบบ Meeting Bot กลับมาทำการตรวจสอบและแจ้งเตือนตามปกติ\n"
            "• ระบบ Two-Pass Verification และ Blast Radius Limiter ยังคงปกป้องระบบอยู่ตลอดเวลาครับ 🔥"
        )
    elif text in ("/help", "help", "คำสั่ง", "วิธีใช้", "เมนู", "?"):
        return handle_command_help()

    # Explicit /ai prefix
    if text.startswith("/ai ") or text.startswith("ai "):
        prompt = cmd_text.split(" ", 1)[1].strip()
        cal_summary = _get_quick_calendar_summary(service)
        return ai_helper.answer_user_chat(prompt, cal_summary, is_owner=True)

    # Unknown slash command
    if text.startswith("/") and not (
        text.startswith("/create") or text.startswith("/add") or text.startswith("/cancel") or text.startswith("/ยกเลิก") or
        text.startswith("/reschedule") or text.startswith("/เลื่อน") or text.startswith("/check") or
        text.startswith("/focus") or text.startswith("/testcase") or text.startswith("/qa") or text.startswith("/test") or
        text.startswith("/bug") or text.startswith("/note")
    ):
        return f"❓ ไม่พบคำสั่ง '{cmd_text}'\n\n" + handle_command_help()

    # Natural Language Intent Parsing via Gemini NLP
    parsed = ai_helper.parse_user_intent(cmd_text)
    intent = parsed.get("intent", "chat")

    if intent == "dashboard_link":
        user_name = None
        magic_token = None
        if is_owner:
            admin_user = db.get_user_by_email("pond@merudy.com") or linked_user
            admin_id = admin_user["id"] if admin_user else 1
            magic_token = generate_magic_token(admin_id)
            user_name = "น้องปอนด์"
        elif is_team_member and linked_user:
            magic_token = generate_magic_token(linked_user["id"])
            user_name = linked_user.get("nickname") or linked_user.get("full_name")
        return build_dashboard_link_flex(user_name=user_name, is_admin=is_owner, magic_token=magic_token)

    if intent == "create_meeting":
        title = parsed.get("title") or "การประชุม"
        d_str = parsed.get("date")
        s_time = parsed.get("start_time") or "10:00"
        e_time = parsed.get("end_time") or "11:00"
        attendees = parsed.get("attendees") or []
        with_meet = parsed.get("with_meet", True)

        try:
            target_date = datetime.date.fromisoformat(d_str) if d_str else datetime.date.today()
            sh, sm = [int(x) for x in s_time.split(":")]
            eh, em = [int(x) for x in e_time.split(":")]
            s_dt = datetime.datetime.combine(target_date, datetime.time(sh, sm), tzinfo=BANGKOK_TZ)
            e_dt = datetime.datetime.combine(target_date, datetime.time(eh, em), tzinfo=BANGKOK_TZ)

            return create_calendar_event(title, s_dt, e_dt, attendees=attendees, create_meet=with_meet, service=service)
        except Exception as e:
            log(f"Error parsing date/time for meeting creation: {e}", "warning")

    elif intent == "focus_time":
        hours = parsed.get("duration_hours", 1)
        pref = parsed.get("preferred")
        return book_focus_time(duration_hours=hours, preferred_time=pref, service=service)

    elif intent == "qa_testcase":
        feat = parsed.get("feature", cmd_text)
        return ai_helper.generate_qa_testcases(feat)

    elif intent == "qa_bug":
        raw_bug = parsed.get("raw_bug", cmd_text)
        return ai_helper.format_bug_report(raw_bug)

    elif intent == "meeting_note":
        q = parsed.get("query", "")
        n = parsed.get("note", "")
        return append_calendar_event_note(q, n, service=service)

    elif intent == "check_freebusy":
        targets = parsed.get("targets") or []
        d_str = parsed.get("date")
        if targets:
            return check_freebusy_availability(targets, date_str=d_str, service=service)

    elif intent == "cancel_meeting":
        query = parsed.get("query") or ""
        d_str = parsed.get("date")
        return cancel_calendar_event(query, date_str=d_str, service=service)

    elif intent == "reschedule_meeting":
        query = parsed.get("query") or ""
        s_time = parsed.get("new_start") or "14:00"
        e_time = parsed.get("new_end") or "15:00"
        d_str = parsed.get("new_date")
        return reschedule_calendar_event(query, s_time, e_time, new_date_str=d_str, service=service)

    elif intent == "ai_health":
        return ai_helper.format_ai_health_line()

    elif intent == "reset_ai":
        return ai_helper.reset_ai_engine()["message"]

    # Natural conversational AI message via LINE chat
    cal_summary = _get_quick_calendar_summary(service)
    return ai_helper.answer_user_chat(cmd_text, cal_summary, is_owner=True)

# ================= MONITOR ENGINE & REAL-TIME WEBHOOK =================

_sync_lock = threading.Lock()

def setup_google_watch(public_url, service=None):
    """
    Register a push notification watch channel with Google Calendar API.
    Google will push a POST request to {public_url}/google/webhook whenever
    any calendar event is created, modified, moved, or deleted.
    """
    if not public_url:
        return False

    if service is None:
        try:
            service = get_service()
        except Exception as e:
            log(f"Cannot setup Google watch (auth failed): {e}", "error")
            return False

    state = load_state()
    # If a channel is already registered, stop it first to avoid duplicate webhooks
    old_channel = state.get("watch_channel")
    if old_channel and old_channel.get("id") and old_channel.get("resourceId"):
        try:
            service.channels().stop(body={
                "id": old_channel["id"],
                "resourceId": old_channel["resourceId"]
            }).execute()
            log(f"Previous Google watch channel stopped: {old_channel['id']}")
        except Exception:
            pass

    channel_id = f"mb-{uuid.uuid4().hex[:12]}"
    webhook_url = f"{public_url.rstrip('/')}/google/webhook"
    body = {
        "id": channel_id,
        "type": "web_hook",
        "address": webhook_url
    }

    try:
        res = service.events().watch(calendarId="primary", body=body).execute()
        watch_info = {
            "id": res.get("id", channel_id),
            "resourceId": res.get("resourceId"),
            "expiration": res.get("expiration"),
            "address": webhook_url,
            "created_at": datetime.datetime.now(BANGKOK_TZ).isoformat()
        }
        state["watch_channel"] = watch_info
        sys_st = state.setdefault("system_status", {})
        sys_st["event_trigger"] = "active"
        sys_st["watch_url"] = webhook_url
        save_state(state)
        log(f"⚡ Real-time Google Calendar Event Trigger activated! [Channel: {channel_id}]")
        log(f"   Webhook URL: {webhook_url}")
        return True
    except Exception as e:
        log(f"Failed to register Google watch channel: {e}", "error")
        return False

def stop_google_watch(service=None):
    """Stop active Google watch channel cleanly on application shutdown."""
    state = load_state()
    channel = state.get("watch_channel")
    if not channel or not channel.get("id") or not channel.get("resourceId"):
        return False

    if service is None:
        try:
            service = get_service()
        except Exception:
            return False

    try:
        service.channels().stop(body={
            "id": channel["id"],
            "resourceId": channel["resourceId"]
        }).execute()
        log(f"Google watch channel stopped successfully: {channel['id']}")
        state["watch_channel"] = None
        if "system_status" in state:
            state["system_status"]["event_trigger"] = "inactive"
        save_state(state)
        return True
    except Exception as e:
        log(f"Error stopping Google watch channel: {e}", "warning")
        return False

def sync_and_notify_once(service=None):
    """
    Perform a single complete calendar synchronization cycle.
    - Fetches Google Calendar events for the 30-day window.
    - Compares against local meeting_state.json.
    - Sends notifications for newly created, moved/rescheduled, cancelled events, and timely reminders.
    - Updates system_status in meeting_state.json.
    Thread-safe via _sync_lock.
    """
    with _sync_lock:
        try:
            now = datetime.datetime.now(BANGKOK_TZ)
            today = now.date()
            tomorrow = today + datetime.timedelta(days=1)

            start_today = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
            end_today = start_today + datetime.timedelta(days=1)

            if service is None:
                service = get_service()

            state = load_state()

            # 1. Fetch upcoming events for next 30 days to detect all new/future meetings
            start_upcoming = start_today
            end_upcoming = start_today + datetime.timedelta(days=DETECTION_WINDOW_DAYS)
            try:
                upcoming_events = get_events(service, start_upcoming, end_upcoming, raise_on_error=True, bypass_cache=True)
            except Exception as fe:
                log(f"⚠️ Calendar sync aborted: Failed to fetch upcoming events from primary calendar ({fe}). Preserving state to prevent false cancellations.", "warning")
                return False

            # Filter today's events for reminders and free slots
            events = [e for e in upcoming_events if e["time"].date() == today]
            free = find_free_slots(events, today)
            conflicts = detect_conflicts(events)

            new_events = {}
            changed = False

            # 2. Process all upcoming events across the 30-day window
            for e in upcoming_events:
                event_id = e["id"]
                new_events[event_id] = {
                    "title": e["title"],
                    "time": e["time"].isoformat(),
                    "end": e["end"].isoformat() if e.get("end") else "",
                    "meet": e["meet"],
                    "location": e["location"],
                    "is_recurring": e.get("is_recurring", False),
                    "recurring_id": e.get("recurring_id", ""),
                    "attendees": e.get("attendees", [])
                }

                # Check New Meeting (within 30 days)
                if event_id not in state["events"]:
                    if state.get("is_first_run", False):
                        log(f"Initial event mapped: {e['title']}")
                    else:
                        new_key = f"new_{event_id}"
                        if new_key not in state["alerts"]:
                            # RECURRING RULE: If it's a recurring meeting, do NOT spam 'New Meeting' alert!
                            # Recurring meetings are only notified when updated (rescheduled) or cancelled.
                            if not e.get("is_recurring", False):
                                ev_date = e["time"].date()
                                s_str = "All Day" if e.get("is_all_day") else e["time"].strftime("%H:%M")
                                e_str = e["end"].strftime("%H:%M") if (e.get("end") and not e.get("is_all_day")) else ""
                                time_range_str = f"{s_str} - {e_str}" if e_str else s_str
                                if ev_date == today:
                                    date_str = f"วันนี้ {time_range_str}"
                                elif ev_date == tomorrow:
                                    date_str = f"พรุ่งนี้ {time_range_str}"
                                else:
                                    date_str = f"{ev_date.strftime('%d/%m/%Y')} {time_range_str}"

                                log(f"🆕 New one-off meeting detected: '{e['title']}' ({date_str})")
                                push_meeting_notification(
                                    e,
                                    "new",
                                    f"นัดหมาย: {date_str}",
                                    fallback_text=f"🆕 มีการนัดหมายใหม่!\n{e['title']}\nกำหนดการ: {date_str}"
                                )
                            else:
                                log(f"🔁 Recurring meeting mapped silently: '{e['title']}'")
                            state["alerts"].append(new_key)
                    changed = True

                # Check Meeting Updates (Time, End Time, Title, Meet Link, Location)
                elif event_id in state["events"]:
                    old_ev = state["events"][event_id]
                    old_time = old_ev.get("time")
                    old_end = old_ev.get("end")
                    new_time = e["time"].isoformat()
                    new_end = e["end"].isoformat() if e.get("end") else ""

                    time_changed = (old_time != new_time)
                    # Detect end time change (backward compatible if old_end wasn't tracked)
                    end_changed = bool(old_end and old_end != new_end)

                    old_title = old_ev.get("title", "")
                    new_title = e.get("title", "")
                    title_changed = bool(old_title and new_title and old_title != new_title)

                    old_meet = old_ev.get("meet", "")
                    new_meet = e.get("meet", "")
                    meet_changed = bool((not old_meet and new_meet) or (old_meet and new_meet and old_meet != new_meet))

                    old_loc = old_ev.get("location", "")
                    new_loc = e.get("location", "")
                    loc_changed = bool(old_loc != new_loc and (old_loc or new_loc))

                    rec_tag = " [นัดประจำ]" if e.get("is_recurring") else ""

                    if time_changed or end_changed:
                        ev_date = e["time"].date()
                        s_str = "All Day" if e.get("is_all_day") else e["time"].strftime("%H:%M")
                        e_str = e["end"].strftime("%H:%M") if (e.get("end") and not e.get("is_all_day")) else ""
                        time_range_str = f"{s_str} - {e_str}" if e_str else s_str

                        if ev_date == today:
                            date_display = f"วันนี้ {time_range_str}"
                        elif ev_date == tomorrow:
                            date_display = f"พรุ่งนี้ {time_range_str}"
                        else:
                            date_display = f"{ev_date.strftime('%d/%m/%Y')} {time_range_str}"

                        if not time_changed and end_changed:
                            reason_text = f"ปรับเวลาสิ้นสุดเป็น {e_str} น."
                            log_msg = f"🔄 Meeting end time changed for '{e['title']}'{rec_tag}: from {old_end} to {new_end}"
                        else:
                            reason_text = f"เปลี่ยนเวลาใหม่เป็น {date_display}"
                            log_msg = f"🔄 Meeting time changed for '{e['title']}'{rec_tag}: from {old_time} to {date_display}"

                        log(log_msg)

                        # Reset reminders for this event so it will alert at its new time
                        state["alerts"] = [
                            k for k in state["alerts"]
                            if not (k.endswith(f"_{event_id}") and k.split("_")[0] in ("10", "20", "5", "0"))
                        ]
                        # Clear old conflict alerts for this event so conflict engine re-evaluates
                        state["alerts"] = [
                            k for k in state["alerts"]
                            if not (k.startswith("conflict_") and event_id in k)
                        ]

                        push_meeting_notification(
                            e,
                            "changed",
                            reason_text,
                            fallback_text=f"🔄 มีการปรับเปลี่ยนเวลาประชุม{rec_tag}!\n{e['title']}\nเวลาใหม่: {date_display}"
                        )
                        changed = True

                    elif title_changed:
                        import difflib
                        ratio = difflib.SequenceMatcher(None, old_title.strip(), new_title.strip()).ratio()
                        if ratio >= 0.85 and not (time_changed or end_changed or meet_changed or loc_changed):
                            log(f"📝 Minor title typo/edit detected (similarity {ratio:.2f}): '{old_title}' -> '{new_title}'. State updated silently without LINE push.")
                            changed = True
                        else:
                            log(f"📝 Meeting title changed: '{old_title}' -> '{new_title}'")
                            push_meeting_notification(
                                e,
                                "changed",
                                "เปลี่ยนชื่อการประชุม",
                                fallback_text=f"📝 มีการเปลี่ยนชื่อการประชุม{rec_tag}!\nเดิม: {old_title}\nใหม่: {new_title}"
                            )
                            changed = True

                    elif meet_changed:
                        log(f"🎥 Meeting link updated for '{e['title']}': {new_meet}")
                        push_meeting_notification(
                            e,
                            "changed",
                            "เพิ่ม/อัปเดตลิงก์ห้องประชุมแล้ว",
                            fallback_text=f"🎥 มีการเพิ่ม/อัปเดตลิงก์ Google Meet{rec_tag}!\n{e['title']}\nลิงก์: {new_meet}"
                        )
                        changed = True

                    elif loc_changed:
                        log(f"📍 Location changed for '{e['title']}': {new_loc}")
                        push_meeting_notification(
                            e,
                            "changed",
                            f"เปลี่ยนสถานที่: {new_loc}",
                            fallback_text=f"📍 มีการเปลี่ยนสถานที่ประชุม{rec_tag}!\n{e['title']}\nสถานที่ใหม่: {new_loc}"
                        )
                        changed = True

            # 3. Reminders for TODAY's meetings (T-10m and T-0m Join Meeting reminder)
            # Sort today's events chronologically
            events.sort(key=lambda x: x["time"])

            # Detect back-to-back meetings (starts within 2 mins of previous meeting ending)
            for idx, e in enumerate(events):
                if idx > 0:
                    prev_e = events[idx - 1]
                    if prev_e.get("end") and e.get("time"):
                        gap_sec = (e["time"] - prev_e["end"]).total_seconds()
                        if 0 <= gap_sec <= 120:
                            e["is_back_to_back"] = True
                            e["prev_meeting"] = prev_e

            for e in events:
                if not e.get("is_all_day"):
                    event_id = e["id"]

                    # RSVP "Declined" Suppression: Skip reminders if user has declined
                    if is_event_declined_by_user(e):
                        k10 = f"10_{event_id}"
                        k0 = f"0_{event_id}"
                        if k10 not in state["alerts"]:
                            state["alerts"].append(k10)
                        if k0 not in state["alerts"]:
                            state["alerts"].append(k0)
                        continue

                    diff = (e["time"] - now).total_seconds() / 60
                    key10 = f"10_{event_id}"
                    key0 = f"0_{event_id}"

                    # Stale Reminder Auto-Flush: Mark meetings in the past as already alerted
                    if diff < -2.0:
                        if key10 not in state["alerts"]:
                            state["alerts"].append(key10)
                        if key0 not in state["alerts"]:
                            state["alerts"].append(key0)
                        continue

                    is_b2b = e.get("is_back_to_back", False)
                    prev_m = e.get("prev_meeting")

                    # T-10 min reminder (between 8.5 and 11.5 mins)
                    if 8.5 <= diff <= 11.5 and key10 not in state["alerts"]:
                        countdown_txt = "เริ่มในอีก 10 นาที (นัดถัดไปต่อเนื่อง)" if is_b2b else "เริ่มในอีก 10 นาที (เตรียมตัวเข้าห้องประชุม)"
                        push_meeting_notification(
                            e,
                            "10m",
                            countdown_txt,
                            fallback_text=f"⏰ แจ้งเตือนประชุมในอีก 10 นาที!\n{e['title']}\nเริ่มเวลา: {e['time'].strftime('%H:%M')}\nลิงก์: {e.get('meet', '')}"
                        )
                        state["alerts"].append(key10)
                        changed = True

                    # T-0 min reminder: When meeting starts now (-1.0 to 1.5 mins)
                    if -1.0 <= diff <= 1.5 and key0 not in state["alerts"]:
                        if is_b2b and prev_m:
                            countdown_txt = f"สลับห้อง: จบ '{prev_m['title'][:20]}' ➡️ เริ่ม '{e['title'][:20]}'"
                            log(f"🔄 Back-to-back transition reminder triggered: '{prev_m['title']}' -> '{e['title']}'")
                        else:
                            countdown_txt = "เริ่มแล้วตอนนี้ (กดเข้าห้องประชุมได้ทันที)"
                        push_meeting_notification(
                            e,
                            "0m",
                            countdown_txt,
                            fallback_text=f"▶️ เริ่มประชุมแล้วตอนนี้!\n{e['title']}\nเข้าห้องประชุม: {e.get('meet', '')}"
                        )
                        state["alerts"].append(key0)
                        changed = True

            # 4. Check Cancelled Meetings (Two-Pass Verification)
            # Pass 1: When an event disappears from calendar, mark it in state["pending_cancels"]
            #         and retain in new_events so it can be re-checked in the next cycle.
            # Pass 2: If the event is still missing in consecutive cycle, confirm cancellation,
            #         alert attendees (subject to Circuit Breaker & Rate Limiter), and remove from tracked events.
            # Reappeared: If an event in pending_cancels reappears in calendar, clear it silently.
            state.setdefault("pending_cancels", {})

            # 4.1 Check for reappeared events (transient glitch resolved)
            for p_id in list(state["pending_cancels"].keys()):
                if p_id in new_events:
                    p_title = state["pending_cancels"][p_id].get("title", p_id)
                    log(f"🔄 Two-Pass Check: Event '{p_title}' ({p_id}) reappeared in calendar! Pending cancellation resolved.")
                    del state["pending_cancels"][p_id]
                    changed = True

            # 4.2 Prune expired pending_cancels older than today
            for p_id, p_ev in list(state["pending_cancels"].items()):
                try:
                    p_dt = datetime.datetime.fromisoformat(p_ev.get("time", ""))
                    if p_dt < start_today:
                        del state["pending_cancels"][p_id]
                        changed = True
                except Exception:
                    pass

            cancelled_to_alert = []
            for old_id, old_ev in list(state.get("events", {}).items()):
                try:
                    old_dt = datetime.datetime.fromisoformat(old_ev.get("time", ""))
                    if old_dt >= start_today and old_dt <= end_upcoming and old_id not in new_events:
                        cancel_key = f"cancel_{old_id}"
                        if cancel_key not in state["alerts"]:
                            if old_id not in state["pending_cancels"]:
                                # PASS 1: First time missing. Mark pending and retain in new_events to re-verify in cycle 2.
                                log(f"⏳ Two-Pass Check (Pass 1): Event '{old_ev.get('title')}' missing from calendar. Queued for confirmation in next cycle.")
                                state["pending_cancels"][old_id] = old_ev
                                new_events[old_id] = old_ev  # Retain in new_events so it remains tracked for pass 2
                                changed = True
                            else:
                                # PASS 2: Still missing in consecutive cycle! Cancellation is confirmed.
                                date_display = old_dt.strftime('%d/%m/%Y %H:%M')
                                rec_tag = " [นัดประจำ]" if old_ev.get("is_recurring") else ""
                                log(f"❌ Cancelled meeting confirmed (Pass 2): '{old_ev['title']}'{rec_tag} ({date_display})")
                                old_attendees = old_ev.get("attendees", [])
                                cancelled_to_alert.append({
                                    "id": old_id,
                                    "title": f"{old_ev['title']}{rec_tag}",
                                    "time": old_dt,
                                    "end": old_dt,
                                    "meet": "",
                                    "time_str": date_display,
                                    "attendees": old_attendees,
                                    "cancel_key": cancel_key
                                })
                                state["pending_cancels"].pop(old_id, None)
                                # Note: Do NOT add to new_events so it is successfully removed from state["events"]
                                changed = True
                except Exception as ex:
                    log(f"Error checking cancellation for event {old_id}: {ex}", "warning")

            MAX_CANCEL_ANOMALY_THRESHOLD = 5
            if len(cancelled_to_alert) > MAX_CANCEL_ANOMALY_THRESHOLD:
                log(f"🚨 ANOMALY CIRCUIT BREAKER: {len(cancelled_to_alert)} meetings detected as cancelled in a single cycle! Suppressing attendee notifications to prevent false alarm spam.", "warning")
                batch_card = build_batch_cancelled_flex(cancelled_to_alert)
                push([batch_card])
                for item in cancelled_to_alert:
                    state["alerts"].append(item["cancel_key"])
                changed = True
            elif len(cancelled_to_alert) > 1:
                batch_card = build_batch_cancelled_flex(cancelled_to_alert)
                push([batch_card])
                for item in cancelled_to_alert:
                    state["alerts"].append(item["cancel_key"])
                # Deduplicate attendees across all cancelled meetings to send batch card AT MOST ONCE per attendee
                all_cancelled_attendees = []
                for item in cancelled_to_alert:
                    all_cancelled_attendees.extend(item.get("attendees", []))
                notify_event_attendees(all_cancelled_attendees, [batch_card], exclude_line_user_ids=[USER_ID])
                changed = True
                try:
                    import telegram_bot
                    if telegram_bot.is_telegram_enabled():
                        items_str = "\n".join([f"• {x['title']} ({x['time_str']})" for x in cancelled_to_alert[:8]])
                        tg_cancel_msg = f"❌ <b>การประชุมถูกยกเลิก ({len(cancelled_to_alert)} รายการ):</b>\n{items_str}"
                        telegram_bot.send_telegram_message(tg_cancel_msg, parse_mode="HTML")
                except Exception:
                    pass
            elif len(cancelled_to_alert) == 1:
                item = cancelled_to_alert[0]
                push_meeting_notification(
                    {"title": item["title"], "time": item["time"], "end": item["end"], "meet": "", "attendees": item["attendees"]},
                    "cancelled",
                    f"ยกเลิกแล้ว ({item['time_str']})",
                    fallback_text=f"❌ การประชุมถูกยกเลิก\n{item['title']} ({item['time_str']})"
                )
                state["alerts"].append(item["cancel_key"])
                changed = True

            # 5. Check Conflicts across the entire 30-day window!
            upcoming_conflicts = detect_conflicts(upcoming_events)
            for c in upcoming_conflicts:
                e1, e2 = c
                conflict_key = f"conflict_{e1['id']}_{e2['id']}_{e1['time'].strftime('%Y%m%d%H%M')}_{e2['time'].strftime('%H%M')}"
                if conflict_key not in state["alerts"]:
                    date_str = e1["time"].strftime("%d/%m/%Y")
                    t1_str = f"{e1['time'].strftime('%H:%M')} - {e1['end'].strftime('%H:%M')}"
                    t2_str = f"{e2['time'].strftime('%H:%M')} - {e2['end'].strftime('%H:%M')}"
                    log(f"⚠️ Conflict detected: '{e1['title']}' ({t1_str}) vs '{e2['title']}' ({t2_str}) on {date_str}")
                    conflict_flex = build_meeting_conflict_flex(e1, e2, date_str)
                    push([conflict_flex])
                    # Also notify attendees of both meetings
                    all_c_attendees = list(e1.get("attendees", [])) + list(e2.get("attendees", []))
                    notify_event_attendees(all_c_attendees, [conflict_flex], exclude_line_user_ids=[USER_ID])
                    try:
                        import telegram_bot
                        if telegram_bot.is_telegram_enabled():
                            tg_conflict_text = (
                                f"⚠️ <b>ตรวจพบเวลาประชุมชนกัน! ({date_str})</b>\n\n"
                                f"1️⃣ <b>{e1['title']}</b>: {t1_str} น.\n"
                                f"2️⃣ <b>{e2['title']}</b>: {t2_str} น.\n\n"
                                f"💡 <i>คำแนะนำ: กรุณาเข้าไปที่แดชบอร์ดเพื่อกดเลื่อนเวลา หรือพิมพ์ /conflicts</i>"
                            )
                            telegram_bot.send_telegram_message(tg_conflict_text, parse_mode="HTML")
                    except Exception:
                        pass
                    state["alerts"].append(conflict_key)
                    changed = True

            ctx = ai_helper.get_day_context(now)

            # 6. Scheduled Daily Notifications (Optimized quota schedule)
            # Morning briefing at 08:00 (Includes Sunday Recharge, Monday Ignite, or Holiday Greetings)
            if now.hour == 8 and state.get("agenda_today") != str(today):
                push_daily_briefing_now(service, skip_if_empty=True)
                state["agenda_today"] = str(today)
                changed = True

            # Find next upcoming meeting for state / dashboard
            next_m = None
            for e in events:
                if e["time"] > now:
                    next_m = {
                        "id": e["id"],
                        "title": e["title"],
                        "time": e["time"].strftime("%H:%M"),
                        "end": e["end"].strftime("%H:%M"),
                        "meet": e["meet"],
                        "location": e["location"]
                    }
                    break

            # Update system status for Dashboard integration
            state["events"] = new_events
            state["is_first_run"] = False
            prev_status = state.get("system_status", {})
            state["system_status"] = {
                "bot_status": "online",
                "calendar_status": "connected",
                "line_status": "ready",
                "event_trigger": prev_status.get("event_trigger", "inactive"),
                "watch_url": prev_status.get("watch_url", ""),
                "last_sync": now.isoformat(),
                "events_today_count": len(events),
                "upcoming_30d_count": len(upcoming_events),
                "next_meeting": next_m,
                "free_slots_count": len(free),
                "conflicts_count": len(upcoming_conflicts),
                "errors_count": prev_status.get("errors_count", 0),
                "last_error": None
            }

            save_state(state)
            return True

        except Exception as e:
            log(f"Sync error: {e}", "error")
            try:
                err_state = load_state()
                sys_st = err_state.setdefault("system_status", {})
                sys_st["bot_status"] = "error"
                sys_st["last_error"] = str(e)
                sys_st["errors_count"] = sys_st.get("errors_count", 0) + 1
                save_state(err_state)
            except Exception:
                pass
            return False

_last_watchdog_check_time = 0
_web_server_fail_count = 0
_db_fail_count = 0

def check_system_watchdog(port=None):
    """
    Continuous proactive surveillance by Watchdog Bot (P'M):
    0. Morning Guard Report (08:00 AM Daily Shift Briefing)
    1. Line Push Quota (80%, 90%, 100%)
    2. Gemini AI Health (cooldown, 429 errors, daily 80% quota, recovery)
    3. Dashboard Web Server Health (probes localhost health endpoint, alerts after 2 failures, alerts recovery)
    4. Google Calendar Watch Expiry (auto-renews 7-day watch if < 24h remaining)
    5. Database Health Probe (Supabase PostgreSQL ping, alerts after 2 failures, alerts recovery)
    6. Google OAuth Token Freshness Inspector
    """
    global _last_watchdog_check_time, _web_server_fail_count, _db_fail_count

    now = time.time()
    # Check every 60 seconds
    if now - _last_watchdog_check_time < 60:
        return

    _last_watchdog_check_time = now
    now_dt = datetime.datetime.now(BANGKOK_TZ)
    date_str = now_dt.strftime("%Y-%m-%d")
    hour_str = now_dt.strftime("%Y-%m-%d_%H")
    now_ts_str = now_dt.strftime("%d/%m/%Y %H:%M:%S")

    state = load_state()
    alerts = state.setdefault("watchdog_alerts", {})

    # ================= 0. MORNING GUARD REPORT (08:00 AM) =================
    if now_dt.hour == 8 and not alerts.get(f"guard_morning_{date_str}"):
        try:
            quota = get_line_quota()
            ai_st = ai_helper.get_ai_health_status()
            today_events = [ev for ev in state.get("events", {}).values() if ev.get("time", "").startswith(date_str)]
            card = build_watchdog_flex_card(
                title="🌅 รายงานเวรเช้า 08:00 น. จาก รปภ. พรี่เอ็ม",
                speech=(
                    f"ว.1 เรียก ว.2! อรุณสวัสดิ์ครับหัวหน้า! พรี่เอ็มเดินตรวจความเรียบร้อยรอบป้อมช่วงเช้าแล้ว "
                    f"ระบบพร้อมทำงาน 100%, ปฏิทินเชื่อมต่อแน่นหนา, AI พรี่โตตื่นเต็มตา วันนี้มีภารกิจประชุม {len(today_events)} นัด "
                    "ผมสแตนด์บายเฝ้าป้อมให้ตลอดวัน มีอะไรผิดปกติวิทยุเรียกได้ทันทีครับ!"
                ),
                details={
                    "🛡️ สถานะป้อมยาม": "พร้อมปฏิบัติหน้าที่ 24 ชม.",
                    "📅 นัดหมายวันนี้": f"{len(today_events)} การประชุม",
                    "📦 โควต้า LINE": f"{quota.get('used', 0)} / {quota.get('total', 300)} ข้อความ (เหลือ {quota.get('remaining', 0)})",
                    "🤖 สถานะ AI": f"{ai_st.get('status', 'healthy').upper()} ({ai_st.get('active_model')})",
                    "⏱️ เวลาส่งเวร": now_ts_str
                },
                level="info"
            )
            if send_watchdog_flex(card):
                alerts[f"guard_morning_{date_str}"] = True
        except Exception as _me:
            log(f"Watchdog morning report error: {_me}", "warning")

    # ================= 1. LINE PUSH QUOTA CHECK =================
    try:
        quota = get_line_quota()
        pct = quota.get("percent_used", 0.0)
        used = quota.get("used", 0)
        total = quota.get("total", 300)
        remaining = quota.get("remaining", 0)

        if total > 0:
            if pct >= 100 and not alerts.get(f"quota_100_{date_str}"):
                speech = (
                    f"ว.1 เรียก ว.2 ด่วนที่สุด! โควต้าข้อความ LINE พรี่โตแห้งสนิท 100% แล้วครับหัวหน้า! "
                    f"({used}/{total} ข้อความ) ตอนนี้พรี่โตส่งแจ้งเตือน push ไม่ได้แล้ว "
                    "ต้องรอขึ้นเดือนใหม่ หรือรอให้คนทักเข้ามาก่อนถึงตอบกลับได้ พรี่เอ็มมารายงานฉุกเฉินให้แล้วครับ!"
                )
                card = build_watchdog_flex_card(
                    title="🛑 โควต้า LINE พรี่โต แห้งสนิท 100% แล้ว!",
                    speech=speech,
                    details={
                        "💬 ใช้ไป": f"{used} / {total} ข้อความ (100%)",
                        "📦 คงเหลือ": "0 ข้อความ (Push ถูกบล็อก)",
                        "🔄 รอบรีเซ็ต": "วันแรกของเดือนหน้า",
                        "⏱️ เวลาตรวจ": now_ts_str
                    },
                    level="danger"
                )
                if send_watchdog_flex(card):
                    alerts[f"quota_100_{date_str}"] = True

            elif pct >= 90 and not alerts.get(f"quota_90_{date_str}"):
                speech = (
                    f"หัวหน้าครับ! วิ่งมาเคาะห้องแจ้งเลย โควต้า LINE พรี่โตวิ่งแตะ {pct}% แล้ว ({used}/{total})! "
                    f"เหลืออีกแค่ {remaining} ข้อความจะหมดเกลี้ยงป้อมแล้ว เพลาๆ ข้อความหน่อยครับหัวหน้า!"
                )
                card = build_watchdog_flex_card(
                    title="🚨 โควต้า LINE พรี่โต วิ่งแตะ 90% แล้ว!",
                    speech=speech,
                    details={
                        "💬 ใช้ไป": f"{used} / {total} ข้อความ ({pct}%)",
                        "📦 คงเหลือ": f"{remaining} ข้อความ",
                        "⏱️ เวลาตรวจ": now_ts_str
                    },
                    level="danger"
                )
                if send_watchdog_flex(card):
                    alerts[f"quota_90_{date_str}"] = True

            elif pct >= 80 and not alerts.get(f"quota_80_{date_str}"):
                speech = (
                    f"ว.8 รายงานครับหัวหน้า: โควต้าข้อความ LINE พรี่โตแตะ 80% แล้วนะ ({used}/{total}) "
                    f"ยังเหลือ {remaining} ข้อความ ใช้แบบระวังๆ หน่อยนะ เดี๋ยวไม่มีตั๋วแจกสิ้นเดือน!"
                )
                card = build_watchdog_flex_card(
                    title="⚠️ โควต้า LINE พรี่โต วิ่งแตะ 80% แล้ว",
                    speech=speech,
                    details={
                        "💬 ใช้ไป": f"{used} / {total} ข้อความ ({pct}%)",
                        "📦 คงเหลือ": f"{remaining} ข้อความ",
                        "⏱️ เวลาตรวจ": now_ts_str
                    },
                    level="warning"
                )
                if send_watchdog_flex(card):
                    alerts[f"quota_80_{date_str}"] = True
    except Exception as e:
        log(f"Watchdog line quota check error: {e}", "warning")

    # ================= 2. GEMINI AI HEALTH & QUOTA CHECK =================
    try:
        ai_st = ai_helper.get_ai_health_status()
        status = ai_st.get("status", "healthy")
        daily_calls = ai_st.get("daily_calls", 0)
        daily_limit = ai_st.get("daily_limit", 1500)
        daily_pct = ai_st.get("daily_pct_used", 0.0)

        # AI Cooldown / Rate Limit alert
        if status == "cooldown" and not alerts.get(f"ai_cooldown_{hour_str}"):
            speech = (
                "ว.8 แจ้งเหตุฉุกเฉิน! AI พรี่โตตอบเร็วเกินจนโดน Google แจกใบเหลือง Rate Limit (HTTP 429) "
                f"ต้องพักเหนื่อย {ai_st.get('cooldown_remaining_sec', 60)} วินาที "
                f"พรี่เอ็มสับคัตเอาต์ไปใช้โมเดลสำรอง '{ai_st.get('active_model')}' ให้เรียบร้อย ไม่ต้องตกใจครับหัวหน้า!"
            )
            card = build_watchdog_flex_card(
                title="🔥 AI พรี่โต ติด Cooldown / Rate Limit",
                speech=speech,
                details={
                    "🤖 สถานะ AI": "Cooldown (พัก 60 วินาที)",
                    "🔄 โมเดลสลับใช้": ai_st.get("active_model"),
                    "⚡ อัตราสำเร็จ": f"{ai_st.get('success_rate_pct', 0)}%",
                    "⏱️ เวลาเกิดเหตุ": now_ts_str
                },
                level="warning"
            )
            if send_watchdog_flex(card):
                alerts[f"ai_cooldown_{hour_str}"] = True
                alerts["ai_was_cooldown"] = True

        # AI Recovered alert
        elif status == "healthy" and alerts.get("ai_was_cooldown"):
            speech = (
                "ว.2 แจ้งป้อม: AI พรี่โตหายเหนื่อยแล้ว ฟื้นตัวกลับมาพร้อมรับคำสั่งหัวหน้าได้ 100% "
                "ปลอดภัย ไร้กังวล ลุยงานต่อได้เลยครับ!"
            )
            card = build_watchdog_flex_card(
                title="✅ AI พรี่โต ฟื้นตัวสู่สภาพปกติแล้ว!",
                speech=speech,
                details={
                    "🤖 สถานะ AI": "HEALTHY (พร้อมใช้งาน)",
                    "🧠 โมเดลปัจจุบัน": ai_st.get("active_model"),
                    "⏱️ เวลาฟื้นตัว": now_ts_str
                },
                level="success"
            )
            if send_watchdog_flex(card):
                alerts.pop("ai_was_cooldown", None)

        # Daily AI Limit 80% warning
        if daily_pct >= 80.0 and not alerts.get(f"ai_quota_80_{date_str}"):
            speech = (
                f"วันนี้หัวหน้าใช้งาน AI พรี่โตคุ้มมาก ยิงคำถามไปแล้ว {daily_calls}/{daily_limit} ครั้ง ({daily_pct}%) "
                "โควต้ารายวันใกล้เพดานแล้วนะ เพลาๆ มือหน่อย เดี๋ยวสมองพรี่โตโอเวอร์ฮีต!"
            )
            card = build_watchdog_flex_card(
                title=f"⚡ โควต้า AI รายวันแตะ {daily_pct}% แล้ว",
                speech=speech,
                details={
                    "⚡ ใช้งานรายวัน": f"{daily_calls} / {daily_limit} ครั้ง ({daily_pct}%)",
                    "📦 คงเหลือวันนี้": f"{ai_st.get('daily_remaining', 0)} ครั้ง",
                    "⏱️ เวลาตรวจ": now_ts_str
                },
                level="warning"
            )
            if send_watchdog_flex(card):
                alerts[f"ai_quota_80_{date_str}"] = True
    except Exception as e:
        log(f"Watchdog AI health check error: {e}", "warning")

    # ================= 3. DASHBOARD WEB SERVER HEALTH PROBE =================
    try:
        check_port = port or int(os.getenv("PORT", os.getenv("DASHBOARD_PORT", "5000")))
        probe_url = f"http://127.0.0.1:{check_port}/api/system/health"
        is_server_up = False
        try:
            req = urllib.request.Request(probe_url)
            with urllib.request.urlopen(req, timeout=4) as resp:
                if resp.getcode() == 200:
                    is_server_up = True
        except Exception:
            is_server_up = False

        if not is_server_up:
            _web_server_fail_count += 1
            if _web_server_fail_count >= 2 and not alerts.get(f"dash_down_{hour_str}"):
                speech = (
                    f"หัวหน้าครับ! พรี่เอ็มเดินตรวจตึกแล้วพบว่าหน้าเว็บ Dashboard ไม่หือไม่อือ 2 รอบติดแล้ว "
                    f"ปิงหาพอร์ต {check_port} ไม่ตอบสนอง หลับในหรือเปล่าไม่รู้ ไปดูเดี๋ยวนี้เลยครับ!"
                )
                card = build_watchdog_flex_card(
                    title="🚨 หน้าเว็บ Dashboard ดับ! ตรวจไม่พบสัญญาณ",
                    speech=speech,
                    details={
                        "🔌 พอร์ตที่ตรวจสอบ": f"Port {check_port}",
                        "⚠️ ตรวจสอบล้มเหลว": f"{_web_server_fail_count} ครั้งต่อเนื่อง",
                        "⏱️ เวลาตรวจพบ": now_ts_str
                    },
                    level="danger"
                )
                if send_watchdog_flex(card):
                    alerts[f"dash_down_{hour_str}"] = True
                    alerts["dash_was_down"] = True
        else:
            if alerts.get("dash_was_down"):
                speech = (
                    "ว.2 เคลียร์พื้นที่! หน้าเว็บ Dashboard กลับมาฟื้นตื่นแล้ว ปิงตอบสนองปกติ "
                    "เข้าใช้งานได้ตามเดิมครับหัวหน้า โล่งอกไปที!"
                )
                card = build_watchdog_flex_card(
                    title="✅ หน้าเว็บ Dashboard กลับมาออนไลน์แล้ว!",
                    speech=speech,
                    details={
                        "🔌 พอร์ตที่ตรวจสอบ": f"Port {check_port}",
                        "🟢 สถานะการเชื่อมต่อ": "ปกติ (HTTP 200 OK)",
                        "⏱️ เวลาฟื้นตัว": now_ts_str
                    },
                    level="success"
                )
                if send_watchdog_flex(card):
                    alerts.pop("dash_was_down", None)
            _web_server_fail_count = 0
    except Exception as e:
        log(f"Watchdog web probe error: {e}", "warning")

    # ================= 4. GOOGLE CALENDAR WATCH EXPIRY AUTO-RENEW =================
    try:
        sys_st = state.get("system_status", {})
        watch_exp = sys_st.get("watch_expiration")
        public_url = os.getenv("PUBLIC_URL") or (f"https://{os.getenv('RAILWAY_PUBLIC_DOMAIN')}" if os.getenv("RAILWAY_PUBLIC_DOMAIN") else None)

        if watch_exp and public_url:
            exp_ts = int(watch_exp) / 1000.0
            remaining_hours = (exp_ts - now) / 3600.0
            if remaining_hours < 24.0 and not alerts.get(f"cal_renew_{date_str}"):
                log(f"Watch channel expires in {remaining_hours:.1f}h. Auto-renewing...")
                ok = setup_google_watch(public_url)
                if ok:
                    speech = (
                        f"บัตรเฝ้าปฏิทิน Google ใกล้หมดอายุ (เหลือ {remaining_hours:.1f} ชม.) "
                        "พรี่เอ็มไปแสตมป์ต่ออายุ Watch Channel ให้อีก 7 วันเรียบร้อยแล้ว "
                        "นัดหมายไม่มีหลุดรอดสายตายามแน่นอนครับ!"
                    )
                    card = build_watchdog_flex_card(
                        title="🔄 ต่ออายุ Google Watch สำเร็จ (7 วัน)",
                        speech=speech,
                        details={
                            "📅 บริการ": "Google Calendar Push Webhook",
                            "⏱️ เวลาคงเหลือเดิม": f"{remaining_hours:.1f} ชั่วโมง",
                            "🔄 สถานะต่ออายุ": "สำเร็จ (+7 วัน)",
                            "⏱️ เวลาแสตมป์": now_ts_str
                        },
                        level="success"
                    )
                    if send_watchdog_flex(card):
                        alerts[f"cal_renew_{date_str}"] = True
    except Exception as e:
        log(f"Watchdog calendar auto-renew error: {e}", "warning")

    # ================= 5. DATABASE HEALTH PROBE (SUPABASE) =================
    try:
        import db
        db_res = db.ping_database()
        if not db_res.get("ok"):
            _db_fail_count += 1
            if _db_fail_count >= 2 and not alerts.get(f"db_down_{hour_str}"):
                err_msg = str(db_res.get("error", "Connection failed"))[:40]
                speech = (
                    f"หัวหน้าครับ! สายแลนห้องดาต้าเบสหลุดหรือเซิร์ฟเวอร์ Supabase สะอึก ปิงฐานข้อมูลไม่ตอบสนอง 2 รอบติดแล้ว "
                    f"({err_msg}) รีบมาดูหน่อยครับ เดี๋ยวข้อมูลสมาชิกจะเปิดไม่ได้!"
                )
                card = build_watchdog_flex_card(
                    title="🚨 การเชื่อมต่อ Supabase Database หลุด!",
                    speech=speech,
                    details={
                        "🗄️ ฐานข้อมูล": "Supabase PostgreSQL",
                        "⚠️ ตรวจสอบล้มเหลว": f"{_db_fail_count} ครั้งต่อเนื่อง",
                        "💥 ข้อผิดพลาด": err_msg,
                        "⏱️ เวลาเกิดเหตุ": now_ts_str
                    },
                    level="danger"
                )
                if send_watchdog_flex(card):
                    alerts[f"db_down_{hour_str}"] = True
                    alerts["db_was_down"] = True
        else:
            if alerts.get("db_was_down"):
                speech = (
                    f"ว.2 เคลียร์ห้องดาต้าเบส! การเชื่อมต่อ Supabase PostgreSQL กลับมาเป็นปกติแล้ว "
                    f"วัดค่า Latency ได้ {db_res.get('latency_ms', 0)}ms บันทึกข้อมูลได้ฉลุยครับหัวหน้า!"
                )
                card = build_watchdog_flex_card(
                    title="✅ การเชื่อมต่อ Supabase Database คืนสู่ภาวะปกติ!",
                    speech=speech,
                    details={
                        "🗄️ ฐานข้อมูล": "Supabase PostgreSQL",
                        "⚡ Latency": f"{db_res.get('latency_ms', 0)} ms",
                        "🟢 สถานะ": "ONLINE (Ping OK)",
                        "⏱️ เวลาฟื้นตัว": now_ts_str
                    },
                    level="success"
                )
                if send_watchdog_flex(card):
                    alerts.pop("db_was_down", None)
            _db_fail_count = 0
    except Exception as _dbe:
        log(f"Watchdog db probe error: {_dbe}", "warning")

    # ================= 6. GOOGLE OAUTH TOKEN FRESHNESS INSPECTOR =================
    try:
        if os.path.exists(TOKEN_FILE):
            with open(TOKEN_FILE, "r", encoding="utf-8") as tf:
                token_data = json.load(tf)
            expiry_str = token_data.get("expiry")
            if expiry_str:
                exp_clean = expiry_str.replace("Z", "+00:00")
                token_exp_dt = datetime.datetime.fromisoformat(exp_clean)
                if token_exp_dt.tzinfo is None:
                    token_exp_dt = token_exp_dt.replace(tzinfo=datetime.timezone.utc)
                now_utc = datetime.datetime.now(datetime.timezone.utc)
                diff_min = (token_exp_dt - now_utc).total_seconds() / 60.0

                if diff_min < 15.0 and not token_data.get("refresh_token") and not alerts.get(f"token_warn_{date_str}"):
                    speech = (
                        f"หัวหน้าครับ! บัตรผ่าน Google Calendar จะหมดอายุในอีก {int(diff_min)} นาที "
                        "แถมไม่พบ Refresh Token ใน token.json รีบต่ออายุก่อนปฏิทินจะตัดการเชื่อมต่อครับ!"
                    )
                    card = build_watchdog_flex_card(
                        title="⚠️ บัตรผ่าน Google Calendar ใกล้หมดอายุ",
                        speech=speech,
                        details={
                            "🔑 อายุคงเหลือ": f"{int(diff_min)} นาที",
                            "⚠️ สถานะ": "ไม่มี Refresh Token สำรอง",
                            "⏱️ เวลาตรวจ": now_ts_str
                        },
                        level="warning"
                    )
                    if send_watchdog_flex(card):
                        alerts[f"token_warn_{date_str}"] = True
    except Exception as _tfe:
        pass

    save_state(state)

def monitor():
    """Main background monitoring loop (heartbeat fallback & time-based reminders)."""
    log(f"🚀 Meeting Monitor started (30-day detection window, {POLLING_INTERVAL}s heartbeat)")
    service = None

    while True:
        try:
            if service is None:
                service = get_service()
            sync_and_notify_once(service=service)
        except Exception as e:
            log(f"Monitor loop error: {e}", "error")
            service = None

        # Watchdog security guard surveillance
        try:
            check_system_watchdog()
        except Exception as e:
            log(f"Watchdog surveillance error: {e}", "warning")

        time.sleep(POLLING_INTERVAL)

# ================= START =================

if __name__ == "__main__":
    t = threading.Thread(target=monitor, daemon=True)
    t.start()

    # Support running both interactively and in headless background
    if sys.stdin.isatty():
        try:
            print("Meeting Monitor active. Type 'help' for commands or 'exit' to quit.")
            while True:
                cmd = input("> ").strip().lower()
                if cmd == "exit":
                    break
                elif cmd:
                    resp = dispatch_command(cmd)
                    print(resp)
        except (EOFError, KeyboardInterrupt):
            pass
    else:
        try:
            while True:
                time.sleep(1)
        except (KeyboardInterrupt, SystemExit):
            pass