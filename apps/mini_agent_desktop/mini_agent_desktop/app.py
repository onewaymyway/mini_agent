"""入口：python -m mini_agent_desktop [--project-root DIR] [--port N] [--check]

--check      无界面自检：解析 daemon 端点 → 健康检查 → 拉取摘要并打印，
             退出码 0=正常 / 2=daemon 未运行 / 3=认证失败 / 4=其它错误。
             不需要安装 PySide6，可用于排障。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Optional

import httpx

from mini_agent_desktop import __version__
from mini_agent_desktop.api import DaemonApi
from mini_agent_desktop import autostart, logsetup, security
from mini_agent_desktop import project_locator as locator
from mini_agent_desktop.project_locator import Resolved
from mini_agent_desktop.config import DesktopConfig, load_config, save_config
from mini_agent_desktop.controller import DesktopController
from mini_agent_desktop.discovery import count_unacked_crash_alerts, resolve_endpoint, spawn_daemon
from mini_agent_desktop.attention import KIND_DAILY_DIGEST, QuietHours, ToastPolicy
from mini_agent_desktop.config import config_path as _desktop_config_path
from mini_agent_desktop.digest_catchup import DigestToastMemory, pending_digest_event
from mini_agent_desktop.state import TrayModel


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="mini_agent_desktop", description="mini_agent Windows 桌面常驻客户端")
    p.add_argument("--project-root", default="", help="mini_agent 项目根目录（默认读配置，再默认当前目录）")
    p.add_argument("--port", type=int, default=0, help="daemon HTTP 端口（默认读 daemon_info.json/配置）")
    p.add_argument("--auto-start-daemon", action="store_true",
                   help="daemon 未运行时自动拉起（默认关闭；也可在 desktop.json 里开启）")
    p.add_argument("--check", action="store_true", help="无界面自检后退出")
    p.add_argument("--version", action="version", version=f"mini_agent_desktop {__version__}")
    return p.parse_args(argv)


def resolve_project_root(args: argparse.Namespace, cfg: DesktopConfig) -> Optional[Path]:
    """按 project_locator 的优先级解析项目根；找不到返回 None（不再静默用当前目录）。"""
    resolved = resolve_project_root_info(args, cfg)
    return resolved.path if resolved else None


def resolve_project_root_info(args: argparse.Namespace, cfg: DesktopConfig) -> Optional[Resolved]:
    return locator.resolve_project_root(cli_value=args.project_root or "",
                                        config_value=cfg.project_root or "")


NOT_FOUND_HINT = ("未找到 mini_agent 项目目录。请使用 --project-root 指定，或在 desktop.json 中设置 "
                  "project_root，或设置环境变量 MINI_AGENT_PROJECT_ROOT。")


def _popup_status_line(summary: dict) -> str:
    """阶段A：说明弹窗为什么可能不出现（两道开关都要开）。"""
    cfg = load_config()
    daemon_on = bool(summary.get("attention_events_enabled"))
    parts = [
        f"桌面弹窗     : {'开启' if cfg.toast_enabled else '关闭（托盘菜单 → 桌面弹窗提醒）'}",
        f"daemon 推送  : {'开启' if daemon_on else '关闭（agent_config.json → http.desktop_attention_events_enabled）'}",
    ]
    if cfg.quiet_hours:
        parts.append(f"免打扰       : {cfg.quiet_hours}（仅影响非阻塞提醒）")
    return "\n".join(parts)


def run_check(project_root: Path, port: int, source: str = "") -> int:
    ep = resolve_endpoint(project_root, port)
    print(f"project_root : {project_root}" + (f"  （来源：{source}）" if source else ""))
    print(f"Python       : {sys.executable}")
    import importlib.util
    if importlib.util.find_spec("PySide6") is not None:
        print("PySide6      : 已安装")
    else:
        print("PySide6      : 未安装（托盘版无法启动：pip install -r requirements.txt）")
    print(f"endpoint     : {ep.base_url}")
    print(f"token        : {'已找到' if ep.token else '未找到（.agent/agent_api.key）'}")
    print(f"离线崩溃告警 : {count_unacked_crash_alerts(project_root)} 条未确认")
    api = DaemonApi(ep.base_url, ep.token)
    try:
        if not api.health():
            print("health       : 失败（daemon 未运行？）")
            return 2
        print("health       : ok")
        status = api.status()
        print(f"agent state  : {status.get('state')}  queue_depth={status.get('queue_depth')}")
        summary = api.summary()
        print("summary      : " + json.dumps(summary, ensure_ascii=False))
        print(_popup_status_line(summary))
        return 0
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        print(f"请求失败：HTTP {code}" + ("（token 无效或缺失）" if code in (401, 403) else ""))
        return 3 if code in (401, 403) else 4
    except httpx.HTTPError as exc:
        print(f"请求失败：{exc}")
        return 4
    finally:
        api.close()


def _show_fatal(text: str) -> None:
    """pythonw 没有控制台，致命错误必须用弹窗告知，否则用户只会看到\"没反应\"。"""
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        from mini_agent_desktop.bootstrap import native_error
        native_error("mini_agent", text)
        return
    app = QApplication.instance() or QApplication(sys.argv[:1])
    QMessageBox.critical(None, "mini_agent", text)
    del app


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    cfg = load_config()
    resolved = resolve_project_root_info(args, cfg)
    if resolved is None:
        if args.check:
            print(NOT_FOUND_HINT, file=sys.stderr)
            return 4
        _show_fatal(NOT_FOUND_HINT)
        return 1
    project_root = resolved.path
    port = args.port or cfg.http_port

    if args.check:
        return run_check(project_root, port, resolved.source)

    # Qt 延迟导入：--check / 单测不需要装 PySide6
    try:
        from PySide6.QtCore import QDir, QLockFile
        from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon
    except ImportError as exc:
        # pythonw 下 stderr 不可见，必须写日志并弹窗
        msg = ("缺少 PySide6（当前 Python：{}）。请在同一个 Python 环境中执行：\n"
               "pip install -r apps\\mini_agent_desktop\\requirements.txt").format(sys.executable)
        logging.getLogger("mini_agent_desktop.app").error("%s；导入错误：%s", msg, exc)
        from mini_agent_desktop.bootstrap import native_error
        native_error("mini_agent", msg)
        return 1
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    from mini_agent_desktop.pending_dialog import AttentionBridge, PendingDialog
    from mini_agent_desktop.settings_dialog import SettingsDialog
    from mini_agent_desktop.health_window import HealthWindow
    from mini_agent_desktop.workboard_window import WorkboardWindow
    from mini_agent_desktop.quick_panel import QuickHotkeyBridge, QuickPanel
    from mini_agent_desktop.tray import TrayUi
    # UI 符号延迟导入：单测 / --check 不需要装 PySide6，与上方 Qt 延迟导入一致
    from mini_agent_desktop.digest_window import DigestWindow
    from mini_agent_desktop.hotkey import GlobalHotkey
    from mini_agent_desktop.quick import QuickSession

    log_path = logsetup.default_log_path()
    logsetup.setup_logging(log_path)
    log = logging.getLogger("mini_agent_desktop.app")
    log.info("桌面端启动 v%s，project_root=%s（%s）", __version__, project_root, resolved.source)

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)    # 没有窗口也要常驻

    # 单实例：同一用户只允许一个桌面端
    lock = QLockFile(QDir.temp().filePath("mini_agent_desktop.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, "mini_agent", "桌面端已经在运行（请看系统托盘）。")
        return 0
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.warning(None, "mini_agent", "当前系统不支持系统托盘，无法启动。")
        return 1

    model = TrayModel()

    # S4：登录自启以 desktop.json 为准同步注册表项（只动自己的值）
    launcher = autostart.launcher_path()
    auto_cmd = autostart.build_command(sys.executable, launcher, project_root)
    auto_store = autostart.default_store()
    try:
        log.info("开机自启同步：%s", autostart.sync(auto_store, cfg.autostart, auto_cmd))
    except OSError as exc:
        log.warning("开机自启同步失败：%s", exc)

    def api_factory() -> DaemonApi:
        ep = resolve_endpoint(project_root, port)
        return DaemonApi(ep.base_url, ep.token)

    def start_daemon() -> None:
        spawn_daemon(project_root, resolve_endpoint(project_root, port).port)

    def quick_session_factory() -> QuickSession:
        return QuickSession(api_factory())

    holder: dict = {}

    # S3：attention 事件可能来自控制器线程，统一经信号切回主线程做 Toast 判断
    attention_bridge = AttentionBridge()
    try:
        quiet = QuietHours.parse(cfg.quiet_hours)
        quiet_err = ""
    except ValueError as exc:
        quiet, quiet_err = None, str(exc)
    policy = ToastPolicy(enabled=cfg.toast_enabled, quiet=quiet)
    digest_memory = DigestToastMemory(_desktop_config_path().parent / "digest_toast_state.json")

    def on_attention_main(event: dict) -> None:
        toast = policy.decide(event)
        # 阶段A：每条事件都记录判定结果，排查“为什么没弹窗”只需看日志
        log.info("attention kind=%s ref=%s → %s",
                 event.get("kind") if isinstance(event, dict) else "?",
                 event.get("ref_id") if isinstance(event, dict) else "?",
                 "弹窗" if toast is not None else policy.last_reason)
        if toast is not None and "ui" in holder:
            log.info("Toast：%s — %s", toast.title, toast.body)
            holder["ui"].toast(toast.title, toast.body, toast.blocking)
            # 只有真正弹出过 Toast 才记为"已弹过"，离线/免打扰时的日报留给下次重连补弹
            if event.get("kind") == KIND_DAILY_DIGEST:
                digest_memory.mark(str(event.get("ref_id") or ""))

    def toggle_toast(enabled: bool) -> None:
        policy.enabled = enabled
        cfg.toast_enabled = enabled
        try:
            save_config(cfg)
        except OSError as exc:
            log.warning("保存 desktop.json 失败：%s", exc)
        log.info("桌面弹窗提醒切换为 %s", enabled)

    attention_bridge.received.connect(on_attention_main)

    def digest_on_connected(api) -> None:
        # 启动/重连时补弹：生成日报时若桌面端不在线，这里补一次（没弹过才弹）
        if not policy.enabled:
            return
        ev = pending_digest_event(api.digest_daily(), digest_memory)
        if ev is not None:
            log.info("补弹日报：%s", ev["ref_id"])
            attention_bridge.received.emit(ev)

    controller = DesktopController(
        model, api_factory,
        offline_crashes=lambda: count_unacked_crash_alerts(project_root),
        on_change=lambda: holder["ui"].notify_changed(),
        on_attention=attention_bridge.received.emit,
        on_connected=digest_on_connected,
        start_daemon=start_daemon,
        auto_start_daemon=args.auto_start_daemon or cfg.auto_start_daemon,
        poll_interval=cfg.poll_interval_seconds,
    )

    # E1：热键句柄放进 holder，设置窗口保存后可替换（quit_app 也可能早于首次注册）
    hotkey_state: dict = {"hk": None}

    def quit_app() -> None:
        if hotkey_state["hk"] is not None:
            hotkey_state["hk"].stop()
        controller.stop()      # 只停桌面端自己；不碰 daemon
        holder["ui"].hide()
        app.quit()

    # E4：启动时清理超过 24 小时的拖入副本（只动 mini_agent_drop 下的子目录）
    try:
        from mini_agent_desktop.drop_stage import cleanup_old, default_drop_root
        removed = cleanup_old(default_drop_root())
        if removed:
            log.info("已清理过期拖入副本 %d 个", removed)
    except OSError as exc:
        log.warning("清理拖入副本失败：%s", exc)

    panel = QuickPanel(quick_session_factory)
    hotkey_bridge = QuickHotkeyBridge()
    hotkey_bridge.requested.connect(panel.toggle)   # 热键线程 emit → 主线程执行

    pending_dialog = PendingDialog(quick_session_factory)

    # E6：上下文感知默认关闭；开启后面板在打开瞬间读取前台窗口（仅程序名与标题）
    from mini_agent_desktop.context import read_foreground_window
    panel.set_context_reader(read_foreground_window if cfg.context_awareness_enabled else None)

    def toggle_context(enabled: bool) -> None:
        cfg.context_awareness_enabled = enabled
        try:
            save_config(cfg)
        except OSError as exc:
            log.warning("保存 desktop.json 失败：%s", exc)
        panel.set_context_reader(read_foreground_window if enabled else None)
        log.info("快速面板上下文感知切换为 %s（仅记录开关，不记录窗口内容）", enabled)

    def notify(title: str, text: str) -> None:
        if "ui" in holder:
            holder["ui"].notify_text(title, text)

    def toggle_autostart(enabled: bool) -> None:
        cfg.autostart = enabled
        try:
            save_config(cfg)
        except OSError as exc:
            log.warning("保存 desktop.json 失败：%s", exc)
        try:
            result = autostart.sync(auto_store, enabled, auto_cmd)
        except OSError as exc:
            result = f"failed: {exc}"
            notify("mini_agent", f"开机自启设置失败：{exc}")
        log.info("开机自启切换为 %s → %s", enabled, result)
        if result == "unsupported":
            notify("mini_agent", "开机自启仅支持 Windows")

    def harden_tokens() -> None:
        results = security.harden_project_tokens(project_root)
        for r in results:
            log.info("token ACL %s: %s %s", r.status, r.path, r.message)
        hardened = [r for r in results if r.status == "hardened"]
        failed = [r for r in results if r.status == "failed"]
        if failed:
            notify("mini_agent", f"token 权限加固失败：{failed[0].message}")
        elif hardened:
            notify("mini_agent", f"已加固 {len(hardened)} 个 token 文件")
        else:
            notify("mini_agent", "没有找到需要加固的 token 文件")

    def open_logs() -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_path.parent)))

    def quit_and_stop() -> None:
        answer = QMessageBox.question(
            None, "mini_agent",
            "确定停止 Agent 后台进程并退出桌面端？正在执行的任务会被中断。",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        api = api_factory()
        try:
            api.shutdown()
            log.info("已请求 daemon 关停")
        except Exception as exc:  # noqa: BLE001 - daemon 可能已不在运行
            log.info("关停请求未成功（daemon 可能已停止）：%s", exc)
        finally:
            api.close()
        quit_app()

    def apply_hotkey(enabled: bool, combo: str) -> tuple[bool, str]:
        """E1：停止旧热键 → 按新配置注册。返回 (是否成功, 说明)，供设置窗口与托盘气泡使用。"""
        old = hotkey_state["hk"]
        if old is not None:
            old.stop()
            hotkey_state["hk"] = None
        if not enabled:
            log.info("全局热键已关闭")
            return True, "已关闭全局热键"
        try:
            hk = GlobalHotkey(combo)
        except ValueError as exc:
            log.warning("热键配置无效：%s", exc)
            return False, f"热键配置无效：{exc}"
        ok, reason = hk.start(hotkey_bridge.requested.emit)
        log.info("全局热键 %s：%s", combo, "已注册" if ok else reason)
        if not ok:
            return False, f"热键未注册：{reason}"
        hotkey_state["hk"] = hk
        return True, f"已注册热键 {combo}"

    def save_hotkey(enabled: bool, combo: str) -> tuple[bool, str]:
        ok, message = apply_hotkey(enabled, combo)   # 注册失败也保存用户意图，结果原样告知
        cfg.hotkey_enabled = enabled
        if combo:
            cfg.hotkey = combo
        try:
            save_config(cfg)
        except OSError as exc:
            return False, f"保存 desktop.json 失败：{exc}"
        notify("mini_agent", message)
        return ok, message

    def health_snapshot() -> dict:
        ep = resolve_endpoint(project_root, port)
        return {
            "stats": controller.health,
            "crashes": count_unacked_crash_alerts(project_root),
            "toast_enabled": policy.enabled,
            "quiet_hours": cfg.quiet_hours,
            "hotkey_active": hotkey_state["hk"] is not None,
            "hotkey": cfg.hotkey,
            "endpoint": ep.base_url,
            "project_root": str(project_root),
        }

    health_win = {"w": None}

    def open_health() -> None:
        if health_win["w"] is None:
            health_win["w"] = HealthWindow(health_snapshot)
        health_win["w"].show()
        health_win["w"].raise_()
        health_win["w"].activateWindow()

    workboard_win = {"w": None}

    def workboard_fetch():
        api = api_factory()
        try:
            goals = api.goals()
            return goals.get("objectives", []), api.cron_jobs()
        finally:
            api.close()

    def workboard_toggle(job_id: str, enabled: bool) -> None:
        api = api_factory()
        try:
            api.set_cron_enabled(job_id, enabled)
            log.info("定时任务 %s 已%s", job_id, "恢复" if enabled else "暂停")
        finally:
            api.close()

    def open_workboard() -> None:
        if workboard_win["w"] is None:
            workboard_win["w"] = WorkboardWindow(workboard_fetch, workboard_toggle)
        workboard_win["w"].show()
        workboard_win["w"].raise_()
        workboard_win["w"].activateWindow()

    digest_win = {"w": None}

    def digest_fetch(day=None):
        api = api_factory()
        try:
            return api.digest_daily(day)
        finally:
            api.close()

    def open_digest() -> None:
        if digest_win["w"] is None:
            digest_win["w"] = DigestWindow(digest_fetch)
        digest_win["w"].load(None)
        digest_win["w"].show()
        digest_win["w"].raise_()
        digest_win["w"].activateWindow()

    def open_settings() -> None:
        dlg = SettingsDialog(cfg.hotkey_enabled, cfg.hotkey, save_hotkey)
        dlg.exec()

    holder["ui"] = TrayUi(
        model, cfg.console_url,
        on_start_daemon=controller.manual_start_daemon,
        on_reconnect=controller.reconnect_now,
        on_quit=quit_app,
        on_open_quick=panel.toggle,
        on_open_pending=pending_dialog.open_dialog,
        on_quit_stop=quit_and_stop,
        on_toggle_autostart=toggle_autostart,
        autostart_checked=cfg.autostart,
        on_harden_token=harden_tokens,
        on_open_logs=open_logs,
        on_toggle_toast=toggle_toast,
        on_open_settings=open_settings,
        on_open_health=open_health,
        on_open_workboard=open_workboard,
        on_open_digest=open_digest,
        on_toggle_context=toggle_context,
        context_checked=cfg.context_awareness_enabled,
        toast_checked=cfg.toast_enabled,
    )
    holder["ui"].show()
    if not cfg.toast_enabled:
        log.info("桌面弹窗提醒未开启（托盘菜单 → 桌面弹窗提醒 可开启）")
    if quiet_err:
        holder["ui"].notify_text("mini_agent", f"免打扰设置无效，已忽略：{quiet_err}")
    controller.start()

    if cfg.hotkey_enabled:
        apply_hotkey(True, cfg.hotkey)

    code = app.exec()
    if hotkey_state["hk"] is not None:
        hotkey_state["hk"].stop()
    controller.stop()
    lock.unlock()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
