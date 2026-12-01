"""tests/test_goal_negotiate_loop_bounded.py

目标协商循环必须有界：
- 超时/中断（ask 返回 None）最多重问 _NEGOTIATE_MAX_NONE_RETRIES 次，之后放弃；
- 连续空回答达到上限放弃；
- /confirm、/cancel 立即结束，不再重问。

运行：PYTHONPATH=src python3 -m pytest tests/test_goal_negotiate_loop_bounded.py -q
"""

from __future__ import annotations

import unittest
from unittest import mock

from mini_agent.cli.commands import goal_mode_cmd as gmc


class _Spec:
    def __init__(self) -> None:
        self.confirmed = False
        self.goal_text = "demo"

    def render_summary_for_user(self) -> str:
        return "SUMMARY"

    def validate_verifiability(self):
        return []


class _Builder:
    _cfg = None


def _run(answers):
    """answers: 依次返回给 interaction.ask 的结果（dict 或 None）。"""
    it = iter(answers)
    calls = {"n": 0}

    def fake_ask(kind, display, local_read, **kw):
        calls["n"] += 1
        return next(it)

    spec = _Spec()
    with mock.patch("mini_agent.interaction.ask", side_effect=fake_ask), \
         mock.patch("mini_agent.ui.terminal.get_terminal", return_value=mock.MagicMock()), \
         mock.patch.object(gmc.R, "print_info"), mock.patch.object(gmc.R, "print_warning"):
        out = gmc._negotiate_loop(_Builder(), spec, agent=None)
    return out, calls["n"], spec


class NegotiateLoopBoundedTests(unittest.TestCase):
    def test_confirm_ends_immediately(self) -> None:
        out, n, spec = _run([{"answer": "/confirm"}])
        self.assertIs(out, spec)
        self.assertTrue(spec.confirmed)
        self.assertEqual(n, 1)

    def test_cancel_ends_immediately(self) -> None:
        out, n, _ = _run([{"answer": "/cancel"}])
        self.assertIsNone(out)
        self.assertEqual(n, 1)

    def test_none_retried_once_then_abandoned(self) -> None:
        out, n, _ = _run([None, None, {"answer": "/confirm"}])
        self.assertIsNone(out)
        self.assertEqual(n, 2)   # 第二次 None 即放弃，不会继续问

    def test_none_then_confirm_is_accepted(self) -> None:
        out, n, spec = _run([None, {"answer": "/confirm"}])
        self.assertIs(out, spec)
        self.assertEqual(n, 2)

    def test_empty_answers_bounded(self) -> None:
        out, n, _ = _run([{"answer": ""}] * 10)
        self.assertIsNone(out)
        self.assertEqual(n, gmc._NEGOTIATE_MAX_EMPTY_ANSWERS)

    def test_empty_then_confirm_is_accepted(self) -> None:
        out, n, spec = _run([{"answer": ""}, {"answer": ""}, {"answer": "/confirm"}])
        self.assertIs(out, spec)
        self.assertEqual(n, 3)


if __name__ == "__main__":
    unittest.main()
