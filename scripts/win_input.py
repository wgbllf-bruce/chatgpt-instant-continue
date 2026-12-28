# -*- coding: utf-8 -*-
"""
win_input.py —— 安全输入层（ChatGPT 客户端自动化专用）

解决的问题
----------
1) pywinauto 的 type_keys() 对中文会走 Ctrl 组合路径（模拟 IME 选词），
   一旦中途异常，Ctrl 的 keyup 没发出去就会「粘」在键盘上：
   用户之后滚鼠标滚轮变成缩放网页、点任何东西都像按着 Ctrl。
   → 本模块完全不提供 type_keys 封装，文本输入一律走「剪贴板 + Ctrl+V」。

2) UIA 的 set_edit_text() 直接改值，React 收不到 input 事件，发送按钮不渲染。
   注入 Unicode 键盘事件（SendInput）React 同样不响应。
   → 只有剪贴板粘贴（浏览器原生路径）才能让 React 正确响应。

3) click_input() / set_focus() 会移动鼠标指针。
   → 本模块提供 click_element()：先把指针瞬移到目标位置再点击，
     由调用方在操作结束后精确复位。

4) 剪贴板会被占用。
   → 提供 get_clipboard() / set_clipboard()，由调用方在操作前后保存与还原。

5) 异常路径可能残留按键。
   → 所有输入函数在 finally 中调用 release_modifiers()，
     强制释放 Ctrl/Shift/Alt，杜绝粘滞。
"""

import ctypes
import time
from ctypes import wintypes

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
try:
    _user32.SetProcessDPIAware()
except Exception:
    pass

# ---------------- 常量 ----------------
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_V = 0x56
VK_A = 0x41
VK_BACK = 0x08
VK_SHIFT = 0x10
VK_MENU = 0x12

_MODIFIER_VKS = (0x11, 0x10, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5)

# 常见「正在使用键盘」的按键（用于判断用户是否在打字）
_ACTIVE_VKS = (list(range(0x08, 0x10)) + list(range(0x10, 0x25))
               + list(range(0x30, 0x40)) + list(range(0x41, 0x5B))
               + list(range(0x60, 0x70)) + [0x20, 0x1B, 0x0D, 0x09, 0xA3, 0xA5])


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 8)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# ==================== 鼠标 ====================
def get_cursor_pos():
    """当前鼠标指针的屏幕坐标"""
    p = _POINT()
    _user32.GetCursorPos(ctypes.byref(p))
    return (p.x, p.y)


def set_cursor_pos(x, y):
    """把鼠标指针放到指定坐标"""
    _user32.SetCursorPos(int(x), int(y))


def get_foreground_window():
    """当前前台窗口句柄"""
    return _user32.GetForegroundWindow()


def set_foreground_window(hwnd):
    """把前台窗口还回去"""
    if hwnd:
        try:
            _user32.SetForegroundWindow(int(hwnd))
        except Exception:
            pass


# ==================== 键盘 ====================
def _send_key(vk, up=False):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, None)
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def release_modifiers():
    """
    强制释放所有修饰键（Ctrl/Shift/Alt）。
    这是防止「Ctrl 粘滞」的最后一道保险 —— 所有输入路径在 finally 中都会调用。
    """
    for vk in _MODIFIER_VKS:
        try:
            _send_key(vk, up=True)
        except Exception:
            pass
    time.sleep(0.05)


def modifiers_down():
    """当前仍处于按下状态的修饰键名列表（诊断用）"""
    names = {0x11: "CTRL", 0x10: "SHIFT", 0x12: "ALT",
             0xA0: "LSHIFT", 0xA1: "RSHIFT", 0xA2: "LCONTROL",
             0xA3: "RCONTROL", 0xA4: "LALT", 0xA5: "RALT"}
    out = []
    for vk, nm in names.items():
        try:
            if (_user32.GetAsyncKeyState(vk) & 0x8000) != 0:
                out.append(nm)
        except Exception:
            pass
    return out


def seconds_since_last_input():
    """距上次任意输入（键/鼠）的秒数，拿不到时返回 999"""
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not _user32.GetLastInputInfo(ctypes.byref(lii)):
            return 999.0
        # GetTickCount 属于 kernel32，不是 user32（用错 DLL 会抛异常，
        # 导致本函数永远返回 999 兜底值、空闲检测形同虚设）
        now = _kernel32.GetTickCount()
        diff = (now - lii.dwTime) & 0xFFFFFFFF
        return diff / 1000.0
    except Exception:
        return 999.0


def user_using_keyboard(grace_seconds=4.0, unattended_idle=45.0):
    """
    判断用户此刻是否正在用键盘（用于「用户在用电脑时不抢焦点」）。

    关键场景：屏幕常亮、长期无人动键鼠时，必须照常推进自动续推。
    但如果某个修饰键（Ctrl/Shift/Alt）因远程桌面切换、输入法或历史残留
    而「卡住」在按下状态，modifiers_down() 会一直非空 → 看护永远静默等待，
    表现为「没人动反而不执行」。

    因此引入 unattended_idle（无人值守阈值，默认 45 秒）：
      - 距上次任意输入 >= unattended_idle 秒：判定为「长期无人操作」，
        即使修饰键显示按下也视为卡住，先强制释放一次再放行（返回 False）。
      - 否则，若任一修饰键按下：用户正在用快捷键，返回 True。
      - 否则，若距上次输入 < grace_seconds 且有按键活动标志：
        用户正在打字，返回 True。
      - 其余情况返回 False（用户空闲，可以推进）。
    """
    try:
        idle = seconds_since_last_input()
    except Exception:
        idle = 999.0

    # 长期无人操作：不被卡住的修饰键挡住，自愈后放行
    if idle >= unattended_idle:
        if modifiers_down():
            release_modifiers()
        return False

    if modifiers_down():
        return True
    if idle >= grace_seconds:
        return False
    for vk in _ACTIVE_VKS:
        try:
            if (_user32.GetAsyncKeyState(vk) & 0x0001) != 0:
                return True
        except Exception:
            continue
    return False


# ==================== 剪贴板 ====================
def set_clipboard(text):
    """写剪贴板（用 pyperclip，避免手写 ctypes 的内存管理风险）"""
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception:
        return False


def get_clipboard():
    """读剪贴板文本；取不到时返回 None"""
    try:
        import pyperclip
        v = pyperclip.paste()
        return v if isinstance(v, str) else None
    except Exception:
        return None


def clear_text():
    """
    清空当前聚焦的输入框：Ctrl+A 全选 → Backspace 删除。

    为什么不用 UIA 的 set_edit_text("")：
      pywinauto 的 UIA 后端在 Chromium/Electron 输入框上执行
      ValuePattern.SetValue 会**永久阻塞**（实测 py-spy 抓栈卡在
      pywinauto\\controls\\uia_controls.py:462 的 set_edit_text），
      会把整个看护进程挂死、连日志都写不出来。
      键盘路径走的是浏览器原生事件，既不会挂死，
      也能让 React 正常收到 input 事件（发送按钮会随之刷新）。

    Ctrl 的 keydown/keyup 严格配对，finally 中强制释放修饰键，不会粘滞。
    """
    try:
        _send_key(VK_CONTROL)          # ctrl down
        time.sleep(0.05)
        _send_key(VK_A)                 # a down
        time.sleep(0.05)
        _send_key(VK_A, up=True)        # a up
        time.sleep(0.05)
        _send_key(VK_CONTROL, up=True)  # ctrl up
        time.sleep(0.12)
        _send_key(VK_BACK)              # backspace down
        time.sleep(0.05)
        _send_key(VK_BACK, up=True)     # backspace up
        time.sleep(0.15)
    finally:
        release_modifiers()
    return True


# ==================== 输入 ====================
def paste_text(text):
    """
    用剪贴板 + Ctrl+V 写入文本。
    - 不移动鼠标（调用方负责聚焦）
    - Ctrl 的 keydown/keyup 严格配对
    - 结束后强制释放所有修饰键，绝不留下 Ctrl 按下状态
    返回 True 表示投递成功
    """
    if not set_clipboard(text):
        return False
    time.sleep(0.35)
    try:
        _send_key(VK_CONTROL)          # ctrl down
        time.sleep(0.06)
        _send_key(VK_V)                 # v down
        time.sleep(0.06)
        _send_key(VK_V, up=True)        # v up
        time.sleep(0.06)
        _send_key(VK_CONTROL, up=True)  # ctrl up  ← 关键
        time.sleep(0.15)
    finally:
        release_modifiers()
    return True
