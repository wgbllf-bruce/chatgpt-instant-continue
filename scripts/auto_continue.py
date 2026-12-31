# -*- coding: utf-8 -*-
"""
auto_continue.py —— ChatGPT 即时模式「自动续推」看护

解决什么
--------
ChatGPT 客户端的「即时模式」在每轮回答结束后就停下，不会自动接下一轮，
长任务因此无法连续推进。本脚本在检测到「本轮已结束」且「无需人类决策」时，
自动向固定会话发送一条「继续」，让任务持续跑下去。

何时停下（重要）
----------------
不是无脑发「继续」。以下任一情况出现即停止续推并记录原因：
  * 最后一条回复在向人类提问 / 请求确认 / 请求选择
  * 最后一条回复明确表示「等待人类指示 / 需要你回复」
  * 输入框里已有内容（用户正在打字）
  * 用户此刻正在使用键盘（不抢焦点）
  * 会话被切换到非目标会话（连续多次判定后）
  * 达到最大轮数 / 最大运行时长 / 手动停止

用法
----
    python auto_continue.py --target "会话标题关键字" [选项]

    --target KEY       锁定目标会话（标题包含该串即可）。被切走会自动切回
    --message MSG      每轮发送的内容，默认「继续」
    --max-turns N      最大续推轮数，0=不限
    --max-minutes N    最大运行时长（分钟），0=不限
    --poll-interval N  轮询间隔秒，默认 2
    --stable-samples N 判定完成所需的连续采样次数，默认 3
    --cooldown N       每次发送后的冷却秒，默认 10
    --no-restore-mouse 不还原鼠标/剪贴板（调试用）
    --dry-run          只检测不发送，打印将要发送的内容与判定结果
"""

import os
import sys
import time
import datetime
import argparse
import threading

_BASE = os.path.dirname(os.path.abspath(__file__))
if _BASE not in sys.path:
    sys.path.insert(0, _BASE)

# 必须在任何 UIA / Win32 窗口调用之前声明 DPI-aware，否则 125% 缩放下
# UIA 返回物理坐标、SetCursorPos 被虚拟化缩放 1.25 倍，点击全部落空。
# （实测：窗口在物理 (100,80,1500,1080)，非 DPI-aware 点击偏差到屏外）
try:
    import ctypes as _ct
    _ct.windll.user32.SetProcessDpiAwarenessContext(_ct.c_void_p(-4))  # Per-Monitor V2
except Exception:
    try:
        _ct.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import win_input as _wi
from pywinauto import Desktop

# 刻意不 import pywinauto.keyboard —— 它的 send_keys/type_keys 对中文会走
# Ctrl 组合路径，异常时 Ctrl 未释放会让用户的滚轮变成缩放。
# 所有键盘输入统一走 win_input.paste_text()（剪贴板 + Ctrl+V）。

# ==================== 配置 ====================
CONFIG = {
    "window_keywords": ["ChatGPT"],
    "message": "继续",
    "target_conversation": "",
    "poll_interval": 2.0,
    # 专注模式：忽略「用户正在用键盘」的避让（用于老板明确要求自动推进、
    # 人不在电脑前 / 有远程同步等外部键鼠噪音干扰的场景）。
    # 仍保护「输入框有非脚本内容时不覆盖」，只是不因键鼠活动而静默。
    "ignore_user_input": False,
    "stable_samples": 3,
    "cooldown_after_send": 10.0,
    "settle_after_done": 3.0,
    "max_turns": 0,
    "max_minutes": 0.0,
    "startup_delay": 3.0,
    "log_dir": os.path.join(_BASE, "logs"),
    "stop_file": os.path.join(_BASE, "STOP"),
    # 鼠标/键盘控制开关：文件存在 = 挂起（只读监控，绝不碰用户的鼠标键盘）
    # 文件不存在 = 完全接管（正常点击/输入/发送）
    "pause_file": os.path.join(_BASE, "PAUSE"),
    "restore_mouse": True,
    "type_retries": 4,
    "keyboard_idle_grace": 4.0,
    "off_target_debounce": 3,
    "nav_retry_interval": 15.0,
    # BUSY 超时保护：ChatGPT 某轮可能卡在「正在思考」数小时不结束（实测 5 小时），
    # 看护若一直等 BUSY 就永远不发下一轮。超过此秒数就点一次「停止生成」打断，
    # 让它回归 IDLE 后继续发「继续」。0 = 关闭。
    "busy_timeout": 1800.0,  # 30 分钟
    # 会话长度上限自动换会话（在原有项目内新建，保证继承项目资料/资产/文件）
    # 需要这两个配置：项目名（侧边栏里显示的名字）+ 会话标题前缀
    # 命名规则：前缀 + 序号，序号从当前会话递增（如 -6 -> -7）
    "handoff_project": "",          # 例：6.外公帮百宝箱
    "handoff_title_prefix": "",     # 例：【锦程帮】规划升学就业程序-
    "handoff_message": (
        "继续推进【锦程帮】规划升学就业程序。上一个会话已达长度上限，"
        "这是在同一项目内新建的接续会话，继承原有项目资料与文件。"
        "接续档案与数据底稿在已上传文件中，请自行读取最新交接文档确认进度，"
        "然后按既定优先级继续推进：茂名五校实际录取分数及注册名单、"
        "江门三项目官方批复、湛江实际录取人数与注册人数、惠州原始录取名单、"
        "中山/云浮/汕头官方录取结果。原则：不提前合并未经核验的数据，"
        "不重复已验收采集。本条之后我会持续发送「继续」。"
    ),
    # ★ 多会话模式：一个看护进程轮流管理多个会话，避免多进程抢同一个输入框。
    # 格式：JSON 字符串，键是会话标识，值是配置：
    #   {"<标识>": {"target": "标题关键字", "project": "项目名",
    #               "prefix": "标题前缀-", "message": "交接消息"}}
    # 键任意（如 a/b），只用于日志区分。target 为空表示锁定该会话当前窗口。
    # 例：
    #   {"jin": {"target":"规划升学就业程序-6","project":"6.外公帮百宝箱",
    #            "prefix":"【锦程帮】规划升学就业程序-"},
    #    "ava": {"target":"阿瓦隆&中国战旗部署上线","project":"6.外公帮百宝箱",
    #            "prefix":"2- 阿瓦隆&中国战旗部署上线-"}}
    "sessions": "",
    "dry_run": False,
    # 无条件续推：True = 只要本轮结束就发「继续」，不再判断「是否需要人类决策」。
    # 仅在用户明确要求「不管什么就发继续」时开启。此时若 AI 在提问，它会自问自答
    # 继续跑，结果是否可用需用户自行判断。
    # 输入框保护仍然生效（用户在打字时不会被打断）。
    "force_continue": False,
}

LOG_PATH = None
HEARTBEAT_PATH = None


def heartbeat():
    """
    写心跳文件，供主管判断 worker 是否还活着。
    每轮主循环写一次 —— 若某次 UIA 调用永久阻塞，心跳就会停更，
    主管据此在超时后强杀并重启（避免静默死亡）。
    """
    if not HEARTBEAT_PATH:
        return
    try:
        with open(HEARTBEAT_PATH, "w", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    except Exception:
        pass


def log(msg):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = "[%s] %s" % (ts, msg)
    print(line, flush=True)
    if LOG_PATH:
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


_wi._log = log   # 让 win_input 的卡键自愈能写日志


# ==================== 输入层封装 ====================
def get_cursor_pos():
    return _wi.get_cursor_pos()


def set_cursor_pos(x, y):
    _wi.set_cursor_pos(x, y)


def get_foreground_window():
    return _wi.get_foreground_window()


def set_foreground_window(hwnd):
    _wi.set_foreground_window(hwnd)


def release_modifiers():
    _wi.release_modifiers()


def paste_text(text):
    return _wi.paste_text(text)


# ==================== UIA 调用超时保护 ====================
# pywinauto 的 UIA 后端在 Chromium/Electron 上偶发永久阻塞
# （实测：ValuePattern.SetValue 会卡死在 uia_controls.py:462）。
# 一旦阻塞，整个看护进程从此不再写日志，等于静默死亡。
#
# 这里把所有 UIA 调用放进「独立线程 + 超时」中：
#   - 超时 → 放弃本次调用，记日志，继续下一轮（损失一轮，不损失整个进程）
#   - 线程是 daemon，即使卡死也不会阻止主线程退出
def _uia_call(fn, timeout=5.0, what=""):
    """
    执行一个 UIA 调用，最多等 timeout 秒。
    返回 (ok, result)；超时或异常时 ok=False。
    """
    box = {}

    def _runner():
        try:
            box["value"] = fn()
        except Exception as e:
            box["error"] = e

    th = threading.Thread(target=_runner, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        log("  [超时] UIA 调用 %s 超过 %.0fs，放弃本次操作" % (what or "?", timeout))
        return False, None
    if "error" in box:
        return False, None
    return True, box.get("value")


def uia_get_value(el, timeout=5.0):
    ok, v = _uia_call(lambda: el.get_value(), timeout, "读取输入框")
    if not ok:
        return None
    return v or ""


def uia_set_edit_text(el, text, timeout=5.0):
    """带超时的 set_edit_text（仍可能被 Chromium 卡住，故超时后放弃）"""
    ok, _ = _uia_call(lambda: el.set_edit_text(text), timeout, "写入输入框")
    return ok


def uia_click(el, timeout=5.0):
    ok, _ = _uia_call(lambda: el.click_input(), timeout, "点击元素")
    return ok


def point_is_obscured(rect, owner_hwnd):
    """
    判断元素所在的屏幕坐标点，当前是否被别的窗口挡住。
    物理点击（click_input）打在坐标上，若该点被更上层的窗口覆盖，
    点击会落到那个窗口上 —— 表现为「消息没发出去」。
    实测：ChatGPT 被 Edge 最大化盖住时，WindowFromPoint 返回 0，
    物理点击完全打不到 ChatGPT；而 UIA invoke（逻辑调用）不受遮挡影响。
    """
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        cx = (rect.left + rect.right) // 2
        cy = (rect.top + rect.bottom) // 2
        p = POINT(cx, cy)
        hit = u.WindowFromPoint(ctypes.byref(p))
        if not hit:
            return True   # 该坐标没有任何窗口 -> 一定点不到
        # 命中窗口的根祖先与 ChatGPT 根窗口不同 -> 被别的窗口盖住
        try:
            root = u.GetAncestor(hit, 2)  # GA_ROOT
        except Exception:
            root = hit
        if owner_hwnd and root and int(root) != int(owner_hwnd):
            return True
        return False
    except Exception:
        return False


def uia_invoke(el, timeout=5.0):
    """UIA invoke（逻辑调用），不受窗口遮挡影响"""
    ok, _ = _uia_call(lambda: el.invoke(), timeout, "invoke 元素")
    return ok


def chatgpt_hwnd():
    """按标题找 ChatGPT 主窗口的根句柄（用于遮挡判断）"""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        kws = [k.lower() for k in CONFIG["window_keywords"]]
        found = []
        EP = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def cb(h, l):
            n = u.GetWindowTextLengthW(h)
            if n:
                b = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(h, b, n + 1)
                tl = (b.value or "").strip().lower()
                if tl in kws:
                    found.append(h)
            return True

        u.EnumWindows(EP(cb), 0)
        return found[0] if found else 0
    except Exception:
        return 0


def uia_children(el, timeout=5.0):
    ok, kids = _uia_call(lambda: el.children(), timeout, "遍历子节点")
    if not ok:
        return []
    return kids or []


def uia_rect(el, timeout=3.0):
    ok, r = _uia_call(lambda: el.rectangle(), timeout, "读取元素位置")
    if not ok:
        return None
    return r


def clear_input(edit):
    """
    清空输入框。
    走「点击聚焦 → Ctrl+A → Backspace」的原生键盘路径，
    绝不使用 UIA 的 set_edit_text（Chromium 上会永久阻塞）。
    """
    try:
        click_element(edit, chatgpt_hwnd())
        time.sleep(0.25)
    except Exception:
        pass
    try:
        _wi.clear_text()
    except Exception as e:
        log("  清空输入框异常: %s" % e)
        return False
    time.sleep(0.35)
    # 校验是否真的清空了（读值超时会返回 None，此时不阻塞流程）
    now = uia_get_value(edit, timeout=3.0)
    if now is not None and now.strip():
        # 键盘路径没清掉，退回 UIA 写入（带超时，不会挂死）
        if not uia_set_edit_text(edit, "", timeout=3.0):
            return False
        time.sleep(0.3)
    return True


def user_using_keyboard():
    try:
        return _wi.user_using_keyboard(CONFIG["keyboard_idle_grace"])
    except Exception:
        return False


def click_element(el, owner_hwnd=0):
    """
    点击元素且尽量不惊动用户鼠标：
    先把指针瞬移到元素中心（SetCursorPos，不产生移动轨迹），
    再执行真实点击；调用方负责最后复位。

    ★ 若元素所在坐标被别的窗口遮挡（老板开了别的软件盖住 ChatGPT），
      物理点击会打到上层窗口去。此时改用 UIA invoke —— 逻辑调用，
      不受遮挡影响（实测 ChatGPT 被 Edge 最大化盖住时 invoke 依然有效）。
    """
    # 遮挡检测：坐标点被别的窗口覆盖 -> 直接走 invoke
    try:
        r = uia_rect(el)
        if r is not None and owner_hwnd and point_is_obscured(r, owner_hwnd):
            if uia_invoke(el):
                return True
            # invoke 失败再退回物理点击
    except Exception:
        pass
    try:
        r = uia_rect(el)
        if r is not None:
            set_cursor_pos((r.left + r.right) // 2, (r.top + r.bottom) // 2)
            time.sleep(0.12)
    except Exception:
        pass
    if not uia_click(el):
        try:
            ok, _ = _uia_call(lambda: el.set_focus(), 3.0, "聚焦元素")
            if ok:
                time.sleep(0.2)
        except Exception:
            pass


# ==================== 窗口与节点 ====================
def get_window():
    """
    找到 ChatGPT 主窗口。

    注意：ChatGPT 客户端会额外开一个辅助窗口，标题形如
    「ChatGPT is using your computer. Esc to cancel」（Agent 接管电脑时出现）。
    这个窗口里没有输入框，若误选它会导致「找不到输入框 / 发不出消息」。

    因此：优先选标题**恰好等于**关键字的主窗口；找不到再退回包含匹配，
    但排除掉带附加说明文字的辅助窗口。
    """
    kws = [k.lower() for k in CONFIG["window_keywords"]]
    exact = []
    loose = []
    try:
        ok, wins = _uia_call(lambda: list(Desktop(backend="uia").windows()),
                              8.0, "枚举桌面窗口")
        if not ok:
            return None
        for w in wins:
            try:
                ok2, t = _uia_call(lambda: w.window_text(), 3.0, "读取窗口标题")
                if not ok2:
                    continue
                t = t or ""
            except Exception:
                continue
            tl = t.strip().lower()
            if not tl:
                continue
            if any(tl == k for k in kws):
                exact.append(w)
            elif any(k in tl for k in kws):
                loose.append(w)
    except Exception:
        pass

    if exact:
        return exact[0]
    if loose:
        # 排除 'ChatGPT is using your computer...' 这类辅助窗口
        for w in loose:
            try:
                t = (w.window_text() or "").lower()
            except Exception:
                continue
            if "using your computer" in t or "esc to cancel" in t:
                continue
            return w
        return loose[0]
    return None


def online_monitors():
    """当前所有在线显示器的物理矩形列表（DPI-aware 下与 UIA 坐标一致）"""
    import ctypes as _ct
    from ctypes import wintypes as _wt
    u = _ct.windll.user32
    out = []
    MP = _ct.WINFUNCTYPE(_ct.c_bool, _wt.HMONITOR, _wt.HDC,
                         _ct.POINTER(_wt.RECT), _wt.LPARAM)
    def _cb(hm, hdc, rc, lp):
        out.append((rc.contents.left, rc.contents.top,
                    rc.contents.right, rc.contents.bottom))
        return True
    u.EnumDisplayMonitors(None, None, MP(_cb), 0)
    return out


def check_display_topology(win):
    """
    显示器拓扑自适应：关掉主屏 / 插拔显示器时，Windows 会把剩余屏幕提升为
    主屏并重排虚拟坐标（如副屏从 -1920,234 挪到 0,0）。这可能导致 ChatGPT
    窗口残留在屏外、UIA 引用失效 → 自动控制中断。

    策略（尊重用户把窗口放任意屏的意愿，绝不抢窗口）：
      - 只在「窗口完全落在所有在线显示器之外」时，才把它移回最大的在线屏
      - 窗口只要有部分可见，就完全不动它的位置
    返回 (是否发生变化, 可能更新的 win)。
    """
    import ctypes as _ct
    from ctypes import wintypes as _wt
    u = _ct.windll.user32
    mons = online_monitors()
    if not mons:
        return False, win
    changed = False
    try:
        hwnd = int(win.handle)
        r = _wt.RECT()
        if not u.GetWindowRect(hwnd, _ct.byref(r)):
            return False, win
        # 是否与任一在线显示器有交集（有交集 = 可见，不动）
        visible = any(
            not (r.right <= m[0] or r.left >= m[2] or
                 r.bottom <= m[1] or r.top >= m[3])
            for m in mons)
        if not visible:
            # 窗口完全跑出所有屏 → 救回最大的在线屏
            big = max(mons, key=lambda m: (m[2]-m[0])*(m[3]-m[1]))
            bw, bh = big[2]-big[0], big[3]-big[1]
            nw, nh = min(int(win.rectangle().width()), int(bw*0.9)), \
                     min(int(win.rectangle().height()), int(bh*0.9))
            nx, ny = big[0] + (bw - nw)//2, big[1] + (bh - nh)//2
            u.ShowWindow(hwnd, 9)  # SW_RESTORE
            u.MoveWindow(hwnd, nx, ny, nw, nh, True)
            log("窗口跑出所有在线显示器，已救回可见屏 (%d,%d,%d,%d)"
                % (nx, ny, nw, nh))
            changed = True
    except Exception as e:
        log("显示器拓扑自检异常: %r" % (e,))
    return changed, win


def screen_is_rendering(monitor_rect, hwnd=0, samples=2, interval=2.0):
    """
    检测某块屏幕当前是否在正常渲染（画面在变化）。

    混合显卡（Optimus）笔记本上，副屏常挂在核显、主屏挂在独显。当独立显卡
    接管输出或系统休眠时，非主显卡那块屏会**冻结画面**（进程还活着、UIA
    还能读到内容，但画面不刷新）。此时：
      - 用户看不到 ChatGPT，以为「自动控制停了」
      - ChatGPT 前台渲染停滞，回复流也出不来
    实测副屏连续 3 次采样像素哈希完全相同（311265f5f5d9）即属此状态。

    注意：不能用「固定小块区域」判断 —— 静态界面（没人动）像素本来就不变，
    会误判成冻结（实测主屏静态区域同样哈希不变）。
    因此改为：**看整块屏幕在采样间隔内是否有任何像素变化**。
    若完全无变化，则再看 ChatGPT 窗口所在区域是否有变化（生成中的界面会动）。

    返回 True 表示画面在变化（健康）。
    """
    try:
        from PIL import ImageGrab
        import hashlib
        left, top, right, bottom = monitor_rect
        w = right - left
        h = bottom - top
        if w <= 10 or h <= 10:
            return True
        # 降采样后比较，降低开销又保留动态信息
        bbox = (left, top, right, bottom)
        hashes = []
        for i in range(samples):
            img = ImageGrab.grab(bbox=bbox)
            small = img.convert("RGB").resize((160, 90))
            hashes.append(hashlib.md5(small.tobytes()).hexdigest())
            if i < samples - 1:
                time.sleep(interval)
        if len(set(hashes)) > 1:
            return True   # 整屏有变化 -> 在渲染

        # 整屏静止：再检查 ChatGPT 窗口所在区域是否有变化
        # （生成中的回复会持续滚动/增长）
        if hwnd:
            try:
                import ctypes as _ct
                from ctypes import wintypes as _wt
                u = _ct.windll.user32
                r = _wt.RECT()
                if u.GetWindowRect(hwnd, _ct.byref(r)):
                    wb = (max(r.left, left), max(r.top, top),
                          min(r.right, right), min(r.bottom, bottom))
                    if wb[2] - wb[0] > 50 and wb[3] - wb[1] > 50:
                        h2 = []
                        for i in range(2):
                            img = ImageGrab.grab(bbox=wb)
                            small = img.convert("RGB").resize((160, 90))
                            h2.append(hashlib.md5(small.tobytes()).hexdigest())
                            if i < 1:
                                time.sleep(interval)
                        if len(set(h2)) > 1:
                            return True
            except Exception:
                pass
        return False
    except Exception as e:
        log("渲染健康检查异常: %r" % (e,))
        return True


def check_screen_rendering(win):
    """
    保证 ChatGPT 窗口所在屏幕在正常渲染。
    若窗口所在屏幕画面冻结（混合显卡常见），把窗口迁移到正在渲染的屏幕。
    返回 True 表示发生了迁移。
    """
    import ctypes as _ct
    from ctypes import wintypes as _wt
    u = _ct.windll.user32
    mons = online_monitors()
    if len(mons) < 2:
        return False  # 单屏无从选择
    try:
        hwnd = int(win.handle)
        r = _wt.RECT()
        if not u.GetWindowRect(hwnd, _ct.byref(r)):
            return False
        cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        # 找到窗口当前所在的那块屏
        cur = None
        for m in mons:
            if m[0] <= cx <= m[2] and m[1] <= cy <= m[3]:
                cur = m
                break
        if cur is None:
            return False
        if screen_is_rendering(cur, hwnd):
            return False
        # 当前屏冻结 -> 找一块在渲染的屏
        healthy = [m for m in mons if m != cur and screen_is_rendering(m, hwnd)]
        if not healthy:
            # 无人操作时整屏像素本来就不变，属正常，不刷警告日志。
            return False
        tgt = max(healthy, key=lambda m: (m[2] - m[0]) * (m[3] - m[1]))
        nw = min(int(win.rectangle().width()), int((tgt[2] - tgt[0]) * 0.8))
        nh = min(int(win.rectangle().height()), int((tgt[3] - tgt[1]) * 0.85))
        nx = tgt[0] + ((tgt[2] - tgt[0]) - nw) // 2
        ny = tgt[1] + ((tgt[3] - tgt[1]) - nh) // 2
        u.ShowWindow(hwnd, 9)
        u.MoveWindow(hwnd, nx, ny, nw, nh, True)
        log("窗口所在屏幕画面已冻结（混合显卡/休眠），已迁移到正常渲染的屏幕 (%d,%d)"
            % (nx, ny))
        return True
    except Exception as e:
        log("屏幕渲染检查异常: %r" % (e,))
        return False


def scan_nodes(win, max_depth=40):
    res = []

    def walk(el, depth=0):
        if depth > max_depth:
            return
        try:
            i = el.element_info
            res.append((i.control_type, (i.name or ""), (i.class_name or ""), el))
        except Exception:
            return
        ch = uia_children(el)
        if not ch:
            return
        for c in ch:
            walk(c, depth + 1)
    try:
        walk(win)
    except Exception:
        pass
    return res


# ==================== 占位符 / 状态分析 ====================
PLACEHOLDER_TEXTS = {
    "发送消息", "询问 chatgpt", "ask chatgpt", "send a message",
    "message chatgpt", "问点什么", "有什么可以帮你的吗", "给 chatgpt 发消息",
    "chatgpt", "输入消息", "消息",
}


def is_placeholder(value, edit_name=""):
    t = (value or "").strip()
    if not t:
        return True
    low = t.lower()
    if low in {p.lower() for p in PLACEHOLDER_TEXTS}:
        return True
    if edit_name and t.lower() == edit_name.strip().lower():
        return True
    return False


# AI 生成的"技术回执"特征 —— 用于识别 ChatGPT 上一轮留在输入框里的草稿。
# 这类内容不是用户在打字，可以安全清理掉。
_AI_DRAFT_MARKERS = [
    "SHA256", "sha256", "SHA-256",
    "字节", "KB", "MB",
    "CRC", "UTF-8",
    "回执", "REC-",
    "已投", "已生成", "已写入", "已落盘",
    "解压", "校验通过", "全匹配", "全置位",
    "zip", "tar.gz",
    "条目",
]


def looks_like_ai_draft(text):
    """
    判断输入框内容是否像 AI 留下的草稿/回执（而非用户正在输入）。
    命中多个特征才判定，避免误伤用户输入。
    """
    t = (text or "").strip()
    if not t:
        return False
    # ★ 精确规则：内容与脚本自己要发的消息完全一致 —— 必然是脚本残留。
    #   之前只靠特征标记识别，导致「继续」这种短消息被误当作用户输入保护起来，
    #   导致输入框残留「继续」时看护永远卡住不发送。
    msg = (CONFIG.get("message") or "").strip()
    if msg:
        if t == msg:
            return True
        # 重试残留可能出现「继续继续继续」这类重复拼接（可能夹空格/换行），
        # 去掉所有空白后再比对，只要字符都来自消息本身就算脚本残留。
        compact = "".join(t.split())
        mcompact = "".join(msg.split())
        if mcompact and len(compact) <= len(mcompact) * 4 and set(compact) <= set(mcompact):
            return True
    # 用户输入通常较短；AI 回执往往较长且带技术特征
    hits = sum(1 for m in _AI_DRAFT_MARKERS if m in t)
    if hits >= 2:
        return True
    # 短文本也要有强特征才算（回执编号、SHA256 片段等）
    if hits >= 1 and (len(t) >= 60 or "REC-" in t or "SHA256" in t):
        return True
    return False


def find_conv_title(nodes):
    """
    当前会话标题。
    ChatGPT 桌面端（Electron）的网页根节点 aid='RootWebArea'，其 name 即会话标题，
    例如 '【锦程帮】规划升学就业程序-2'。这是最可靠的来源。
    """
    for ct, name, _cls, _el in nodes:
        if ct == "Document" and name.strip():
            return name.strip()
    return ""


def analyze(nodes):
    """采集窗口状态"""
    has_stop = False
    has_send = False
    edit = None
    edit_value = ""
    edit_name = ""
    for ct, name, _cls, el in nodes:
        low = name.lower()
        if ct == "Button":
            # ★ 只把「停止生成」类按钮算 has_stop。
            #   侧边栏会话名可能含「停止」二字（如老板建的「停止鼠标控制」会话），
            #   若笼统用 "停止" in name 会误判成正在生成 -> 看护永远不发消息。
            #   停止生成按钮是发送区的精确名称：「停止」/「Stop generating」/「停止生成」。
            stop_names = ("停止", "stop generating", "stop response", "停止生成")
            is_stop = (name.strip() in ("停止", "停止生成")
                       or "stop generating" in low
                       or "stop response" in low)
            if is_stop and "鼠标" not in name and "控制" not in name:
                has_stop = True
            elif "发送" in name or "send" in low:
                has_send = True
        elif ct == "Edit" and edit is None:
            edit = el
            edit_name = name
            v = uia_get_value(el)
            edit_value = v if v is not None else ""
    if is_placeholder(edit_value, edit_name):
        edit_value = ""
    return {
        "has_stop": has_stop,
        "has_send": has_send,
        "edit": edit,
        "edit_name": edit_name,
        "edit_value": edit_value,
        "conv_title": find_conv_title(nodes),
    }


# ==================== 最后一条回复 ====================
ROLE_USER = "你说："
ROLE_ASSISTANT = "ChatGPT 说："


def get_last_assistant_message(nodes):
    """
    取最后一条 ChatGPT 回复的文本内容。
    依据对话区里 sr-only 的角色标记「ChatGPT 说：」定位。
    返回 (文本, 是否找到) ；文本为空字符串表示没找到。
    """
    # 找对话容器
    container = None
    for ct, name, _cls, el in nodes:
        if ct == "Group" and name == "对话":
            container = el
            break
    if container is None:
        return "", False
    kids = uia_children(container)
    if not kids:
        return "", False

    # 找出最后一个角色标记
    last_role_idx = -1
    last_role = None
    for i, k in enumerate(kids):
        try:
            ki = k.element_info
        except Exception:
            continue
        if ki.control_type == "Text" and (ki.name or "").strip() in (ROLE_USER, ROLE_ASSISTANT):
            last_role_idx = i
            last_role = (ki.name or "").strip()

    if last_role_idx < 0 or last_role != ROLE_ASSISTANT:
        return "", False

    # 收集该标记之后、下一个角色标记之前的文本
    texts = []
    for j in range(last_role_idx + 1, len(kids)):
        try:
            kj = kids[j].element_info
        except Exception:
            continue
        nm = (kj.name or "").strip()
        if kj.control_type == "Text" and nm in (ROLE_USER, ROLE_ASSISTANT):
            break
        if kj.control_type == "Text" and nm:
            r = uia_rect(kids[j], timeout=3.0)
            top = r.top if r is not None else 0
            texts.append((top, nm))
    texts.sort(key=lambda x: x[0])   # top 越大越靠下（视觉上更晚）
    joined = "\n".join(t[1] for t in texts)
    return joined, bool(joined)


# ==================== 是否需要人类决策 ====================
# 需要人判断的信号词（中英混排，覆盖常见问法）
NEEDS_HUMAN_PATTERNS = [
    # 直接提问 / 征询
    "？", "?", "请问", "您看", "你看", "是否需要", "要不要", "可以吗",
    "能否确认", "请确认", "需要你", "需要您", "由你决定", "由您决定",
    "你决定", "您决定", "您选", "你选", "请选择", "请告知", "麻烦确认",
    "which do you", "would you like", "please confirm", "let me know",
    "do you want", "shall i", "your call", "any preference",
    # 等待指示 / 阻塞
    "等你", "等您", "等你回复", "等您回复", "等你确认", "等您确认",
    "等待你的", "等待您的", "需要你回复", "需要您回复", "请回复", "请给指示",
    "你回复后", "您回复后", "你确认后", "您确认后", "再继续",
    "我先停", "先停在这里", "暂停在这里", "等你指示", "等您指示",
    "waiting for your", "awaiting your", "await your", "reply to continue",
    # 权限 / 风险 / 花钱（用精确短语，避免「不涉及付费」这类陈述误判）
    "需要付费", "需要充值", "需要授权", "需要登录", "需要验证码",
    "需要你提供", "需要您提供", "请提供账号", "请提供密码", "请提供验证码",
    "无法继续", "需要购买", "请开通", "要付费的",
    "payment required", "credential", "permission required",
    # 需要人工验收
    "请你验收", "请老板验收", "需要你验收", "请您确认", "等你验收",
]


# 否定/免责表述：出现这些说明这句是「声明不需要你」，不是「在等你」
# 例如「本轮不需要你确认，我继续推进」「不用你决定，我按默认方案走」
NEGATION_MARKERS = [
    "不需要你", "不需要您", "无需你", "无需您", "不用你", "不用您",
    "不必你", "不必您", "不需你", "不需您", "无需确认", "不用确认",
    "不需要确认", "无需你确认", "不用你确认", "不需确认",
    "不涉及", "不涉及付费", "不开收费", "无付费",
]


def needs_human_decision(text):
    """
    判断最后一条回复是否在等待人类判断/决策。
    返回 (是否需要, 命中的原因说明)
    """
    if not text:
        return False, ""
    # 只看尾部，最后一条回复的收尾部分最能表达「在等你」
    tail = text[-800:]
    # 先剔除否定表述（它会包含「需要你」等子串）
    scan = tail
    for neg in NEGATION_MARKERS:
        scan = scan.replace(neg, "")
    for pat in NEEDS_HUMAN_PATTERNS:
        if pat in scan:
            return True, "命中信号词 %r" % pat
    # 结尾是问号（含中英文）也算在征询
    stripped = scan.rstrip()
    if stripped.endswith("？") or stripped.endswith("?"):
        return True, "回复以问号结尾"
    return False, ""


# ==================== 会话切换 ====================
def find_sidebar_conv(nodes, keyword):
    """在侧边栏找目标会话条目（按可点击性与干净度打分）"""
    if not keyword:
        return []
    scored = []
    for ct, name, _cls, el in nodes:
        if ct not in ("ListItem", "Button", "Text", "Hyperlink", "DataItem"):
            continue
        n = name.strip()
        if not n or keyword not in n:
            continue
        score = 0
        if ct == "Button":
            score += 100
        elif ct == "ListItem":
            score += 60
        else:
            score += 20
        if n.startswith("置顶聊天"):
            score -= 80          # 「置顶聊天XXX」是前缀变体，优先排除
        if n == keyword:
            score += 50
        if n.startswith(keyword) and len(n) - len(keyword) <= 2:
            score += 30
        if len(n) > len(keyword) + 12:
            score -= 30
        scored.append((score, ct, n, el))
    scored.sort(key=lambda x: -x[0])
    return [(ct, n, el) for _s, ct, n, el in scored]


def navigate_to_target(win, keyword, good_name=None):
    """
    切到目标会话。逐个尝试候选并验证标题真的变了，
    避免点到「置顶/最近」里同名但不同名的条目。
    返回有效条目名 或 False
    """
    try:
        nodes = scan_nodes(win)
    except Exception:
        nodes = []
    cands = find_sidebar_conv(nodes, keyword)
    if not cands:
        return False
    if good_name:
        cands.sort(key=lambda c: 0 if c[1] == good_name else 1)

    saved_pos = saved_fg = None
    if CONFIG["restore_mouse"]:
        try:
            saved_pos = get_cursor_pos()
            saved_fg = get_foreground_window()
        except Exception:
            saved_pos = None

    def restore():
        try:
            release_modifiers()
        except Exception:
            pass
        if saved_pos is None:
            return
        try:
            set_cursor_pos(saved_pos[0], saved_pos[1])
            if saved_fg:
                set_foreground_window(saved_fg)
        except Exception:
            pass

    tried = set()
    try:
        for _ct, name, el in cands[:6]:
            if name in tried:
                continue
            tried.add(name)
            try:
                click_element(el, chatgpt_hwnd())
            except Exception as e:
                log("点击会话条目失败(%s): %s" % (name[:20], e))
                continue
            for _ in range(6):
                time.sleep(0.8)
                try:
                    cur = analyze(scan_nodes(win)).get("conv_title", "")
                except Exception:
                    cur = ""
                if cur and keyword in cur:
                    return name
            log("  点击 '%s' 后标题未变为目标，尝试下一个候选" % name[:24])
    finally:
        if CONFIG["restore_mouse"]:
            time.sleep(0.2)
            restore()
    return False


def save_slot(states, key, **kw):
    """把当前状态写回会话槽"""
    if not states or key not in states:
        return
    st_obj = states[key]
    for k, v in kw.items():
        st_obj[k] = v


def next_slot(states, session_cfgs, slot_idx, cur_key, vars_map):
    """
    多会话：把当前状态写回槽位并轮到下一个会话。
    vars_map: {'turns':turns, 'stable_count':..., ...}
    返回新的 slot_idx
    """
    if not states:
        return slot_idx
    save_slot(states, cur_key, **vars_map)
    return (slot_idx + 1) % len(session_cfgs)


def parse_sessions():
    """
    解析多会话配置（CONFIG['sessions']，JSON 字符串）。
    返回 [(标识, {target, project, prefix, message}), ...]
    未配置时返回 []，表示走单会话模式。
    """
    raw = (CONFIG.get("sessions") or "").strip()
    if not raw:
        return []
    try:
        import json
        data = json.loads(raw)
    except Exception as e:
        log("!! sessions 配置解析失败: %r" % (e,))
        return []
    if not isinstance(data, dict):
        return []
    out = []
    for key, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        out.append((str(key), {
            "target": (cfg.get("target") or "").strip(),
            "project": (cfg.get("project") or "").strip(),
            "prefix": (cfg.get("prefix") or "").strip(),
            "message": cfg.get("message") or CONFIG.get("handoff_message", "继续"),
        }))
    return out


def switch_to_session(win, target):
    """切换到目标会话（点侧边栏条目），返回是否成功。
    点完会等待并确认标题真的切过来了，避免返回时仍是旧会话。"""
    if not target:
        return True
    try:
        res = navigate_to_target(win, target, None)
        if not res:
            return False
        # 等待并确认切换生效（最多 4 秒）
        for _ in range(8):
            time.sleep(0.5)
            try:
                cur = analyze(scan_nodes(win)).get("conv_title", "") or ""
            except Exception:
                cur = ""
            if title_matches_target(cur, target):
                return True
        return False
    except Exception as e:
        log("切换会话异常: %r" % (e,))
    return False


def title_matches_target(title, target):
    """
    判断当前会话标题是否属于目标会话。

    严格守原会话，但要容忍两种「合法变化」：
      1) 用户给会话改名（新名字）→ 不算脱离，因为还是同一个会话；
         但这种我们无法从标题区分，只能靠「目标会话锚点」辅助。
      2) ChatGPT 生成中会用临时标题（去掉 -序号），生成完恢复 → 算同一会话。

    判定：
      - 标题含 target（含序号）→ 匹配
      - target 去掉末尾序号后的主体名出现在标题里，且标题不含「别的序号」→ 视为
        生成中的临时标题，匹配
      - 否则不匹配
    """
    import re
    t = (title or "").strip()
    g = (target or "").strip()
    if not g:
        return True
    if g in t:
        return True
    # 主体名（去掉 -N）：规划升学就业程序-6 -> 规划升学就业程序
    body = re.sub(r"[-－]\s*\d+\s*$", "", g).strip()
    # 标题里若含有「其他序号」，说明是别的会话，绝不算匹配
    other_seq = re.findall(r"[-－]\s*(\d+)\s*$", t)
    if other_seq:
        return False
    if body and body in t:
        return True   # 含完整主体名，生成中的临时标题
    # 放宽：ChatGPT 生成时的临时标题常简化（如「继续推进升学就业程序」
    # 比「规划升学就业程序」少了「规划」二字）。做法：把主体名按常见修饰词
    # 切分，只要标题含有其中一段 ≥4 字的核心词，就视为同一会话。
    # 取主体名的后缀核心（去掉「规划」「推进」等前缀修饰）。
    import re as _re
    for part in _re.split(r"[【】\s·、，,]+", body):
        if len(part) >= 4 and part in t:
            return True
    # 再退一步：取主体名后 6 字（典型的独特核心，如「升学就业程序」）
    if len(body) >= 6 and body[-6:] in t:
        return True
    return False


def is_conversation_full(nodes):
    """检测 ChatGPT 的「对话长度上限」提示（可能有多语言版本）"""
    try:
        texts = [nm for ct, nm, cls, el in nodes if ct == "Text" and nm.strip()]
        joined = " ".join(texts)
        for marker in ("已达到此对话的长度上限", "对话长度上限",
                       "length limit", "hit the length limit",
                       "message limit", "开始新聊天以继续"):
            if marker in joined:
                return True
    except Exception:
        pass
    return False


def _seq_regex(prefix):
    """把前缀模板转成正则：支持 {n} 占位（如「{n}- 阿瓦隆&中国战旗部署上线」）。"""
    import re
    if not prefix or "{n}" not in prefix:
        return None
    return re.compile(re.escape(prefix).replace(r"\{n\}", r"(\d+)"))


def _current_seq(nodes, prefix=None):
    """从侧边栏会话标题里解析当前最大序号。

    两种命名格式都支持：
      - 尾部序号：前缀「【锦程帮】规划升学就业程序-」+ 序号 → ...-6
      - 前置序号：前缀含 {n}，如「{n}- 阿瓦隆&中国战旗部署上线」→ 6- 阿瓦隆...
    """
    import re
    if prefix is None:
        prefix = CONFIG.get("handoff_title_prefix", "").strip()
    seqs = []
    pat = _seq_regex(prefix)
    if pat is not None:
        for ct, nm, cls, el in nodes:
            if not nm:
                continue
            for m in pat.finditer(nm):
                try:
                    seqs.append(int(m.group(1)))
                except Exception:
                    pass
        # 当前目标本身也算候选（新会话可能被 ChatGPT 自动改名，保证序号只增不减）
        cur_tgt = (CONFIG.get("target_conversation") or "").strip()
        if cur_tgt:
            for m in pat.finditer(cur_tgt):
                try:
                    seqs.append(int(m.group(1)))
                except Exception:
                    pass
        return max(seqs) if seqs else 0
    for ct, nm, cls, el in nodes:
        if not prefix or prefix in nm:
            m = re.search(r"-\s*(\d+)\s*$", nm.strip())
            if m:
                seqs.append(int(m.group(1)))
    return max(seqs) if seqs else 0


def _handoff_target_name(prefix, seq):
    """由前缀 + 序号生成新会话标题。"""
    if not prefix:
        return ""
    if "{n}" in prefix:
        return prefix.replace("{n}", str(seq))
    return "%s%d" % (prefix, seq)


def _handoff_core_tokens(name):
    """从会话标题里取核心词（用于交接宽限期认领 ChatGPT 自动生成的标题）。"""
    import re
    s = re.sub(r"^\s*\d+\s*[-－.、]\s*", "", (name or "").strip())
    s = re.sub(r"[-－]\s*\d+\s*$", "", s).strip()
    toks = [t for t in re.split(r"[&＆/|·\s【】\[\]（）()、，,]+", s) if len(t) >= 3]
    return toks or ([s] if s else [])


def create_next_session_in_project(win, nodes, project=None, prefix=None,
                                   message=None, tag=""):
    """
    会话超限时，在【原有项目内】新建接续会话：
      1) 点侧边栏「在 <项目> 中开启新聊天」（保证继承项目资料/资产/文件）
      2) 写入交接消息并发送（消息里让 ChatGPT 按 前缀+序号 命名）
      3) 记录新会话标题，供看护继续锁定

    返回 (是否成功, 新会话标题)
    """
    if project is None:
        project = CONFIG.get("handoff_project", "").strip()
    if prefix is None:
        prefix = CONFIG.get("handoff_title_prefix", "").strip()
    if message is None:
        message = CONFIG.get("handoff_message", "继续")
    pfx = ("[%s] " % tag) if tag else ""
    if not project:
        log("%s!! 会话超限但未配置 handoff_project，无法在原有项目内新建" % pfx)
        return False, None

    # 1) 找「在 <project> 中开启新聊天」按钮
    btn = None
    for ct, name, cls, el in nodes:
        if ct == "Button" and "开启新聊天" in name and project in name:
            btn = el
            break
    if btn is None:
        # 尝试模糊匹配（项目名可能被截断）
        for ct, name, cls, el in nodes:
            if ct == "Button" and "开启新聊天" in name:
                key = project.split()[-1] if project.split() else project
                if key in name:
                    btn = el
                    break
    if btn is None:
        log("%s!! 找不到「在 %s 中开启新聊天」按钮" % (pfx, project))
        return False, None

    seq = _current_seq(nodes, prefix) + 1
    target_name = _handoff_target_name(prefix, seq)
    log("%s会话已达上限：在原有项目 %r 内新建接续会话（目标 %s）"
        % (pfx, project, target_name or "自动命名"))

    _wi.self_op_begin()
    try:
        btn.click_input()
        time.sleep(3.0)

        # 2) 重新扫描，找输入框
        nodes2 = scan_nodes(win)
        st2 = analyze(nodes2)
        edit = st2["edit"]
        if edit is None:
            log("%s!! 新建会话后找不到输入框" % pfx)
            return False, None

        # 3) 写交接消息（含命名指令）
        msg = message
        if target_name:
            msg = "请将会话命名为「%s」。\n" % target_name + msg
        click_element(edit, chatgpt_hwnd())
        time.sleep(0.3)
        ac_clear = clear_input(edit)
        paste_text(msg)
        time.sleep(1.0)

        # 4) 点发送
        nodes3 = scan_nodes(win)
        send_btn = None
        for ct, name, cls, el in nodes3:
            if ct == "Button" and ("发送" in name or "send" in name.lower()):
                send_btn = el
                break
        if send_btn is None:
            log("!! 新建会话后找不到发送按钮")
            return False, None
        if os.path.exists(CONFIG["pause_file"]):
            log("!! 交接发送前检测到 PAUSE，放弃发送（不碰鼠标键盘）")
            return False, None
        click_element(send_btn, chatgpt_hwnd())
        time.sleep(3.0)

        st3 = analyze(scan_nodes(win))
        new_title = st3["conv_title"] or ""
        log("已在新会话发送交接消息：%r" % new_title[:60])
        # 记录交接结果：目标切换到新会话（命名指令生效后标题即为 target_name）
        CONFIG["_handoff_expected"] = target_name or new_title
        CONFIG["_handoff_at"] = time.time()
        return True, new_title
    except Exception as e:
        log("新建接续会话异常: %r" % (e,))
        return False, None
    finally:
        _wi.self_op_end()
        _wi.mark_self_input_done()


def stop_generation(win):
    """点「停止生成」按钮，打断卡死的 BUSY 轮次。返回是否点到。"""
    try:
        nodes = scan_nodes(win)
        btn = None
        for ct, name, _cls, el in nodes:
            if (ct == "Button" and ("停止" in name or "stop" in name.lower())
                    and "鼠标" not in name and "控制" not in name):
                btn = el
                break
        if btn is None:
            return False
        try:
            click_element(btn, chatgpt_hwnd())
        except Exception:
            ok, _ = _uia_call(lambda: btn.invoke(), 3.0, "调用停止按钮")
            if not ok:
                return False
        time.sleep(1.5)
        return True
    except Exception as e:
        log("点停止生成异常: %r" % (e,))
        return False
    except Exception as e:
        log("点停止生成异常: %r" % (e,))
        return False


# ==================== 发送 ====================
def send_message(win, st):
    """
    写入消息并发送。
    零干扰：记录并还原鼠标、剪贴板、前台窗口；异常也强制释放修饰键。
    """
    edit = st["edit"]
    if edit is None:
        return False
    # ★ 最后一道拦截：进入实际点击/粘贴前再查一次 PAUSE，
    #   避免「暂停指令恰好落在判定与动手之间」时仍抢发一次。
    if os.path.exists(CONFIG["pause_file"]):
        log("  send_message 入口检测到 PAUSE，放弃本轮（不碰鼠标键盘）")
        return False

    saved_pos = saved_fg = saved_clip = None
    if CONFIG["restore_mouse"]:
        try:
            saved_pos = get_cursor_pos()
            saved_fg = get_foreground_window()
            saved_clip = _wi.get_clipboard()
        except Exception:
            saved_pos = None

    def restore():
        try:
            release_modifiers()
        except Exception:
            pass
        if saved_pos is None:
            return
        try:
            set_cursor_pos(saved_pos[0], saved_pos[1])
            if saved_fg:
                set_foreground_window(saved_fg)
            if saved_clip is not None:
                _wi.set_clipboard(saved_clip)
        except Exception:
            pass
        try:
            now = get_cursor_pos()
            drift = (now[0] - saved_pos[0], now[1] - saved_pos[1])
            stuck = _wi.modifiers_down()
            if drift != (0, 0):
                log("  [自检] 鼠标复位偏差 %s" % (drift,))
            if stuck:
                log("  [自检] !! 警告：修饰键仍按下 %s" % stuck)
        except Exception:
            pass

    try:
        # ★ 脚本自身操作闸门：整个发送流程都在「我在操作」状态，
        #   用户活跃检测不再把脚本自己的 Ctrl+V 当成「用户在打字」。
        #   （不这样做会形成自我打断死循环：家里没人也一直报「正在使用键盘」）
        _wi.self_op_begin()
        try:
            return _send_core(win, st, edit)
        finally:
            _wi.self_op_end()
            # 记录「本次脚本输入实际引发的最后一次输入」，
            # 供后续轮次判断「刚才那次输入是我自己造成的」
            _wi.mark_self_input_done()
    finally:
        if CONFIG["restore_mouse"]:
            time.sleep(0.25)
            restore()


def _send_core(win, st, edit):
    # 0) 发送前确认窗口所在屏幕在正常渲染
    #    混合显卡下副屏会冻结：进程活着、UIA 能读，但画面不刷新，
    #    ChatGPT 前台渲染停滞导致「发了也不出回复」。先迁到在渲染的屏。
    try:
        if check_screen_rendering(win):
            log("  发送前发现窗口所在屏冻结，已迁移到在渲染的屏幕")
            # 迁移后窗口/元素引用可能失效，重新取一次
            st2 = analyze(scan_nodes(win))
            if st2["edit"] is not None:
                edit = st2["edit"]
    except Exception:
        pass

    # 1) 真实点击聚焦（Chromium 内部输入框只有真实点击才拿到活动焦点）
    #    ★ 被别的窗口遮挡时，click_element 内部自动改用 UIA invoke（不受遮挡影响）
    try:
        _own = int(getattr(win, "handle", 0) or 0) or chatgpt_hwnd()
        click_element(edit, _own)
        time.sleep(0.5)
    except Exception:
        ok, _ = _uia_call(lambda: edit.set_focus(), 3.0, "聚焦输入框")
        if ok:
            time.sleep(0.4)

    # 2) 输入框已有内容 —— 先判断是「用户正在打字」还是「上一轮残留的 AI 草稿」
    cur = (uia_get_value(edit) or "").strip()
    if cur:
        # 用户此刻在用键盘 → 一定是在打字，绝不覆盖
        if not CONFIG.get("ignore_user_input") and user_using_keyboard():
            log("  用户正在使用键盘且输入框有内容(%r)，本轮放弃（不抢焦点）" % cur[:24])
            return False
        # 内容像 AI 上一轮留下的回执草稿 → 属于残留，可以安全清掉
        if looks_like_ai_draft(cur):
            log("  输入框残留疑似上一轮的 AI 回执草稿(%r)，清空后继续" % cur[:24])
            if not clear_input(edit):
                log("  清空输入框失败，本轮放弃")
                return False
            cur = ""
        else:
            log("  输入框已有内容(%r)，判定为用户正在操作，本轮放弃" % cur[:24])
            return False

    # 3) 用户正在用键盘 → 不抢焦点
    if user_using_keyboard():
        log("  检测到用户正在使用键盘，本轮放弃（不抢焦点）")
        return False

    # 4) 剪贴板 + Ctrl+V 输入
    ok = False
    for attempt in range(CONFIG["type_retries"]):
        try:
            click_element(edit, chatgpt_hwnd())
            time.sleep(0.35)
            paste_text(CONFIG["message"])
            time.sleep(1.0)
            now = (uia_get_value(edit) or "").strip()
            if now == CONFIG["message"].strip():
                ok = True
                break
            log("  第%d次输入内容不符(%r)，清空重试" % (attempt + 1, now[:20]))
            if not clear_input(edit):
                log("  清空输入框失败，放弃本轮")
                return False
        except Exception as e:
            log("  paste failed: %s" % e)
            time.sleep(0.5)
    if not ok:
        log("!! 输入 %r 未能完整写入，放弃本轮" % CONFIG["message"])
        try:
            clear_input(edit)
        except Exception:
            pass
        return False

    # 5) 点击发送
    # 注意：不强行移动窗口！用户会主动把 ChatGPT 放到任意屏幕（含副屏）。
    # 只要进程声明了 DPI-aware，UIA 物理坐标与 SetCursorPos 就一致，
    # 窗口在哪个屏都能直接点中，无需挪动窗口。
    # 找按钮加短重试：粘贴后 UI 可能瞬时抖动一下按钮名，避免偶发误判放弃。
    # 重试次数由 4 提到 10（每次 0.5 秒，共 5 秒）：实测按钮可能短暂消失更久。
    btn = None
    for _try in range(10):
        nodes = scan_nodes(win)
        for ct, name, _cls, el in nodes:
            if ct == "Button" and ("发送" in name or "send" in name.lower()):
                # 排除「停止鼠标控制」这类侧边栏会话名
                if "鼠标" in name or "控制" in name:
                    continue
                btn = el
                break
        if btn is not None:
            break
        time.sleep(0.5)
    if btn is None:
        # ★ 兜底：找不到「发送」按钮时直接按 Enter 发送。
        #   ChatGPT 在输入框有内容时，发送区按钮可能短暂不叫「发送」
        #   （如被渲染成语音/停止态），此时按 Enter 同样能提交。
        #   安全前提：只有当输入框内容 == 期望发送的消息时才按 Enter，
        #   否则可能把别人的内容误发出去。
        try:
            cur = (uia_get_value(edit, timeout=3.0) or "").strip()
        except Exception:
            cur = ""
        if cur != CONFIG["message"].strip():
            log("  找不到发送按钮且输入框内容非预期消息(%r)，放弃（不误发）" % cur[:24])
            return False
        log("  找不到发送按钮，改用 Enter 键发送")
        try:
            _wi.press_enter()
            time.sleep(1.0)
            for _ in range(10):
                after = uia_get_value(edit, timeout=3.0)
                if after is None or after.strip() != CONFIG["message"].strip():
                    log("  Enter 发送成功")
                    return True
                time.sleep(0.5)
            log("  Enter 发送后输入框仍有内容，可能未发出")
            return False
        except Exception as e:
            log("  Enter 发送异常: %r" % (e,))
            return False
    # ★ 真正点发送前的最后一道闸门：若此刻已暂停，清空输入框并放弃，
    #   保证「点了暂停就绝不会再把消息发出去」。
    if os.path.exists(CONFIG["pause_file"]):
        log("  点击发送前检测到 PAUSE，清空输入框并放弃（不发送）")
        try:
            clear_input(edit)
        except Exception:
            pass
        return False
    try:
        _own = int(getattr(win, "handle", 0) or 0) or chatgpt_hwnd()
        click_element(btn, _own)
    except Exception:
        ok, _ = _uia_call(lambda: btn.invoke(), 3.0, "调用发送按钮")
        if not ok:
            return False

    # 6) 确认真的发出去了（轮询最多 6 秒，避免 ChatGPT 反应慢时误判失败）
    #    点击发送后输入框清空 = 发出；若一直不清空才算真失败。
    for _ in range(12):
        time.sleep(0.5)
        after = uia_get_value(edit, timeout=3.0)
        if after is None or after.strip() != CONFIG["message"].strip():
            return True
    log("  发送后输入框仍有内容（等待6秒未清空），可能未发出")
    return False


# ==================== 主循环 ====================
def main():
    global LOG_PATH
    global HEARTBEAT_PATH
    os.makedirs(CONFIG["log_dir"], exist_ok=True)
    LOG_PATH = os.path.join(
        CONFIG["log_dir"],
        "auto_continue_%s.log" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    HEARTBEAT_PATH = os.path.join(_BASE, "worker_heartbeat.txt")

    if os.path.exists(CONFIG["stop_file"]):
        try:
            os.remove(CONFIG["stop_file"])
        except Exception:
            pass

    log("=" * 60)
    log("ChatGPT 即时模式自动续推看护启动")
    log("目标会话=%r 消息=%r"
        % (CONFIG["target_conversation"] or "(当前会话)", CONFIG["message"]))
    log("参数: poll=%ss stable=%d cooldown=%ss max_turns=%s max_min=%s dry_run=%s"
        % (CONFIG["poll_interval"], CONFIG["stable_samples"],
           CONFIG["cooldown_after_send"], CONFIG["max_turns"],
           CONFIG["max_minutes"], CONFIG["dry_run"]))
    log("日志: %s" % LOG_PATH)
    log("=" * 60)

    time.sleep(CONFIG["startup_delay"])

    win = None
    for _ in range(20):
        win = get_window()
        if win is not None:
            break
        time.sleep(1.5)
    if win is None:
        log("FATAL: 找不到 ChatGPT 窗口，请确认客户端已打开")
        return 1

    log("已锁定窗口")
    start = time.time()

    # ★ 多会话模式：把状态按会话槽存放，轮流推进
    session_cfgs = parse_sessions()
    multi = len(session_cfgs) > 0
    if multi:
        log("多会话模式启动，共 %d 个会话：%s"
            % (len(session_cfgs), ", ".join(k for k, _ in session_cfgs)))
        states = {}
        for key, cfg in session_cfgs:
            states[key] = {
                "cfg": cfg,
                "turns": 0, "stable_count": 0, "last_state": None,
                "expected_title": None, "title_votes": {}, "good_item": None,
                "off_target_streak": 0, "last_reply": "", "busy_since": None,
                "last_check": 0.0, "seq": 0,
            }
        slot_idx = 0
        cur_key = session_cfgs[0][0]
    else:
        states = None
        session_cfgs = []

    def _stash():
        """把当前局部状态写回当前会话槽（多会话模式用）"""
        if not multi:
            return
        st_obj = states[cur_key]
        st_obj["turns"] = turns
        st_obj["stable_count"] = stable_count
        st_obj["last_state"] = last_state
        st_obj["expected_title"] = expected_title
        st_obj["title_votes"] = title_votes
        st_obj["good_item"] = good_item
        st_obj["off_target_streak"] = off_target_streak
        st_obj["last_reply"] = last_reply
        st_obj["busy_since"] = busy_since

    def _advance():
        """写回状态并轮到下一个会话槽；返回 True 表示已切槽"""
        if not multi:
            return False
        _stash()
        nonlocal slot_idx
        slot_idx = (slot_idx + 1) % len(session_cfgs)
        return True

    turns = 0
    stable_count = 0
    last_state = None
    expected_title = None
    title_votes = {}
    good_item = None
    off_target_streak = 0
    user_busy_logged = False
    last_reply = ""
    paused_state = None
    paused_last_state = None
    busy_since = None
    last_monitors = online_monitors()
    next_render_check = time.time() + 30.0

    while True:
        heartbeat()

        # ★ 多会话模式：轮转到下一个会话槽，切到目标会话后再走下面的单会话逻辑。
        #   单进程顺序处理，避免两个进程抢同一个 ChatGPT 输入框。
        if multi:
            key, cfg = session_cfgs[slot_idx]
            st_obj = states[key]
            cur_key = key
            # 状态变量绑定到当前槽
            turns = st_obj["turns"]
            stable_count = st_obj["stable_count"]
            last_state = st_obj["last_state"]
            expected_title = st_obj["expected_title"]
            title_votes = st_obj["title_votes"]
            good_item = st_obj["good_item"]
            off_target_streak = st_obj["off_target_streak"]
            last_reply = st_obj["last_reply"]
            busy_since = st_obj["busy_since"]
            # 切到该会话
            tgt = cfg["target"]
            if tgt:
                cur_title = ""
                try:
                    cur_title = analyze(scan_nodes(win)).get("conv_title", "") or ""
                except Exception:
                    pass
                if not title_matches_target(cur_title, tgt):
                    if not switch_to_session(win, tgt):
                        st_obj["last_check"] = time.time()
                        slot_idx = (slot_idx + 1) % len(session_cfgs)
                        time.sleep(CONFIG["poll_interval"])
                        continue
                    expected_title = None
                    title_votes = {}
            # 本槽本轮处理完后切到下一个槽
            st_obj["turns"] = turns
            st_obj["stable_count"] = stable_count
            st_obj["last_state"] = last_state
            st_obj["expected_title"] = expected_title
            st_obj["title_votes"] = title_votes
            st_obj["good_item"] = good_item
            st_obj["off_target_streak"] = off_target_streak
            st_obj["last_reply"] = last_reply
            st_obj["busy_since"] = busy_since
            st_obj["last_check"] = time.time()

        # --- 显示器拓扑自适应：关主屏/插拔显示器导致坐标重排时自愈 ---
        mons = online_monitors()
        if mons != last_monitors:
            log("显示器拓扑变化: %s -> %s" % (last_monitors, mons))
            last_monitors = mons
            stable_count = 0
            # 句柄可能失效，重新获取一次主窗口
            alt = get_window()
            if alt is not None:
                win = alt
        check_display_topology(win)

        # --- 屏幕渲染健康巡检（每 30 秒一次）---
        # 混合显卡笔记本上，副屏可能冻结不刷新：进程活着、UIA 能读，
        # 但用户看不见界面、ChatGPT 也不出回复。此时把窗口迁到在渲染的屏幕。
        if time.time() >= next_render_check:
            next_render_check = time.time() + 30.0
            if check_screen_rendering(win):
                stable_count = 0
        if os.path.exists(CONFIG["stop_file"]):
            log("检测到停止标记，退出。共发送 %d 轮。" % turns)
            return 0

        # --- 鼠标/键盘控制开关（PAUSE 标记文件）---
        # 存在 = 挂起：只读监控，绝不移动鼠标、绝不点击、绝不输入。
        # 不存在 = 完全接管：正常推进任务。
        paused = os.path.exists(CONFIG["pause_file"])
        if paused != paused_state:
            if paused_state is None:
                # 首次检查：只在已经是挂起态时才记录，避免启动时误报「已恢复」
                if paused:
                    log(">> 启动时即为挂起状态（PAUSE 标记已就位）："
                        "只读监控，不做任何点击与输入")
            elif paused:
                log(">> 已挂起鼠标/键盘自动控制（PAUSE 标记已就位）："
                    "只读监控，不做任何点击与输入")
            else:
                log("<< 已恢复鼠标/键盘自动控制：看护重新接管")
                stable_count = 0
            paused_state = paused
        if paused:
            try:
                pnodes = scan_nodes(win)
                pst = analyze(pnodes)
                p_state = "BUSY(生成中)" if pst["has_stop"] else "IDLE(空闲)"
                if p_state != paused_last_state:
                    log("[挂起] 目标会话=%r | 状态=%s | 输入框=%r"
                        % (pst["conv_title"] or "?", p_state,
                           pst["edit_value"][:30]))
                    paused_last_state = p_state
            except Exception:
                pass
            heartbeat()
            time.sleep(CONFIG["poll_interval"])
            continue
        if CONFIG["max_turns"] and turns >= CONFIG["max_turns"]:
            log("达到最大轮数 %d，退出。共发送 %d 轮。" % (CONFIG["max_turns"], turns))
            return 0
        if CONFIG["max_minutes"]:
            el = (time.time() - start) / 60.0
            if el >= CONFIG["max_minutes"]:
                log("达到最大运行时长 %.1f 分钟，退出。共发送 %d 轮。" % (el, turns))
                return 0

        try:
            nodes = scan_nodes(win)
        except Exception:
            nodes = []
        st = analyze(nodes)
        heartbeat()

        # ★ 多会话关键修正：确认扫描到的确实是当前槽的目标会话。
        #   切换会话有延迟，若此时读到的还是上一个会话的状态，
        #   就会把「上一会话的 BUSY/IDLE」误当成当前会话的状态
        #   （实测导致 BUSY 超时计时被清零、超时打断从未触发）。
        #   不一致就再等一轮，绝不拿别的会话的状态做判断。
        if multi:
            _tgt = cfg["target"]
            _cur = st.get("conv_title") or ""
            if _tgt and not title_matches_target(_cur, _tgt):
                time.sleep(0.8)
                try:
                    nodes = scan_nodes(win)
                except Exception:
                    nodes = []
                st = analyze(nodes)
                _cur = st.get("conv_title") or ""
                if _tgt and not title_matches_target(_cur, _tgt):
                    # 还没切过来，本轮跳过这个槽，轮到下一个
                    _advance()
                    time.sleep(1.0)
                    continue

        # --- 兜底：读不到输入框（可能抓到辅助窗口或界面正在切换），
        #     重新挑一个主窗口再试 ---
        if st["edit"] is None:
            alt = get_window()
            if alt is not None:
                try:
                    nodes = scan_nodes(alt)
                    st2 = analyze(nodes)
                    if st2["edit"] is not None:
                        win = alt
                        nodes = nodes
                        st = st2
                        log("重新定位到主窗口：%r" % (st["conv_title"] or "ChatGPT"))
                except Exception:
                    pass

        # --- 用户活跃检测：用户用电脑时完全不动作 ---
        # 专注模式下跳过（老板明确要求自动推进 + 外部键鼠噪音干扰时）
        if CONFIG.get("ignore_user_input"):
            if user_busy_logged:
                log("专注模式：忽略用户活跃避让，继续自动推进")
                user_busy_logged = False
        elif user_using_keyboard():
            if not user_busy_logged:
                log("检测到用户正在使用键盘，看护进入静默等待（不抢焦点）")
                user_busy_logged = True
            stable_count = 0
            if _advance():
                time.sleep(1.0)
                continue
            time.sleep(CONFIG["poll_interval"])
            continue
        if user_busy_logged:
            log("用户已空闲，恢复看护")
            user_busy_logged = False

        # --- 会话长度上限：在原有项目内自动新建接续会话 ---
        # 超限提示在虚拟滚动区，可能不在当前视口；用 UIA 全文+滚动搜索。
        _h_project = (cfg.get("project") if multi else CONFIG.get("handoff_project", "")).strip()
        _h_prefix = (cfg.get("prefix") if multi else CONFIG.get("handoff_title_prefix", "")).strip()
        _h_msg = (cfg.get("message") if multi else CONFIG.get("handoff_message", "继续"))
        if _h_project:
            try:
                # 超限提示在虚拟滚动区，需先点「滚动到底部」让它进入视口
                cur_nodes = scan_nodes(win, max_depth=60)
                for ct, nm, cls, el in cur_nodes:
                    if ct == "Button" and nm == "滚动到底部":
                        try:
                            el.click_input()
                            time.sleep(0.8)
                        except Exception:
                            pass
                        break
                full = scan_nodes(win, max_depth=60)
                if is_conversation_full(full):
                    log("[%s] 检测到会话已达长度上限，准备在原有项目内新建接续会话"
                        % (cur_key if multi else "会话"))
                    ok, new_title = create_next_session_in_project(
                        win, full, _h_project, _h_prefix, _h_msg,
                        tag=(cur_key if multi else ""))
                    if ok:
                        # 目标切到新会话，否则守卫会把窗口切回已满的旧会话
                        exp = (CONFIG.get("_handoff_expected") or "").strip()
                        if exp:
                            if multi:
                                cfg["target"] = exp
                            else:
                                CONFIG["target_conversation"] = exp
                            log("交接完成，目标会话已切换为 %r" % exp)
                        # 重置状态，让看护锁定新会话继续推进
                        expected_title = None
                        title_votes = {}
                        stable_count = 0
                        last_reply = ""
                        good_item = None
                        time.sleep(CONFIG["poll_interval"])
                        continue
                    else:
                        log("新建接续会话失败，本轮跳过（稍后重试）")
            except Exception as e:
                log("超限检测异常: %r" % (e,))

        # --- 会话守卫 ---
        title = st["conv_title"]
        # 多会话时用当前槽自己的 target；单会话用全局配置
        target = (cfg["target"] if multi else CONFIG["target_conversation"]).strip()
        if target and not (title and title_matches_target(title, target)):
            # 交接宽限期（15 分钟）：新会话刚建好时 ChatGPT 常给临时标题/自动
            # 摘要标题，只要标题含新会话核心词，就认领为新目标，
            # 免得会话守卫把窗口切回已满的旧会话。
            _ha = CONFIG.get("_handoff_at") or 0
            if _ha and (time.time() - _ha) < 900 and title:
                _toks = _handoff_core_tokens(target)
                if any(tk in title for tk in _toks):
                    log("[会话] 交接宽限期：认领新会话标题 %r（原目标 %r）"
                        % (title, target))
                    if multi:
                        cfg["target"] = title
                    else:
                        CONFIG["target_conversation"] = title
                    target = title
                    CONFIG["_handoff_at"] = 0
                    off_target_streak = 0
        if target:
            if not title or not title_matches_target(title, target):
                off_target_streak += 1
                if off_target_streak < CONFIG["off_target_debounce"]:
                    if _advance():
                        time.sleep(1.0)
                        continue
                    time.sleep(CONFIG["poll_interval"])
                    continue
                log("[%s] 当前会话=%r，不在目标 %r 上（持续 %d 次），尝试切回..."
                    % (cur_key if multi else "会话", title, target,
                       off_target_streak))
                res = navigate_to_target(win, target, good_item)
                if res:
                    good_item = res
                    off_target_streak = 0
                    log("已切回目标会话（入口=%r）" % good_item)
                    time.sleep(CONFIG["poll_interval"])
                    continue
                log("侧边栏未找到目标会话 %r，等待中..." % target)
                time.sleep(CONFIG["nav_retry_interval"])
                continue
            off_target_streak = 0
            if expected_title is None:
                expected_title = title
                log("[%s] 已锁定目标会话: %r"
                    % (cur_key if multi else "会话", title))
        else:
            if title:
                if expected_title is None:
                    title_votes[title] = title_votes.get(title, 0) + 1
                    if title_votes[title] >= 3:
                        expected_title = title
                        log("锁定当前会话: %r" % title)
                    else:
                        time.sleep(CONFIG["poll_interval"])
                        continue
                elif title != expected_title:
                    # 「当前会话」模式（未指定 CICC_TARGET）：标题变化通常是
                    # 用户手动改名，或 ChatGPT 在首条回复后自动重命名 —— 仍是
                    # 同一个会话，不能退出。改用投票确认新标题后重新锁定。
                    # 只有连续多次稳定出现新标题才认，避免 UIA 抖动误判。
                    title_votes[title] = title_votes.get(title, 0) + 1
                    if title_votes.get(title, 0) >= 3:
                        log("会话标题已更新 (%r -> %r)，已重新锁定当前会话"
                            % (expected_title, title))
                        expected_title = title
                        title_votes = {}
                        stable_count = 0
                        last_reply = ""   # 标题变了，回复基线重置
                    else:
                        time.sleep(CONFIG["poll_interval"])
                        continue
            elif expected_title is None:
                time.sleep(CONFIG["poll_interval"])
                continue

        # --- 状态判定 ---
        busy = st["has_stop"]
        state = "BUSY(生成中)" if busy else "IDLE(空闲)"
        if state != last_state:
            log("状态: %s | 发送按钮=%s | 输入框=%r"
                % (state, st["has_send"], st["edit_value"][:40]))
            last_state = state

        if busy:
            stable_count = 0
            now = time.time()
            if busy_since is None:
                busy_since = now
            elif CONFIG["busy_timeout"] > 0 and (now - busy_since) >= CONFIG["busy_timeout"]:
                log("[%s] BUSY 持续 %.1f 分钟，疑似生成卡死，尝试点「停止生成」打断"
                    % (cur_key if multi else "会话", (now - busy_since) / 60.0))
                if stop_generation(win):
                    log("[%s] 已点「停止生成」，等待回归 IDLE 后继续"
                        % (cur_key if multi else "会话"))
                    busy_since = None
                else:
                    # 没点到就再等一小段重试，避免每轮狂点
                    busy_since = now - CONFIG["busy_timeout"] + 60
            # ★ 多会话：当前在生成中，让位给下一个会话，别占着
            if _advance():
                time.sleep(1.0)
                continue
            time.sleep(CONFIG["poll_interval"])
            continue
        # ★ 注意：这里不能无条件清空 busy_since。
        #   多会话轮转时，切换会话的中间过程会被读成「不是 BUSY」，
        #   若在此清零，该会话的 BUSY 计时永远达不到阈值，
        #   超时打断功能形同虚设（实测「BUSY 持续」从未触发）。
        #   改为：只有当本会话确实处于 IDLE 且已发过一轮，才算真正结束。
        if not multi:
            busy_since = None
        elif busy_since is not None and st["has_send"] and not st["has_stop"]:
            # IDLE 且有发送按钮 —— 真的空闲了，但要先确认输入框已消费干净
            if not st["edit_value"]:
                busy_since = None

        if st["edit_value"]:
            # 输入框有内容：先判断是「用户在打字」还是「AI 残留草稿」
            if user_using_keyboard() or not looks_like_ai_draft(st["edit_value"]):
                stable_count = 0
                if _advance():
                    time.sleep(1.0)
                    continue
                time.sleep(CONFIG["poll_interval"])
                continue
            # 像 AI 草稿 → 允许进入发送流程，由发送逻辑负责清理
            log("输入框残留疑似 AI 回执草稿(%r)，准备清理后继续"
                % st["edit_value"][:24])

        stable_count += 1
        # 多会话轮转时，每个槽轮到时 stable_count 会被清零再累加，
        # 所以「连续 N 次确认」在轮转下永远达不到 —— 这里按多会话放宽为 1 次，
        # 轮转本身已经保证了检查间隔（每个会话每轮至少被检查一次）。
        need_samples = 1 if multi else CONFIG["stable_samples"]
        if stable_count < need_samples:
            if _advance():
                time.sleep(1.0)
                continue
            time.sleep(CONFIG["poll_interval"])
            continue

        time.sleep(CONFIG["settle_after_done"])

        # --- 判断这一轮是否需要人类决策 ---
        reply, found = get_last_assistant_message(nodes)
        if found and reply != last_reply:
            last_reply = reply
        need, why = needs_human_decision(reply)
        if need and not CONFIG["force_continue"]:
            log("!! 最后一条回复在等待人类判断（%s），停止续推。" % why)
            log("---- 最后一条回复摘要 ----")
            for line in reply.strip().splitlines()[-12:]:
                log("   " + line[:160])
            log("------------------------")
            return 0
        if need and CONFIG["force_continue"]:
            # 无条件续推模式：明知它在提问也照样发，但留痕以便事后判断
            log("[强制续推] 检测到回复像在提问（%s），按要求仍继续。" % why)

        if CONFIG["dry_run"]:
            log("[dry-run] 本轮已完成，将发送 %r（回复摘要：%r）"
                % (CONFIG["message"], reply.strip()[-80:] if reply else ""))
            stable_count = 0
            if _advance():
                time.sleep(1.0)
                continue
            time.sleep(CONFIG["poll_interval"])
            continue

        # 发送前二次确认：缩小「点下暂停」与「实际点击」之间的竞态窗口。
        # 即使暂停指令恰好落在判定与发送之间，这一轮也会放弃动手。
        if os.path.exists(CONFIG["pause_file"]):
            log("发送前检测到挂起标记，本轮放弃发送（鼠标键盘保持不动）")
            stable_count = 0
            if _advance():
                time.sleep(1.0)
                continue
            time.sleep(CONFIG["poll_interval"])
            continue

        log(">>> [%s] 检测到本轮已完成（第 %d 轮），发送 %r"
            % (cur_key if multi else "会话", turns + 1, CONFIG["message"]))
        if send_message(win, st):
            turns += 1
            log("<<< [%s] 已发送，本轮累计 %d 次"
                % (cur_key if multi else "会话", turns))
        else:
            log("!!! [%s] 发送失败，稍后重试" % (cur_key if multi else "会话"))
        stable_count = 0

        # ★ 多会话：写回当前槽状态，轮到下一个会话
        if _advance():
            time.sleep(1.0)
            continue

        time.sleep(CONFIG["cooldown_after_send"])


def apply_cli():
    p = argparse.ArgumentParser(description="ChatGPT 即时模式自动续推看护")
    p.add_argument("--target", default=None, help="锁定目标会话标题关键字")
    p.add_argument("--message", "-m", default=None, help="每轮发送的内容，默认「继续」")
    p.add_argument("--poll-interval", type=float, default=None)
    p.add_argument("--stable-samples", type=int, default=None)
    p.add_argument("--cooldown", type=float, default=None)
    p.add_argument("--settle", type=float, default=None)
    p.add_argument("--max-turns", type=int, default=None)
    p.add_argument("--max-minutes", type=float, default=None)
    p.add_argument("--handoff-message", default=None,
                   help="会话超限时发给新会话的交接消息（继承记忆要求/规范/成果）")
    p.add_argument("--sessions", default=None,
                   help="多会话配置 JSON：{\"标识\":{\"target\":\"标题\","
                        "\"project\":\"项目名\",\"prefix\":\"前缀-\"}}")
    p.add_argument("--handoff-project", default=None,
                   help="会话超限时在哪个项目内新建（保证继承项目资料），如：6.外公帮百宝箱")
    p.add_argument("--handoff-prefix", default=None,
                   help="新会话标题前缀，序号自动递增，如：【锦程帮】规划升学就业程序-")
    p.add_argument("--busy-timeout", type=float, default=None,
                   help="BUSY 超过此秒数点停止打断卡死轮次，0=关闭，默认 1800")
    p.add_argument("--window", default=None, help="窗口标题关键字，默认 ChatGPT")
    p.add_argument("--no-restore-mouse", action="store_true", help="不还原鼠标/剪贴板（调试用）")
    p.add_argument("--dry-run", action="store_true", help="只检测不发送")
    p.add_argument("--ignore-user-input", action="store_true",
                   help="专注模式：忽略「用户正在用键盘」的避让（人不在电脑前/外部键鼠噪音时使用）")
    p.add_argument("--force", action="store_true",
                   help="无条件续推：本轮结束就发「继续」，不判断是否需要人类决策。"
                        "仅在用户明确要求「不管什么就发继续」时使用")
    a = p.parse_args()

    if a.target is not None:
        CONFIG["target_conversation"] = a.target
    if a.message is not None:
        CONFIG["message"] = a.message
    if a.poll_interval is not None:
        CONFIG["poll_interval"] = a.poll_interval
    if a.stable_samples is not None:
        CONFIG["stable_samples"] = a.stable_samples
    if a.cooldown is not None:
        CONFIG["cooldown_after_send"] = a.cooldown
    if a.settle is not None:
        CONFIG["settle_after_done"] = a.settle
    if a.sessions is not None:
        CONFIG["sessions"] = a.sessions
    if a.handoff_project is not None:
        CONFIG["handoff_project"] = a.handoff_project
    if a.handoff_prefix is not None:
        CONFIG["handoff_title_prefix"] = a.handoff_prefix
    if a.handoff_message is not None:
        CONFIG["handoff_message"] = a.handoff_message
    if a.busy_timeout is not None:
        CONFIG["busy_timeout"] = a.busy_timeout
    if a.max_turns is not None:
        CONFIG["max_turns"] = a.max_turns
    if a.max_minutes is not None:
        CONFIG["max_minutes"] = a.max_minutes
    if a.window is not None:
        CONFIG["window_keywords"] = [a.window]
    if a.no_restore_mouse:
        CONFIG["restore_mouse"] = False
    if a.dry_run:
        CONFIG["dry_run"] = True
    if a.force:
        CONFIG["force_continue"] = True
    if a.ignore_user_input:
        CONFIG["ignore_user_input"] = True


if __name__ == "__main__":
    try:
        apply_cli()
        sys.exit(main() or 0)
    except KeyboardInterrupt:
        log("用户中断，退出。")
        sys.exit(0)
    except Exception:
        import traceback
        log("异常退出:\n" + traceback.format_exc())
        sys.exit(1)
