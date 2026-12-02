"""
setup_google_auth.py
Clean OAuth local server on port 8088.
"""
import os
import sys
import shutil
import subprocess
import http.server
import urllib.parse
from google_auth_oauthlib.flow import InstalledAppFlow

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(BASE_DIR, "token.json")
BACKUP_FILE = os.path.join(BASE_DIR, "token.json.bak")
CREDS_FILE = os.path.join(BASE_DIR, "credentials.json")

SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events"
]

# 1. Backup old token if it exists
if os.path.exists(TOKEN_FILE):
    shutil.copyfile(TOKEN_FILE, BACKUP_FILE)
    os.remove(TOKEN_FILE)
    print(f"[*] Backed up old token to {BACKUP_FILE} and removed token.json", flush=True)

PORT = 8088
REDIRECT_URI = f"http://localhost:{PORT}/"

flow = InstalledAppFlow.from_client_secrets_file(CREDS_FILE, SCOPES)
flow.redirect_uri = REDIRECT_URI

auth_url, state = flow.authorization_url(access_type="offline", prompt="consent")

print("\n" + "=" * 70, flush=True)
print("GOOGLE AUTHENTICATION LINK:", flush=True)
print(auth_url, flush=True)
print("=" * 70 + "\n", flush=True)

# Launch Edge via PowerShell
try:
    print("[*] Launching Microsoft Edge...", flush=True)
    subprocess.Popen(["powershell", "-Command", f'Start-Process msedge "{auth_url}"'])
except Exception as e:
    print(f"[-] Could not launch Edge: {e}", flush=True)

auth_code = None
server_error = None

class OAuthHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        global auth_code, server_error
        parsed_url = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed_url.query)

        if "code" in params:
            auth_code = params["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            html = """
            <!DOCTYPE html>
            <html>
            <head><meta charset="utf-8"><title>Authentication Successful</title></head>
            <body style="font-family: sans-serif; text-align: center; padding-top: 50px;">
                <h1 style="color: #2e7d32;">Authentication Successful!</h1>
                <p style="font-size: 18px;">ระบบได้รับสิทธิ์เรียบร้อยแล้วครับ คุณปอนด์สามารถปิดหน้านี้และกลับไปใช้งานบอทได้เลยครับ</p>
            </body>
            </html>
            """
            self.wfile.write(html.encode("utf-8"))
        else:
            err = params.get("error", ["Unknown error"])[0]
            server_error = err
            self.send_response(400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"Authentication failed: {err}".encode("utf-8"))

    def log_message(self, format, *args):
        pass

httpd = http.server.HTTPServer(("localhost", PORT), OAuthHandler)
print(f"[*] Waiting for authorization callback on {REDIRECT_URI} ...", flush=True)

while auth_code is None and server_error is None:
    httpd.handle_request()

httpd.server_close()

if auth_code:
    print("[*] Authorization code received! Exchanging for token...", flush=True)
    flow.fetch_token(code=auth_code)
    creds = flow.credentials
    with open(TOKEN_FILE, "w") as f:
        f.write(creds.to_json())
    print("\n[SUCCESS] New Google OAuth credentials obtained and saved to token.json!", flush=True)
    from googleapiclient.discovery import build
    service = build("calendar", "v3", credentials=creds)
    events = service.events().list(calendarId="primary", maxResults=1).execute()
    print("[SUCCESS] Verified Google Calendar API connection with calendar.events scope.", flush=True)
else:
    print(f"\n[ERROR] OAuth failed: {server_error}", flush=True)
    if os.path.exists(BACKUP_FILE) and not os.path.exists(TOKEN_FILE):
        shutil.copyfile(BACKUP_FILE, TOKEN_FILE)
        print("[*] Restored previous token.json from backup.", flush=True)
    sys.exit(1)
