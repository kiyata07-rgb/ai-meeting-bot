import datetime
import requests
import os.path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

LINE_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")
USER_ID = os.getenv("LINE_USER_ID", "")

SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events"
]

# =========================
# LINE SEND
# =========================

def send_line(message):

    url = "https://api.line.me/v2/bot/message/push"

    headers = {
        "Authorization": f"Bearer {LINE_TOKEN}",
        "Content-Type": "application/json"
    }

    body = {
        "to": USER_ID,
        "messages": [
            {
                "type": "text",
                "text": message
            }
        ]
    }

    response = requests.post(url, headers=headers, json=body)

    if response.status_code != 200:

        print(f"Failed to send LINE message: {response.text}")

    else:

        print("LINE message sent successfully.")

# =========================
# GOOGLE AUTH
# =========================

def get_calendar_service():

    creds = None
    script_dir = os.path.dirname(os.path.abspath(__file__))
    token_path = os.path.join(script_dir, "token.json")
    creds_path = os.path.join(script_dir, "credentials.json")

    if os.path.exists(token_path):
        creds = Credentials.from_authorized_user_file(token_path, SCOPES)

    if not creds or not creds.valid:

        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())

        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                creds_path, SCOPES
            )
            creds = flow.run_local_server(port=0)

        with open(token_path, "w") as token:
            token.write(creds.to_json())

    service = build("calendar", "v3", credentials=creds)

    return service

# =========================
# GET EVENTS TODAY
# =========================

def get_today_events(service):

    start = datetime.datetime.combine(
        datetime.date.today(),
        datetime.time.min
    ).isoformat() + "+07:00"

    end = datetime.datetime.combine(
        datetime.date.today(),
        datetime.time.max
    ).isoformat() + "+07:00"

    events_result = service.events().list(
        calendarId="primary",
        timeMin=start,
        timeMax=end,
        singleEvents=True,
        orderBy="startTime"
    ).execute()

    return events_result.get("items", [])

# =========================
# FORMAT MESSAGE
# =========================

def build_message(events):

    if not events:
        return "วันนี้ไม่มีประชุม"

    msg = "ประชุมวันนี้\n"

    for event in events:

        start = event["start"].get("dateTime", event["start"].get("date"))

        time = start[11:16] if "T" in start else "All Day"

        title = event.get("summary", "No Title")

        msg += f"\n{time}  {title}"

    return msg

# =========================
# MAIN
# =========================

def main():

    send_line("ทดสอบแจ้งเตือนประชุม")

    service = get_calendar_service()

    events = get_today_events(service)

    message = build_message(events)

    send_line(message)

    print("Send complete")


if __name__ == "__main__":
    main()