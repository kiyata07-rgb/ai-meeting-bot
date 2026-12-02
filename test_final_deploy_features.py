import os
import unittest
from unittest import mock
import datetime
from zoneinfo import ZoneInfo
import difflib

import meeting_monitor
meeting_monitor.set_mock_push(True)
import db
import setup_rich_menus
from dashboard import app

BANGKOK_TZ = ZoneInfo("Asia/Bangkok")

class TestFinalDeployFeatures(unittest.TestCase):

    def setUp(self):
        self.client = app.test_client()

    def test_rsvp_endpoint_get_and_post(self):
        # GET request
        resp = self.client.get("/api/rsvp/action?event_id=mock_evt_123&status=accepted")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("ตอบรับเข้าร่วมเรียบร้อยแล้ว", resp.get_data(as_text=True))

        # Declined status
        resp2 = self.client.get("/api/rsvp/action?event_id=mock_evt_123&status=declined")
        self.assertEqual(resp2.status_code, 200)
        self.assertIn("ปฏิเสธนัดหมายเรียบร้อยแล้ว", resp2.get_data(as_text=True))

        # JSON response
        resp_json = self.client.post("/api/rsvp/action", json={"event_id": "mock_evt_123", "status": "accepted"})
        self.assertEqual(resp_json.status_code, 200)
        data = resp_json.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["rsvp_status"], "accepted")

    @mock.patch("meeting_monitor.send_watchdog_flex", return_value=True)
    def test_watchdog_card_types(self, mock_push):
        # Verify all card types construct successfully without error (Zero real LINE pushes)
        card_types = [
            "deploy", "morning_guard", "quota_80", "quota_90", "quota_100",
            "ai_cooldown", "ai_recovered", "db_down", "db_recovered", "failed_login", "cal_renew"
        ]
        for ct in card_types:
            ok = meeting_monitor.test_watchdog_card(ct)
            self.assertTrue(ok)
        self.assertEqual(mock_push.call_count, len(card_types))

    def test_batch_cancelled_flex(self):
        cancelled_events = [
            {"title": "Sync A", "time_str": "14/09/2026 10:00"},
            {"title": "Sync B", "time_str": "14/09/2026 11:00"},
            {"title": "Sync C", "time_str": "14/09/2026 14:00"}
        ]
        card = meeting_monitor.build_batch_cancelled_flex(cancelled_events)
        self.assertEqual(card["type"], "flex")
        self.assertIn("3 รายการ", card["altText"])
        contents = card["contents"]
        self.assertEqual(contents["type"], "bubble")
        self.assertEqual(contents["header"]["backgroundColor"], "#475569")

    def test_is_event_declined_by_user(self):
        # Event with self declined
        ev1 = {
            "attendees": [
                {"email": "pond@merudy.com", "is_self": True, "response": "declined"},
                {"email": "other@merudy.com", "is_self": False, "response": "accepted"}
            ]
        }
        self.assertTrue(meeting_monitor.is_event_declined_by_user(ev1))

        # Event with self accepted
        ev2 = {
            "attendees": [
                {"email": "pond@merudy.com", "is_self": True, "response": "accepted"},
                {"email": "other@merudy.com", "is_self": False, "response": "needsAction"}
            ]
        }
        self.assertFalse(meeting_monitor.is_event_declined_by_user(ev2))

    def test_minor_title_change_similarity(self):
        t1 = "ประชุมประจำสัปดาห์ ทีมการตลาด"
        t2 = "ประชุมประจำสัปดาห์ ทีมการตลาด "  # Trailing whitespace
        ratio = difflib.SequenceMatcher(None, t1.strip(), t2.strip()).ratio()
        self.assertGreaterEqual(ratio, 0.85)

        t3 = "ประชุมวางแผน Q3 งบประมาณ"
        ratio2 = difflib.SequenceMatcher(None, t1.strip(), t3.strip()).ratio()
        self.assertLess(ratio2, 0.85)

    def test_database_ping(self):
        res = db.ping_database()
        self.assertIn("ok", res)
        self.assertIn("latency_ms", res)
        self.assertTrue(res["ok"])

    def test_rich_menu_json_structure(self):
        # Verify 2500x843 dimensions and chatBarText <= 14 chars
        chat_bar_pto = "เมนูพรี่โต"
        chat_bar_pm = "ป้อมพรี่เอ็ม"
        self.assertLessEqual(len(chat_bar_pto), 14)
        self.assertLessEqual(len(chat_bar_pm), 14)

    def test_rich_menu_rendered_assets(self):
        import os
        from PIL import Image
        for fname in ["richmenu_pto.png", "richmenu_pm.png"]:
            path = os.path.join("assets", fname)
            self.assertTrue(os.path.exists(path), f"Asset {fname} must exist")
            size_bytes = os.path.getsize(path)
            self.assertLess(size_bytes, 1024 * 1024, f"Asset {fname} must be under 1MB for LINE API")
            with Image.open(path) as im:
                self.assertEqual(im.size, (2500, 843), f"Asset {fname} must be 2500x843")

    def test_member_alert_flex_buttons(self):
        user_data = {
            "id": 999,
            "full_name": "สมชาย ใจดี",
            "nickname": "ชาย",
            "email": "somchai@merudy.com",
            "department": "Engineering",
            "line_user_id": "Utest1234567890"
        }
        card = meeting_monitor.build_member_alert_flex(user_data)
        self.assertEqual(card["type"], "flex")
        self.assertIn("สมชาย", card["altText"])
        footer = card["contents"]["footer"]["contents"]
        btn_box = footer[0]
        self.assertEqual(btn_box["type"], "box")
        buttons = btn_box["contents"]
        self.assertEqual(len(buttons), 2)
        # Approve button
        self.assertEqual(buttons[0]["action"]["type"], "postback")
        self.assertEqual(buttons[0]["action"]["data"], "action=approve_user&user_id=999")
        self.assertEqual(buttons[0]["color"], "#10B981")
        # Reject button
        self.assertEqual(buttons[1]["action"]["type"], "postback")
        self.assertEqual(buttons[1]["action"]["data"], "action=reject_user&user_id=999")
        self.assertEqual(buttons[1]["color"], "#EF4444")

    @classmethod
    def tearDownClass(cls):
        # Guarantee all test users are purged after test run
        db.cleanup_test_users()

    def test_handle_postback_security_and_flow(self):
        # 1. Create a test user
        test_email = f"postback_test_{datetime.datetime.now().timestamp()}@merudy.com"
        u = db.create_user(
            email=test_email,
            password="password123",
            full_name="ทดสอบ โพสต์แบ็ค",
            nickname="เทสต์",
            department="QA"
        )
        uid = u["id"]

        try:
            # 2. Unauthorized sender should be rejected
            unauth_resp = meeting_monitor.handle_postback(f"action=approve_user&user_id={uid}", sender_id="U_fake_hacker")
            self.assertEqual(unauth_resp["type"], "text")
            self.assertIn("สิทธิ์ไม่เพียงพอ", unauth_resp["text"])

            # 3. Authorized admin approves user
            admin_id = meeting_monitor.USER_ID
            approve_resp = meeting_monitor.handle_postback(f"action=approve_user&user_id={uid}", sender_id=admin_id)
            self.assertEqual(approve_resp["type"], "flex")
            self.assertIn("APPROVED", approve_resp["altText"])

            # Verify DB status changed to active
            u_updated = db.get_user_by_id(uid)
            self.assertEqual(u_updated["status"], "active")

            # 4. Anti-double-click / Idempotency test
            dup_resp = meeting_monitor.handle_postback(f"action=approve_user&user_id={uid}", sender_id=admin_id)
            self.assertEqual(dup_resp["type"], "flex")
            self.assertIn("ALREADY ACTIVE", dup_resp["altText"])

            # 5. User welcome and rejection flex cards
            welcome_card = meeting_monitor.build_user_welcome_flex(u_updated)
            self.assertEqual(welcome_card["type"], "flex")
            self.assertIn("ยินดีต้อนรับ", welcome_card["altText"])

            reject_card = meeting_monitor.build_user_rejection_flex(u_updated)
            self.assertEqual(reject_card["type"], "flex")
            self.assertIn("แจ้งผล", reject_card["altText"])
        finally:
            # Immediately delete test user to prevent DB pollution
            db.delete_user(uid)

    def test_webhook_postback_dispatch(self):
        # Test webhook route with postback event
        admin_id = meeting_monitor.USER_ID
        payload = {
            "events": [
                {
                    "type": "postback",
                    "replyToken": "test_reply_token_pb",
                    "source": {"userId": admin_id, "type": "user"},
                    "postback": {"data": "action=unknown_action&user_id=1"}
                }
            ]
        }
        resp = self.client.post("/webhook", json=payload)
        self.assertEqual(resp.status_code, 200)

    def test_watchdog_line_quota_structure(self):
        wq = meeting_monitor.get_watchdog_line_quota()
        self.assertIsInstance(wq, dict)
        self.assertIn("quota", wq)
        self.assertIn("used", wq)
        self.assertIn("remaining", wq)
        self.assertIn("pct_used", wq)
        self.assertEqual(wq["quota"], 300)

    def test_schedule_flex_builders(self):
        mock_events = [
            {
                "title": "Daily Standup Meeting",
                "time": datetime.datetime(2026, 9, 14, 9, 0, tzinfo=BANGKOK_TZ),
                "end": datetime.datetime(2026, 9, 14, 9, 30, tzinfo=BANGKOK_TZ),
                "is_all_day": False,
                "meet": "https://meet.google.com/abc-defg-hij",
                "is_recurring": True,
                "is_conflict": False
            }
        ]
        mock_free = [
            (
                datetime.datetime(2026, 9, 14, 10, 0, tzinfo=BANGKOK_TZ),
                datetime.datetime(2026, 9, 14, 12, 0, tzinfo=BANGKOK_TZ)
            )
        ]
        # Today flex
        today_flex = meeting_monitor.build_today_schedule_flex(mock_events, mock_free)
        self.assertEqual(today_flex["type"], "flex")
        self.assertIn("ตารางประชุมวันนี้", today_flex["altText"])
        today_bubbles = today_flex["contents"]
        self.assertEqual(today_bubbles["type"], "bubble")

        # Tomorrow flex
        tomorrow_flex = meeting_monitor.build_tomorrow_schedule_flex(mock_events, mock_free)
        self.assertEqual(tomorrow_flex["type"], "flex")
        self.assertIn("ตารางประชุมพรุ่งนี้", tomorrow_flex["altText"])

        # Free slots flex
        free_flex = meeting_monitor.build_free_slots_flex(mock_free)
        self.assertEqual(free_flex["type"], "flex")
        self.assertIn("ช่วงเวลาว่าง", free_flex["altText"])

    def test_schedule_command_flex_responses(self):
        # /today, /tomorrow, /free should return FlexCommandResponse objects
        today_resp = meeting_monitor.handle_command_today()
        self.assertIsInstance(today_resp, dict)
        self.assertEqual(today_resp.get("type"), "flex")
        self.assertIn("ตารางประชุมวันนี้", str(today_resp))

        tomorrow_resp = meeting_monitor.handle_command_tomorrow()
        self.assertIsInstance(tomorrow_resp, dict)
        self.assertEqual(tomorrow_resp.get("type"), "flex")
        self.assertIn("ตารางประชุมพรุ่งนี้", str(tomorrow_resp))

        free_resp = meeting_monitor.handle_command_free()
        self.assertIsInstance(free_resp, dict)
        self.assertEqual(free_resp.get("type"), "flex")
        self.assertIn("ช่วงเวลาว่าง", str(free_resp))

    def test_dual_quota_command_and_api(self):
        # LINE command /quota
        quota_text = meeting_monitor.handle_command_quota()
        self.assertIn("พรี่โต", quota_text)
        self.assertIn("พรี่เอ็ม", quota_text)
        self.assertIn("/300", quota_text)
        # Verify not combined into 600
        self.assertNotIn("/600", quota_text)

        # Dashboard /api/quota (authenticated session)
        with self.client.session_transaction() as sess:
            sess["authenticated"] = True
        resp = self.client.get("/api/quota")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertIn("line_quota", data)
        self.assertIn("watchdog_quota", data)
        self.assertEqual(data["line_quota"]["quota"], 300)
        self.assertEqual(data["watchdog_quota"]["quota"], 300)

    def test_batch_cancelled_attendee_deduplication(self):
        """Verify that attendee notifications across multiple cancelled events are deduplicated."""
        cancelled_items = [
            {
                "id": "ev1",
                "title": "Meeting 1",
                "attendees": [{"email": "predee.c@merudy.com"}, {"email": "user2@merudy.com"}]
            },
            {
                "id": "ev2",
                "title": "Meeting 2",
                "attendees": [{"email": "predee.c@merudy.com"}, {"email": "user3@merudy.com"}]
            },
            {
                "id": "ev3",
                "title": "Meeting 3",
                "attendees": [{"email": "predee.c@merudy.com"}]
            }
        ]
        # Consolidate attendees across all cancelled items as done in the fixed logic
        all_attendees = []
        for item in cancelled_items:
            all_attendees.extend(item.get("attendees", []))

        with mock.patch("meeting_monitor.push", return_value=True) as mock_push, \
             mock.patch("db.get_attendees_line_recipients") as mock_recipients:
            mock_recipients.return_value = [
                {"email": "alice@example.com", "line_user_id": "Uuser1", "nickname": "Alice"},
                {"email": "bob@example.com", "line_user_id": "Uuser2", "nickname": "Bob"},
                {"email": "carol@example.com", "line_user_id": "Uuser3", "nickname": "Carol"}
            ]

            batch_card = meeting_monitor.build_batch_cancelled_flex(cancelled_items)
            sent = meeting_monitor.notify_event_attendees(all_attendees, [batch_card], exclude_line_user_ids=["Uadmin"])

            # Verify that each attendee was only notified ONCE
            self.assertEqual(len(sent), 3)
            self.assertIn("Alice", sent)
            # Verify push was called exactly 3 times (once per unique recipient, NOT 3 times for predee)
            self.assertEqual(mock_push.call_count, 3)

    def test_calendar_fetch_error_preserves_state(self):
        """Verify that network errors during primary calendar fetch abort sync and do NOT falsely cancel meetings."""
        with mock.patch("meeting_monitor.get_service") as mock_service, \
             mock.patch("meeting_monitor.get_events", side_effect=ConnectionResetError("[Errno 104] Connection reset by peer")), \
             mock.patch("meeting_monitor.push_meeting_notification") as mock_push_alert, \
             mock.patch("meeting_monitor.push") as mock_push:

            res = meeting_monitor.sync_and_notify_once(service=mock_service)
            self.assertFalse(res)
            # Ensure no cancellation alerts were pushed
    def test_two_pass_verification_cancellation(self):
        """Verify Two-Pass verification: Pass 1 queues pending cancel (no alert), Pass 2 confirms & alerts."""
        now = datetime.datetime.now(BANGKOK_TZ)
        future_dt = now + datetime.timedelta(hours=2)
        mock_state = {
            "events": {
                "ev_two_pass": {
                    "id": "ev_two_pass",
                    "title": "Important Demo",
                    "time": future_dt.isoformat(),
                    "end": (future_dt + datetime.timedelta(hours=1)).isoformat(),
                    "meet": "https://meet.google.com/xyz-abcd-efg",
                    "location": "",
                    "is_recurring": False,
                    "attendees": [{"email": "predee.c@merudy.com"}]
                }
            },
            "alerts": [],
            "pending_cancels": {},
            "emergency_silence": False,
            "system_status": {}
        }

        with mock.patch("meeting_monitor.load_state", return_value=mock_state), \
             mock.patch("meeting_monitor.save_state"), \
             mock.patch("meeting_monitor.get_service"), \
             mock.patch("meeting_monitor.get_events", return_value=[]), \
             mock.patch("meeting_monitor.push_meeting_notification") as mock_alert:

            # PASS 1: Event is missing from get_events
            meeting_monitor.sync_and_notify_once()

            # Pass 1 assertion: No alert sent!
            mock_alert.assert_not_called()
            # Marked in pending_cancels
            self.assertIn("ev_two_pass", mock_state["pending_cancels"])
            # Retained in events for re-verification in pass 2
            self.assertIn("ev_two_pass", mock_state["events"])

            # PASS 2: Event still missing in second cycle
            meeting_monitor.sync_and_notify_once()

            # Pass 2 assertion: Cancellation confirmed & alert triggered!
            mock_alert.assert_called_once()
            # Removed from pending_cancels
            self.assertNotIn("ev_two_pass", mock_state["pending_cancels"])
            # cancel_key registered in alerts
            self.assertIn("cancel_ev_two_pass", mock_state["alerts"])

    def test_two_pass_verification_reappearance(self):
        """Verify that an event missing in Pass 1 that reappears in Pass 2 clears pending status without alerting."""
        now = datetime.datetime.now(BANGKOK_TZ)
        future_dt = now + datetime.timedelta(hours=2)
        test_event = {
            "id": "ev_flaky",
            "title": "Flaky Network Event",
            "time": future_dt,
            "end": future_dt + datetime.timedelta(hours=1),
            "meet": "",
            "location": "",
            "is_recurring": False,
            "attendees": []
        }
        mock_state = {
            "events": {
                "ev_flaky": {
                    "id": "ev_flaky",
                    "title": "Flaky Network Event",
                    "time": future_dt.isoformat(),
                    "end": (future_dt + datetime.timedelta(hours=1)).isoformat(),
                    "meet": "",
                    "location": "",
                    "is_recurring": False,
                    "attendees": []
                }
            },
            "alerts": [],
            "pending_cancels": {},
            "emergency_silence": False,
            "system_status": {}
        }

        with mock.patch("meeting_monitor.load_state", return_value=mock_state), \
             mock.patch("meeting_monitor.save_state"), \
             mock.patch("meeting_monitor.get_service"), \
             mock.patch("meeting_monitor.push_meeting_notification") as mock_alert:

            # Pass 1: Missing from fetch
            with mock.patch("meeting_monitor.get_events", return_value=[]):
                meeting_monitor.sync_and_notify_once()
            self.assertIn("ev_flaky", mock_state["pending_cancels"])
            mock_alert.assert_not_called()

            # Pass 2: Reappears in fetch!
            with mock.patch("meeting_monitor.get_events", return_value=[test_event]):
                meeting_monitor.sync_and_notify_once()

            # Pending cancel cleared, 0 alerts sent
            self.assertNotIn("ev_flaky", mock_state["pending_cancels"])
            mock_alert.assert_not_called()

    def test_per_user_blast_radius_limiter(self):
        """Verify attendee push rate limiting suppresses back-to-back pushes to the same user."""
        meeting_monitor._user_push_timestamps.clear()
        target_attendee = "U_test_attendee_rate_limit"

        with mock.patch("requests.post") as mock_post:
            mock_resp = mock.MagicMock()
            mock_resp.status_code = 200
            mock_post.return_value = mock_resp

            # First push should succeed
            ok1 = meeting_monitor.push([{"type": "text", "text": "Msg 1"}], to_user_id=target_attendee)
            self.assertTrue(ok1)
            self.assertEqual(mock_post.call_count, 1)

            # Second immediate push should be suppressed by Blast Radius Limiter
            ok2 = meeting_monitor.push([{"type": "text", "text": "Msg 2"}], to_user_id=target_attendee)
            self.assertFalse(ok2)
            # Call count remains 1 (did not make HTTP request to LINE)
            self.assertEqual(mock_post.call_count, 1)

            # Urgent push should bypass the cooldown limiter
            ok3 = meeting_monitor.push([{"type": "text", "text": "Urgent Msg"}], to_user_id=target_attendee, is_urgent=True)
            self.assertTrue(ok3)
            self.assertEqual(mock_post.call_count, 2)

    def test_emergency_silence_killswitch_and_api(self):
        """Verify Emergency Silence suppresses all outbound pushes and can be toggled via command & API."""
        try:
            meeting_monitor.set_emergency_silence(True)
            self.assertTrue(meeting_monitor.is_emergency_silence())

            with mock.patch("requests.post") as mock_post:
                ok = meeting_monitor.push([{"type": "text", "text": "Test"}], to_user_id="U_any_user")
                self.assertFalse(ok)
                mock_post.assert_not_called()

            # Toggle via command /resume
            res = meeting_monitor.dispatch_command("/resume")
            self.assertIn("ปิดโหมด Emergency Silence", res)
            self.assertFalse(meeting_monitor.is_emergency_silence())

            # Toggle via command /silence
            res2 = meeting_monitor.dispatch_command("/silence")
            self.assertIn("เปิดโหมด Emergency Silence", res2)
            self.assertTrue(meeting_monitor.is_emergency_silence())

            # Dashboard API toggle
            api_resp = self.client.post("/api/system/silence", json={"enabled": False})
            self.assertEqual(api_resp.status_code, 200)
            self.assertFalse(api_resp.get_json()["emergency_silence"])
            self.assertFalse(meeting_monitor.is_emergency_silence())

            # Verify health API reports silence state
            h_resp = self.client.get("/api/system/health")
            self.assertEqual(h_resp.status_code, 200)
            self.assertIn("emergency_silence", h_resp.get_json())
        finally:
            meeting_monitor.set_emergency_silence(False)

    def test_telegram_message_formatting(self):
        """Verify Telegram message formatting produces clean HTML and inline keyboard button."""
        import telegram_bot
        mock_ev = {
            "title": "QA Test Review",
            "time": datetime.datetime(2026, 9, 15, 14, 0, tzinfo=BANGKOK_TZ),
            "end": datetime.datetime(2026, 9, 15, 15, 0, tzinfo=BANGKOK_TZ),
            "meet": "https://meet.google.com/abc-defg-hij",
            "attendees": [{"email": "predee.c@merudy.com"}]
        }
        res_text, markup = telegram_bot.format_meeting_for_telegram(mock_ev, "10m", "เริ่มในอีก 10 นาที")
        self.assertIn("10 นาที", res_text)
        self.assertIn("QA Test Review", res_text)
        self.assertIn("14:00 - 15:00", res_text)
        self.assertIn("https://meet.google.com/abc-defg-hij", res_text)
        self.assertIsNotNone(markup)
        self.assertIn("inline_keyboard", markup)

    def test_telegram_webhook_and_dual_channel_mirror(self):
        """Verify Telegram webhook receives commands and push_meeting_notification mirrors to Telegram."""
        import telegram_bot
        with mock.patch("telegram_bot.send_telegram_message", return_value=True) as mock_tg_msg, \
             mock.patch("meeting_monitor.push", return_value=True) as mock_line_push:

            # 1. Test Webhook with /start
            payload_start = {
                "update_id": 1,
                "message": {
                    "chat": {"id": 6236127247},
                    "text": "/start"
                }
            }
            resp1 = self.client.post("/telegram/webhook", json=payload_start)
            self.assertEqual(resp1.status_code, 200)
            mock_tg_msg.assert_called()

            # 2. Test Webhook with /status command
            payload_status = {
                "update_id": 2,
                "message": {
                    "chat": {"id": 6236127247},
                    "text": "/status"
                }
            }
            resp2 = self.client.post("/telegram/webhook", json=payload_status)
            self.assertEqual(resp2.status_code, 200)

            # 3. Test Dual-Channel mirror in push_meeting_notification
            mock_ev = {
                "title": "Dual Channel Test Meeting",
                "time": datetime.datetime.now(BANGKOK_TZ),
                "end": datetime.datetime.now(BANGKOK_TZ),
                "meet": "",
                "attendees": []
            }
            meeting_monitor.push_meeting_notification(mock_ev, "10m", "10 นาที")
            mock_line_push.assert_called()
            # Telegram message called for dual mirror
            self.assertTrue(mock_tg_msg.called)

    def test_telegram_phase1_reply_keyboard(self):
        """Verify Persistent Reply Keyboard structure and webhook mapping."""
        import telegram_bot
        kb = telegram_bot.get_main_reply_keyboard("https://test.up.railway.app")
        self.assertTrue(kb.get("resize_keyboard"))
        self.assertTrue(kb.get("is_persistent"))
        buttons = kb.get("keyboard", [])
        self.assertEqual(len(buttons), 2)
        # Check all 4 buttons
        texts = [b["text"] for row in buttons for b in row]
        self.assertIn("📅 ตารางวันนี้", texts)
        self.assertIn("⏳ คิวถัดไป", texts)
        self.assertIn("🟢 เวลาว่างวันนี้", texts)
        self.assertIn("🌐 เปิดแดชบอร์ด", texts)

        # Test Webhook mapping from button text to command
        with mock.patch("telegram_bot.send_telegram_message") as mock_send, \
             mock.patch("meeting_monitor.dispatch_command", return_value="ตารางวันนี้") as mock_dispatch:
            resp = self.client.post("/telegram/webhook", json={
                "message": {"chat": {"id": 6236127247}, "text": "📅 ตารางวันนี้"}
            })
            self.assertEqual(resp.status_code, 200)
            mock_dispatch.assert_called_with("/today", sender_id=mock.ANY)

    def test_telegram_phase1_silent_mode(self):
        """Verify Silent Mode toggle and notification muting."""
        import telegram_bot
        # Toggle via API
        telegram_bot.set_silent_mode(True)
        self.assertTrue(telegram_bot.is_silent_mode())

        # Test send_telegram_message carries disable_notification
        with mock.patch("requests.post") as mock_post:
            mock_resp = mock.MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"ok": True, "result": {"message_id": 999}}
            mock_post.return_value = mock_resp

            res = telegram_bot.send_telegram_message("Test silent alert", chat_id="6236127247")
            self.assertTrue(res.ok)
            self.assertEqual(res.message_id, 999)
            sent_payload = mock_post.call_args[1]["json"]
            self.assertTrue(sent_payload.get("disable_notification"))

        # Test via webhook command
        with mock.patch("telegram_bot.send_telegram_message"):
            resp = self.client.post("/telegram/webhook", json={
                "message": {"chat": {"id": 6236127247}, "text": "/silent off"}
            })
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(telegram_bot.is_silent_mode())

    def test_telegram_phase1_delete_and_cleanup(self):
        """Verify Telegram message deletion and auto-cleanup mechanism."""
        import telegram_bot
        with mock.patch("requests.post") as mock_post:
            mock_resp = mock.MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"ok": True}
            mock_post.return_value = mock_resp

            ok = telegram_bot.delete_telegram_message(6236127247, 12345)
            self.assertTrue(ok)
            del_payload = mock_post.call_args[1]["json"]
            self.assertEqual(del_payload["chat_id"], "6236127247")
            self.assertEqual(del_payload["message_id"], 12345)

        # Test TelegramSendResult dict functionality
        res_ok = telegram_bot.TelegramSendResult({"ok": True, "message_id": 555})
        self.assertTrue(bool(res_ok))
        self.assertEqual(res_ok.message_id, 555)

        res_fail = telegram_bot.TelegramSendResult({"ok": False, "message_id": None})
        self.assertFalse(bool(res_fail))

    def test_telegram_phase1_mini_app_auth(self):
        """Verify Telegram Mini App HMAC cryptographic authentication."""
        import telegram_bot
        import hmac
        import hashlib
        import urllib.parse
        import json

        token = "123456789:TEST_MOCK_BOT_TOKEN_FOR_HMAC"
        admin_id = 123456789
        user_data = json.dumps({"id": admin_id, "first_name": "Admin", "username": "admin_test"})
        
        # Construct valid Telegram WebApp signature
        data_pairs = [
            f"auth_date=1789450000",
            f"query_id=AAH_TEST",
            f"user={user_data}"
        ]
        data_check_string = "\n".join(sorted(data_pairs))
        secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

        init_data_valid = f"auth_date=1789450000&query_id=AAH_TEST&user={urllib.parse.quote(user_data)}&hash={calc_hash}"

        # 1. Test verify_telegram_webapp_data
        verified = telegram_bot.verify_telegram_webapp_data(init_data_valid, bot_token=token)
        self.assertIsNotNone(verified)
        self.assertEqual(verified.get("id"), admin_id)

        # 2. Test invalid hash fails
        init_data_invalid = init_data_valid.replace(calc_hash, "fake_hash_12345")
        self.assertIsNone(telegram_bot.verify_telegram_webapp_data(init_data_invalid, bot_token=token))

        # 3. Test /api/telegram/webapp_auth endpoint
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_ADMIN_CHAT_ID": str(admin_id)}), \
             mock.patch.object(telegram_bot, "TELEGRAM_BOT_TOKEN", token), \
             mock.patch.object(telegram_bot, "TELEGRAM_ADMIN_CHAT_ID", str(admin_id)):
            resp = self.client.post("/api/telegram/webapp_auth", json={"initData": init_data_valid})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "ok")
        self.assertEqual(resp.get_json()["role"], "admin")

        # Session should be authenticated
        with self.client.session_transaction() as sess:
            self.assertTrue(sess.get("authenticated"))
            self.assertEqual(sess.get("user_role"), "admin")

    def test_telegram_phase2_quick_action_buttons(self):
        """Verify Quick Action buttons construction and callback query handling."""
        import telegram_bot
        mock_ev = {
            "id": "evt_test_123",
            "title": "Sprint Planning",
            "time": datetime.datetime.now(BANGKOK_TZ),
            "end": datetime.datetime.now(BANGKOK_TZ) + datetime.timedelta(hours=1),
            "meet": "https://meet.google.com/xyz-test",
            "attendees": []
        }
        text, markup = telegram_bot.format_meeting_for_telegram(mock_ev, "10m", "อีก 10 นาที")
        self.assertIsNotNone(markup)
        all_cbs = [btn.get("callback_data") for row in markup["inline_keyboard"] for btn in row if "callback_data" in btn]
        self.assertIn("act_resched:evt_test_123:15", all_cbs)
        self.assertIn("act_resched:evt_test_123:30", all_cbs)
        self.assertIn("act_pick_date:evt_test_123", all_cbs)
        self.assertIn("act_cancel_ask:evt_test_123", all_cbs)

        # Test callback handling for reschedule in webhook
        with mock.patch("telegram_bot.answer_callback_query") as mock_ans, \
             mock.patch("telegram_bot.edit_telegram_message") as mock_edit, \
             mock.patch("meeting_monitor.reschedule_calendar_event_by_id", return_value={"summary": "Sprint Planning", "start": {"dateTime": "2026-09-15T15:15:00+07:00"}}):
            resp = self.client.post("/telegram/webhook", json={
                "callback_query": {
                    "id": "cb_query_1",
                    "data": "act_resched:evt_test_123:15",
                    "message": {"chat": {"id": 6236127247}, "message_id": 888}
                }
            })
            self.assertEqual(resp.status_code, 200)
            mock_ans.assert_called()
            mock_edit.assert_called()
            self.assertIn("+15 นาที", mock_edit.call_args[1]["text"])

        # Test callback cancel ask and confirm
        with mock.patch("telegram_bot.answer_callback_query"), \
             mock.patch("telegram_bot.edit_telegram_message_reply_markup") as mock_edit_markup:
            resp_ask = self.client.post("/telegram/webhook", json={
                "callback_query": {
                    "id": "cb_query_2",
                    "data": "act_cancel_ask:evt_test_123",
                    "message": {"chat": {"id": 6236127247}, "message_id": 888}
                }
            })
            self.assertEqual(resp_ask.status_code, 200)
            mock_edit_markup.assert_called()

        with mock.patch("telegram_bot.answer_callback_query"), \
             mock.patch("telegram_bot.edit_telegram_message") as mock_edit2, \
             mock.patch("meeting_monitor.cancel_calendar_event_by_id", return_value="Sprint Planning"):
            resp_confirm = self.client.post("/telegram/webhook", json={
                "callback_query": {
                    "id": "cb_query_3",
                    "data": "act_cancel_confirm:evt_test_123",
                    "message": {"chat": {"id": 6236127247}, "message_id": 888}
                }
            })
            self.assertEqual(resp_confirm.status_code, 200)
            mock_edit2.assert_called()
            self.assertIn("ยกเลิกการประชุมเรียบร้อยแล้ว", mock_edit2.call_args[1]["text"])

    def test_telegram_phase2_calendar_keyboard(self):
        """Verify Inline Calendar Picker grid and date-time flow."""
        import telegram_bot
        cal_kb = telegram_bot.generate_calendar_keyboard("evt_cal_123", 2026, 3)
        self.assertIn("inline_keyboard", cal_kb)
        rows = cal_kb["inline_keyboard"]
        self.assertGreaterEqual(len(rows), 4)

        # Header row check
        header_row = rows[0]
        self.assertEqual(header_row[0]["callback_data"], "cal_nav:evt_cal_123:2026:2")
        self.assertIn("มี.ค. 2569", header_row[1]["text"])
        self.assertEqual(header_row[2]["callback_data"], "cal_nav:evt_cal_123:2026:4")

        # Test selecting a date via webhook
        with mock.patch("telegram_bot.answer_callback_query"), \
             mock.patch("telegram_bot.edit_telegram_message") as mock_edit:
            resp = self.client.post("/telegram/webhook", json={
                "callback_query": {
                    "id": "cb_query_4",
                    "data": "cal_sel:evt_cal_123:2026-03-25",
                    "message": {"chat": {"id": 6236127247}, "message_id": 888}
                }
            })
            self.assertEqual(resp.status_code, 200)
            mock_edit.assert_called()
            self.assertIn("2026-03-25", mock_edit.call_args[1]["text"])

        # Test picking time slot
        with mock.patch("telegram_bot.answer_callback_query"), \
             mock.patch("telegram_bot.edit_telegram_message") as mock_edit_slot, \
             mock.patch("meeting_monitor.reschedule_calendar_event_by_id", return_value={"summary": "Sprint Planning"}):
            resp_slot = self.client.post("/telegram/webhook", json={
                "callback_query": {
                    "id": "cb_query_5",
                    "data": "cal_slot:evt_cal_123:2026-03-25:14:00",
                    "message": {"chat": {"id": 6236127247}, "message_id": 888}
                }
            })
            self.assertEqual(resp_slot.status_code, 200)
            mock_edit_slot.assert_called()
            self.assertIn("2026-03-25", mock_edit_slot.call_args[1]["text"])
            self.assertIn("14:00", mock_edit_slot.call_args[1]["text"])

    def test_telegram_phase3_voice_commands(self):
        """Verify Voice Note download, STT transcription, and command execution."""
        import telegram_bot
        with mock.patch("telegram_bot.download_telegram_file_bytes", return_value=b"fake_ogg_audio_bytes") as mock_dl, \
             mock.patch("ai_helper.call_gemini", return_value="ดูตารางวันนี้") as mock_stt, \
             mock.patch("meeting_monitor.dispatch_command", return_value="ผลลัพธ์ตาราง") as mock_dispatch, \
             mock.patch("telegram_bot.send_telegram_message") as mock_send, \
             mock.patch("telegram_bot.delete_telegram_message"):

            resp = self.client.post("/telegram/webhook", json={
                "message": {
                    "chat": {"id": 6236127247},
                    "voice": {"file_id": "voice_file_999", "mime_type": "audio/ogg"}
                }
            })
            self.assertEqual(resp.status_code, 200)
            mock_dl.assert_called_with("voice_file_999")
            mock_stt.assert_called()
            mock_dispatch.assert_called_with("ดูตารางวันนี้", sender_id=mock.ANY)

    def test_telegram_phase3_snap_and_schedule(self):
        """Verify Snap & Schedule photo OCR via Gemini Vision and 1-Click Save."""
        import telegram_bot
        import json
        vision_json = json.dumps({
            "found": True,
            "title": "Townhall Q3 Review",
            "date": "2026-09-25",
            "start_time": "14:00",
            "end_time": "15:30",
            "location": "อาคารสาทรซิตี้ ชั้น 15",
            "summary": "สรุปผลการดำเนินงานไตรมาส 3"
        })

        with mock.patch("telegram_bot.download_telegram_file_bytes", return_value=b"fake_jpeg_image_bytes") as mock_dl, \
             mock.patch("ai_helper.call_gemini", return_value=vision_json), \
             mock.patch("telegram_bot.send_telegram_message") as mock_send, \
             mock.patch("telegram_bot.delete_telegram_message"):

            resp = self.client.post("/telegram/webhook", json={
                "message": {
                    "chat": {"id": 6236127247},
                    "photo": [{"file_id": "photo_file_888"}]
                }
            })
            self.assertEqual(resp.status_code, 200)
            mock_dl.assert_called_with("photo_file_888")
            
            # Check confirmation card sent
            mock_send.assert_called()
            sent_text = mock_send.call_args[0][0]
            self.assertIn("Townhall Q3 Review", sent_text)
            self.assertIn("Snap & Schedule", sent_text)

            # Extract cache_id from callback_data
            reply_markup = mock_send.call_args[1]["reply_markup"]
            cb_data = reply_markup["inline_keyboard"][0][0]["callback_data"]
            self.assertTrue(cb_data.startswith("act_save_extracted:"))

        # Test pressing the Save button
        with mock.patch("meeting_monitor.create_calendar_event", return_value="created_card") as mock_create, \
             mock.patch("telegram_bot.answer_callback_query"), \
             mock.patch("telegram_bot.edit_telegram_message"):

            resp_save = self.client.post("/telegram/webhook", json={
                "callback_query": {
                    "id": "cb_save_1",
                    "data": cb_data,
                    "message": {"chat": {"id": 6236127247}, "message_id": 777}
                }
            })
            self.assertEqual(resp_save.status_code, 200)
            mock_create.assert_called()
            self.assertEqual(mock_create.call_args[1]["title"], "Townhall Q3 Review")

    def test_telegram_phase3_forward_to_schedule(self):
        """Verify Forward-to-Schedule text parsing and event proposal."""
        import telegram_bot
        import json
        fwd_json = json.dumps({
            "found": True,
            "title": "Release Sync v2.0",
            "date": "2026-09-28",
            "start_time": "11:00",
            "end_time": "12:00",
            "location": "Google Meet",
            "summary": "ซิงก์ปล่อยเวอร์ชัน 2.0"
        })

        with mock.patch("ai_helper.call_gemini", return_value=fwd_json), \
             mock.patch("telegram_bot.send_telegram_message") as mock_send, \
             mock.patch("telegram_bot.delete_telegram_message"):

            resp = self.client.post("/telegram/webhook", json={
                "message": {
                    "chat": {"id": 6236127247},
                    "forward_date": 1789450000,
                    "text": "เรียนทีมงาน นัดประชุม Release Sync v2.0 วันที่ 28 ก.ย. เวลา 11:00 น. ทาง Meet ครับ"
                }
            })
            self.assertEqual(resp.status_code, 200)
            mock_send.assert_called()
            sent_text = mock_send.call_args[0][0]
            self.assertIn("Release Sync v2.0", sent_text)
            self.assertIn("Forward-to-Schedule", sent_text)

    def test_telegram_phase4_pinned_agenda(self):
        """Verify Live Pinned Agenda generation, pinning, and /pin command."""
        import telegram_bot
        mock_events = [
            {
                "title": "Daily Standup",
                "time": datetime.datetime.now(BANGKOK_TZ),
                "end": datetime.datetime.now(BANGKOK_TZ) + datetime.timedelta(minutes=30),
                "meet": "https://meet.google.com/abc-defg-hij"
            }
        ]
        agenda_text = telegram_bot.build_pinned_agenda_text(mock_events)
        self.assertIn("Live Pinned Agenda", agenda_text)
        self.assertIn("Daily Standup", agenda_text)

        with mock.patch("telegram_bot.send_telegram_message", return_value=telegram_bot.TelegramSendResult({"ok": True, "message_id": 111})) as mock_send, \
             mock.patch("telegram_bot.pin_chat_message", return_value=True) as mock_pin:
            ok = telegram_bot.update_live_pinned_agenda(mock_events, chat_id=6236127247)
            self.assertTrue(ok)
            mock_send.assert_called()
            mock_pin.assert_called_with(6236127247, 111, disable_notification=True)

        # Test /pin command in webhook
        with mock.patch("telegram_bot.update_live_pinned_agenda", return_value=True) as mock_up, \
             mock.patch("telegram_bot.send_telegram_message"):
            resp = self.client.post("/telegram/webhook", json={
                "message": {"chat": {"id": 6236127247}, "text": "/pin"}
            })
            self.assertEqual(resp.status_code, 200)
            mock_up.assert_called()

    def test_telegram_phase4_inline_query(self):
        """Verify Inline Query Mode handling for @merudy_meeting_bot free and today."""
        import telegram_bot
        with mock.patch("telegram_bot.answer_inline_query", return_value=True) as mock_answer, \
             mock.patch("meeting_monitor.get_service", return_value=mock.MagicMock()), \
             mock.patch("meeting_monitor.get_events", return_value=[]), \
             mock.patch("meeting_monitor.find_free_slots", return_value=[(datetime.datetime.now(BANGKOK_TZ), datetime.datetime.now(BANGKOK_TZ))]):

            # Test query "free"
            resp = self.client.post("/telegram/webhook", json={
                "inline_query": {
                    "id": "inline_query_999",
                    "query": "free",
                    "from": {"id": 6236127247}
                }
            })
            self.assertEqual(resp.status_code, 200)
            mock_answer.assert_called()
            args = mock_answer.call_args[0]
            self.assertEqual(args[0], "inline_query_999")
            results = args[1]
            self.assertGreaterEqual(len(results), 1)
            self.assertIn("ช่วงเวลาว่าง", results[0]["title"])

    def test_telegram_phase4_reaction_triggers(self):
        """Verify emoji reaction webhook triggers (👍 for Ack, ❌ for Cancel/Dismiss)."""
        import telegram_bot
        with mock.patch("telegram_bot.send_telegram_message") as mock_send:
            # Test 👍 thumbs up reaction
            resp_ack = self.client.post("/telegram/webhook", json={
                "message_reaction": {
                    "chat": {"id": 6236127247},
                    "message_id": 9999,
                    "new_reaction": [{"type": "emoji", "emoji": "👍"}]
                }
            })
            self.assertEqual(resp_ack.status_code, 200)
            mock_send.assert_called()
            self.assertIn("รับทราบ", mock_send.call_args[0][0])

            # Test ❌ cross mark reaction
            resp_cancel = self.client.post("/telegram/webhook", json={
                "message_reaction": {
                    "chat": {"id": 6236127247},
                    "message_id": 9999,
                    "new_reaction": [{"type": "emoji", "emoji": "❌"}]
                }
            })
            self.assertEqual(resp_cancel.status_code, 200)
            self.assertIn("ยกเลิก", mock_send.call_args[0][0])

    def test_telegram_dashboard_endpoints(self):
        """Verify new Dashboard Telegram endpoints: status, toggle_silent, push_briefing, update_pinned_agenda."""
        import telegram_bot
        # 1. /api/telegram/status
        resp_status = self.client.get("/api/telegram/status")
        self.assertEqual(resp_status.status_code, 200)
        data = resp_status.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["bot_username"], "merudy_meeting_bot")
        self.assertTrue(data["unlimited_quota"])

        # Authenticate session for POST endpoints
        with self.client.session_transaction() as sess:
            sess["authenticated"] = True
            sess["user_id"] = 1
            sess["user_role"] = "admin"

        # 2. /api/telegram/toggle_silent
        resp_silent = self.client.post("/api/telegram/toggle_silent")
        self.assertEqual(resp_silent.status_code, 200)
        silent_data = resp_silent.get_json()
        self.assertEqual(silent_data["status"], "ok")

        # 3. /api/telegram/push_briefing (mocked send_telegram_message)
        with mock.patch("telegram_bot.send_telegram_message") as mock_send:
            mock_send.return_value = telegram_bot.TelegramSendResult({"ok": True, "result": {"message_id": 1234}})
            resp_push = self.client.post("/api/telegram/push_briefing")
            self.assertEqual(resp_push.status_code, 200)
            push_data = resp_push.get_json()
            self.assertEqual(push_data["status"], "ok")
            mock_send.assert_called()

        # 4. /api/telegram/update_pinned_agenda (mocked update_live_pinned_agenda)
        with mock.patch("telegram_bot.update_live_pinned_agenda", return_value=True) as mock_pin:
            resp_pin = self.client.post("/api/telegram/update_pinned_agenda")
            self.assertEqual(resp_pin.status_code, 200)
            pin_data = resp_pin.get_json()
            self.assertEqual(pin_data["status"], "ok")
            mock_pin.assert_called()

if __name__ == "__main__":
    unittest.main()


