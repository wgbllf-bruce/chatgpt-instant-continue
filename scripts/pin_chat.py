#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
pin_chat.py —— 给 ChatGPT 本地客户端的某个会话「置顶 / 取消置顶」

用法：
  python pin_chat.py --title "【锦程帮】规划升学就业程序-7" --action status
  python pin_chat.py --title "..." --action unpin
  python pin_chat.py --title "..." --action pin
  python pin_chat.py --title "..." --action toggle

原理（2026-01-02 实测）：
  侧边栏里会话是 ListItem：
    已置顶：window_text() = "置顶聊天<标题>"
            内部 Button: "<标题>" / "取消置顶聊天" / "归档聊天"
    未置顶：window_text() = "<标题>"
            内部 Button: "<标题>" / "置顶聊天" / "归档聊天"
  操作前需先把鼠标 hover 到条目上（按钮才会渲染出来），再 invoke / 点击按钮。
  注意：置顶后会话会从「最近」区挪到「置顶聊天」区，看护 find_sidebar_conv
  会因「置顶聊天」前缀给它扣分，若同时存在同名非置顶条目可能点错，使用前确认。
"""
import argparse
import sys
import time

try:
    from pywinauto import Desktop, mouse
except Exception as e:  # pragma: no cover
    print("需要 pywinauto:", e)
    sys.exit(2)


def get_win():
    d = Desktop(backend="uia")
    for x in d.windows():
        try:
            if (x.window_text() or "").strip() == "ChatGPT":
                return x
        except Exception:
            pass
    return None


def _iter_items(win):
    for el in win.descendants(control_type="ListItem"):
        try:
            yield el, (el.window_text() or "").strip()
        except Exception:
            continue


def find_item(win, title):
    """返回 (item, pinned)。已置顶条目的文本会带「置顶聊天」前缀。"""
    pin_name = "置顶聊天" + title
    plain = None
    for el, nm in _iter_items(win):
        if nm == pin_name:
            return el, True
        if nm == title and plain is None:
            plain = el
    if plain is not None:
        return plain, False
    return None, None


def find_button(item, label):
    try:
        for b in item.descendants(control_type="Button"):
            try:
                if (b.window_text() or "").strip() == label:
                    return b
            except Exception:
                pass
    except Exception:
        pass
    return None


def hover(item):
    r = item.rectangle()
    mouse.move(coords=(r.left + 60, (r.top + r.bottom) // 2))


def do_pin(win, title, want_pin):
    """want_pin=True → 置顶；False → 取消置顶。返回 (ok, msg)"""
    item, pinned = find_item(win, title)
    if item is None:
        return False, "侧边栏找不到会话: %s" % title
    if pinned == want_pin:
        return True, "无需操作（当前%s）" % ("已置顶" if pinned else "未置顶")
    hover(item)
    time.sleep(0.8)
    label = "置顶聊天" if want_pin else "取消置顶聊天"
    # hover 后重新定位，按钮此时才出现在 UIA 树里
    item, _ = find_item(win, title)
    btn = find_button(item, label) if item is not None else None
    if btn is None:
        return False, "找不到按钮: %s" % label
    try:
        btn.invoke()
    except Exception:
        btn.click_input()
    # 校验
    for _ in range(10):
        time.sleep(0.4)
        _it, now_pinned = find_item(win, title)
        if now_pinned == want_pin:
            return True, "已%s" % ("置顶" if want_pin else "取消置顶")
    return False, "点击后状态未变化"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", required=True, help="会话标题（不含「置顶聊天」前缀）")
    ap.add_argument("--action", default="status",
                    choices=["status", "pin", "unpin", "toggle"])
    a = ap.parse_args()

    win = get_win()
    if not win:
        print("找不到 ChatGPT 窗口")
        return 1
    item, pinned = find_item(win, a.title)
    if item is None:
        print("侧边栏找不到会话: %s" % a.title)
        return 1
    if a.action == "status":
        print("pinned=%s" % pinned)
        return 0
    want = (not pinned) if a.action == "toggle" else (a.action == "pin")
    ok, msg = do_pin(win, a.title, want)
    print(("OK " if ok else "FAIL ") + msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
