"""单元测试：过滤与 payload 解析（无网络）。"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP_EXAMPLE = str(ROOT / "account-feishu-map.json.example")

os.environ.setdefault("ZENTAO_BASE_URL", "http://zentao.example.com/zentao")
os.environ.setdefault("ZENTAO_ACCOUNT", "ops-bot")
os.environ.setdefault("ZENTAO_PASSWORD", "test")
os.environ["ACCOUNT_FEISHU_MAP_FILE"] = MAP_EXAMPLE

spec = importlib.util.spec_from_file_location(
    "zentao_webhook",
    ROOT / "zentao-bug-feishu-webhook.py",
)
mod = importlib.util.module_from_spec(spec)
sys.modules["zentao_webhook"] = mod
spec.loader.exec_module(mod)


class TestNormalizePayload(unittest.TestCase):
    def test_parses_bug_id_from_text(self):
        payload = {"text": "张三 指派 Bug bug-view-1234.html 给 李四"}
        out = mod.normalize_webhook_payload(payload)
        self.assertEqual(out["objectType"], "bug")
        self.assertEqual(out["objectID"], 1234)
        self.assertEqual(out.get("action"), "assigned")

    def test_keeps_existing_bug_payload(self):
        payload = {"objectType": "bug", "objectID": 99, "action": "opened"}
        out = mod.normalize_webhook_payload(payload)
        self.assertEqual(out["objectID"], 99)


class TestRelatedReasons(unittest.TestCase):
    def setUp(self):
        for key in (
            "MATCH_ASSIGNED",
            "MATCH_OPENED",
            "MATCH_RESOLVED",
            "MATCH_CLOSED",
            "MATCH_MAILTO",
            "MATCH_ACTOR",
            "MATCH_LAST_EDITED",
        ):
            os.environ[key] = "1"

    def test_assigned_to_account(self):
        bug = {"assignedTo": "zhangsan", "openedBy": "admin"}
        reasons = mod.related_reasons(bug, "admin", "zhangsan")
        self.assertIn("assignedTo", reasons)

    def test_actor_match(self):
        bug = {"assignedTo": "lisi"}
        reasons = mod.related_reasons(bug, "zhangsan", "zhangsan")
        self.assertIn("actor", reasons)


class TestFindRecipients(unittest.TestCase):
    def test_skips_placeholder_webhook(self):
        account_map = {
            "zhangsan": "https://open.feishu.cn/open-apis/bot/v2/hook/请替换为张三个人群的token",
        }
        bug = {"assignedTo": "zhangsan"}
        recipients = mod.find_recipients(bug, "admin", account_map)
        self.assertEqual(recipients, [])


class TestFormatMessage(unittest.TestCase):
    def test_title_contains_account_not_at(self):
        hook = {"action": "assigned", "objectID": 1, "actor": "admin", "date": "2026-01-01"}
        bug = {"title": "测试", "severity": 3, "assignedTo": "zhangsan", "openedBy": "admin"}
        msg = mod.format_message(hook, bug, "zhangsan")
        self.assertIn("【禅道 Bug 提醒 · zhangsan】", msg)
        self.assertNotIn("@zhangsan", msg)


if __name__ == "__main__":
    unittest.main()
