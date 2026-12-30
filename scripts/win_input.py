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


def press_enter():
    """
    按下并松开 Enter（用于找不到「发送」按钮时提交消息）。
    ChatGPT 输入框默认 Enter 发送、Shift+Enter 换行。
    """
    try:
        VK_RETURN = 0x0D
        _send_key(VK_RETURN, up=False)
        time.sleep(0.05)
        _send_key(VK_RETURN, up=True)
        return True
    except Exception:
        return False


def release_modifiers():
    """
    强制释放所有修饰键（Ctrl/Shift/Alt）。
    这是防止「Ctrl 粘滞」的最后一道保险 —— 所有输入路径在 finally 中都会调用。
    """
    mark_self_input()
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


def last_input_tick():
    """
    返回「最近一次输入」的系统 tick 值（GetTickCount 口径）。
    拿不到时返回 0。用于把输入活动与自操作时刻做精确时间比较。
    """
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not _user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0
        return int(lii.dwTime)
    except Exception:
        return 0


def now_tick():
    """当前系统 tick 值（与 last_input_tick 同口径）"""
    try:
        return int(_kernel32.GetTickCount())
    except Exception:
        return 0


# ==================== 自我输入豁免 ====================
# 脚本自己按 Ctrl+V / Ctrl+A / Backspace 时，Windows 会记成「用户输入」，
# 导致下一轮判定误以为用户在打字。这里记录自操作时刻用于豁免。
_SELF_INPUT_WINDOW = 8.0     # 自操作后 8 秒内的输入活动算「自己干的」
_self_op_at = 0.0            # 最近一次自操作的 tick 值
_self_op_tick = 0            # 最近一次自操作时「最近输入」的 tick（操作前采样）
_self_op_end_tick = 0        # 本次自操作实际引发的最后一次输入的 tick（操作结束）


def mark_self_input():
    """
    标记「接下来这次输入是脚本自己造成的」。
    记录两个时刻：
      - 操作前的 last_input_tick（用户上一次输入的时间）
      - 当前 tick
    之后若「最近一次输入」的 tick 落在 [操作前, 操作后+窗口] 区间内，
    就判定这次输入是脚本自己造成的。

    注意：一次操作里会连续调用多次（paste_text -> finally release_modifiers）。
    若重复标记会用「已经发生过输入」的 tick 覆盖基线，导致豁免失效。
    因此：窗口内已有标记时，只延长结束时刻，不动基线。
    """
    global _self_op_at, _self_op_tick, _self_op_end_tick
    now = now_tick()
    if _self_op_at > 0 and (now - _self_op_at) < int(_SELF_INPUT_WINDOW * 1000):
        # 已有进行中的标记：只延长窗口，保留最初基线
        _self_op_at = now
        return
    _self_op_tick = last_input_tick()
    _self_op_at = now
    _self_op_end_tick = 0


def mark_self_input_done():
    """
    标记「脚本这次输入操作已结束」。
    结束时刻取「本次操作实际引发的最后一次输入」的 tick，
    这样用户在此之后新按的键（tick 更大）就一定不会被豁免。
    """
    global _self_op_end_tick
    _self_op_end_tick = last_input_tick()
    if _self_op_end_tick <= 0:
        _self_op_end_tick = now_tick()


def _self_input_recent(window=None):
    """
    判断当前这次「输入活动」是否来自脚本自己。

    精确判据（避免误伤真实用户输入）：
      最近一次输入的 tick 必须落在「自操作前」到「自操作后 + window」之间。
      如果用户是在自操作**之后**才按键，其输入 tick 会晚于自操作结束时刻，
      不会被豁免，仍能正常检测到「用户正在打字」。
    """
    if window is None:
        window = _SELF_INPUT_WINDOW
    if _self_op_at <= 0:
        return False
    li = last_input_tick()
    if li <= 0:
        return False
    # 输入发生在我这次自操作**之前** -> 不是自操作造成的（是老输入）
    if li < _self_op_tick:
        return False
    # 上界：本次自操作实际引发的最后一次输入。
    # 用户在此之后新按的键 tick 更大 -> 不豁免，能正常检测到「用户正在打字」。
    upper = _self_op_end_tick or _self_op_at
    if li > upper:
        return False
    # 输入落在自操作区间内 -> 判定为脚本自己造成
    return True


# ★ 显式的「脚本正在操作」闸门
# 发送流程里，脚本明确知道自己马上要按 Ctrl+V / 点按钮，
# 这段时间内的输入活动 100% 是脚本自己造成的，无需任何时间推断。
# 用一个显式开关最可靠，也不会误伤真正的用户输入。
_self_op_depth = 0


def self_op_begin():
    """进入脚本自身操作区间（成对调用 self_op_end）"""
    global _self_op_depth
    _self_op_depth += 1


def self_op_end():
    """离开脚本自身操作区间"""
    global _self_op_depth
    if _self_op_depth > 0:
        _self_op_depth -= 1


def in_self_operation():
    """当前是否正处于脚本自身操作区间"""
    return _self_op_depth > 0


def keyboard_activity_recent(grace_seconds=4.0):
    """
    判断「刚刚是否有键盘活动」，不依赖 GetAsyncKeyState 的可消费标志。

    做法：采样前后各读一次 last_input_tick，看这个「最近输入时刻」在采样期间
    是否发生了变化；变了说明期间刚有输入。再配合 idle 判断新鲜度。
    这样既能抓到真实按键，也不受标志位被消费的影响。
    """
    t1 = last_input_tick()
    if t1 <= 0:
        return False
    idle = seconds_since_last_input()
    if idle >= grace_seconds:
        return False
    # 最近的输入时刻很新（idle 小），且它不是我们已知的自操作造成的
    return idle < grace_seconds


_STUCK_MODIFIER_SEC = 6.0   # 修饰键持续按住超过此秒数视为卡键，强制释放
_stuck_last_key = None
_stuck_since = 0.0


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

    ★ 自我输入豁免（关键）：
      脚本自己按 Ctrl+V 粘贴「继续」时，Windows 会把它记成一次「用户输入」，
      GetLastInputInfo 的 idle 被重置为 0，V 键的「曾按下」标志也被点亮。
      结果就是：脚本每粘贴一次，下一轮判定认为「用户正在打字」→ 放弃发送，
      形成自我打断的死循环（实测家里没人也一直报「检测到用户正在使用键盘」）。

      因此：脚本自己造成的输入活动必须被排除。做法是记录「最近一次自操作
      时刻」，判定时若当前这次输入活动正好落在自操作窗口内，就视为自己干的，
      放行。真正用户的输入会刷新 idle，从而与自操作窗口错开。
    """
    try:
        idle = seconds_since_last_input()
    except Exception:
        idle = 999.0

    # ★ 脚本自身操作区间：此刻的输入活动必然是脚本造成的，直接放行
    if in_self_operation():
        return False

    # 长期无人操作：不被卡住的修饰键挡住，自愈后放行
    if idle >= unattended_idle:
        if modifiers_down():
            release_modifiers()
        return False

    if modifiers_down():
        # ★ 卡键自愈：修饰键（尤其 CTRL）可能因远程桌面切换/输入法残留而
        # 「卡住」在按下状态，且外部鼠标移动会持续刷新 idle，使
        # unattended_idle=45 永远达不到。若同一组修饰键持续按住超过
        # _STUCK_MODIFIER_SEC 秒，判定为卡键：强制释放并放行，不再静默。
        now = time.monotonic()
        key = tuple(sorted(modifiers_down()))
        if key != _stuck_last_key:
            _stuck_last_key = key
            _stuck_since = now
        elif (now - _stuck_since) >= _STUCK_MODIFIER_SEC:
            log_fn = globals().get("_log")
            if log_fn:
                log_fn("检测到修饰键持续卡住 %s 超过 %.0f 秒，强制释放并放行"
                       % (key, _STUCK_MODIFIER_SEC))
            release_modifiers()
            _stuck_last_key = None
            _stuck_since = 0.0
            return False
        return True
    _stuck_last_key = None
    _stuck_since = 0.0

    # ★ 自我输入豁免：这次「输入活动」是脚本自己造成的，不是用户在打字
    if _self_input_recent():
        return False

    if idle >= grace_seconds:
        return False

    # ★ 关键修正（v2.0）：idle 很小可能是**鼠标移动**造成的，而非键盘打字。
    #   实测外部有高频鼠标移动（远程同步/触控板抖动），每 ~0.8s 刷新一次
    #   GetLastInputInfo，使 idle 恒为 0；若只凭 idle 判断，看护会永远误判
    #   「用户正在打字」而静默，即使家里没人也一动不动。
    #   因此这里必须区分「键盘活动」和「纯鼠标移动」：
    #     - 按住位 0x8000：某键正被按住（不被系统消费，可靠）-> 用户在用键盘
    #     - 曾按下位 0x0001：自上次调用以来敲过键（真实打字会持续产生）
    #   若两者都无 -> 即使 idle=0 也是纯鼠标移动，放行。
    for vk in _ACTIVE_VKS:
        try:
            st = _user32.GetAsyncKeyState(vk)
            if (st & 0x8000) or (st & 0x0001):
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
    mark_self_input()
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
    mark_self_input()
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
