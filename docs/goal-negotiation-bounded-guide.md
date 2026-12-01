# /goal 协商循环有界化

## 问题

`/goal` 协商（`cli/commands/goal_mode_cmd.py::_negotiate_loop`）在 `interaction.ask()` 返回 `None`（超时、中断、无人应答）时，原来会把它当成空字符串并立即 `continue`，于是重新发起一条新的 `goal_negotiation` 请求。循环没有上限，表现为看板上确认卡片反复出现。

## 修复后的行为

| 情况 | 行为 |
|---|---|
| `/confirm`、`/cancel`（或中文等价词） | 立即结束：确认则进入执行，取消则放弃 |
| 修改意见 | 调用 builder 修订草案后继续协商 |
| 返回 `None`（超时/中断） | 最多重问 1 次（`_NEGOTIATE_MAX_NONE_RETRIES`），第二次仍无回答则放弃，提示“长时间没有收到回答，已放弃本次目标协商（未启动执行）” |
| 连续空回答 | 连续 3 次（`_NEGOTIATE_MAX_EMPTY_ANSWERS`）后放弃并提示 |

`None` 与空回答现在是两条独立的计数路径，不再混为一谈。

## 不做的事

- 不自动重启或终止已经在运行的目标。运行中的目标仍用 `/goal pause` 与 `/goal resume` 控制。

## 测试

```
PYTHONPATH=src python3 -m pytest tests/test_goal_negotiate_loop_bounded.py -q
```
