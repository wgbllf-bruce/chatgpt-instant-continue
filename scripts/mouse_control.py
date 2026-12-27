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

    lines.append("目标会话：%s" % (os.environ.get("CICC_TARGET") or "未指定"))
    return "\n".join(lines)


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
