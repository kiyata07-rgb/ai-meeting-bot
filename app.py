import sys
import os
import time
import threading
import subprocess
import re
import atexit
import webbrowser
from dotenv import load_dotenv

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(os.path.join(BASE_DIR, ".env"))

import meeting_monitor
import dashboard

tunnel_proc = None

def cleanup():
    """Cleanup tunnel subprocess and unregister Google watch channel."""
    global tunnel_proc
    try:
        meeting_monitor.stop_google_watch()
    except Exception:
        pass
    if tunnel_proc:
        try:
            tunnel_proc.terminate()
            tunnel_proc.wait(timeout=2)
        except Exception:
            pass

atexit.register(cleanup)

def start_tunnel_and_watch(port):
    """Start Cloudflare Tunnel (local) or link Google Calendar Webhook (cloud/Railway)."""
    global tunnel_proc

    # 1. Cloud / Railway Detection:
    # If PUBLIC_URL or RAILWAY_PUBLIC_DOMAIN is provided, use it directly without cloudflared!
    public_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN")
    public_url = os.getenv("PUBLIC_URL") or (f"https://{public_domain}" if public_domain else None)

    if public_url:
        public_url = public_url.rstrip("/")
        print(f"[⚡] Running in Cloud / Railway environment with public URL: {public_url}")
        ok = meeting_monitor.setup_google_watch(public_url)
        if ok:
            print(f"[⚡] Real-time Push Trigger CONNECTED to Google Calendar!")
            print(f"    Google Push Webhook: {public_url}/google/webhook")
            print(f"    LINE Webhook URL:    {public_url}/webhook")
        else:
            print("[-] Failed to register Google watch channel, running fallback polling.")

        # Register Telegram Webhook if Telegram Bot is enabled
        try:
            import telegram_bot
            if telegram_bot.is_telegram_enabled():
                tg_ok = telegram_bot.set_telegram_webhook(f"{public_url}/telegram/webhook")
                if tg_ok:
                    print(f"    Telegram Webhook:    {public_url}/telegram/webhook [ACTIVE]")
                telegram_bot.set_chat_menu_button(web_app_url=public_url)
        except Exception as e:
            print(f"[-] Telegram webhook setup error: {e}")
        return

    # 2. Local Windows fallback using cloudflared.exe
    cloudflared_bin = os.path.join(BASE_DIR, "cloudflared.exe")
    if not os.path.exists(cloudflared_bin) and hasattr(sys, "_MEIPASS"):
        alt_bin = os.path.join(sys._MEIPASS, "cloudflared.exe")
        if os.path.exists(alt_bin):
            cloudflared_bin = alt_bin

    if not os.path.exists(cloudflared_bin):
        print("[-] cloudflared.exe not found and no PUBLIC_URL configured. Running with 10s polling heartbeat.")
        return

    print("[*] Starting Cloudflare Tunnel for real-time Google Calendar webhook...")
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        tunnel_proc = subprocess.Popen(
            [cloudflared_bin, "tunnel", "--url", f"http://localhost:{port}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            creationflags=creationflags
        )

        tunnel_url = None
        start_time = time.time()
        for line in tunnel_proc.stdout:
            m = re.search(r"(https://[a-zA-Z0-9-]+\.trycloudflare\.com)", line)
            if m:
                tunnel_url = m.group(1)
                break
            if time.time() - start_time > 15:
                break

        if tunnel_url:
            print(f"[⚡] Cloudflare Tunnel active: {tunnel_url}")
            ok = meeting_monitor.setup_google_watch(tunnel_url)
            if ok:
                print(f"[⚡] Real-time Push Trigger CONNECTED to Google Calendar!")
                print(f"    Webhook URL: {tunnel_url}/google/webhook")
            else:
                print("[-] Failed to register Google watch channel, running fallback polling.")

            # Keep reading stdout in background thread so buffer never blocks
            def drain():
                try:
                    for _ in tunnel_proc.stdout:
                        pass
                except Exception:
                    pass
            threading.Thread(target=drain, daemon=True).start()
        else:
            print("[-] Could not obtain Cloudflare Tunnel URL within 15s. Running fallback polling.")
    except Exception as e:
        print(f"[-] Tunnel error: {e}. Running fallback polling.")

def main():
    print("=" * 60)
    print("      MEETING BOT & INTELLIGENCE DASHBOARD")
    print("=" * 60)
    port = int(os.getenv("PORT", os.getenv("DASHBOARD_PORT", "5000")))

    # 0. Initialize database schema & admin seed
    try:
        import db
        db.init_db()
        cleaned = db.cleanup_test_users()
        if cleaned:
            print(f"[⚡] Cleaned up {cleaned} leftover test users from database.")
        print("[⚡] Database schema & default admin verified.")
    except Exception as _dbe:
        print(f"[-] DB init warning: {_dbe}")

    # 1. Start Meeting Monitor in a background daemon thread
    print("[1/3] Starting Meeting Monitor engine (30-day window, 10s heartbeat)...")
    monitor_thread = threading.Thread(
        target=meeting_monitor.monitor,
        daemon=True,
        name="MeetingMonitorThread"
    )
    monitor_thread.start()

    # 2. Start Flask Web Server & Webhook in a background daemon thread
    print(f"[2/3] Starting Web Dashboard & Webhook on port {port}...")
    server_thread = threading.Thread(
        target=lambda: dashboard.app.run(host="0.0.0.0", port=port, use_reloader=False),
        daemon=True,
        name="DashboardServerThread"
    )
    server_thread.start()

    # 3. Start Cloudflare Tunnel & Google Watch in background thread
    print(f"[3/3] Initializing Real-time Event Trigger (Cloudflare Tunnel / Public URL)...")
    threading.Thread(
        target=start_tunnel_and_watch,
        args=(port,),
        daemon=True,
        name="TunnelWatchThread"
    ).start()

    # 4. Automatically open Dashboard in default browser (if desktop)
    def open_browser():
        if os.getenv("RAILWAY_PUBLIC_DOMAIN") or os.getenv("DYNO") or not sys.stdin.isatty():
            return
        time.sleep(1.5)
        url = f"http://localhost:{port}"
        print(f"[*] Dashboard URL: {url}")
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=open_browser, daemon=True).start()

    # 5. Notify Deploy Success via Watchdog Bot (P'M) if running in Cloud / Production
    def send_deploy_notification():
        time.sleep(3)
        try:
            meeting_monitor.notify_deploy_success()
        except Exception as _e:
            print(f"[-] Watchdog deploy notification error: {_e}")

    threading.Thread(target=send_deploy_notification, daemon=True, name="WatchdogDeployNotificationThread").start()

    # 6. Initialize & Register LINE Rich Menus for both bots in background thread
    def init_rich_menus():
        time.sleep(5)
        try:
            import setup_rich_menus
            setup_rich_menus.setup_both_rich_menus()
        except Exception as _rme:
            print(f"[-] Rich Menu background setup warning: {_rme}")

    threading.Thread(target=init_rich_menus, daemon=True, name="RichMenuInitThread").start()

    print("=" * 60)
    print("System active! Available interactive console commands:")
    print("  • today    : ดูตารางประชุมวันนี้")
    print("  • tomorrow : ดูตารางประชุมพรุ่งนี้")
    print("  • next     : ดูการประชุมถัดไป")
    print("  • free     : ดูช่วงเวลาว่างวันนี้")
    print("  • conflict : ตรวจสอบการประชุมที่เวลาชนกัน (30 วัน)")
    print("  • status   : ตรวจสอบสถานะระบบ")
    print("  • help     : ดูคำสั่งทั้งหมด")
    print("  • exit     : ปิดโปรแกรม")
    print("=" * 60)

    # Interactive console loop
    if sys.stdin.isatty():
        try:
            while True:
                cmd = input("\n[Bot]> ").strip()
                if cmd.lower() == "exit":
                    print("\nShutting down Meeting Bot gracefully...")
                    cleanup()
                    sys.exit(0)
                elif cmd:
                    resp = meeting_monitor.dispatch_command(cmd)
                    print(resp)
        except (KeyboardInterrupt, EOFError):
            print("\nShutting down Meeting Bot...")
            cleanup()
            sys.exit(0)
    else:
        try:
            while True:
                time.sleep(1)
        except (KeyboardInterrupt, SystemExit):
            cleanup()
            sys.exit(0)

if __name__ == "__main__":
    main()

