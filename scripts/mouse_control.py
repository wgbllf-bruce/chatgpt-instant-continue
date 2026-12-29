#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
鼠标 / 键盘自动控制开关控制器
================================
看护脚本的"自动操作"分三级，由本工具随时切换（秒级生效，无需重启）：

    完全接管   无 PAUSE 标记 —— 脚本会点击输入框、发送按钮、必要时切会话
    挂起观察   有 PAUSE 标记 —— 只读监控目标会话状态，绝不碰你的鼠标和键盘
    完全停止   有 STOP  标记 —— 看护进程退出，什么都不做

用法:
    python mouse_control.py pause     挂起（脚本让出鼠标键盘）
    python mouse_control.py resume    恢复（脚本重新接管鼠标键盘）
    python mouse_control.py toggle    切换挂起/恢复
    python mouse_control.py status    查看当前状态

加 --msg 参数会弹出 Windows 提示框（桌面一键脚本用）。
"""

import os
import sys
import time
import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
PAUSE_FILE = os.path.join(BASE, "PAUSE")
STOP_FILE = os.path.join(BASE, "STOP")
HEARTBEAT = os.path.join(BASE, "worker_heartbeat.txt")

# 心跳超过这个秒数没更新，视为看护已停摆
HEARTBEAT_STALE = 150


# ---------------- 状态读取 ----------------
def is_paused():
    return os.path.exists(PAUSE_FILE)


def is_stopped():
    return os.path.exists(STOP_FILE)


def worker_alive():
    """
    通过心跳文件判断看护 worker 是否还活着。
    返回 (是否活着, 心跳时间文本 或 None)
    """
    if not os.path.exists(HEARTBEAT):
        return False, None
    try:
        age = time.time() - os.path.getmtime(HEARTBEAT)
        txt = open(HEARTBEAT, encoding="utf-8").read().strip()
        return age < HEARTBEAT_STALE, txt
    except Exception:
        return False, None


def describe():
    """生成状态描述文本"""
    lines = []
    if is_stopped():
        lines.append("当前状态：完全停止（看护已退出，什么都不做）")
    elif is_paused():
        lines.append("当前状态：挂起观察（脚本不会碰你的鼠标和键盘）")
    else:
        lines.append("当前状态：完全接管（脚本会自动点击、输入、发送）")

    alive, txt = worker_alive()
    if alive:
        lines.append("看护进程：运行中（心跳 %s）" % (txt or "正常"))
    elif txt:
        try:
            age = int(time.time() - os.path.getmtime(HEARTBEAT))
            lines.append("看护进程：已停摆（心跳停了约 %d 秒）" % age)
        except Exception:
            lines.append("看护进程：已停摆")
    else:
        lines.append("看护进程：未运行（没有心跳文件）")

    # 优先读注册表里的真实配置（计划任务启动的 worker 从这里取），
    # 避免 status 拿到调用者旧的环境变量快照而显示过期的目标会话
    # 注册表是配置的权威来源；空字符串表示「锁定当前会话」，是有效值，
    # 不能再 fallback 到调用者可能过期的环境变量快照。
    reg = _registry_env("CICC_TARGET")
    target = reg if reg is not None else os.environ.get("CICC_TARGET")
    lines.append("目标会话：%s" % (target or "未指定"))
    return "\n".join(lines)


def _registry_env(name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            v, _ = winreg.QueryValueEx(k, name)
            return v
    except Exception:
        return None


# ---------------- 操作 ----------------
def pause():
    if is_stopped():
        return "看护已停止，无法挂起。请先启动看护。", True
    if is_paused():
        return "已经是「挂起观察」状态，脚本没有碰你的鼠标键盘。", False
    try:
        with open(PAUSE_FILE, "w", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    except Exception as e:
        return "写入 PAUSE 标记失败：%s" % e, True
    return "已挂起：脚本交还鼠标和键盘，只读监控任务状态。\n几秒内生效，恢复时不用重启任何东西。", False


def resume():
    if is_stopped():
        return "看护已停止，无法恢复。请先启动看护。", True
    if not is_paused():
        return "已经是「完全接管」状态，脚本本来就在自动操作。", False
    try:
        os.remove(PAUSE_FILE)
    except Exception as e:
        return "删除 PAUSE 标记失败：%s" % e, True
    return "已恢复：脚本重新接管鼠标键盘，继续自动推进任务。", False


def toggle():
    return resume() if is_paused() else pause()


# ---------------- 看护进程启停 ----------------
TASK_NAME = "ChatGptAutoContinue"


def _ps(cmd, timeout=30):
    """跑一条 PowerShell 命令，返回 (成功?, 输出)"""
    try:
        import subprocess
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
            capture_output=True, text=True, timeout=timeout)
        out = (r.stdout or "") + (r.stderr or "")
        return r.returncode == 0, out.strip()
    except Exception as e:
        return False, str(e)


def stop_watchdog():
    """
    完全停止看护：停计划任务 + 写 STOP 标记。
    与「挂起」的区别：挂起是进程还活着只是不动手，停止是进程真的退出。
    """
    # 1) 先停计划任务（会终止主管与 worker 整个进程树）
    ok, out = _ps("Stop-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue" % TASK_NAME)
    # 2) 再写 STOP 标记，双保险（没有计划任务时靠它让 worker 优雅退出）
    try:
        with open(STOP_FILE, "w", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    except Exception as e:
        return "写 STOP 标记失败：%s" % e, True
    # 3) 等一下让进程真的退干净
    time.sleep(1.5)
    alive, _ = worker_alive()
    if alive:
        return "已发出停止指令，看护正在退出中（心跳还没停，稍等一两秒）。", False
    return "已完全停止：看护进程已退出，不会再动你的鼠标键盘。", False


def start_watchdog():
    """启动看护：优先用计划任务（带开机自启与崩溃重启），否则直接起主管进程"""
    # 先清掉旧的 STOP 标记，否则 worker 一启动就退出
    try:
        if os.path.exists(STOP_FILE):
            os.remove(STOP_FILE)
    except Exception:
        pass

    # 情况 1：进程还活着，直接返回
    alive, _ = worker_alive()
    if alive:
        return "看护本来就在运行，无需重复启动。", False

    # 情况 2：计划任务存在 → 启动它
    ok, out = _ps(
        "if (Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue) "
        "{ Start-ScheduledTask -TaskName '%s'; exit 0 } else { exit 1 }"
        % (TASK_NAME, TASK_NAME))
    if ok:
        time.sleep(2.5)
        alive, _ = worker_alive()
        if alive:
            return "已启动看护（通过计划任务），现在可以点「开始接管」。", False
        return "已触发计划任务，但看护还没起来，稍等几秒再看状态。", False

    # 情况 3：没有计划任务 → 直接起主管进程
    try:
        import subprocess
        py = sys.executable
        if py.lower().endswith("pythonw.exe"):
            pass
        else:
            py = os.path.join(os.path.dirname(py), "pythonw.exe")
            if not os.path.exists(py):
                py = sys.executable
        subprocess.Popen([py, os.path.join(BASE, "run_watchdog.py")], cwd=BASE,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(3.0)
        alive, _ = worker_alive()
        if alive:
            return "已启动看护（独立进程）。", False
        return "看护进程已拉起，但心跳还没出现，请稍后刷新状态。", False
    except Exception as e:
        return "启动失败：%s" % e, True


def sent_rounds():
    """从主日志里读出已发送轮数"""
    log_dir = os.path.join(BASE, "logs")
    try:
        files = [os.path.join(log_dir, f) for f in os.listdir(log_dir)
                 if f.startswith("auto_continue_") and f.endswith(".log")]
        if not files:
            return None
        newest = max(files, key=os.path.getmtime)
        data = open(newest, "rb").read()
        text = data.decode("utf-8", "replace")
        import re
        m = re.findall(r"本轮累计\s*(\d+)\s*次", text)
        return int(m[-1]) if m else 0
    except Exception:
        return None


# ---------------- 提示框 ----------------
def show_msg(title, text, is_error=False):
    try:
        import ctypes
        MB_OK = 0x00
        MB_ICONINFORMATION = 0x40
        MB_ICONERROR = 0x30
        icon = MB_ICONERROR if is_error else MB_ICONINFORMATION
        ctypes.windll.user32.MessageBoxW(None, text, title, MB_OK | icon)
    except Exception:
        print(text)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    cmd = args[0].lower() if args else "status"
    with_msg = "--msg" in sys.argv

    if cmd in ("pause", "stop-mouse", "挂起"):
        text, err = pause()
    elif cmd in ("resume", "start-mouse", "恢复"):
        text, err = resume()
    elif cmd in ("toggle", "switch"):
        text, err = toggle()
    elif cmd in ("status", "state", "状态"):
        text, err = describe(), False
    else:
        print("用法: python mouse_control.py [pause|resume|toggle|status] [--msg]")
        return 2

    print(text)
    if with_msg:
        show_msg("ChatGPT 鼠标自动控制", text, err)
    return 1 if err else 0


if __name__ == "__main__":
    sys.exit(main())
