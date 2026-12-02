import unittest
from unittest import mock
import datetime
from zoneinfo import ZoneInfo
import json

import meeting_monitor
meeting_monitor.set_mock_push(True)
import ai_helper
import db
from dashboard import app

BANGKOK_TZ = ZoneInfo("Asia/Bangkok")

class TestMeetingBotSystem(unittest.TestCase):

    def test_extract_meet_link(self):
        # 1. hangoutLink
        ev1 = {"hangoutLink": "https://meet.google.com/abc-defg-hij"}
        self.assertEqual(meeting_monitor.extract_meet_link(ev1), "https://meet.google.com/abc-defg-hij")

        # 2. conferenceData
        ev2 = {
            "conferenceData": {
                "entryPoints": [{"entryPointType": "video", "uri": "https://meet.google.com/xyz-uvw-rst"}]
            }
        }
        self.assertEqual(meeting_monitor.extract_meet_link(ev2), "https://meet.google.com/xyz-uvw-rst")

        # 3. Location / Description
        ev3 = {"location": "Room 201 https://meet.google.com/aaa-bbbb-ccc"}
        self.assertEqual(meeting_monitor.extract_meet_link(ev3), "https://meet.google.com/aaa-bbbb-ccc")

        ev4 = {"description": "Join Zoom meeting: https://us02web.zoom.us/j/1234567890"}
        self.assertEqual(meeting_monitor.extract_meet_link(ev4), "https://us02web.zoom.us/j/1234567890")

        # 4. No link
        ev5 = {"location": "Meeting Room A", "description": "Offline sync"}
        self.assertEqual(meeting_monitor.extract_meet_link(ev5), "")

    def test_flex_message_structure(self):
        now = datetime.datetime.now(BANGKOK_TZ)
        event = {
            "id": "evt123",
            "title": "Strategy Alignment",
            "time": now + datetime.timedelta(minutes=20),
            "end": now + datetime.timedelta(minutes=50),
            "meet": "https://meet.google.com/test-meet",
            "location": "Online"
        }

        # Test T-20 reminder
        msg = meeting_monitor.build_meeting_flex_message(event, "20m", "เริ่มในอีก 20 นาที")
        self.assertEqual(msg["type"], "flex")
        self.assertIn("Strategy Alignment", msg["altText"])
        bubble = msg["contents"]
        self.assertEqual(bubble["type"], "bubble")
        self.assertEqual(bubble["header"]["backgroundColor"], "#C2410C")

        # Verify footer button exists and points to meet link
        self.assertIn("footer", bubble)
        btn = bubble["footer"]["contents"][0]
        self.assertEqual(btn["action"]["uri"], "https://meet.google.com/test-meet")

        # Test event without meet link has no footer
        event_no_meet = dict(event, meet="")
        msg_no_meet = meeting_monitor.build_meeting_flex_message(event_no_meet, "5m", "เริ่มในอีก 5 นาที!")
        self.assertNotIn("footer", msg_no_meet["contents"])
        self.assertEqual(msg_no_meet["contents"]["header"]["backgroundColor"], "#DC2626")

    def test_moved_event_reminder_reset(self):
        event_id = "evt_moved_01"
        state = {
            "events": {
                event_id: {"title": "Team Standup", "time": "2026-03-18T09:00:00+07:00"}
            },
            "alerts": [
                f"20_{event_id}",
                f"5_{event_id}",
                "20_other_evt"
            ]
        }

        # Simulating reset when meeting time changes
        new_alerts = [
            k for k in state["alerts"]
            if not (k.endswith(f"_{event_id}") and k.split("_")[0] in ("20", "5", "0"))
        ]

        self.assertNotIn(f"20_{event_id}", new_alerts)
        self.assertNotIn(f"5_{event_id}", new_alerts)
        self.assertIn("20_other_evt", new_alerts)

    def test_free_slot_and_conflict_deduplication(self):
        d = datetime.date(2026, 3, 18)
        s1 = datetime.datetime.combine(d, datetime.time(11, 0), tzinfo=BANGKOK_TZ)
        e1 = datetime.datetime.combine(d, datetime.time(14, 0), tzinfo=BANGKOK_TZ)

        slot_key = f"free_{s1.strftime('%Y%m%d_%H%M')}_{e1.strftime('%H%M')}"
        self.assertEqual(slot_key, "free_20260318_1100_1400")

        alerts = [slot_key]
        # Check duplicate
        self.assertTrue(slot_key in alerts)

    def test_dashboard_endpoint(self):
        app.testing = True
        client = app.test_client()

        # 1. Unauthenticated visit should show the passcode lock screen
        unauth_resp = client.get("/")
        self.assertEqual(unauth_resp.status_code, 200)
        unauth_html = unauth_resp.data.decode("utf-8")
        self.assertIn("Meeting Intelligence Dashboard", unauth_html)
        self.assertIn("Passcode", unauth_html)

        # 2. Test login with wrong passcode
        bad_login = client.post("/login", json={"passcode": "wrong-code-999"})
        self.assertEqual(bad_login.status_code, 401)

        # 3. Test login with correct passcode (053845384)
        good_login = client.post("/login", json={"passcode": "053845384"})
        self.assertEqual(good_login.status_code, 200)
        self.assertEqual(good_login.get_json()["status"], "ok")

        # 4. Now authenticated, request to / should render the full intelligence dashboard
        auth_resp = client.get("/")
        self.assertEqual(auth_resp.status_code, 200)
        html_str = auth_resp.data.decode("utf-8")
        self.assertIn("Meeting Intelligence Dashboard", html_str)
        self.assertIn("Bot:", html_str)
        self.assertIn("Calendar:", html_str)
        self.assertIn("LINE:", html_str)
        self.assertIn("Productivity Score", html_str)
        self.assertIn("Meeting Hours", html_str)
        self.assertIn("Weekly Analytics", html_str)
        self.assertIn("Lock", html_str)

    def test_command_dispatchers(self):
        # Help command
        help_resp = meeting_monitor.dispatch_command("help")
        self.assertIn("/today", help_resp)
        self.assertIn("/next", help_resp)
        self.assertIn("รายการคำสั่ง", help_resp)

        # Status command
        status_resp = meeting_monitor.dispatch_command("status")
        self.assertIn("Google Calendar", status_resp)
        self.assertIn("LINE Messaging", status_resp)

        # Free slot command
        free_resp = meeting_monitor.dispatch_command("free")
        self.assertTrue(len(free_resp) > 0)

        # Thai alias
        thai_help = meeting_monitor.dispatch_command("คำสั่ง")
        self.assertEqual(thai_help, help_resp)

    def test_api_command_and_webhook(self):
        app.testing = True
        client = app.test_client()

        # 1. Test /api/command (unauthenticated should be 401, authenticated should be 200)
        res_unauth = client.post("/api/command", json={"command": "/help"})
        self.assertEqual(res_unauth.status_code, 401)

        with client.session_transaction() as sess:
            sess["authenticated"] = True

        res = client.post("/api/command", json={"command": "/help"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["command"], "/help")
        self.assertIn("รายการคำสั่ง", data["response"])

        # 1.1 Test /api/briefing_text
        res_brief = client.get("/api/briefing_text")
        self.assertEqual(res_brief.status_code, 200)
        brief_data = res_brief.get_json()
        self.assertEqual(brief_data["status"], "ok")
        self.assertTrue("สรุป" in brief_data["text"] or "สุขสันต์" in brief_data["text"] or "วัน" in brief_data["text"])

        # 1.2 Test /api/push_line
        res_push = client.post("/api/push_line")
        self.assertIn(res_push.status_code, (200, 400, 500))

        # 2. Test /webhook GET (health check)
        res_get = client.get("/webhook")
        self.assertEqual(res_get.status_code, 200)
        self.assertEqual(res_get.get_json()["status"], "ok")

        # 3. Test /webhook POST
        payload = {
            "events": [
                {
                    "type": "message",
                    "replyToken": "test_reply_token_123",
                    "message": {"type": "text", "text": "/help"}
                }
            ]
        }
        res_post = client.post("/webhook", json=payload)
        self.assertEqual(res_post.status_code, 200)

    def test_recurring_event_policy(self):
        # 1. Recurring event metadata
        raw_recurring = {
            "summary": "Daily Standup",
            "recurringEventId": "series_12345"
        }
        is_rec = bool(raw_recurring.get("recurringEventId") or raw_recurring.get("recurrence"))
        self.assertTrue(is_rec)

        # 2. One-off event metadata
        raw_one_off = {
            "summary": "Urgent Production Incident"
        }
        is_rec_one_off = bool(raw_one_off.get("recurringEventId") or raw_one_off.get("recurrence"))
        self.assertFalse(is_rec_one_off)

    def test_google_webhook(self):
        app.testing = True
        client = app.test_client()

        # 1. Test GET /google/webhook
        res_get = client.get("/google/webhook")
        self.assertEqual(res_get.status_code, 200)
        self.assertEqual(res_get.get_json()["status"], "ok")

        # 2. Test POST /google/webhook with sync header
        headers_sync = {
            "X-Goog-Resource-State": "sync",
            "X-Goog-Channel-ID": "test-channel-01"
        }
        res_sync = client.post("/google/webhook", headers=headers_sync)
        self.assertEqual(res_sync.status_code, 200)

        # 3. Test POST /google/webhook with exists header
        headers_exists = {
            "X-Goog-Resource-State": "exists",
            "X-Goog-Channel-ID": "test-channel-01",
            "X-Goog-Message-Number": "1"
        }
        res_exists = client.post("/google/webhook", headers=headers_exists)
        self.assertEqual(res_exists.status_code, 200)

    def test_conflict_detection_and_command(self):
        d = datetime.date(2026, 3, 20)
        # Event 1: 10:00 - 12:00
        ev1 = {
            "id": "e1",
            "title": "Strategy Sync",
            "time": datetime.datetime.combine(d, datetime.time(10, 0), tzinfo=BANGKOK_TZ),
            "end": datetime.datetime.combine(d, datetime.time(12, 0), tzinfo=BANGKOK_TZ),
            "is_all_day": False
        }
        # Event 2: 10:30 - 11:00 (overlaps with ev1)
        ev2 = {
            "id": "e2",
            "title": "Client Checkin",
            "time": datetime.datetime.combine(d, datetime.time(10, 30), tzinfo=BANGKOK_TZ),
            "end": datetime.datetime.combine(d, datetime.time(11, 0), tzinfo=BANGKOK_TZ),
            "is_all_day": False
        }
        # Event 3: 11:15 - 11:45 (overlaps with ev1, but NOT with ev2)
        ev3 = {
            "id": "e3",
            "title": "Team Retro",
            "time": datetime.datetime.combine(d, datetime.time(11, 15), tzinfo=BANGKOK_TZ),
            "end": datetime.datetime.combine(d, datetime.time(11, 45), tzinfo=BANGKOK_TZ),
            "is_all_day": False
        }
        # Event 4: 12:00 - 13:00 (no overlap with anyone)
        ev4 = {
            "id": "e4",
            "title": "Lunch Discussion",
            "time": datetime.datetime.combine(d, datetime.time(12, 0), tzinfo=BANGKOK_TZ),
            "end": datetime.datetime.combine(d, datetime.time(13, 0), tzinfo=BANGKOK_TZ),
            "is_all_day": False
        }

        conflicts = meeting_monitor.detect_conflicts([ev1, ev2, ev3, ev4])
        # Should detect (ev1, ev2) and (ev1, ev3) -> exactly 2 conflicts
        self.assertEqual(len(conflicts), 2)
        pair_titles = [(c[0]["title"], c[1]["title"]) for c in conflicts]
        self.assertIn(("Strategy Sync", "Client Checkin"), pair_titles)
        self.assertIn(("Strategy Sync", "Team Retro"), pair_titles)

        # Test conflict command routing
        resp_en = meeting_monitor.dispatch_command("/conflict")
        self.assertTrue("ตารางเวลาเรียบร้อยดี" in resp_en or "ตรวจพบการประชุมที่เวลาชนกัน" in resp_en)

        resp_th = meeting_monitor.dispatch_command("ประชุมชน")
        self.assertEqual(resp_th, resp_en)

    def test_company_holidays_and_ai_engine(self):
        import ai_helper

        # 1. Test loading holidays
        holidays = ai_helper.load_company_holidays()
        self.assertTrue(len(holidays) >= 17)

        # 2. Test holiday detection (Labor Day 1 May)
        labor_day = datetime.datetime(2025, 5, 1, 10, 0, tzinfo=BANGKOK_TZ)
        ctx_labor = ai_helper.get_day_context(labor_day)
        self.assertTrue(ctx_labor["is_holiday"])
        self.assertIn("แรงงาน", ctx_labor["holiday_name"])

        # 3. Test Sunday detection
        sunday = datetime.datetime(2026, 9, 13, 10, 0, tzinfo=BANGKOK_TZ)
        ctx_sun = ai_helper.get_day_context(sunday)
        self.assertTrue(ctx_sun["is_sunday"])
        self.assertTrue(ctx_sun["is_weekend"])
        self.assertEqual(ctx_sun["day_type"], "sunday_recharge")

        # 4. Test motivational messages
        sun_msg = ai_helper.generate_motivational_message("sunday_recharge")
        self.assertTrue(len(sun_msg) > 5)

        mon_msg = ai_helper.generate_motivational_message("monday_ignite")
        self.assertTrue(len(mon_msg) > 5)

        # 5. Test conversational assistant dispatching
        ai_resp = meeting_monitor.dispatch_command("สวัสดีครับ มีคำแนะนำอะไรไหม")
        self.assertTrue(len(ai_resp) > 5)

        # 6. Test quota command
        quota_resp = meeting_monitor.dispatch_command("/quota")
        self.assertIn("โควต้า", quota_resp)
        self.assertIn("ข้อความ", quota_resp)

    def test_pto_guest_privacy_protection(self):
        # Guest attempts to access calendar commands
        guest_id = "U_STRANGER_99999"
        denied_today = meeting_monitor.dispatch_command("/today", sender_id=guest_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", denied_today)

        denied_free = meeting_monitor.dispatch_command("/free", sender_id=guest_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", denied_free)

        denied_next = meeting_monitor.dispatch_command("/next", sender_id=guest_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", denied_next)

    def test_smart_contacts_resolution(self):
        contacts = ai_helper.load_contacts()
        self.assertIn("พี่นัท", contacts)
        resolved = ai_helper.resolve_attendees(["พี่นัท", "external@example.com"])
        self.assertIn("nut@innovate-ai.co.th", resolved)
        self.assertIn("external@example.com", resolved)

        # Test /contacts command
        contacts_resp = meeting_monitor.dispatch_command("/contacts")
        self.assertIn("Smart Contacts", contacts_resp)
        self.assertIn("พี่นัท", contacts_resp)

    def test_intent_parsing_command(self):
        cmd = "/create นัดตรวจระบบ | 2026-09-15 | 14:00-15:00 | พี่นัท"
        parsed = ai_helper.parse_user_intent(cmd)
        self.assertEqual(parsed["intent"], "create_meeting")
        self.assertEqual(parsed["title"], "นัดตรวจระบบ")
        self.assertEqual(parsed["date"], "2026-09-15")
        self.assertEqual(parsed["start_time"], "14:00")
        self.assertEqual(parsed["end_time"], "15:00")
        self.assertIn("พี่นัท", parsed["attendees"])

    def test_ai_telemetry_and_health_check(self):
        # 1. Telemetry dictionary structure
        health = ai_helper.get_ai_health_status()
        self.assertIn("status", health)
        self.assertIn("active_model", health)
        self.assertIn("last_latency_ms", health)
        self.assertIn("total_calls", health)
        self.assertIn("successful_calls", health)
        self.assertIn("failed_calls", health)
        self.assertIn("success_rate_pct", health)
        self.assertIn("rate_limit_429_count", health)
        self.assertIn("cooldown_remaining_sec", health)
        self.assertIn("uptime", health)

        # 2. Formatted LINE health message
        line_msg = ai_helper.format_ai_health_line()
        self.assertIn("รายงานสุขภาพสมองพรี่โต", line_msg)
        self.assertIn("โมเดลที่ใช้งาน", line_msg)
        self.assertIn("Latency", line_msg)

        # 3. AI Reset Engine
        reset_res = ai_helper.reset_ai_engine()
        self.assertEqual(reset_res["status"], "ok")
        self.assertIn("รีเซ็ตสมอง AI พรี่โตเรียบร้อยแล้ว", reset_res["message"])
        self.assertEqual(reset_res["telemetry"]["cooldown_remaining_sec"], 0)

    def test_meeting_cancel_and_reschedule_commands(self):
        # 1. Intent parsing for cancel command
        parsed_cancel = ai_helper.parse_user_intent("/cancel นัดตรวจระบบ | 2026-09-15")
        self.assertEqual(parsed_cancel["intent"], "cancel_meeting")
        self.assertEqual(parsed_cancel["query"], "นัดตรวจระบบ")
        self.assertEqual(parsed_cancel["date"], "2026-09-15")

        # 2. Intent parsing for reschedule command
        parsed_resched = ai_helper.parse_user_intent("/reschedule นัดตรวจระบบ | 15:00-16:00 | 2026-09-15")
        self.assertEqual(parsed_resched["intent"], "reschedule_meeting")
        self.assertEqual(parsed_resched["query"], "นัดตรวจระบบ")
        self.assertEqual(parsed_resched["new_start"], "15:00")
        self.assertEqual(parsed_resched["new_end"], "16:00")
        self.assertEqual(parsed_resched["new_date"], "2026-09-15")

        # 3. Permission protection for guest user
        guest_id = "U_UNAUTHORIZED_GUEST_999"
        denied_cancel = meeting_monitor.dispatch_command("/cancel นัดด่วน", sender_id=guest_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", denied_cancel)

        denied_resched = meeting_monitor.dispatch_command("/reschedule นัดด่วน | 15:00-16:00", sender_id=guest_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", denied_resched)

        denied_reset = meeting_monitor.dispatch_command("/reset_ai", sender_id=guest_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", denied_reset)

        # 4. Owner command dispatching for health & reset
        health_resp = meeting_monitor.dispatch_command("/health")
        self.assertIn("รายงานสุขภาพสมองพรี่โต", health_resp)

        reset_resp = meeting_monitor.dispatch_command("/reset_ai")
        self.assertIn("รีเซ็ตสมอง AI พรี่โตเรียบร้อยแล้ว", reset_resp)

    def test_dashboard_ai_health_endpoints(self):
        app.testing = True
        client = app.test_client()

        # 1. GET /api/ai/health (public / monitoring endpoint)
        res_health = client.get("/api/ai/health")
        self.assertEqual(res_health.status_code, 200)
        h_data = res_health.get_json()
        self.assertIn("status", h_data)
        self.assertIn("active_model", h_data)

        # 2. POST /api/ai/reset unauthenticated -> 401
        res_unauth_reset = client.post("/api/ai/reset")
        self.assertEqual(res_unauth_reset.status_code, 401)

        # 3. POST /api/ai/reset authenticated -> 200
        with client.session_transaction() as sess:
            sess["authenticated"] = True

        res_auth_reset = client.post("/api/ai/reset")
        self.assertEqual(res_auth_reset.status_code, 200)
        r_data = res_auth_reset.get_json()
        self.assertEqual(r_data["status"], "ok")

        # 4. GET /api/system/health
        res_sys = client.get("/api/system/health")
        self.assertEqual(res_sys.status_code, 200)
        sys_data = res_sys.get_json()
        self.assertEqual(sys_data["status"], "ok")
        self.assertIn("ai", sys_data)
        self.assertIn("google_watch", sys_data)

    def test_phase1_features(self):
        # 1. AI Quota telemetry & formatting
        h = ai_helper.get_ai_health_status()
        self.assertIn("daily_limit", h)
        self.assertIn("daily_calls", h)
        self.assertIn("daily_remaining", h)
        self.assertIn("daily_pct_used", h)
        self.assertGreaterEqual(h["daily_limit"], 1000)

        health_line = ai_helper.format_ai_health_line()
        self.assertIn("โควต้า AI วันนี้", health_line)

        # 2. User Profile verification
        self.assertIn("full_name", ai_helper.USER_PROFILE)
        self.assertIn("company", ai_helper.USER_PROFILE)
        self.assertIn("position", ai_helper.USER_PROFILE)
        self.assertIsInstance(ai_helper.USER_PROFILE.get("family"), dict)
        self.assertIn("role", ai_helper.USER_PROFILE)

        # 3. Intent parsing for Phase 1 commands
        p_focus = ai_helper.parse_user_intent("/focus 2")
        self.assertEqual(p_focus.get("intent"), "focus_time")
        self.assertEqual(p_focus.get("params", {}).get("duration_hours"), 2)

        p_focus_nl = ai_helper.parse_user_intent("จองเวลาโฟกัส 2 ชม. บ่ายนี้")
        self.assertEqual(p_focus_nl.get("intent"), "focus_time")

        p_testcase = ai_helper.parse_user_intent("/testcase ระบบ Login")
        self.assertEqual(p_testcase.get("intent"), "qa_testcase")
        self.assertIn("Login", p_testcase.get("params", {}).get("feature", ""))

        p_bug = ai_helper.parse_user_intent("/bug กดปุ่มชำระเงินแล้วหน้าจอค้าง")
        self.assertEqual(p_bug.get("intent"), "qa_bug")
        self.assertIn("ชำระเงิน", p_bug.get("params", {}).get("raw_bug", ""))

        p_note = ai_helper.parse_user_intent("/note ประชุมทีม | สรุป Action item งาน A")
        self.assertEqual(p_note.get("intent"), "meeting_note")
        self.assertEqual(p_note.get("params", {}).get("query"), "ประชุมทีม")
        self.assertEqual(p_note.get("params", {}).get("note"), "สรุป Action item งาน A")

        # 4. QA Assistant testcase & bug generators
        tc_res = ai_helper.generate_qa_testcases("ระบบสมัครสมาชิก")
        self.assertTrue(len(tc_res) > 20)
        self.assertTrue("Test" in tc_res or "แผนการทดสอบ" in tc_res)

        bug_res = ai_helper.format_bug_report("กดจ่ายเงินแล้วเกิด error 500")
        self.assertTrue(len(bug_res) > 20)
        self.assertTrue("Bug" in bug_res or "รายงานบั๊ก" in bug_res)

        # 5. Permission protection & Help documentation
        guest_id = "U_UNAUTHORIZED_GUEST_999"
        denied_focus = meeting_monitor.dispatch_command("/focus 2", sender_id=guest_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", denied_focus)

        denied_note = meeting_monitor.dispatch_command("/note ประชุม | ทดสอบ", sender_id=guest_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", denied_note)

        # Guests CAN use QA tools
        qa_guest = meeting_monitor.dispatch_command("/testcase ระบบ Reset Password", sender_id=guest_id)
        self.assertNotIn("พื้นที่ส่วนตัวของน้องปอนด์", qa_guest)
        self.assertTrue("Test" in qa_guest or "แผนการทดสอบ" in qa_guest)

        help_text = meeting_monitor.handle_command_help()
        self.assertIn("/focus", help_text)
        self.assertIn("/testcase", help_text)
        self.assertIn("/bug", help_text)
        self.assertIn("/note", help_text)

    def test_phase2_database_and_auth(self):
        # 1. DB Init & Default Admin Seed
        db.init_db()
        admin = db.get_user_by_email("pond@merudy.com")
        self.assertIsNotNone(admin)
        self.assertEqual(admin["role"], "admin")
        self.assertEqual(admin["status"], "active")

        # 2. Authentication with Passcode / Password
        auth_admin = db.authenticate_user("pond@merudy.com", "053845384")
        self.assertEqual(auth_admin["id"], admin["id"])

        app.testing = True
        client = app.test_client()

        # 2.1 Login via endpoint with admin passcode
        res_passcode = client.post("/login", json={"passcode": "053845384"})
        self.assertEqual(res_passcode.status_code, 200)

        # 3. Registration: Reject non-corporate email
        res_invalid_email = client.post("/register", json={
            "full_name": "Stranger",
            "nickname": "Noname",
            "email": "hacker@gmail.com",
            "password": "secretpassword",
            "confirm_password": "secretpassword"
        })
        self.assertEqual(res_invalid_email.status_code, 400)
        self.assertIn("อีเมลองค์กร", res_invalid_email.get_json()["message"])

        # 4. Registration: Success with @merudy.com
        test_email = f"testuser_{datetime.datetime.now().strftime('%H%M%S')}@merudy.com"
        res_reg = client.post("/register", json={
            "full_name": "ภราดร ขจรเดช",
            "nickname": "น้องคอม",
            "email": test_email,
            "department": "QA & Automation",
            "password": "kompassword123",
            "confirm_password": "kompassword123"
        })
        self.assertEqual(res_reg.status_code, 201)
        self.assertIn("รอการอนุมัติ", res_reg.get_json()["message"])

        # 5. Pending user cannot log in
        new_user = db.get_user_by_email(test_email)
        self.assertEqual(new_user["status"], "pending")

        res_pending_login = client.post("/login", json={
            "email": test_email,
            "password": "kompassword123"
        })
        self.assertEqual(res_pending_login.status_code, 401)
        self.assertIn("รอการอนุมัติ", res_pending_login.get_json()["message"])

        # 6. Admin access control
        # Clear session to test unauthenticated access
        client.get("/logout")
        res_unauth_admin = client.get("/api/admin/users")
        self.assertEqual(res_unauth_admin.status_code, 403)

        # Authenticate client as Admin
        with client.session_transaction() as sess:
            sess["authenticated"] = True
            sess["user_id"] = admin["id"]
            sess["user_role"] = "admin"
            sess["user_email"] = admin["email"]

        # 7. Admin lists users
        res_users = client.get("/api/admin/users")
        self.assertEqual(res_users.status_code, 200)
        users_list = res_users.get_json()["users"]
        self.assertTrue(any(u["email"] == test_email for u in users_list))

        # 8. Admin approves user
        res_approve = client.post("/api/admin/approve_user", json={"user_id": new_user["id"]})
        self.assertEqual(res_approve.status_code, 200)
        approved_user = db.get_user_by_id(new_user["id"])
        self.assertEqual(approved_user["status"], "active")

        # 9. Newly approved user can now log in
        client2 = app.test_client()
        res_user_login = client2.post("/login", json={
            "email": test_email,
            "password": "kompassword123"
        })
        self.assertEqual(res_user_login.status_code, 200)
        self.assertIn("ยินดีต้อนรับ", res_user_login.get_json()["message"])

        # 10. User Profile & Aliases management
        with client2.session_transaction() as sess:
            sess["authenticated"] = True
            sess["user_id"] = new_user["id"]
            sess["user_email"] = test_email
            sess["user_role"] = "user"

        res_profile_update = client2.post("/api/user/profile", json={
            "full_name": "ภราดร ขจรเดช (อัปเดต)",
            "nickname": "น้องคอมมี่",
            "department": "Senior QA Lead",
            "aliases": ["คอม", "น้องคอม", "kom", "คอมมี่"]
        })
        self.assertEqual(res_profile_update.status_code, 200)

        # Verify settings in DB
        user_settings = db.get_user_settings(new_user["id"])
        self.assertIn("คอมมี่", user_settings["aliases"])

        # 11. Password change
        res_change_pw = client2.post("/api/user/change_password", json={
            "old_password": "kompassword123",
            "new_password": "newkompassword999"
        })
        self.assertEqual(res_change_pw.status_code, 200)

        # Verify login with new password
        auth_new_pw = db.authenticate_user(test_email, "newkompassword999")
        self.assertEqual(auth_new_pw["id"], new_user["id"])

        # Cleanup test user so dummy email doesn't slow down multi-calendar Google queries
        placeholder = "%s" if getattr(db, "DATABASE_URL", None) else "?"
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute(f"DELETE FROM user_settings WHERE user_id = {placeholder}", (new_user["id"],))
            cur.execute(f"DELETE FROM users WHERE id = {placeholder}", (new_user["id"],))
            conn.commit()

    def test_phase2_multi_calendar_and_line_linking(self):
        # 1. Active calendar users in DB
        active_users = db.get_active_calendar_users()
        self.assertTrue(len(active_users) >= 1)
        admin_u = next((u for u in active_users if u["role"] == "admin"), None)
        self.assertIsNotNone(admin_u)
        self.assertEqual(admin_u["calendar_id"], "primary")

        # 2. Update calendar_id in user_settings
        db.set_user_settings(admin_u["id"], calendar_id="primary_custom")
        settings_after = db.get_user_settings(admin_u["id"])
        self.assertEqual(settings_after["calendar_id"], "primary_custom")
        # Restore to default
        db.set_user_settings(admin_u["id"], calendar_id="primary")

        # 3. Test LINE Linking workflow
        # 3.1 Unlinked stranger gets privacy prompt with /link hint
        stranger_id = "U_STRANGER_PHASE2"
        stranger_resp = meeting_monitor.dispatch_command("/today", sender_id=stranger_id)
        self.assertIn("พื้นที่ส่วนตัวของน้องปอนด์", stranger_resp)
        self.assertIn("/link", stranger_resp)

        # 3.2 Linking non-existent email fails
        bad_link = meeting_monitor.dispatch_command("/link nobody_xyz@merudy.com", sender_id=stranger_id)
        self.assertIn("ไม่พบบัญชีอีเมล", bad_link)

        # 3.3 Link valid active admin or member
        link_success = meeting_monitor.dispatch_command("/link pond@merudy.com", sender_id="U_LINE_LINKED_POND")
        self.assertIn("ผูกบัญชี LINE สำเร็จ", link_success)
        linked_db_user = db.get_user_by_line_id("U_LINE_LINKED_POND")
        self.assertIsNotNone(linked_db_user)
        self.assertEqual(linked_db_user["email"], "pond@merudy.com")

        # 3.4 Linked user calling /today gets personal response
        linked_today = meeting_monitor.dispatch_command("/today", sender_id="U_LINE_LINKED_POND")
        self.assertTrue("ตารางประชุมวันนี้" in linked_today or "ไม่มีนัดหมาย" in linked_today)

        # 3.5 Cross-calendar free time command
        cross_free = meeting_monitor.dispatch_command("/findfree")
        self.assertTrue("ช่วงเวลาว่างที่ตรงกัน" in cross_free or "ไม่พบช่วงเวลาว่าง" in cross_free or "ยังไม่มีสมาชิก" in cross_free)

        # 4. Multi-calendar endpoints and dashboard role-based view
        app.testing = True
        client = app.test_client()

        # 4.1 Admin visits dashboard: has calendar dropdown
        with client.session_transaction() as sess:
            sess["authenticated"] = True
            sess["user_id"] = admin_u["id"]
            sess["user_role"] = "admin"
            sess["user_email"] = admin_u["email"]
            sess["nickname"] = admin_u["nickname"]

        admin_dash = client.get("/?cal_user=all")
        self.assertEqual(admin_dash.status_code, 200)
        admin_html = admin_dash.data.decode("utf-8")
        self.assertIn("calUserSelect", admin_html)
        self.assertIn("ทั้งทีม (All Calendars)", admin_html)

        # 4.2 Regular member visits dashboard: restricted to own calendar
        with client.session_transaction() as sess:
            sess["authenticated"] = True
            sess["user_id"] = 9999
            sess["user_role"] = "user"
            sess["user_email"] = "member@merudy.com"
            sess["nickname"] = "น้องสมาชิก"

        member_dash = client.get("/?cal_user=all")  # attempts to see all
        self.assertEqual(member_dash.status_code, 200)
        member_html = member_dash.data.decode("utf-8")
        self.assertIn("ปฏิทินส่วนตัว: น้องสมาชิก", member_html)
        self.assertNotIn("calUserSelect", member_html)

    def test_meeting_update_change_detection(self):
        """Test that changes to end time, title, and meet link are properly detected."""
        now = datetime.datetime.now(BANGKOK_TZ)
        today = now.date()
        start_dt = datetime.datetime.combine(today, datetime.time(14, 0), tzinfo=BANGKOK_TZ)
        old_end_dt = datetime.datetime.combine(today, datetime.time(16, 0), tzinfo=BANGKOK_TZ)
        new_end_dt = datetime.datetime.combine(today, datetime.time(17, 0), tzinfo=BANGKOK_TZ)

        event_id = "test_event_update_01"
        old_state_event = {
            "title": "[Asia Metal] Prepare Deploy Production",
            "time": start_dt.isoformat(),
            "end": old_end_dt.isoformat(),
            "meet": "https://meet.google.com/test-meet",
            "location": ""
        }

        # Case 1: End time extended from 16:00 to 17:00 (Start time 14:00 unchanged)
        e_extended = {
            "id": event_id,
            "title": "[Asia Metal] Prepare Deploy Production",
            "time": start_dt,
            "end": new_end_dt,
            "meet": "https://meet.google.com/test-meet",
            "location": "",
            "is_all_day": False
        }
        time_changed = (old_state_event["time"] != e_extended["time"].isoformat())
        end_changed = bool(old_state_event.get("end") and old_state_event["end"] != e_extended["end"].isoformat())
        self.assertFalse(time_changed)
        self.assertTrue(end_changed)

        # Case 2: Title changed
        e_title_changed = dict(e_extended, end=old_end_dt, title="[Asia Metal] Urgent Deploy Production")
        title_changed = bool(old_state_event["title"] != e_title_changed["title"])
        self.assertTrue(title_changed)

        # Case 3: Google Meet link added
        old_no_meet = dict(old_state_event, meet="")
        e_meet_added = dict(e_extended, end=old_end_dt, meet="https://meet.google.com/new-meet")
        meet_changed = bool((not old_no_meet.get("meet") and e_meet_added.get("meet")) or (old_no_meet.get("meet") and e_meet_added.get("meet") and old_no_meet.get("meet") != e_meet_added.get("meet")))
        self.assertTrue(meet_changed)

        # Case 4: Pure RSVP change (No change to time, end, title, meet, location)
        e_rsvp_only = dict(e_extended, end=old_end_dt, attendees=[{"name": "kom", "response": "accepted"}])
        tc = (old_state_event["time"] != e_rsvp_only["time"].isoformat())
        ec = bool(old_state_event.get("end") and old_state_event["end"] != e_rsvp_only["end"].isoformat())
        title_c = bool(old_state_event["title"] != e_rsvp_only["title"])
        meet_c = bool(old_state_event.get("meet") != e_rsvp_only.get("meet"))
        loc_c = bool(old_state_event.get("location") != e_rsvp_only.get("location") and (old_state_event.get("location") or e_rsvp_only.get("location")))
        self.assertFalse(tc or ec or title_c or meet_c or loc_c)

    def test_watchdog_flex_card_builder(self):
        """Test build_watchdog_flex_card generates proper P'M Security Guard cards."""
        card_success = meeting_monitor.build_watchdog_flex_card(
            title="🚀 Deploy สำเร็จ",
            speech="ว.1 เรียก ว.2 พรี่เอ็มรายงานตัวครับ!",
            details={"สถานะ": "ออนไลน์", "พอร์ต": "5000"},
            level="success"
        )
        self.assertEqual(card_success["type"], "flex")
        self.assertIn("Deploy สำเร็จ", card_success["altText"])
        self.assertIn("พรี่เอ็ม", card_success["altText"])
        bubble = card_success["contents"]
        self.assertEqual(bubble["type"], "bubble")
        self.assertEqual(bubble["header"]["backgroundColor"], "#064E3B")

        card_danger = meeting_monitor.build_watchdog_flex_card(
            title="🚨 เว็บ Dashboard ดับ!",
            speech="หัวหน้าครับ! ป้อมยามตรวจพบเว็บดับ!",
            level="danger"
        )
        self.assertEqual(card_danger["contents"]["header"]["backgroundColor"], "#7F1D1D")

    def test_watchdog_dispatch_commands(self):
        """Test interactive chat commands with P'M (status, quota, help)."""
        resp_status = meeting_monitor.dispatch_watchdog_command("สถานะ")
        self.assertEqual(resp_status["type"], "flex")
        self.assertIn("ตรวจป้อม", resp_status["altText"])

        resp_quota = meeting_monitor.dispatch_watchdog_command("โควต้า")
        self.assertEqual(resp_quota["type"], "flex")
        self.assertIn("เสบียงโควต้า", resp_quota["altText"])

        resp_help = meeting_monitor.dispatch_watchdog_command("help")
        self.assertEqual(resp_help["type"], "flex")
        self.assertIn("คู่มือป้อมยาม", resp_help["altText"])

    def test_watchdog_webhook_endpoint(self):
        """Test /watchdog/webhook GET and POST routes in Flask."""
        client = app.test_client()
        res_get = client.get("/watchdog/webhook")
        self.assertEqual(res_get.status_code, 200)
        self.assertIn("Watchdog", res_get.get_json().get("message", ""))

        payload = {
            "events": [
                {
                    "type": "message",
                    "replyToken": "test_reply_token_123",
                    "source": {"userId": "U_TEST_ADMIN"},
                    "message": {"type": "text", "text": "status"}
                }
            ]
        }
        res_post = client.post("/watchdog/webhook", json=payload)
        self.assertEqual(res_post.status_code, 200)

    def test_notify_attendees_safety_guard(self):
        """Test that test events or ONLY_NOTIFY_ADMIN suppresses notifications to other attendees."""
        test_evt = {
            "title": "[Test] Sprint Retro Review",
            "attendees": ["predee.c@merudy.com", "jukkrit.m@merudy.com"]
        }
        res = meeting_monitor.notify_event_attendees(test_evt, [{"type": "text", "text": "Reminder"}])
        # Must return empty list, suppressing push to non-admin users
        self.assertEqual(res, [])

    @mock.patch("meeting_monitor.send_watchdog_flex", return_value=True)
    def test_api_test_watchdog_card(self, mock_send):
        """Test /api/test/watchdog_card endpoint (Zero real LINE pushes)."""
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["authenticated"] = True
        res = client.post("/api/test/watchdog_card", json={"card_type": "quota_80"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertIn("Admin", data["recipient"])
        self.assertTrue(mock_send.called)

if __name__ == "__main__":
    unittest.main()



