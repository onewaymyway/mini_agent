"""tests/test_desktop_pending_inbox.py

待办面板必须与托盘计数用同一口径（/v1/inbox，遍历所有活跃会话）。
旧实现读 /v1/interactions/pending 只看全局默认 bridge，独立会话里的提问
会被气泡提示到，面板却显示"没有待处理事项"。

运行方式：
    PYTHONPATH=src:apps/mini_agent_desktop python3 -m pytest tests/test_desktop_pending_inbox.py -q
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_DESKTOP = Path(__file__).resolve().parents[1] / "apps" / "mini_agent_desktop"
if str(_DESKTOP) not in sys.path:
    sys.path.insert(0, str(_DESKTOP))

from mini_agent_desktop.attention import collect_pending  # noqa: E402


class _FakeApi:
    def __init__(self, inbox=None, inbox_error=None, cron=None):
        self._inbox = inbox
        self._inbox_error = inbox_error
        self._cron = cron or []
        self.legacy_called = False

    def inbox(self):
        if self._inbox_error is not None:
            raise self._inbox_error
        return {"items": self._inbox or []}

    # 旧接口不应再被调用
    def interactions_pending(self):
        self.legacy_called = True
        return []

    def permissions_pending(self):
        self.legacy_called = True
        return []

    def cron_questions_pending(self, limit=20):
        return self._cron


class CollectPendingTests(unittest.TestCase):
    def test_interaction_from_any_session_is_listed(self) -> None:
        api = _FakeApi(inbox=[{
            "type": "interaction",
            "session_id": "independent-session-1",
            "req_id": "ix-42",
            "summary": "选择部署环境",
            "interaction_kind": "ask_user_choice",
            "data": {"question": "选择部署环境", "options": ["staging", "prod"], "hint": "二选一"},
        }])
        items = collect_pending(api)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it.kind, "interaction")
        self.assertEqual(it.ref_id, "ix-42")
        self.assertEqual(it.title, "选择部署环境")
        self.assertEqual(it.options, ("staging", "prod"))
        self.assertEqual(it.interaction_kind, "ask_user_choice")
        self.assertFalse(api.legacy_called)

    def test_permission_item_has_tool_context(self) -> None:
        api = _FakeApi(inbox=[{
            "type": "permission", "session_id": "s", "req_id": "p-1",
            "summary": "bash", "tool_name": "bash", "tool_input": {"cmd": "ls"},
        }])
        items = collect_pending(api)
        self.assertEqual(items[0].kind, "permission")
        self.assertEqual(items[0].ref_id, "p-1")
        self.assertIn("bash", items[0].title)

    def test_non_pending_types_are_ignored(self) -> None:
        api = _FakeApi(inbox=[{"type": "objective_failed", "summary": "x"}])
        self.assertEqual(collect_pending(api), [])

    def test_inbox_failure_keeps_cron_questions(self) -> None:
        api = _FakeApi(inbox_error=RuntimeError("down"),
                       cron=[{"question_id": "q1", "question": "是否继续？", "options": ["是", "否"]}])
        items = collect_pending(api)
        self.assertEqual([i.kind for i in items], ["cron"])


if __name__ == "__main__":
    unittest.main()
