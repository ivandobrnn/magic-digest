"""Regression checks for interrupted sends. No network or Git writes."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import digest


class DigestRecoveryTests(unittest.TestCase):
    def run_digest(self, responses, pending=None, previous_published=False, mode="publish", keys=("a","b","c"), status_error=False):
        today = datetime.now(timezone(timedelta(hours=3))).date().isoformat()
        items = {key: {"first_seen": today, "category": "X", "source": "X", "title": key, "url": "https://example.invalid", "image": "", "video": ""} for key in keys}
        if previous_published:
            items["a"]["published"] = 100
        state = {"items": items, "urls": {}, "last_issue": "2020-01-01"}
        if pending:
            state["pending"] = {"key": pending, "date": today}
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "state.json"
            file.write_text(json.dumps(state), encoding="utf-8")
            saves = []
            def save_state(state, push):
                saves.append(json.loads(json.dumps(state)))
                file.write_text(json.dumps(state), encoding="utf-8")
            def tg(method, payload):
                if status_error and method == "editMessageText":
                    raise digest.TelegramResponseUnknown("test")
                return {"message_id": 999}, 0
            with patch.object(digest, "STATE", file), patch.object(digest, "save", side_effect=save_state), patch.object(digest,"collect"), patch.object(digest,"publish_item",side_effect=responses) as sender, patch.object(digest,"telegram",side_effect=tg) as tele, patch.object(digest.time,"sleep"), patch.dict(os.environ,{"MODE":mode,"GITHUB_ACTIONS":"true","TELEGRAM_BOT_TOKEN":"test","TELEGRAM_CHAT_ID":"test","BUTTON_MESSAGE_ID":"123"}):
                failure = None
                try:
                    digest.main()
                except SystemExit as exc:
                    failure = str(exc)
                result=json.loads(file.read_text(encoding="utf-8"))
                sent=[call.args[0]["title"] for call in sender.call_args_list]
                return result,sent,failure,saves,tele.call_args_list

    def test_previous_pending_skips_only_one(self):
        state,sent,failure,_,_=self.run_digest([({"message_id":101},0),({"message_id":102},0)],pending="a",status_error=True)
        self.assertEqual(sent,["b","c"])
        self.assertNotIn("pending",state)
        self.assertIn("a",state["uncertain_deliveries"])
        self.assertNotIn("published",state["items"]["a"])
        self.assertIsNone(failure)

    def test_unknown_then_success(self):
        state,sent,failure,_,calls=self.run_digest([digest.TelegramResponseUnknown("timeout"),({"message_id":101},0),({"message_id":102},0)])
        self.assertEqual(sent,["a","b","c"])
        self.assertIn("a",state["uncertain_deliveries"])
        self.assertNotIn("pending",state)
        self.assertEqual(state["items"]["c"]["published"],102)
        self.assertTrue(any("Опубликовано карточек: 2." in c.args[1].get("text","") for c in calls))
        self.assertIsNone(failure)

    def test_bad_card_continues(self):
        state,sent,failure,_,_=self.run_digest([(None,400),({"message_id":101},0),({"message_id":102},0)])
        self.assertEqual(sent,["a","b","c"])
        self.assertIn("rejected_on",state["items"]["a"])
        self.assertNotIn("pending",state)
        self.assertIsNone(failure)

    def test_outage_no_pending(self):
        state,sent,failure,_,_=self.run_digest([digest.TelegramResponseUnknown("timeout"), (None,502)])
        self.assertEqual(sent,["a","b"])
        self.assertEqual(set(state["uncertain_deliveries"]),{"a","b"})
        self.assertNotIn("pending",state)
        self.assertNotIn("published",state["items"]["c"])
        self.assertEqual(state["last_issue"],"2020-01-01")
        self.assertIsNotNone(failure)

    def test_existing_history_preserved(self):
        state,sent,failure,_,_=self.run_digest([({"message_id":101},0),({"message_id":102},0)],pending="a",previous_published=True)
        self.assertEqual(sent,["b","c"])
        self.assertEqual(state["items"]["a"]["published"],100)
        self.assertNotIn("a",state.get("uncertain_deliveries",{}))
        self.assertIsNone(failure)

    def test_rate_limit_no_pending(self):
        state,sent,failure,_,_=self.run_digest([(None,429)])
        self.assertEqual(sent,["a"])
        self.assertNotIn("pending",state)
        self.assertNotIn("a",state.get("uncertain_deliveries",{}))
        self.assertIsNotNone(failure)

if __name__=="__main__":
    unittest.main()
