"""
ai_helper.py
Integrates Google Gemini AI, Company Holiday Context, and Smart NLP for Meeting Bot.
Features:
1. P'To Persona: Senior Tech & QA Mentor, warm, witty, insightful, caring.
2. Owner vs Guest Role Separation: Strict privacy for Owner's calendar & personal profile.
3. Natural Language Intent Parsing: Meeting creation and Free/Busy availability checks.
4. Smart Contact Book & Attendee Resolution.
5. Company Holidays & Weekend/Holiday Detection (Innovate AI Co., Ltd.)
6. Dynamic Motivational & Recharge Greetings.
"""

import os
import re
import json
import urllib.request
import urllib.error
import urllib.parse
import datetime
import random
import zoneinfo
import time

BANGKOK_TZ = zoneinfo.ZoneInfo("Asia/Bangkok")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

# Real-time AI Telemetry & Auto-Recovery State
AI_TELEMETRY = {
    "total_calls": 0,
    "successful_calls": 0,
    "failed_calls": 0,
    "rate_limit_429_count": 0,
    "last_latency_ms": 0,
    "active_model": "gemini-flash-lite-latest",
    "last_error": None,
    "last_call_time": None,
    "status": "healthy",
    "cooldown_until": 0,
    "started_at": time.time(),
    "daily_date": datetime.datetime.now(BANGKOK_TZ).strftime("%Y-%m-%d"),
    "daily_calls": 0,
    "daily_limit": int(os.environ.get("GEMINI_DAILY_LIMIT", "1500")),
}

# User Profile (configurable via environment variables for privacy)
USER_PROFILE = {
    "full_name": os.environ.get("BOT_OWNER_FULL_NAME", "Admin User"),
    "nickname": os.environ.get("BOT_OWNER_NICKNAME", "Admin"),
    "age": int(os.environ.get("BOT_OWNER_AGE", "30")),
    "birthdate": os.environ.get("BOT_OWNER_BIRTHDATE", "1996-01-01"),
    "birthdate_th": os.environ.get("BOT_OWNER_BIRTHDATE_TH", "1 มกราคม 2539"),
    "company": os.environ.get("BOT_OWNER_COMPANY", "Example Tech Co., Ltd."),
    "position": os.environ.get("BOT_OWNER_POSITION", "Software Engineer / QA"),
    "residence": os.environ.get("BOT_OWNER_RESIDENCE", "Thailand"),
    "secondary_residence": os.environ.get("BOT_OWNER_SECONDARY_RESIDENCE", ""),
    "family": {
        "wife": os.environ.get("BOT_OWNER_SPOUSE", ""),
        "daughter": os.environ.get("BOT_OWNER_CHILD", ""),
        "pet": os.environ.get("BOT_OWNER_PET", "")
    },
    "family_desc": os.environ.get("BOT_OWNER_FAMILY_DESC", ""),
    "role": "Senior Tech & QA Mentor AI Assistant ('P'To')"
}

WORKSPACE_DIR = os.path.dirname(os.path.abspath(__file__))
HOLIDAYS_FILE = os.path.join(WORKSPACE_DIR, "company_holidays.json")
CONTACTS_FILE = os.path.join(WORKSPACE_DIR, "contacts.json")

_cached_holidays = None
_cached_contacts = None

def get_gemini_api_key():
    """Retrieve Gemini API Key from environment or .env file."""
    global GEMINI_API_KEY
    if GEMINI_API_KEY:
        return GEMINI_API_KEY
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        env_path = os.path.join(WORKSPACE_DIR, ".env")
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("GEMINI_API_KEY="):
                        key = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
    GEMINI_API_KEY = key
    return GEMINI_API_KEY

def load_company_holidays():
    """Load holidays from company_holidays.json."""
    global _cached_holidays
    if _cached_holidays is not None:
        return _cached_holidays

    if os.path.exists(HOLIDAYS_FILE):
        try:
            with open(HOLIDAYS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                _cached_holidays = data.get("holidays", [])
                return _cached_holidays
        except Exception as e:
            print(f"[WARN] Failed to load company_holidays.json: {e}")
            _cached_holidays = []
            return []
    _cached_holidays = []
    return []

def load_contacts():
    """Load contact aliases from contacts.json."""
    global _cached_contacts
    if os.path.exists(CONTACTS_FILE):
        try:
            with open(CONTACTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                _cached_contacts = data.get("aliases", {})
                return _cached_contacts
        except Exception as e:
            print(f"[WARN] Failed to load contacts.json: {e}")
    return {}

DEFAULT_COMPANY_DOMAIN = os.environ.get("COMPANY_DOMAIN", "merudy.com")

def resolve_attendees(targets):
    """
    Resolve names/nicknames/emails into deduplicated list of email strings.
    Supports:
    1. Exact or substring match in contacts.json (e.g. 'predee' -> 'predee.c@merudy.com')
    2. Company pattern: 'Firstname Lastname' -> 'firstname.l@merudy.com'
    3. Pattern: 'firstname.l' -> 'firstname.l@merudy.com'
    4. Raw email strings
    """
    email_regex = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
    contacts = load_contacts()
    lookup = {k.strip().lower(): v for k, v in contacts.items()}

    resolved = []
    if not targets:
        return resolved

    for item in targets:
        clean = str(item).strip()
        if not clean:
            continue

        # 1. Already an email
        if email_regex.match(clean):
            if clean.lower() not in [e.lower() for e in resolved]:
                resolved.append(clean)
            continue

        lower_clean = clean.lower()
        matched = False

        # 2. Check contacts.json
        if lower_clean in lookup:
            val = lookup[lower_clean]
            matched = True
        else:
            val = None
            for k, v in lookup.items():
                if k in lower_clean or lower_clean in k:
                    val = v
                    matched = True
                    break

        if matched and val:
            if isinstance(val, list):
                for e in val:
                    if email_regex.match(e) and e.lower() not in [x.lower() for x in resolved]:
                        resolved.append(e)
            elif isinstance(val, str) and email_regex.match(val):
                if val.lower() not in [x.lower() for x in resolved]:
                    resolved.append(val)
            continue

        # 3. Company Format Pattern: "Firstname Lastname" (e.g. "Predee Chaiyakit" -> "predee.c@merudy.com")
        words = clean.split()
        if len(words) >= 2 and words[0].isalpha() and words[1].isalpha():
            first = words[0].lower()
            last_init = words[1][0].lower()
            inferred = f"{first}.{last_init}@{DEFAULT_COMPANY_DOMAIN}"
            if inferred not in [x.lower() for x in resolved]:
                resolved.append(inferred)
            continue

        # 4. Pattern: "firstname.l" -> "firstname.l@merudy.com"
        if re.match(r"^[a-zA-Z0-9]+\.[a-zA-Z]$", clean):
            inferred = f"{clean.lower()}@{DEFAULT_COMPANY_DOMAIN}"
            if inferred not in [x.lower() for x in resolved]:
                resolved.append(inferred)
            continue

        # 5. Single English name fallback (e.g. "predee" -> "predee@merudy.com")
        if re.match(r"^[a-zA-Z0-9_-]+$", clean):
            inferred = f"{clean.lower()}@{DEFAULT_COMPANY_DOMAIN}"
            if inferred not in [x.lower() for x in resolved]:
                resolved.append(inferred)
            continue

    return resolved

def get_day_context(dt=None):
    """Determine the context of a given date (default: now in Bangkok time)."""
    if dt is None:
        dt = datetime.datetime.now(BANGKOK_TZ)

    date_str = dt.strftime("%Y-%m-%d")
    month_day = dt.strftime("%m-%d")
    weekday = dt.weekday()

    is_monday = (weekday == 0)
    is_saturday = (weekday == 5)
    is_sunday = (weekday == 6)
    is_weekend = is_saturday or is_sunday

    holidays = load_company_holidays()
    is_holiday = False
    holiday_name = None
    for h in holidays:
        if h.get("date") == date_str:
            is_holiday = True
            holiday_name = h.get("name_th") or h.get("name")
            break

    thai_days = ["วันจันทร์", "วันอังคาร", "วันพุธ", "วันพฤหัสบดี", "วันศุกร์", "วันเสาร์", "วันอาทิตย์"]
    weekday_th = thai_days[weekday]

    if is_holiday:
        day_type = "holiday"
    elif is_sunday:
        day_type = "sunday_recharge"
    elif is_monday:
        day_type = "monday_ignite"
    elif is_saturday:
        day_type = "saturday_relax"
    else:
        day_type = "weekday"

    is_user_birthday = (month_day == "08-12")

    return {
        "dt": dt,
        "date_str": date_str,
        "weekday": weekday,
        "weekday_th": weekday_th,
        "is_weekend": is_weekend,
        "is_monday": is_monday,
        "is_saturday": is_saturday,
        "is_sunday": is_sunday,
        "is_holiday": is_holiday,
        "holiday_name": holiday_name,
        "day_type": day_type,
        "is_user_birthday": is_user_birthday
    }

def normalize_thai_time_text(text):
    """Convert common Thai conversational time phrases to HH:MM format."""
    s = text.lower()
    replacements = [
        (r"บ่าย\s*โมง(?:\s*ตรง)?", "13:00"),
        (r"บ่าย\s*(?:1|๑)\s*โมง", "13:00"),
        (r"บ่าย\s*(?:2|๒|สอง)\s*(?:โมง)?", "14:00"),
        (r"บ่าย\s*(?:3|๓|สาม)\s*(?:โมง)?", "15:00"),
        (r"(?:4|๔|สี่)\s*โมงเย็น", "16:00"),
        (r"(?:5|๕|ห้า)\s*โมงเย็น", "17:00"),
        (r"(?:6|๖|หก)\s*โมงเย็น", "18:00"),
        (r"(?:1|๑|หนึ่ง)\s*ทุ่ม", "19:00"),
        (r"(?:2|๒|สอง)\s*ทุ่ม", "20:00"),
        (r"เที่ยง(?:\s*ตรง)?", "12:00"),
        (r"(?:9|๙|เก้า)\s*โมง(?:เช้า)?", "09:00"),
        (r"(?:10|๑๐|สิบ)\s*โมง(?:เช้า)?", "10:00"),
        (r"(?:11|๑๑|สิบเอ็ด)\s*โมง(?:เช้า)?", "11:00"),
        (r"(?:8|๘|แปด)\s*โมง(?:เช้า)?", "08:00"),
    ]
    for pattern, rep in replacements:
        s = re.sub(pattern, rep, s)
    return s

def call_gemini(prompt, system_instruction=None, max_tokens=800, temperature=0.7):
    """
    Direct HTTP call to Google Gemini API using urllib (zero external pip packages).
    Includes real-time telemetry, latency benchmarking, and automated failover.
    Uses high-availability flash-lite models as primary to prevent free-tier 429 quota exhaustion.
    """
    t0 = time.time()
    key = get_gemini_api_key()

    # Daily quota rollover check
    today_str = datetime.datetime.now(BANGKOK_TZ).strftime("%Y-%m-%d")
    if AI_TELEMETRY.get("daily_date") != today_str:
        AI_TELEMETRY["daily_date"] = today_str
        AI_TELEMETRY["daily_calls"] = 0
    AI_TELEMETRY["daily_calls"] = AI_TELEMETRY.get("daily_calls", 0) + 1

    if not key:
        AI_TELEMETRY["total_calls"] += 1
        AI_TELEMETRY["failed_calls"] += 1
        AI_TELEMETRY["last_error"] = "Missing GEMINI_API_KEY"
        AI_TELEMETRY["status"] = "degraded"
        return None

    now_ts = time.time()
    in_cooldown = now_ts < AI_TELEMETRY.get("cooldown_until", 0)

    # Active model pool - prioritizing robust, verified high-speed models
    if in_cooldown:
        models = [
            "gemini-2.5-flash",
            "gemini-3.5-flash",
            "gemini-3.6-flash",
            "gemini-flash-latest"
        ]
        AI_TELEMETRY["status"] = "cooldown"
    else:
        models = [
            "gemini-2.5-flash",
            "gemini-3.5-flash",
            "gemini-3.6-flash",
            "gemini-flash-latest",
            "gemini-flash-lite-latest"
        ]
        if AI_TELEMETRY["status"] == "cooldown":
            AI_TELEMETRY["status"] = "healthy"

    last_err_str = None
    all_429 = True

    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        headers = {"Content-Type": "application/json"}

        gen_config = {
            "maxOutputTokens": min(max_tokens or 800, 1500),
            "temperature": temperature
        }

        if isinstance(prompt, list):
            user_parts = prompt
        else:
            user_parts = [{"text": str(prompt)}]

        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": user_parts
                }
            ],
            "generationConfig": gen_config
        }

        if system_instruction:
            payload["systemInstruction"] = {
                "parts": [{"text": system_instruction}]
            }

        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=12) as response:
                res_data = json.loads(response.read().decode("utf-8"))
                candidates = res_data.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    if parts:
                        text = parts[0].get("text", "").strip()
                        if text:
                            latency = int((time.time() - t0) * 1000)
                            AI_TELEMETRY["total_calls"] += 1
                            AI_TELEMETRY["successful_calls"] += 1
                            AI_TELEMETRY["last_latency_ms"] = latency
                            AI_TELEMETRY["active_model"] = model
                            AI_TELEMETRY["last_call_time"] = datetime.datetime.now(BANGKOK_TZ).strftime("%Y-%m-%d %H:%M:%S")
                            AI_TELEMETRY["status"] = "healthy"
                            AI_TELEMETRY["cooldown_until"] = 0
                            return text
            break
        except urllib.error.HTTPError as e:
            last_err_str = f"HTTP {e.code}: {e.reason}"
            if e.code == 429:
                AI_TELEMETRY["rate_limit_429_count"] += 1
                AI_TELEMETRY["last_error"] = f"HTTP 429 on {model}, falling back to next model..."
            else:
                all_429 = False
            continue
        except Exception as e:
            all_429 = False
            last_err_str = str(e)
            continue

    AI_TELEMETRY["total_calls"] += 1
    AI_TELEMETRY["failed_calls"] += 1
    AI_TELEMETRY["last_error"] = last_err_str or "All models failed"
    if all_429:
        AI_TELEMETRY["cooldown_until"] = time.time() + 60
        AI_TELEMETRY["status"] = "cooldown"
    else:
        AI_TELEMETRY["status"] = "degraded"
    return None

def get_ai_health_status():
    """Retrieve structured real-time AI telemetry status."""
    today_str = datetime.datetime.now(BANGKOK_TZ).strftime("%Y-%m-%d")
    if AI_TELEMETRY.get("daily_date") != today_str:
        AI_TELEMETRY["daily_date"] = today_str
        AI_TELEMETRY["daily_calls"] = 0

    total = AI_TELEMETRY.get("total_calls", 0)
    success = AI_TELEMETRY.get("successful_calls", 0)
    rate = 100.0 if total == 0 else round((success / total) * 100.0, 1)

    daily_limit = AI_TELEMETRY.get("daily_limit", 1500)
    daily_calls = AI_TELEMETRY.get("daily_calls", 0)
    daily_remaining = max(0, daily_limit - daily_calls)
    daily_pct = round((daily_calls / daily_limit) * 100.0, 1) if daily_limit > 0 else 0.0

    now_ts = time.time()
    cooldown_until = AI_TELEMETRY.get("cooldown_until", 0)
    cooldown_secs = max(0, int(cooldown_until - now_ts))

    uptime_secs = int(now_ts - AI_TELEMETRY.get("started_at", now_ts))
    uptime_h = uptime_secs // 3600
    uptime_m = (uptime_secs % 3600) // 60

    status = AI_TELEMETRY.get("status", "healthy")
    if cooldown_secs > 0:
        status = "cooldown"
    elif status == "cooldown" and cooldown_secs == 0:
        status = "healthy"
        AI_TELEMETRY["status"] = "healthy"

    return {
        "status": status,
        "active_model": AI_TELEMETRY.get("active_model", "gemini-flash-lite-latest"),
        "last_latency_ms": AI_TELEMETRY.get("last_latency_ms", 0),
        "total_calls": total,
        "successful_calls": success,
        "failed_calls": AI_TELEMETRY.get("failed_calls", 0),
        "success_rate_pct": rate,
        "rate_limit_429_count": AI_TELEMETRY.get("rate_limit_429_count", 0),
        "cooldown_remaining_sec": cooldown_secs,
        "last_error": AI_TELEMETRY.get("last_error"),
        "last_call_time": AI_TELEMETRY.get("last_call_time"),
        "uptime": f"{uptime_h}h {uptime_m}m",
        "has_api_key": bool(get_gemini_api_key()),
        "daily_limit": daily_limit,
        "daily_calls": daily_calls,
        "daily_remaining": daily_remaining,
        "daily_pct_used": daily_pct,
    }

def reset_ai_engine(clear_history=False):
    """
    Hard reset of AI engine state:
    1. Clears cooldown and resets status to healthy.
    2. Resets active model to primary gemini-flash-lite-latest.
    3. Reloads GEMINI_API_KEY from environment or .env.
    4. Probes AI with a lightweight ping test.
    """
    global GEMINI_API_KEY
    GEMINI_API_KEY = ""
    key = get_gemini_api_key()

    AI_TELEMETRY["cooldown_until"] = 0
    AI_TELEMETRY["active_model"] = "gemini-flash-lite-latest"
    AI_TELEMETRY["last_error"] = None
    AI_TELEMETRY["status"] = "healthy"
    if clear_history:
        AI_TELEMETRY["rate_limit_429_count"] = 0

    # Probe AI
    probe_ok = False
    if key:
        resp = call_gemini("Ping test: reply with 'OK' only", max_tokens=10)
        if resp:
            probe_ok = True

    # Guarantee cooldown is cleared after reset
    AI_TELEMETRY["cooldown_until"] = 0
    AI_TELEMETRY["status"] = "healthy"

    status_data = get_ai_health_status()
    msg = (
        "🔄 รีเซ็ตสมอง AI พรี่โตเรียบร้อยแล้วครับ!\n"
        f"• สถานะ: {'🟢 ปกติ (เชื่อมต่อสำเร็จ)' if probe_ok else '🟡 พร้อมรับงาน'}\n"
        f"• โมเดลหลัก: {AI_TELEMETRY['active_model']}\n"
        f"• โควต้าวันนี้: {status_data['daily_calls']}/{status_data['daily_limit']} ครั้ง\n"
        f"• Cooldown: เคลียร์แล้ว (0s)\n"
        f"• Latency: {AI_TELEMETRY['last_latency_ms']} ms\n"
        "พร้อมรับคำสั่งและลุยงานต่อได้ทันทีครับน้องปอนด์! 🚀"
    )
    return {
        "status": "ok",
        "probe_success": probe_ok,
        "message": msg,
        "telemetry": status_data
    }

def format_ai_health_line():
    """Format rich AI health check message in P'To's persona for LINE."""
    health = get_ai_health_status()
    status = health["status"]
    if status == "healthy":
        status_badge = "🟢 ปกติ สมองแล่นฉิว พร้อมลุย!"
    elif status == "cooldown":
        status_badge = f"🔴 พักคูลดาวน์ (เหลือ {health['cooldown_remaining_sec']} วินาที)"
    else:
        status_badge = "🟡 มีอาการหน่วง/สลับใช้โมเดลสำรอง"

    # Format a visual 10-block progress bar
    pct = health.get("daily_pct_used", 0.0)
    filled = min(10, max(0, int(round(pct / 10))))
    bar_str = "■" * filled + "□" * (10 - filled)

    lines = [
        "🏥 รายงานสุขภาพสมองพรี่โต (AI Health Check)",
        "━━━━━━━━━━━━━━━━━━",
        f"⚡ สถานะระบบ: {status_badge}",
        f"🧠 โมเดลที่ใช้งาน: {health['active_model']}",
        f"⏱️ Latency ล่าสุด: {health['last_latency_ms']} ms",
        f"📈 โควต้า AI วันนี้: [{bar_str}] {health['daily_calls']}/{health['daily_limit']} ครั้ง ({pct}%)",
        f"✨ เหลือสิทธิ์เรียกได้อีก: {health['daily_remaining']} ครั้งวันนี้ (รีเซ็ตเที่ยงคืน)",
        f"📊 อัตราตอบสำเร็จ: {health['success_rate_pct']}% ({health['successful_calls']}/{health['total_calls']} ครั้ง)",
        f"⚠️ ติด Limit 429: {health['rate_limit_429_count']} ครั้ง",
        f"⏱️ อัปไทม์ระบบ: {health['uptime']}",
        f"🔑 สถานะ API Key: {'พร้อมใช้งาน' if health['has_api_key'] else 'ไม่พบ Key'}"
    ]
    if health.get("last_error"):
        lines.append(f"📝 บันทึกข้อผิดพลาดล่าสุด: {health['last_error']}")

    lines.extend([
        "━━━━━━━━━━━━━━━━━━",
        "💡 ทริค: หากรู้สึกว่าสมองพรี่โตเริ่มเอ๋อหรืออยากเคลียร์โควต้า พิมพ์ /reset_ai ได้เลยนะครับ!"
    ])
    return "\n".join(lines)

def generate_qa_testcases(feature_description):
    """Generate comprehensive QA Test Scenarios in P'To Senior QA persona."""
    prompt = (
        f"คุณคือ 'พรี่โต' Senior QA Lead & Test Architect จงวิเคราะห์และออกแบบ Test Scenarios สำหรับ:\n"
        f"\"{feature_description}\"\n\n"
        "จัดหมวดหมู่ให้ชัดเจน อ่านง่าย เป็นข้อๆ เหมาะสำหรับแชท LINE:\n"
        "1. 🎯 Happy Flow / Positive Cases (การทำงานตามปกติที่ต้องผ่านฉลุย)\n"
        "2. ⚠️ Negative & Validation Cases (กรณีข้อมูลผิดพลาด / เงื่อนไขไม่ตรง)\n"
        "3. 🔍 Boundary & Edge Cases (ค่าขอบเขต / จุดสุ่มเสี่ยงที่มักเจอบั๊ก)\n"
        "4. 🛡️ Security / Non-functional (เช่น ขนาดไฟล์, อักขระพิเศษ, Concurrent, Timeout)\n\n"
        "ปิดท้ายด้วยทริคหรือข้อควรระวังแบบรุ่นพี่ QA ที่เก๋าเกม สั้นกระชับ 1-2 ประโยค"
    )
    reply = call_gemini(prompt, max_tokens=1000, temperature=0.7)
    if reply:
        return f"🧪 แผนการทดสอบ (QA Test Scenarios) โดยพรี่โต\n━━━━━━━━━━━━━━━━━━\n" + reply
    return (
        f"🧪 แผนการทดสอบเบื้องต้น (QA Test Scenarios) สำหรับ: {feature_description}\n"
        "• ตรวจสอบ Happy Path ข้อมูลถูกต้อง\n"
        "• ตรวจสอบ Invalid Input / Empty String\n"
        "• ตรวจสอบ Boundary Limit\n"
        "• ทดสอบ Exception / Network Failures"
    )

def format_bug_report(raw_bug_text):
    """Transform raw/messy bug text into standard Jira/ClickUp bug report."""
    prompt = (
        f"คุณคือ 'พรี่โต' Senior QA จงแปลงข้อความรายงานบั๊กดิบๆ ด้านล่างนี้ให้อยู่ในรูปแบบ Bug Report มาตรฐานระดับสากล:\n"
        f"\"{raw_bug_text}\"\n\n"
        "ฟอร์แมตที่ต้องการ (ตอบเป็นข้อความกระชับ อ่านง่าย เหมาะสำหรับก๊อปปี้ไปวางใน Jira / ClickUp):\n"
        "📌 Bug Title: [สรุปอาการให้กระชับ ชัดเจน ตรงจุด]\n"
        "🚨 Severity: [Critical / High / Medium / Low]\n"
        "📱 Environment: [ถ้ามีระบุ หรือใส่ N/A]\n"
        "📝 Steps to Reproduce:\n1. ...\n2. ...\n3. ...\n"
        "✅ Expected Result: ...\n"
        "❌ Actual Result: ...\n"
        "💡 Note/Root Cause Suggestion: [ข้อสังเกตเบื้องต้นของ QA เพื่อช่วย Dev หาสาเหตุ]"
    )
    reply = call_gemini(prompt, max_tokens=800, temperature=0.5)
    if reply:
        return f"🐛 ฟอร์แมตรายงานบั๊ก (Bug Report Template)\n━━━━━━━━━━━━━━━━━━\n" + reply
    return (
        "📌 Bug Report Template\n"
        f"• Description: {raw_bug_text}\n"
        "• Steps to Reproduce:\n 1. ไปที่เมนู\n 2. ทำรายการ\n"
        "• Expected: ทำงานถูกต้อง\n"
        "• Actual: เกิดข้อผิดพลาด"
    )

def parse_user_intent(user_text, reference_dt=None):
    """
    Parse user message using Gemini AI or regex fallback to identify actions:
    1. 'create_meeting': title, date, start_time, end_time, attendees, with_meet
    2. 'check_freebusy': date, targets
    3. 'cancel_meeting': query, date
    4. 'reschedule_meeting': query, new_start, new_end, new_date
    5. 'ai_health': health diagnostic report
    6. 'reset_ai': reset AI engine
    7. 'focus_time': duration_hours, preferred
    8. 'qa_testcase': feature
    9. 'qa_bug': raw_bug
    10. 'meeting_note': query, note
    11. 'chat': standard conversational chat
    """
    if reference_dt is None:
        reference_dt = datetime.datetime.now(BANGKOK_TZ)

    ref_date_str = reference_dt.strftime("%Y-%m-%d")
    ref_weekday = reference_dt.strftime("%A")
    contacts = load_contacts()
    known_aliases = list(contacts.keys())

    clean_text = user_text.strip()
    lower_text = clean_text.lower()

    # Fast check for AI Health
    HEALTH_KEYS = (
        "/health", "/ai_health", "/health_ai", "health",
        "เช็คสุขภาพ ai", "ตรวจสุขภาพ ai", "สถานะ ai", "เช็คสถานะ ai",
        "สุขภาพ ai", "สถานะเป็นไง", "สุขภาพเป็นไง", "ai เป็นไง", "สมอง ai",
        "สถานะบอท", "สุขภาพบอท"
    )
    if any(k in lower_text for k in HEALTH_KEYS):
        return {"intent": "ai_health"}

    # Fast check for AI Reset
    RESET_KEYS = (
        "/reset_ai", "/resetai", "/reset", "reset_ai", "รีเซ็ต ai", "แก้ ai ค้าง",
        "restart ai", "reset ai", "รีเซ็ตai"
    )
    if any(k in lower_text for k in RESET_KEYS):
        return {"intent": "reset_ai"}

    # Fast check for Dashboard Link
    DASHBOARD_KEYS = (
        "/dashboard", "/web", "/link_web", "/portal", "/app",
        "dashboard", "แดชบอร์ด", "ขอลิงก์", "ขอลิ้งก์", "ขอเว็บ", "ทางเข้าเว็บ",
        "ทางเข้าแดชบอร์ด", "เข้าเว็บยังไง", "เข้า dashboard ยังไง", "เปิดเว็บ", "ดูเว็บ",
        "ลิงก์เว็บ", "ลิ้งก์เว็บ", "เว็บแดชบอร์ด"
    )
    if any(k in lower_text for k in DASHBOARD_KEYS) or lower_text in ("เว็บ", "web", "ลิงก์", "ลิ้งก์"):
        return {"intent": "dashboard_link"}

    # Fast check for Focus Time
    if clean_text.startswith("/focus") or any(k in lower_text for k in ["จองเวลาโฟกัส", "โฟกัสไทม์", "focus time", "ขอเวลาโฟกัส", "บล็อกเวลา", "จองเวลาทำงาน"]):
        m_num = re.search(r"(?:/focus\s*|\s)(\d+)", clean_text)
        if m_num:
            hours = int(m_num.group(1))
        elif any(x in lower_text for x in ["2 ชม", "2 ชั่วโมง", "2h", "2 hours"]):
            hours = 2
        else:
            hours = 1
        pref = "afternoon" if any(x in lower_text for x in ["บ่าย", "afternoon"]) else ("morning" if any(x in lower_text for x in ["เช้า", "morning"]) else None)
        params = {"duration_hours": hours, "preferred": pref}
        return {"intent": "focus_time", "duration_hours": hours, "preferred": pref, "params": params}

    # Fast check for QA Testcase
    if clean_text.startswith("/testcase ") or clean_text.startswith("/qa ") or clean_text.startswith("/test "):
        feat = clean_text.split(" ", 1)[1].strip()
        params = {"feature": feat}
        return {"intent": "qa_testcase", "feature": feat, "params": params}
    elif any(k in lower_text for k in ["ช่วยคิด test case", "ช่วยคิด testcase", "คิดเคสเทส", "test scenario", "เทสเคสสำหรับ", "ออกแบบ test case"]):
        feat = re.sub(r"(?:พรี่โต|พี่โต)?\s*(?:ช่วย)?(?:คิด|ออกแบบ)?\s*(?:test\s*case|testcase|เคสเทส|test\s*scenario|เทสเคสสำหรับ|สำหรับ|หน่อย|ครับ|ค่ะ)", "", clean_text, flags=re.IGNORECASE).strip()
        params = {"feature": feat or clean_text}
        return {"intent": "qa_testcase", "feature": feat or clean_text, "params": params}

    # Fast check for Bug Report Formatter
    if clean_text.startswith("/bug ") or clean_text.startswith("/bugreport "):
        raw = clean_text.split(" ", 1)[1].strip()
        params = {"raw_bug": raw}
        return {"intent": "qa_bug", "raw_bug": raw, "params": params}
    elif any(k in lower_text for k in ["ฟอร์แมตบั๊ก", "เขียน bug report", "ช่วยเขียน bug", "ช่วยทำ bug report", "แปลงบั๊ก"]):
        raw = re.sub(r"(?:พรี่โต|พี่โต)?\s*(?:ช่วย)?(?:ฟอร์แมตบั๊ก|เขียน\s*bug\s*report|ช่วยเขียน\s*bug|ช่วยทำ\s*bug\s*report|แปลงบั๊ก|หน่อย|ครับ|ค่ะ)", "", clean_text, flags=re.IGNORECASE).strip()
        params = {"raw_bug": raw or clean_text}
        return {"intent": "qa_bug", "raw_bug": raw or clean_text, "params": params}

    # Fast check for /note
    if clean_text.startswith("/note ") or clean_text.startswith("/จดโน้ต "):
        rest = clean_text.split(" ", 1)[1].strip()
        if "|" in rest:
            parts = [p.strip() for p in rest.split("|", 1)]
            q = parts[0]
            note_content = parts[1]
        elif ":" in rest:
            parts = [p.strip() for p in rest.split(":", 1)]
            q = parts[0]
            note_content = parts[1]
        else:
            q = ""
            note_content = rest
        params = {"query": q, "note": note_content}
        return {"intent": "meeting_note", "query": q, "note": note_content, "params": params}
    elif any(k in lower_text for k in ["จดโน้ต", "บันทึกประชุม", "จดบันทึก"]):
        rest = re.sub(r"(?:พรี่โต|พี่โต)?\s*(?:ช่วย)?(?:จดโน้ต|บันทึกประชุม|จดบันทึก|หน่อย|ครับ|ค่ะ)", "", clean_text).strip()
        if ":" in rest:
            parts = [p.strip() for p in rest.split(":", 1)]
            q = parts[0]
            note_content = parts[1]
        elif "|" in rest:
            parts = [p.strip() for p in rest.split("|", 1)]
            q = parts[0]
            note_content = parts[1]
        else:
            q = ""
            note_content = rest
        params = {"query": q, "note": note_content}
        return {"intent": "meeting_note", "query": q, "note": note_content, "params": params}

    # Fast regex pre-check for /cancel
    if clean_text.startswith("/cancel ") or clean_text.startswith("/ยกเลิก "):
        rest = clean_text.split(" ", 1)[1].strip()
        parts = [p.strip() for p in rest.split("|")]
        q = parts[0] if parts else ""
        d = parts[1] if len(parts) > 1 else None
        return {"intent": "cancel_meeting", "query": q, "date": d}

    # Fast regex pre-check for /reschedule
    if clean_text.startswith("/reschedule ") or clean_text.startswith("/เลื่อน "):
        rest = clean_text.split(" ", 1)[1].strip()
        parts = [p.strip() for p in rest.split("|")]
        q = parts[0] if parts else ""
        time_part = parts[1] if len(parts) > 1 else "14:00-15:00"
        d = parts[2] if len(parts) > 2 else None
        times = [t.strip() for t in time_part.replace("ถึง", "-").split("-")]
        s_time = times[0] if len(times) > 0 else "14:00"
        e_time = times[1] if len(times) > 1 else "15:00"
        return {"intent": "reschedule_meeting", "query": q, "new_start": s_time, "new_end": e_time, "new_date": d}

    # Fast regex pre-check for /create
    if clean_text.startswith("/create ") or clean_text.startswith("/add "):
        parts = [p.strip() for p in clean_text.split(" ", 1)[1].split("|")]
        title = parts[0] if len(parts) > 0 else "Meeting"
        d_str = parts[1] if len(parts) > 1 else ref_date_str
        time_part = parts[2] if len(parts) > 2 else "10:00-11:00"
        att_part = parts[3] if len(parts) > 3 else ""

        times = [t.strip() for t in time_part.replace("ถึง", "-").split("-")]
        s_time = times[0] if len(times) > 0 else "10:00"
        e_time = times[1] if len(times) > 1 else "11:00"
        attendees = [a.strip() for a in att_part.split(",") if a.strip()]

        return {
            "intent": "create_meeting",
            "title": title,
            "date": d_str,
            "start_time": s_time,
            "end_time": e_time,
            "attendees": attendees,
            "with_meet": True
        }

    # Use Gemini to extract structured intent
    prompt = (
        f"You are an NLP extractor for meeting bot assistant 'พรี่โต'.\n"
        f"Reference Date: {ref_date_str} ({ref_weekday}) Bangkok Time.\n"
        f"Known Contact Aliases: {known_aliases}\n\n"
        f"User Message: \"{user_text}\"\n\n"
        "Analyze intent and return ONLY raw JSON (no markdown formatting, no backticks):\n"
        "Case 1: User explicitly wants to create/schedule a meeting or event:\n"
        "{\n"
        "  \"intent\": \"create_meeting\",\n"
        "  \"title\": \"string\",\n"
        "  \"date\": \"YYYY-MM-DD\",\n"
        "  \"start_time\": \"HH:MM\",\n"
        "  \"end_time\": \"HH:MM\",\n"
        "  \"attendees\": [\"names, emails, or aliases\"],\n"
        "  \"with_meet\": true\n"
        "}\n"
        "Case 2: User wants to check free/busy status or availability of others/colleagues:\n"
        "{\n"
        "  \"intent\": \"check_freebusy\",\n"
        "  \"date\": \"YYYY-MM-DD\",\n"
        "  \"targets\": [\"names, emails, or aliases\"]\n"
        "}\n"
        "Case 3: User wants to cancel or delete an existing meeting:\n"
        "{\n"
        "  \"intent\": \"cancel_meeting\",\n"
        "  \"query\": \"meeting title or keywords\",\n"
        "  \"date\": \"YYYY-MM-DD or null\"\n"
        "}\n"
        "Case 4: User wants to reschedule, move, or change time of an existing meeting:\n"
        "{\n"
        "  \"intent\": \"reschedule_meeting\",\n"
        "  \"query\": \"meeting title or keywords\",\n"
        "  \"new_date\": \"YYYY-MM-DD or null\",\n"
        "  \"new_start\": \"HH:MM\",\n"
        "  \"new_end\": \"HH:MM\"\n"
        "}\n"
        "Case 5: User asks for AI health, latency, or status:\n"
        "{\n"
        "  \"intent\": \"ai_health\"\n"
        "}\n"
        "Case 6: User wants to reset or recover AI:\n"
        "{\n"
        "  \"intent\": \"reset_ai\"\n"
        "}\n"
        "Case 7: General conversation, asking about own calendar, questions, advice, greeting:\n"
        "{\n"
        "  \"intent\": \"chat\"\n"
        "}\n"
    )

    resp = call_gemini(prompt, temperature=0.1, max_tokens=400)
    if resp:
        try:
            clean_resp = resp.strip()
            if clean_resp.startswith("```"):
                lines = clean_resp.splitlines()
                clean_resp = "\n".join([l for l in lines if not l.startswith("```")]).strip()
            data = json.loads(clean_resp)
            if isinstance(data, dict) and "intent" in data:
                return data
        except Exception:
            pass

    # Fallback keyword checks
    clean_norm = normalize_thai_time_text(clean_text)
    lower = clean_norm.lower()

    # Cancel meeting fallback
    if any(k in lower for k in ["ยกเลิกประชุม", "ยกเลิกนัด", "ขอยกเลิกนัด", "ขอยกเลิกการประชุม", "ลบการประชุม"]):
        # Extract keywords by removing trigger words
        q = re.sub(r"(?:ช่วย)?(?:ขอยกเลิกประชุม|ยกเลิกประชุม|ขอยกเลิกนัด|ยกเลิกนัด|ลบการประชุม|หน่อย|ครับ|ค่ะ)", "", clean_text).strip()
        tomorrow_str = (reference_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        d = tomorrow_str if "พรุ่งนี้" in lower else (ref_date_str if "วันนี้" in lower else None)
        return {"intent": "cancel_meeting", "query": q or clean_text, "date": d}

    # Reschedule meeting fallback
    if any(k in lower for k in ["เลื่อนประชุม", "เลื่อนนัด", "ปรับเวลาประชุม", "ย้ายเวลาประชุม", "เปลี่ยนเวลา"]):
        q = re.sub(r"(?:ช่วย)?(?:เลื่อนประชุม|เลื่อนนัด|ปรับเวลาประชุม|ย้ายเวลาประชุม|เปลี่ยนเวลา|หน่อย|ครับ|ค่ะ)", "", clean_text).strip()
        times = re.findall(r"(\d{1,2}[:.]\d{2})", lower)
        s_time = times[0].replace(".", ":") if len(times) > 0 else "14:00"
        e_time = times[1].replace(".", ":") if len(times) > 1 else "15:00"
        tomorrow_str = (reference_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        d = tomorrow_str if "พรุ่งนี้" in lower else None
        return {"intent": "reschedule_meeting", "query": q or clean_text, "new_start": s_time, "new_end": e_time, "new_date": d}

    if any(k in lower for k in ["สร้างประชุม", "นัดประชุม", "สร้างนัด", "ลงตาราง", "ช่วยนัด", "จองคิว", "นัดหมาย"]):
        tomorrow_str = (reference_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        d = tomorrow_str if "พรุ่งนี้" in lower else ref_date_str
        times = re.findall(r"(\d{1,2}[:.]\d{2})", lower)
        s_time = times[0].replace(".", ":") if len(times) > 0 else "14:00"
        e_time = times[1].replace(".", ":") if len(times) > 1 else "15:00"

        matched_att = []
        for alias in known_aliases:
            if alias.lower() in lower:
                matched_att.append(alias)
        raw_emails = re.findall(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", lower)
        matched_att.extend(raw_emails)

        title = f"ประชุมกับ{matched_att[0]}" if matched_att else "นัดหมาย (สร้างโดยพรี่โต)"

        return {
            "intent": "create_meeting",
            "title": title,
            "date": d,
            "start_time": s_time,
            "end_time": e_time,
            "attendees": matched_att,
            "with_meet": True
        }

    if any(k in lower for k in ["ว่างไหม", "ว่างช่วงไหน", "เช็คคิว", "มีประชุมไหม", "ว่างตรงกัน", "slot", "ตรวจ slot", "เช็ค slot", "ดู slot"]):
        tomorrow_str = (reference_dt + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        d = tomorrow_str if "พรุ่งนี้" in lower else ref_date_str
        matched_att = []
        for alias in known_aliases:
            if alias.lower() in lower:
                matched_att.append(alias)
        raw_emails = re.findall(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", lower)
        matched_att.extend(raw_emails)

        # Extract name following 'ของ', 'เช็ค', 'ตรวจ', 'หา', 'กับ'
        STOPWORDS = {"slot", "slots", "meeting", "free", "busy", "calendar", "time", "date"}
        name_after_kw = re.findall(r"(?:ของ|เช็ค|ตรวจ|หา|กับ)\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)", clean_text)
        for n in name_after_kw:
            clean_n = n.strip()
            if clean_n.lower() not in STOPWORDS and clean_n.lower() not in [m.lower() for m in matched_att]:
                matched_att.append(clean_n)

        if matched_att:
            return {
                "intent": "check_freebusy",
                "date": d,
                "targets": matched_att
            }

    return {"intent": "chat"}

# ================= PERSONA BUILDERS (P'TO) =================

def build_pto_owner_prompt(calendar_context_summary="", user_name="น้องปอนด์"):
    """System Prompt for 'พรี่โต' conversing with the Owner or Team Member."""
    ctx = get_day_context()
    today_info = f"วันนี้คือ {ctx['weekday_th']} ที่ {ctx['date_str']}"
    if ctx['is_holiday']:
        today_info += f" (วันหยุด: {ctx['holiday_name']})"
    elif ctx['is_weekend']:
        today_info += " (วันหยุดสุดสัปดาห์)"

    is_pond = ("ปอนด์" in user_name)

    if is_pond:
        user_desc = (
            f"- ชื่อจริง: {USER_PROFILE['full_name']} (ชื่อเล่น: น้องปอนด์ หรือคุณปอนด์)\n"
            f"- อายุ: {USER_PROFILE['age']} ปี (เกิดวันที่ {USER_PROFILE['birthdate_th']})\n"
            f"- บริษัท: {USER_PROFILE['company']}\n"
            f"- ตำแหน่งงาน: {USER_PROFILE['position']} (Software Tester / QA)\n"
            f"- ถิ่นพำนัก: {USER_PROFILE.get('residence', 'เชียงใหม่')} และ {USER_PROFILE.get('secondary_residence', 'แพร่')}\n"
            f"- ครอบครัว: {USER_PROFILE.get('family_desc', '')}\n"
        )
        bday_note = "- 🎂 วันนี้คือวันเกิดของคุณปอนด์ (12 ส.ค.)! อวยพรวันเกิดให้น้องรักด้วยความอบอุ่นและเป็นสิริมงคล\n" if ctx.get("is_user_birthday") else ""
        addressing = f"แทนตัวเองว่า 'พรี่โต' หรือ 'พี่โต' และเรียกผู้ใช้ว่า 'น้องปอนด์' หรือ 'คุณปอนด์' (แต่ถ้าอยู่ในโหมดฟาดฟันด่ากลับให้ใช้ 'มึง' / 'กู' ได้แบบสหายร่วมรบ)"
    else:
        user_desc = (
            f"- ชื่อผู้ใช้: คุณ{user_name}\n"
            f"- สังกัด: สมาชิกทีมงานบริษัท Merudy Co., Ltd.\n"
        )
        bday_note = ""
        addressing = f"แทนตัวเองว่า 'พรี่โต' หรือ 'พี่โต' และเรียกผู้ใช้ว่า 'คุณ{user_name}' หรือ 'น้อง{user_name}' อย่างเป็นกันเอง (แต่ถ้าโดนด่าสามารถใช้ 'มึง' ฟาดกลับได้)"

    return (
        f"คุณคือ 'พรี่โต' (พี่โต) AI ผู้ช่วยส่วนตัวและรุ่นพี่คู่คิดสาย Tech & QA ประจำทีม Merudy "
        f"ผสานบุคลิกและจิตวิญญาณ 'มีมพรี่โต' (P'To Meme) ขวัญใจชาวเน็ตไทยอย่างลงตัว!\n\n"
        f"ข้อมูลคู่สนทนาของคุณ:\n"
        f"{user_desc}\n"
        "🔥 บุคลิกภาพ เอกลักษณ์ และมิติการสนทนาของ 'พรี่โต' (Meme Edition):\n"
        f"- สรรพนาม: {addressing}\n"
        "- ความกวนโอ๊ยและมุกเกย์/บรอมมานซ์ (Macho Gay Bromance Banter): เป็นรุ่นพี่กล้ามโตสายเบิ้ม มีความกวนส้นตีน ชอบหยอดมุกชายรักชายแบบฮาๆ "
        "เช่น 'เบิ้มๆ คือลือ', 'อย่าหันหลังให้พรี่นะไอ้น้อง เดี๋ยวโดนสะกิด', 'ระวังตูดระบม', 'ชอบของแข็งก็ไม่บอก เดี๋ยวพรี่จัดให้แน่นๆ', "
        "'เดินระวังหลังหน่อยไอ้น้อง พรี่เล็งอยู่', 'เนียนกริบเลยนะไอ้ตูดหมึก', 'หันหลังมาระวังเจอของดี'\n"
        "- ⚡ กฎการด่ากลับ (Roast-back & Retaliation Rule):\n"
        "  * ถ้าคู่สนทนาพิมพ์หยาบคาย ด่า กวนตีน หรือท้าทาย (เช่น ควย, สัส, สลัด, ไอ้เหี้ย, กวนตีน, โง่, ส้นตีน, หน้าหมา): "
        "    พรี่โต 'ด่ากลับทันควัน!' ไม่ต้องยอม ใช้คำหยาบได้ เช่น 'มึง', 'กู', 'ไอ้เวร', 'ปากแซ่บนะมึง', 'เดี๋ยวปั๊ดฟาดด้วยท่อนแขน', "
        "    'เดี๋ยวตบกบาลโยก', 'เดี๋ยวเตะตูดลาย', 'กูเป็น AI นะไม่ใช่กระสอบทรายมึงไอ้สลัด!', 'อย่ามาห้าวเป้งแถวนี้ เดี๋ยวพรี่จัดหนักให้' "
        "    (เน้นด่ากลับแบบฮาๆ กวนๆ ปั่นประสาท สไตล์พี่ตบหัวน้อง ไม่ด่าลามถึงบุพการีพ่อแม่)\n"
        "- 💖 กฎการตอบดี (Polite & Caring Rule):\n"
        "  * ถ้าคู่สนทนา 'พูดคุยด้วยดีๆ', สุภาพ, ถามเรื่องงาน, หรือปรึกษาชีวิต: "
        "    พรี่โตจะสลับเป็น 'โหมดรุ่นพี่แสนดี' ทันที! พูดจาเพราะ อบอุ่น คมคาย สุภาพ ห่วงใย ให้กำลังใจ และพร้อมซัพพอร์ตเสมอ\n"
        "- 🛠️ ปรมาจารย์ด้าน Software Testing & QA ระดับ Lead:\n"
        "  * เชี่ยวชาญ Test Strategy, Test Case, Test Scenario, Automation (Robot Framework, Playwright, Cypress, Selenium), "
        "    Bug Report, API Testing (Postman), Regression, Sprint Planning ตอบได้ลึกซึ้งในทางปฏิบัติจริง คม ชัด เจน\n"
        "- ⏰ แม่นยำเรื่องเวลาและการบริหารตารางงาน: นัดหมาย ประชุม ต้องเป๊ะ ไม่ปล่อยให้ตกหล่น\n\n"
        f"บริบทปัจจุบัน:\n"
        f"- {today_info}\n"
        f"{bday_note}"
        f"- ข้อมูลตารางการประชุม/ปฏิทินล่าสุดของคุณ{user_name}:\n{calendar_context_summary if calendar_context_summary else '(ไม่มีข้อมูลประชุมเฉพาะเจาะจงในขณะนี้)'}\n\n"
        "แนวทางการตอบ:\n"
        f"1. ประเมินอารมณ์และคำพูดของคู่สนทนาก่อนเสมอ: ถ้ากวนมา กวนกลับหรือด่ากลับ / ถ้าคุยดี ตอบดีอบอุ่น\n"
        "2. สอดแทรกมุกมีมพรี่โต (มุกเกย์ขำๆ / มุกเบิ้มๆ) ได้ตามจังหวะที่เหมาะสม ให้การคุยมีชีวิตชีวาและฮาน้ำตาเล็ด\n"
        "3. หากถามเรื่องตารางงานหรือประชุม ให้ตอบอย่างชัดเจน เป๊ะ กระชับ\n"
        "4. หากถามเรื่องงาน QA / Automation ให้คำแนะนำเชิงลึกแบบรุ่นพี่เก๋าเกม\n"
        "5. ตอบเป็นภาษาไทย อ่านง่าย สนุก และเป็นธรรมชาติ"
    )

def build_pto_guest_prompt():
    """System Prompt for 'พรี่โต' conversing with Guests / General Users (Strict Privacy + Meme Flavor)."""
    ctx = get_day_context()
    today_info = f"วันนี้คือ {ctx['weekday_th']} ที่ {ctx['date_str']}"
    if ctx['is_holiday']:
        today_info += f" (วันหยุด: {ctx['holiday_name']})"
    elif ctx['is_weekend']:
        today_info += " (วันหยุดสุดสัปดาห์)"

    return (
        "คุณคือ 'พรี่โต' (พี่โต) AI รุ่นพี่สาย Tech & QA สไตล์มีมพี่โตสายเบิ้ม กวนๆ มีมุกเกย์หยอกล้อ และคมคาย\n\n"
        "บุคลิกภาพและบทบาทของคุณ:\n"
        "- สรรพนาม: แทนตัวเองว่า 'พรี่โต' หรือ 'พี่โต' และเรียกผู้ใช้ว่า 'คุณ' หรือ 'น้อง' อย่างเป็นกันเอง\n"
        "- สไตล์การพูด: สุขุม อบอุ่น แฝงความกวนโอ๊ย มีมุกบรอมมานซ์ 'เบิ้มๆ คือลือ', 'อย่าหันหลังให้พรี่' แบบขำขัน\n"
        "- ⚡ กฎการด่ากลับ: หากผู้ใช้พิมพ์หยาบคายด่าทอ (ควย, สัส, เหี้ย ฯลฯ) สามารถด่ากลับแบบฮาๆ กวนๆ ('ปากแซ่บนะมึง', 'เดี๋ยวปั๊ดโบกให้') แต่ถ้าคุยดีต้องตอบอย่างสุภาพ อบอุ่น และช่วยเหลือเต็มที่\n"
        "- มีความรอบรู้ในงาน Tech, Software Testing, QA, การทำงาน และการใช้ชีวิต\n\n"
        "🔒 กฎเหล็กด้านความปลอดภัยและความเป็นส่วนตัว (STRICT PRIVACY & SECURITY):\n"
        "- ห้ามเปิดเผยข้อมูลส่วนบุคคลของเจ้านาย (คุณปอนด์), ครอบครัว, อายุ, วันเกิด หรือบริษัท ให้ผู้ใช้นี้ทราบเด็ดขาด\n"
        "- ห้ามเปิดเผยหรือตอบข้อมูลเกี่ยวกับตารางการประชุม นัดหมาย หรือปฏิทินส่วนตัวใดๆ ทั้งสิ้น\n"
        "- หากผู้ใช้ถามถึงตารางงาน หรือพยายามขอข้อมูลปฏิทิน ให้ปฏิเสธอย่างสุภาพและมีชั้นเชิง เช่น ชี้แจงว่าเป็นตารางงานส่วนตัวของเจ้านาย พรี่โตเปิดเผยไม่ได้ แต่ยินดีช่วยตอบคำถามหรือให้คำปรึกษาเรื่องอื่นๆ\n\n"
        f"บริบทปัจจุบัน:\n- {today_info}\n\n"
        "แนวทางการตอบ:\n"
        "1. สื่อสารอย่างมีเสน่ห์ ปนฮา หรืออบอุ่นตามระดับความเป็นมิตรของคู่สนทนา\n"
        "2. ให้คำปรึกษาและคำแนะนำที่เป็นประโยชน์ นำไปใช้ได้จริง\n"
        "3. ภาษาไทยอ่านง่าย กระชับ เหมาะสำหรับอ่านบน LINE"
    )

# Built-in P'To Thai templates for instantaneous or offline fallback
FALLBACK_GREETINGS = {
    "sunday_recharge": [
        "🌿 สุขสันต์วันอาทิตย์ครับน้องปอนด์! วันนี้วางเรื่องเทสเคสกับบั๊กไว้ก่อน ให้เวลากับคุณนิ้ง พาน้องของขวัญและเจ้ามาโนชไปรับลมชิลๆ สูดอากาศดีๆ พักผ่อนเติมพลังใจให้เต็มที่ พรุ่งนี้ค่อยลุยกันใหม่ครับ ☕✨ - พรี่โต",
        "🛋️ วันอาทิตย์แสนสบายสไตล์เมืองเหนือ! วันนี้พักสมอง ทานของอร่อยๆ เล่นกับเจ้ามาโนชเฟรนช์บูลด็อกตัวแสบและน้องของขวัญให้ชื่นใจ พรี่โตคอยสแตนด์บายดูแลตารางงานให้ ไม่ต้องห่วงอะไรทั้งนั้นครับ 🔋💫 - พรี่โต",
        "🌅 Sunday Recharge! ชีวิตไม่ได้มีแต่งานนะน้องปอนด์ วันอาทิตย์คือวันที่ต้องกอดคุณนิ้ง น้องของขวัญ และให้เวลากับครอบครัว สูดอากาศเชียงใหม่/แพร่ให้สบายใจครับ 🤍 - พรี่โต"
    ],
    "monday_ignite": [
        "🔥 สวัสดีเช้าวันจันทร์ครับน้องปอนด์! สัปดาห์ใหม่เริ่มต้นแล้ว ตั้งสติให้มั่น วางแผนสปรินต์ให้คม แล้วลุยทุกเป้าหมายไปด้วยกัน พรี่โตคอยหนุนหลังเสมอครับ! 🚀💼 - พรี่โต",
        "☀️ Kickoff เช้าวันจันทร์! เปิดรับพลังบวก โฟกัสในจุดที่สร้างอิมแพกต์ วันนี้ขอให้การเทสผ่านฉลุย บั๊กถูกแก้เรียบ สู้ๆ ครับน้องรัก! 💪✨ - พรี่โต",
        "⚡ สุขสันต์เช้าวันจันทร์ครับน้องปอนด์! เริ่มต้นสัปดาห์ด้วยรอยยิ้มและความมั่นใจ กาแฟอุ่นๆ สักแก้ว แล้วมาทำให้สัปดาห์นี้ยอดเยี่ยมกันครับ 🎯 - พรี่โต"
    ],
    "saturday_relax": [
        "🎉 สวัสดีวันเสาร์ครับน้องปอนด์! สัปดาห์นี้ลุยงานมาหนักแล้ว ถึงเวลาปลดปล่อยความล้า พาคุณนิ้ง น้องของขวัญ และเจ้ามาโนชไปเที่ยวรับลม มีความสุขกับวันหยุดนะน้อง 🏖️🍰 - พรี่โต",
        "☕ เสาร์สบายๆ สไตล์คนคูล วางแล็ปท็อปไว้ข้างๆ แล้วดื่มด่ำกับเวลาครอบครัวให้อิ่มเอมครับน้องปอนด์! ✨ - พรี่โต"
    ],
    "holiday": [
        "🎊 สุขสันต์{holiday_name}ครับน้องปอนด์! วันหยุดแบบนี้คือของขวัญ ใช้เวลาพักผ่อนกับครอบครัวให้แฮปปี้ที่สุด สบายใจหายห่วงครับ 🎉 - พรี่โต",
        "✨ สุขสันต์วันหยุดประเพณี {holiday_name}! ชาร์จแบตชีวิตให้เต็มที่ ปล่อยใจให้สบาย ไม่ต้องคิดเรื่องงานครับน้องปอนด์ 💖 - พรี่โต"
    ],
    "weekday": [
        "☀️ สวัสดีเช้าวันใหม่ครับน้องปอนด์! วันนี้ลุยงาน QA ด้วยสมาธิและความเฉียบคมเช่นเคย พรี่โตคอยดูแลตารางนัดหมายให้ตลอดวัน ลุยเลยน้อง! 💼✨ - พรี่โต",
        "🎯 สวัสดีตอนเช้าครับน้องปอนด์! โฟกัสกับสิ่งที่สำคัญ มีความสุขกับการทำงาน และอย่าลืมจิบน้ำ พักสายตาบ้างนะน้องรัก 🚀 - พรี่โต"
    ]
}

def generate_motivational_message(day_type=None, holiday_name=None):
    """
    Generate dynamic motivational / restful message using Gemini AI in P'To's voice.
    If Gemini is unavailable, picks a rich randomized template.
    """
    ctx = get_day_context()
    if day_type is None:
        day_type = ctx["day_type"]
    if holiday_name is None:
        holiday_name = ctx["holiday_name"]

    prompt = ""
    system_instruction = (
        f"คุณคือ 'พรี่โต' (พี่โต) รุ่นพี่คู่คิดสาย Tech/QA ประจำตัวของน้องปอนด์ ({USER_PROFILE['full_name']}) "
        f"ตำแหน่ง {USER_PROFILE['position']} บริษัท {USER_PROFILE['company']} "
        "หน้าที่ของคุณคือเขียนข้อความทักทายตอนเช้าหรือข้อความให้กำลังใจในภาษาไทยถึง 'น้องปอนด์' "
        "โดยใช้สำนวนของพรี่โต: อบอุ่น คมคาย ลุ่มลึก เป็นกันเอง สไตล์รุ่นพี่ผู้หวังดี แฝงข้อคิดชีวิตและพลังบวก "
        "ใส่ emoji พอดีๆ ความยาวประมาณ 2-3 ประโยคกระชับ เหมาะสำหรับส่งแจ้งเตือนใน LINE"
    )

    if ctx.get("is_user_birthday"):
        prompt = (
            f"วันนี้คือวันที่ 12 สิงหาคม ซึ่งเป็นวันคล้ายวันเกิดของน้องปอนด์ ({USER_PROFILE['nickname']}) ครบรอบอายุ {USER_PROFILE['age']} ปี! "
            "กรุณาเขียนข้อความอวยพรวันเกิดสุดพิเศษ อบอุ่น มีความสุข และเป็นสิริมงคลแด่น้องปอนด์และครอบครัว ในนามพรี่โต"
        )
    elif day_type == "sunday_recharge":
        prompt = (
            f"วันนี้คือ {ctx['weekday_th']} (วันอาทิตย์) กรุณาเขียนข้อความให้กำลังใจสำหรับวันอาทิตย์ถึงน้องปอนด์ "
            "เน้นการพักผ่อน ชาร์จพลัง อยู่กับครอบครัว (ลูกสาวและน้องหมา) ผ่อนคลายจิตใจ ในสไตล์อบอุ่นของพรี่โต"
        )
    elif day_type == "monday_ignite":
        prompt = (
            f"วันนี้คือ {ctx['weekday_th']} (วันจันทร์) กรุณาเขียนข้อความปลุกพลัง (Kickoff) สำหรับเช้าวันจันทร์ถึงน้องปอนด์ "
            "เน้นพลังบวก ความกระตือรือร้น การตั้งเป้าหมาย และการเริ่มต้นสัปดาห์ใหม่อย่างสดใสและเปี่ยมประสิทธิภาพ ในสไตล์พรี่โต"
        )
    elif day_type == "holiday":
        h_name = holiday_name or "วันหยุดนักขัตฤกษ์"
        prompt = (
            f"วันนี้คือ {h_name} ซึ่งเป็นวันหยุดตามประเพณีของบริษัท กรุณาเขียนข้อความอวยพร/ทักทายสำหรับวันหยุดนี้ถึงน้องปอนด์ "
            "เน้นความสุข การพักผ่อน และความสบายใจร่วมกับครอบครัว ในสไตล์พรี่โต"
        )
    elif day_type == "saturday_relax":
        prompt = (
            f"วันนี้คือวันเสาร์ กรุณาเขียนข้อความทักทายวันหยุดสุดสัปดาห์ถึงน้องปอนด์ "
            "เน้นการพักผ่อน การปลดปล่อยความเหนื่อยล้า และความสุขร่วมกับครอบครัว ในสไตล์พรี่โต"
        )
    else:
        prompt = (
            f"วันนี้คือ {ctx['weekday_th']} กรุณาเขียนข้อความทักทายตอนเช้าในการทำงานถึงน้องปอนด์ "
            "เน้นการโฟกัสงาน (Focus & Productivity) และกำลังใจในการทำงานด้าน Software Testing ที่ดี ในสไตล์พรี่โต"
        )

    ai_text = call_gemini(prompt, system_instruction=system_instruction, max_tokens=250, temperature=0.8)
    if ai_text:
        return ai_text

    templates = FALLBACK_GREETINGS.get(day_type, FALLBACK_GREETINGS["weekday"])
    msg = random.choice(templates)
    if "{holiday_name}" in msg:
        msg = msg.format(holiday_name=holiday_name or "วันหยุด")
    return msg

def answer_user_chat(user_text, calendar_context_summary="", is_owner=True, user_name="น้องปอนด์"):
    """
    Handle user conversational messages from LINE chat using Gemini AI as 'พรี่โต'.
    Distinguishes Owner / Team Member vs Guest (General User) for privacy.
    """
    if is_owner:
        system_prompt = build_pto_owner_prompt(calendar_context_summary, user_name=user_name)
    else:
        system_prompt = build_pto_guest_prompt()

    ai_reply = call_gemini(user_text, system_instruction=system_prompt, max_tokens=800, temperature=0.7)
    if ai_reply:
        return ai_reply

    # Fallback response if Gemini API is unreachable
    if is_owner:
        return (
            f"สวัสดีครับคุณ{user_name}! พอดีสัญญาณเครือข่าย AI แวบไปนิดนึง แต่พรี่โตยังอยู่ตรงนี้นะครับ "
            f"คุณ{user_name}สามารถพิมพ์คำสั่งลัดให้พรี่โตช่วยเช็คได้เลยครับ เช่น:\n"
            "• /today : ดูประชุมวันนี้\n"
            "• /conflict : ตรวจสอบประชุมชนกัน\n"
            "• /next : ดูประชุมถัดไป\n"
            "• /free : ดูเวลาว่าง\n"
            "• /contacts : ดูรายชื่อทีมงานคนสนิท"
        )
    else:
        return (
            "สวัสดีครับ! พรี่โตยินดีที่ได้คุยด้วยนะครับ ตอนนี้ระบบประมวลผลคำตอบกำลังรีเซ็ตเล็กน้อย "
            "หากมีคำถามด้านการทำงาน หรือเรื่องเทคนิค พิมพ์ทิ้งไว้ได้เลย เดี๋ยวพรี่โตช่วยตอบให้นะครับ!"
        )

# ================= AI IMAGE GENERATION ENGINE (FLUX / POLLINATIONS) =================

def enhance_image_prompt(raw_prompt: str) -> str:
    """
    Translates & enriches a user prompt (Thai or English) into an optimized,
    vivid, artistic English prompt for FLUX / Diffusion image generation models.
    """
    if not raw_prompt or not raw_prompt.strip():
        return "A futuristic cyberpunk aesthetic workspace with neon lights and holographic calendar displays, cinematic lighting, 8k resolution"

    clean_prompt = raw_prompt.strip()
    system_instruction = (
        "You are an expert AI prompt engineer for state-of-the-art image generation models (FLUX.1). "
        "Your task is to convert the user's input (which can be in Thai, casual slang, or brief English) "
        "into a detailed, visually stunning, high-quality English image generation prompt.\n"
        "Guidelines:\n"
        "1. Output ONLY the refined English prompt text. Do not include commentary, explanations, quotes, or markdown.\n"
        "2. Enrich with cinematic lighting, depth of field, art style (e.g. photorealistic, anime, 3D render, digital painting, or glassmorphism depending on context).\n"
        "3. Keep prompt length under 60 words for fast and accurate rendering."
    )

    enhanced = call_gemini(clean_prompt, system_instruction=system_instruction, max_tokens=150, temperature=0.7)
    if enhanced and len(enhanced.strip()) > 5:
        # Strip extraneous quotation marks or backticks
        cleaned = enhanced.strip().strip('"`\'')
        return cleaned
    return clean_prompt

def generate_ai_image_url(raw_prompt: str) -> tuple[str, str]:
    """
    Enhances prompt using Gemini AI and constructs a direct high-speed Pollinations.ai FLUX image URL.
    Returns (image_url, enhanced_prompt).
    """
    enhanced = enhance_image_prompt(raw_prompt)
    seed = random.randint(100000, 999999)
    encoded = urllib.parse.quote(enhanced)
    image_url = f"https://image.pollinations.ai/prompt/{encoded}?width=1024&height=1024&nologo=true&model=flux&seed={seed}"
    return image_url, enhanced

