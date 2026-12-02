# 📅 AI Meeting Bot & Calendar Assistant

An intelligent, multi-channel meeting assistant that integrates **Google Calendar**, **Google Gemini AI**, **LINE Messaging API**, **Telegram Bot**, and a **Flask Web Dashboard**. Designed to automate meeting reminders, natural-language scheduling, availability checks, visual daily agenda cards, and team notifications.

---

## ✨ Key Features

- **Real-Time Google Calendar Sync & Push Webhooks**
  - Uses Google Calendar Watch API (`/google/webhook`) for instant change detection (new, rescheduled, or cancelled meetings) with an automatic polling fallback.
  - Supports **Cloudflare Tunnel** (`cloudflared`) for local development and **Railway** (`PUBLIC_URL` / `RAILWAY_PUBLIC_DOMAIN`) for cloud deployment.
- **Natural Language Scheduling & AI Assistant (Google Gemini)**
  - Parses conversational meeting creation requests, attendee resolution (`contacts.json`), and Free/Busy availability checks (`ai_helper.py`).
  - Built-in AI telemetry tracking (call counts, latency, 429 rate-limit auto-cooldown) and strict **Owner vs. Guest** privacy separation.
  - Supports **Telegram Voice Note** commands via Gemini speech-to-text.
- **Multi-Channel Notifications (LINE & Telegram)**
  - **LINE Messaging API:** Rich interactive Flex Messages for meeting reminders, batch cancellations, RSVP confirmation pages, and Rich Menu shortcuts.
  - **Telegram Bot:** Inline keyboards, daily/weekly agenda commands, and **Silent Mode** (auto-mute during off-hours or manual toggle).
  - **Watchdog Monitor:** Dedicated health & quota alert channel for bot uptime and API usage monitoring.
- **Visual Infographic Card Generator**
  - Generates 1080×1350 glassmorphism-styled PNG agenda and evening wrap-up cards using **Pillow (PIL)** and bundled Thai/English fonts (`card_generator.py`).
- **Web Dashboard & User Management**
  - Flask-based admin dashboard (`dashboard.py`) with authentication, holiday calendar awareness (`company_holidays.json`), bot health telemetry, and **PostgreSQL / SQLite** dual-backend support (`db.py`).

---

## 🏗️ Architecture

```mermaid
flowchart LR
    GC["Google Calendar API\n(Events & Push Watch)"] <-->|"Webhook / Polling"| MON["Meeting Monitor\n(meeting_monitor.py)"]
    MON <-->|"NLP & Voice STT"| AI["Gemini AI Helper\n(ai_helper.py)"]
    MON -->|"Infographic PNG"| PIL["Card Generator\n(card_generator.py)"]
    MON <-->|"PostgreSQL / SQLite"| DB["Database Layer\n(db.py)"]
    MON -->|"Flex Messages & RSVP"| LINE["LINE Messaging API"]
    MON <-->|"Commands & Alerts"| TG["Telegram Bot\n(telegram_bot.py)"]
    MON <-->|"Admin UI & API"| WEB["Flask Dashboard\n(dashboard.py)"]
```

---

## 🛠️ Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend & Web** | Python 3.12, Flask 3, Gunicorn / Procfile (Railway) |
| **AI & NLP** | Google Gemini API (Intent Parsing, Free/Busy NLP, Voice STT) |
| **Messaging** | LINE Messaging API (Flex Messages, Rich Menu), Telegram Bot API |
| **Calendar & Auth** | Google Calendar API v3, OAuth 2.0 (`google-auth-oauthlib`) |
| **Database** | PostgreSQL (`psycopg2-binary`) with automatic SQLite fallback |
| **Graphics** | Pillow (PIL) for dynamic 1080×1350 agenda card rendering |
| **Testing** | `pytest` & `unittest` (mocked APIs, zero external side effects) |

---

## 📁 Project Structure

```text
├── app.py                        # Main entry point (tunnel/webhook setup + Flask + monitor)
├── meeting_monitor.py            # Core calendar polling, webhook handling & notification engine
├── dashboard.py                  # Flask web dashboard, LINE/Telegram/Google webhooks & REST APIs
├── ai_helper.py                  # Google Gemini AI integration, NLP parsing & telemetry
├── telegram_bot.py               # Telegram Bot API client, keyboards & Silent Mode
├── card_generator.py             # Pillow glassmorphism infographic card generator
├── db.py                         # PostgreSQL / SQLite abstraction & user management
├── setup_google_auth.py          # Interactive Google OAuth 2.0 token generator
├── setup_rich_menus.py           # LINE Rich Menu builder & deployer
├── contacts.example.json         # Sample contact alias directory
├── company_holidays.json         # Company & public holiday calendar config
├── .env.example                  # Environment variable template
├── requirements.txt              # Python dependencies
└── test_meeting_system.py        # Automated unit & integration tests
```

---

## 🚀 Getting Started

### 1. Clone & Install Dependencies

```bash
git clone <your-repo-url>
cd meeting-bot
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure Environment & Contacts

```bash
cp .env.example .env
cp contacts.example.json contacts.json
```

Fill in `.env` with your credentials:
- `LINE_CHANNEL_ACCESS_TOKEN` & `LINE_USER_ID`
- `GEMINI_API_KEY`
- `TELEGRAM_BOT_TOKEN` & `TELEGRAM_ADMIN_CHAT_ID` (optional)
- `DATABASE_URL` (optional; defaults to local SQLite if omitted)

Place your Google OAuth `credentials.json` in the project root and run:

```bash
python setup_google_auth.py
```

### 3. Run the Application

```bash
python app.py
```

---

## 🧪 Running Tests

All external APIs (LINE, Telegram, Google Calendar, Gemini) are mocked in the test suite so tests run offline without sending real notifications:

```bash
python -m pytest test_meeting_system.py -v
```
