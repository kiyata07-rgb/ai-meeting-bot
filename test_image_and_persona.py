import unittest
import os
import datetime
from zoneinfo import ZoneInfo
from PIL import Image

import ai_helper
import meeting_monitor
import card_generator

BANGKOK_TZ = ZoneInfo("Asia/Bangkok")

class TestImageAndPersonaSystem(unittest.TestCase):

    def test_pto_meme_prompt_builders(self):
        owner_prompt = ai_helper.build_pto_owner_prompt(calendar_context_summary="ประชุม 10:00", user_name="น้องปอนด์")
        self.assertIn("มีมพรี่โต", owner_prompt)
        self.assertIn("เบิ้มๆ คือลือ", owner_prompt)
        self.assertIn("Roast-back", owner_prompt)
        self.assertIn("มึง", owner_prompt)
        self.assertIn("Software Testing", owner_prompt)

        guest_prompt = ai_helper.build_pto_guest_prompt()
        self.assertIn("มีมพี่โตสายเบิ้ม", guest_prompt)
        self.assertIn("STRICT PRIVACY", guest_prompt)

    def test_image_generation_urls(self):
        url, prompt = ai_helper.generate_ai_image_url("sunset office desk")
        self.assertTrue(url.startswith("https://image.pollinations.ai/prompt/"))
        self.assertIn("flux", url)
        self.assertIn("1024", url)
        self.assertIsInstance(prompt, str)

    def test_dispatch_image_and_card_commands(self):
        # 1. /draw or /image command
        res_image = meeting_monitor.dispatch_command("/draw cute bulldog in space")
        self.assertIsInstance(res_image, list)
        self.assertEqual(len(res_image), 2)
        self.assertEqual(res_image[0]["type"], "image")
        self.assertTrue(res_image[0]["originalContentUrl"].startswith("https://image.pollinations.ai/"))
        self.assertEqual(res_image[1]["type"], "text")
        self.assertIn("FLUX.1", res_image[1]["text"])

        # 2. /card command
        res_card = meeting_monitor.dispatch_command("/card")
        self.assertIsInstance(res_card, list)
        self.assertEqual(len(res_card), 2)
        self.assertEqual(res_card[0]["type"], "image")
        self.assertIn("agenda_today.png", res_card[0]["originalContentUrl"])
        self.assertEqual(res_card[1]["type"], "text")

    def test_visual_card_generation(self):
        now = datetime.datetime.now(BANGKOK_TZ)
        data = {
            "date_str": "วันจันทร์ที่ 15 ก.ย. 2569",
            "total_meetings": 2,
            "total_hours": 2.0,
            "free_hours": 6.0,
            "pomodoro_count": 5,
            "efficiency_score": 96,
            "completed_meetings": [
                {"time": "10:00 - 11:00", "summary": "Daily Standup"},
                {"time": "14:00 - 15:00", "summary": "API Automation Testing"}
            ],
            "tomorrow_meetings_count": 3,
            "pto_message": "พักผ่อนเยอะๆ ไอ้น้องชาย คืนนี้อย่าหันหลังให้พรี่นะ เบิ้มๆ ครับ! 💪"
        }
        wrapup_path = card_generator.generate_evening_wrapup_card(data)
        self.assertTrue(os.path.exists(wrapup_path))
        with Image.open(wrapup_path) as im:
            self.assertEqual(im.size, (1080, 1350))

        events = [
            {"start": "10:00", "end": "11:00", "summary": "Test Meeting", "meet_link": "https://meet.google.com/test"}
        ]
        agenda_path = card_generator.generate_agenda_card(events)
        self.assertTrue(os.path.exists(agenda_path))
        with Image.open(agenda_path) as im:
            self.assertEqual(im.size, (1080, 1350))

    def test_next_gen_flex_builders(self):
        now = datetime.datetime.now(BANGKOK_TZ)
        event = {
            "id": "evt999",
            "title": "Release Go/No-Go Decision",
            "time": now + datetime.timedelta(minutes=10),
            "end": now + datetime.timedelta(minutes=40),
            "meet": "https://meet.google.com/go-no-go"
        }
        # 1. 10m reminder flex
        msg10 = meeting_monitor.build_meeting_flex_message(event, "10m", "เริ่มในอีก 10 นาที (เตรียมตัวเข้าห้องประชุม)")
        self.assertEqual(msg10["type"], "flex")
        bubble = msg10["contents"]
        self.assertEqual(bubble["header"]["backgroundColor"], "#1E40AF")
        btn = bubble["footer"]["contents"][0]
        self.assertEqual(btn["action"]["label"], "🎥 เข้าห้องประชุม (Google Meet)")
        self.assertEqual(btn["action"]["uri"], "https://meet.google.com/go-no-go")

        # 2. Member approval flex
        user_info = {
            "full_name": "สมชาย รักงาน",
            "nickname": "ชาย",
            "email": "somchai@merudy.com",
            "department": "Backend Engineer"
        }
        member_flex = meeting_monitor.build_member_alert_flex(user_info)
        self.assertEqual(member_flex["type"], "flex")
        self.assertIn("สมชาย", member_flex["altText"])

        # 3. Morning briefing flex
        briefing_flex = meeting_monitor.build_morning_briefing_flex([event], "สวัสดีเช้าวันใหม่ ลุยงานให้เต็มที่ครับ", "วันจันทร์ที่ 15/09/2569")
        self.assertEqual(briefing_flex["type"], "flex")
        self.assertIn("MORNING BRIEFING", briefing_flex["contents"]["header"]["contents"][0]["text"])

if __name__ == "__main__":
    unittest.main()
