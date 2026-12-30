#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ChatGPT 自动控制 —— 图形面板
==============================
一个简约的 Windows 图形界面：
  - 一眼看到当前鼠标/键盘的控制状态
  - 点「开始控制 / 暂停控制」直接切
  - 点「启动看护 / 停止看护」管进程生死
  - 点右上角 X 关闭面板（不影响后台看护），桌面「控制面板.bat」可随时再开
  - 系统托盘图标 + 右键菜单，可随时唤出面板

不依赖任何第三方库：界面用 tkinter，托盘用 Windows 原生 Shell_NotifyIcon。
"""

import os
import sys
import time
import queue
import ctypes
import threading
from ctypes import wintypes

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import mouse_control as mc  # noqa: E402

try:
    import tkinter as tk
    from tkinter import font as tkfont
    TK_OK = True
except Exception:
    tk = None
    tkfont = None
    TK_OK = False


# ==================== 配色 ====================
BG = "#F4F5F7"
CARD = "#FFFFFF"
INK = "#1F2933"
INK2 = "#7B8794"
LINE = "#E3E7EC"
GREEN = "#15A34A"
ORANGE = "#D97706"
GREY = "#6B7280"
BLUE = "#2563EB"
DANGER = "#DC2626"

STATE_STYLE = {
    "takeover": (GREEN, "完全接管", "脚本会自动点击、输入、发送"),
    "paused": (ORANGE, "已暂停", "脚本不会碰你的鼠标和键盘"),
    "stopped": (GREY, "已停止", "看护进程未运行"),
}


def log(msg):
    """GUI 在 pythonw 下没有 stdout，写文件更稳"""
    try:
        with open(os.path.join(BASE, "logs", "panel.log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _install_excepthook():
    """pythonw 下没有 stderr，异常必须落盘，否则出问题查不到"""
    def hook(t, v, tb):
        import traceback
        log("UNCAUGHT:\n" + "".join(traceback.format_exception(t, v, tb)))
    sys.excepthook = hook
    try:
        import threading
        def thook(args):
            log("THREAD UNCAUGHT:\n" + "".join(
                traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
                if args.exc_traceback else str(args.exc_value))
        threading.excepthook = thook
    except Exception:
        pass


# ==================== 系统托盘（原生 Win32）====================
WM_TRAY = 0x8000 + 1
WM_CMD = 0x8000 + 2          # 跨进程命令：命令行 -> 面板
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_LBUTTONDBLCLK = 0x0203
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING = 0
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
IDI_APPLICATION, IDI_WARNING, IDI_ERROR = 32512, 32515, 32513

MENU_OPEN, MENU_TOGGLE, MENU_STOP, MENU_START, MENU_QUIT = 1001, 1002, 1003, 1004, 1005

# 跨进程命令编号（命令行 --cmd 与面板约定一致）
CMD_MAP = {
    "toggle": 1, "pause": 2, "resume": 3,
    "start": 4, "stop": 5, "show": 6,
}
CMD_NAMES = {v: k for k, v in CMD_MAP.items()}


# ==================== Win32 声明 ====================
# 关键：64 位下不设 restype/argtypes，HWND 会被截断成 32 位，
# CreateWindowExW 会静默失败（返回 0），托盘图标和跨进程消息全部失效。
WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_long, wintypes.HWND, wintypes.UINT,
    wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEX(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
    ]


class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


_APIS_READY = False
USER32 = None
SHELL32 = None


def setup_apis():
    """统一声明 Win32 API 的参数类型（必须做，否则 64 位下句柄被截断）"""
    global _APIS_READY, USER32, SHELL32
    if _APIS_READY:
        return USER32
    _APIS_READY = True
    # 全局只用一个 user32 对象：argtypes / last error 都挂在对象上，
    # 换用 ctypes.windll.user32 会拿到另一个对象，导致声明完全不生效。
    # use_last_error=True 才能拿到真实错误码（1410=类已存在 等）
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    USER32 = user32
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEX)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.DefWindowProcW.restype = ctypes.c_long
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM]
    user32.GetMessageW.restype = ctypes.c_int
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                    wintypes.UINT, wintypes.UINT]
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    kernel32 = ctypes.windll.kernel32
    # 模块句柄在 64 位下是 64 位，不设 restype 会被截断，
    # 导致 CreateWindowExW 用错误的 hInstance 找不到已注册的窗口类
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    user32.LoadIconW.restype = wintypes.HICON
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    SHELL32 = shell32
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD,
                                          ctypes.POINTER(NOTIFYICONDATA)]
    return USER32


class Tray(object):
    """
    原生系统托盘图标。跑在独立线程（Win32 要求创建窗口与消息循环同线程），
    通过 queue 把用户操作送回主线程执行。
    """

    def __init__(self, cmd_queue):
        self.cmd_queue = cmd_queue
        self.hwnd = None
        self.ready = threading.Event()
        self._keep = []          # 保住回调引用，防被 GC
        self._icon_id = 1

    # ---------- 内部 ----------
    def _notify(self, msg, nid=None):
        setup_apis()
        hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
        # LoadIconW 的第二参是 MAKEINTRESOURCE 语义：要传指针，不是整数
        icon_id = self._icon_kind()
        hicon = USER32.LoadIconW(
            None, ctypes.cast(ctypes.c_void_p(icon_id), wintypes.LPCWSTR))
        data = NOTIFYICONDATA()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATA)
        data.hWnd = self.hwnd
        data.uID = self._icon_id
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = WM_TRAY
        data.hIcon = hicon
        tip = self._tip_text()
        data.szTip = tip[:127]
        if msg == NIM_DELETE:
            data.uFlags = 0
        ok = SHELL32.Shell_NotifyIconW(msg, ctypes.byref(data))
        if not ok:
            log("Shell_NotifyIconW failed msg=%s" % msg)
        return ok

    def _icon_kind(self):
        if mc.is_stopped():
            return IDI_ERROR
        if mc.is_paused():
            return IDI_WARNING
        return IDI_APPLICATION

    def _tip_text(self):
        if mc.is_stopped():
            s = "ChatGPT 自动控制 - 已停止"
        elif mc.is_paused():
            s = "ChatGPT 自动控制 - 已暂停"
        else:
            s = "ChatGPT 自动控制 - 完全接管"
        return s

    def refresh(self):
        try:
            self._notify(NIM_MODIFY)
        except Exception:
            pass

    # ---------- 线程主体 ----------
    def run(self):
        """托盘线程入口：任何异常都不能带崩主界面"""
        try:
            self._run_inner()
        except Exception:
            import traceback
            log("tray thread error:\n" + traceback.format_exc())
        finally:
            self.ready.set()

    def _run_inner(self):
        setup_apis()
        user32 = USER32

        def _wndproc_impl(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_TRAY:
                    if lparam == WM_LBUTTONDBLCLK:
                        self.cmd_queue.put(("show", None))
                    elif lparam == WM_RBUTTONUP or lparam == 0x0205:
                        self._popup(hwnd)
                    return 0
                if msg == WM_COMMAND:
                    self.cmd_queue.put(("menu", wparam & 0xFFFF))
                    return 0
                if msg == WM_CMD:
                    # 来自命令行的跨进程命令
                    self.cmd_queue.put(("cmd", wparam & 0xFFFF))
                    return 0
                if msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            # lparam 是 64 位：WM_NCCREATE 等消息里它是结构体指针，
            # 绝不能截断，否则窗口创建会失败（ERROR_ALREADY_EXISTS 183）
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        wndproc = WNDPROC(_wndproc_impl)
        self._keep.append(wndproc)

        hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
        cls = WNDCLASSEX()
        cls.cbSize = ctypes.sizeof(WNDCLASSEX)
        cls.lpfnWndProc = wndproc
        cls.hInstance = hinst
        cls.lpszClassName = "ChatGPTAutoControlTray"
        # WNDCLASSEX 结构只能用 RegisterClassExW 注册，
        # 配 RegisterClassW 会直接返回 ERROR_INVALID_PARAMETER(87)
        atom = user32.RegisterClassExW(ctypes.byref(cls))
        if not atom:
            err = ctypes.get_last_error()
            log("RegisterClassExW failed err=%s (1410=类已存在)" % err)
            return

        log("create tray window: hinst=%s atom=%s cbSize=%s"
            % (hex(hinst), atom, cls.cbSize))
        # 用原子号创建窗口（等价 MAKEINTRESOURCE），避开「类名字符串→原子」
        # 的转换冲突（冲突时 CreateWindowExW 返回 ERROR_ALREADY_EXISTS 183）
        hwnd = user32.CreateWindowExW(
            0, ctypes.cast(ctypes.c_void_p(atom), wintypes.LPCWSTR),
            "ChatGPT 自动控制 · 托盘", 0,
            0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            err = ctypes.windll.kernel32.GetLastError()
            log("CreateWindowExW failed err=%s" % err)
            self.ready.set()
            return
        self.hwnd = hwnd
        self._notify(NIM_ADD)
        self.ready.set()

        # 消息循环
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _popup(self, hwnd):
        setup_apis()
        user32 = USER32
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.CreatePopupMenu.argtypes = []
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT,
                                       ctypes.c_size_t, wintypes.LPCWSTR]
        user32.TrackPopupMenu.restype = wintypes.UINT
        user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT,
                                          ctypes.c_int, ctypes.c_int,
                                          ctypes.c_int, wintypes.HWND,
                                          wintypes.LPCVOID]
        user32.DestroyMenu.argtypes = [wintypes.HMENU]

        CreatePopupMenu = user32.CreatePopupMenu
        AppendMenuW = user32.AppendMenuW
        TrackPopupMenu = user32.TrackPopupMenu
        DestroyMenu = user32.DestroyMenu

        hmenu = CreatePopupMenu()
        AppendMenuW(hmenu, MF_STRING, MENU_OPEN, "打开面板")
        AppendMenuW(hmenu, MF_STRING, MENU_TOGGLE, "开始/暂停控制")
        AppendMenuW(hmenu, MF_STRING, MENU_START, "启动看护")
        AppendMenuW(hmenu, MF_STRING, MENU_STOP, "停止看护")
        AppendMenuW(hmenu, MF_STRING, MENU_QUIT, "退出面板")
        # 鼠标点击位置
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        cmd = TrackPopupMenu(hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, None)
        DestroyMenu(hmenu)
        if cmd:
            self.cmd_queue.put(("menu", cmd))

    def destroy(self):
        try:
            if self.hwnd:
                self._notify(NIM_DELETE)
        except Exception:
            pass


# ==================== 单实例保护 ====================
WINDOW_TITLE = "ChatGPT 自动控制"


def _focus_existing():
    """如果已经有一个面板在跑，把它顶到前面，返回 True"""
    try:
        setup_apis()
        user32 = USER32
        hwnd = user32.FindWindowW("TkTopLevel", WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 9)          # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


# ==================== 主面板 ====================
class Panel(object):

    def __init__(self):
        try:
            os.makedirs(CMD_DIR, exist_ok=True)
        except Exception:
            pass
        # 已有实例就把老窗口顶到前面，不新开第二个
        if _focus_existing():
            raise SystemExit(0)
        self.root = tk.Tk()
        self.root.title("ChatGPT 自动控制")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        # 强制最小尺寸，防止被系统/远程桌面压成一条标题栏（193x38 那类故障）
        self.root.wm_minsize(420, 520)
        self.root.geometry("440x620")
        self.cmd_queue = queue.Queue()
        self.tray = Tray(self.cmd_queue)
        self._build()
        # 托盘线程
        t = threading.Thread(target=self.tray.run, daemon=True)
        t.start()
        self.tray.ready.wait(3.0)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(300, self._poll_queue)
        self.root.after(400, self._poll_cmd_files)
        self.root.after(500, self._refresh)
        self._start_state_poller()
        self._last_state = None

    # ---------- 界面 ----------
    def _build(self):
        f = self.root
        self.f_title = tkfont.Font(family="Microsoft YaHei UI", size=13, weight="bold")
        self.f_big = tkfont.Font(family="Microsoft YaHei UI", size=20, weight="bold")
        self.f_mid = tkfont.Font(family="Microsoft YaHei UI", size=10)
        self.f_small = tkfont.Font(family="Microsoft YaHei UI", size=9)
        self.f_btn = tkfont.Font(family="Microsoft YaHei UI", size=11, weight="bold")

        # 标题
        tk.Label(f, text="自动控制面板", bg=BG, fg=INK,
                 font=self.f_title).pack(anchor="w", padx=20, pady=(18, 2))
        self.l_target = tk.Label(f, text="看护任务：—", bg=BG, fg=INK2,
                                 font=self.f_small)
        self.l_target.pack(anchor="w", padx=20)

        # 状态卡片
        card = tk.Frame(f, bg=CARD, highlightbackground=LINE,
                         highlightthickness=1, bd=0)
        card.pack(fill="x", padx=20, pady=14)

        dot = tk.Canvas(card, width=26, height=26, bg=CARD,
                        highlightthickness=0)
        self.dot = dot
        self.dot_item = dot.create_oval(4, 4, 22, 22, fill=GREEN, outline="")
        dot.pack(side="left", padx=(16, 0), pady=18)

        box = tk.Frame(card, bg=CARD)
        box.pack(side="left", fill="both", expand=True, padx=12, pady=16)
        self.l_state = tk.Label(box, text="完全接管", bg=CARD, fg=GREEN,
                                font=self.f_big)
        self.l_state.pack(anchor="w")
        self.l_desc = tk.Label(box, text="脚本会自动点击、输入、发送",
                               bg=CARD, fg=INK2, font=self.f_small)
        self.l_desc.pack(anchor="w", pady=(4, 0))

        # 信息行
        info = tk.Frame(f, bg=BG)
        info.pack(fill="x", padx=20)
        self.l_task = self._info_row(info, "任务状态", "—")
        self.l_proc = self._info_row(info, "看护进程", "—")
        self.l_rounds = self._info_row(info, "已发送轮数", "—")
        self.l_beat = self._info_row(info, "心跳", "—")

        # 主按钮
        self.btn_main = tk.Button(
            f, text="暂停控制", command=self.on_toggle,
            bg=ORANGE, fg="#FFFFFF", activebackground=ORANGE,
            activeforeground="#FFFFFF", relief="flat", bd=0,
            font=self.f_btn, cursor="hand2", height=1)
        self.btn_main.pack(fill="x", padx=20, pady=(16, 0), ipady=8)

        # 次按钮
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", padx=20, pady=10)
        self.btn_start = tk.Button(row, text="启动看护", command=self.on_start,
                                   bg="#FFFFFF", fg=INK, relief="flat", bd=0,
                                   font=self.f_mid, cursor="hand2",
                                   highlightbackground=LINE, highlightthickness=1)
        self.btn_start.pack(side="left", fill="x", expand=True, ipady=6)
        self.btn_stop = tk.Button(row, text="停止看护", command=self.on_stop,
                                  bg="#FFFFFF", fg=DANGER, relief="flat", bd=0,
                                  font=self.f_mid, cursor="hand2",
                                  highlightbackground=LINE, highlightthickness=1)
        self.btn_stop.pack(side="left", fill="x", expand=True, ipady=6, padx=(10, 0))

        # 底部
        self.var_top = tk.IntVar(value=0)
        tk.Checkbutton(f, text="窗口总在最前（点 X 关闭面板，不影响看护）",
                       variable=self.var_top,
                       command=self._toggle_top, bg=BG, fg=INK2,
                       activebackground=BG, activeforeground=INK2,
                       selectcolor=BG, font=self.f_small,
                       bd=0, highlightthickness=0).pack(anchor="w", padx=20,
                                                      pady=(10, 14))

        # 高度自适应：不同 DPI / 字体下内容高度不同，固定尺寸会裁掉底部按钮。
        # 注意 tkinter 用的是「逻辑像素」，系统 120% 缩放时物理尺寸只有 0.83 倍，
        # 所以这里必须留够余量，不能按截图上的物理高度去凑。
        self.root.geometry("440x620")
        self.root.after(300, self._fit_window)

    def _fit_window(self):
        """按实际内容高度收紧窗口，保证底部按钮和复选框不被裁掉"""
        try:
            self.root.update_idletasks()
            need_h = self.root.winfo_reqheight()
            need_w = max(440, self.root.winfo_reqwidth())
            cur_h = self.root.winfo_height()
            # 只在明显不够时加高，避免窗口忽大忽小
            target_h = max(need_h + 46, cur_h)
            self.root.geometry("%dx%d" % (need_w, target_h))
        except Exception as e:
            log("fit window failed: %r" % (e,))

    def _info_row(self, parent, key, val):
        r = tk.Frame(parent, bg=BG)
        r.pack(fill="x", pady=2)
        tk.Label(r, text=key, bg=BG, fg=INK2, font=self.f_small,
                 width=10, anchor="w").pack(side="left")
        v = tk.Label(r, text=val, bg=BG, fg=INK, font=self.f_small,
                     anchor="w")
        v.pack(side="left", fill="x", expand=True)
        return v

    # ---------- 任务状态（后台线程读 UIA，绝不阻塞界面）----------
    def _start_state_poller(self):
        self.state_q = queue.Queue()
        threading.Thread(target=self._poll_chat_state, daemon=True).start()
        self.root.after(1000, self._drain_state)

    def _poll_chat_state(self):
        try:
            import auto_continue as ac
        except Exception:
            ac = None
        while True:
            try:
                if ac is None:
                    self.state_q.put(("err", ""))
                else:
                    w = ac.get_window()
                    if w is None:
                        self.state_q.put(("none", ""))
                    else:
                        st = ac.analyze(ac.scan_nodes(w))
                        self.state_q.put(
                            ("busy" if st["has_stop"] else "idle",
                             st["conv_title"] or ""))
            except Exception:
                self.state_q.put(("err", ""))
            time.sleep(4)

    def _drain_state(self):
        try:
            while True:
                kind, title = self.state_q.get_nowait()
                if kind == "busy":
                    self.l_task.config(text="生成中", fg=BLUE)
                elif kind == "idle":
                    self.l_task.config(text="空闲（可续推）", fg=INK)
                elif kind == "none":
                    self.l_task.config(text="未找到 ChatGPT 窗口", fg=GREY)
                else:
                    self.l_task.config(text="读取失败", fg=GREY)
        except queue.Empty:
            pass
        self.root.after(1000, self._drain_state)

    # ---------- 状态刷新 ----------
    def _current_state(self):
        if mc.is_stopped() or not mc.worker_alive()[0]:
            return "stopped"
        if mc.is_paused():
            return "paused"
        return "takeover"

    def _refresh(self):
        state = self._current_state()
        color, title, desc = STATE_STYLE[state]
        if state != self._last_state:
            self._last_state = state
            self.l_state.config(text=title, fg=color)
            self.l_desc.config(text=desc)
            self.dot.itemconfig(self.dot_item, fill=color)
            if state == "takeover":
                self.btn_main.config(text="暂停控制", bg=ORANGE)
            elif state == "paused":
                self.btn_main.config(text="开始控制", bg=GREEN)
            else:
                self.btn_main.config(text="启动看护", bg=GREEN)
            self.tray.refresh()

        # 看护进程
        alive, beat = mc.worker_alive()
        self.l_proc.config(text="运行中" if alive else "未运行",
                           fg=GREEN if alive else GREY)
        # 已发送轮数
        r = mc.sent_rounds()
        self.l_rounds.config(text=("%d 轮" % r) if r is not None else "—")
        # 心跳
        if alive and beat:
            try:
                t = time.strptime(beat, "%Y-%m-%d %H:%M:%S")
                age = int(time.time() - time.mktime(t))
                self.l_beat.config(text="%s（%d 秒前）" % (beat[11:], max(0, age)))
            except Exception:
                self.l_beat.config(text=beat)
        else:
            self.l_beat.config(text="—")
        # 目标
        tgt = os.environ.get("CICC_TARGET") or "（当前会话）"
        self.l_target.config(text="看护任务：" + tgt)

        # 尺寸自愈：某些情况（DPI 切换 / 远程桌面 / 休眠唤醒）会把
        # 窗口压成一条标题栏（实测 14x38），导致既看不到也点不到按钮。
        # 关键：tkinter 的 winfo_width() 返回的是逻辑值（440x620），看不出
        # 真实窗口已被压扁，必须用 Win32 GetWindowRect 读实际像素。
        try:
            u = setup_apis()
            hwnd = self.root.winfo_id()
            if not USER32.IsIconic(hwnd):  # 用户主动最小化时不打扰
                r = wintypes.RECT()
                USER32.GetWindowRect(hwnd, ctypes.byref(r))
                w, h = r.right - r.left, r.bottom - r.top
                if w < 300 or h < 420:
                    log("窗口被压扁(Win32 %dx%d)，自动恢复" % (w, h))
                    self.root.geometry("440x620")
                    USER32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    self.root.lift()
        except Exception:
            pass

        self.root.after(1200, self._refresh)

    # ---------- 操作 ----------
    def _flash(self, text, color=INK2):
        """临时在底部显示一行提示（平时不占空间）"""
        lh = getattr(self, "l_hint", None)
        if lh is None:
            lh = tk.Label(self.root, text="", bg=BG, fg=color,
                          font=self.f_small, anchor="w")
            lh.pack(anchor="w", padx=20, pady=(0, 12))
            self.l_hint = lh
        lh.config(text=text, fg=color)
        self.root.after(5000, lambda: lh.config(text=""))

    # ---------- 命令文件轮询（跨进程控制通道）----------
    def _poll_cmd_files(self):
        # ★ 用 try/finally 保证 after 链永不断裂：
        #   以前若 _run_cmd 抛异常或列目录出错，这一行 after 就不会执行，
        #   面板虽活着但从此不再处理任何暂停/继续指令（cmd 文件堆积）。
        try:
            try:
                names = sorted(os.listdir(CMD_DIR))
            except Exception:
                names = []
            # 按修改时间排序，保证 pause/resume 等连续指令按发出顺序执行，
            # 不因目录遍历顺序错乱导致状态颠倒。
            reqs = []
            for f in names:
                if not f.endswith(".request"):
                    continue
                p = os.path.join(CMD_DIR, f)
                try:
                    mt = os.path.getmtime(p)
                except Exception:
                    mt = 0
                reqs.append((mt, f))
            reqs.sort()
            for _mt, f in reqs:
                name = f[:-len(".request")]
                p = os.path.join(CMD_DIR, f)
                try:
                    os.remove(p)
                except Exception:
                    continue  # 删不掉就不重复执行
                if name in CMD_MAP:
                    try:
                        self._run_cmd(name)
                    except Exception as e:
                        log("cmd %s 执行异常: %r" % (name, e))
        except Exception as e:
            log("_poll_cmd_files 异常: %r" % (e,))
        finally:
            self.root.after(300, self._poll_cmd_files)

    def _run_cmd(self, name):
        """执行来自命令行的指令（直接以 PAUSE 文件为准，幂等，不看 UI 缓存）"""
        if name == "toggle":
            self.on_toggle()
        elif name == "pause":
            # 直接调 mc.pause()，它内部以 PAUSE 文件为准且幂等；
            # 以前用 on_toggle() 在 UI 状态与文件不同步时会反向切换。
            text, err = mc.pause()
            log("cmd pause -> %s" % text)
            self._last_state = None
            self._refresh()
        elif name == "resume":
            text, err = mc.resume()
            log("cmd resume -> %s" % text)
            self._last_state = None
            self._refresh()
        elif name == "start":
            self.on_start()
        elif name == "stop":
            self.on_stop()
        elif name == "show":
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()

    def on_toggle(self):
        # 以 STOP / PAUSE 文件为准，不看 UI 缓存（避免不同步时反向切换）
        if mc.is_stopped():
            self.on_start()
            return
        text, err = mc.toggle()
        log("toggle -> %s" % text)
        self._flash(text, DANGER if err else INK2)
        self._last_state = None
        self._refresh()

    def on_start(self):
        text, err = mc.start_watchdog()
        log("start -> %s" % text)
        self._flash(text, DANGER if err else INK2)
        self._last_state = None

    def on_stop(self):
        text, err = mc.stop_watchdog()
        log("stop -> %s" % text)
        self._flash(text, DANGER if err else INK2)
        self._last_state = None

    def _toggle_top(self):
        self.root.attributes("-topmost", bool(self.var_top.get()))

    # ---------- 托盘交互 ----------
    def _poll_queue(self):
        try:
            while True:
                kind, val = self.cmd_queue.get_nowait()
                if kind == "show":
                    self.root.deiconify()
                    self.root.lift()
                    self.root.focus_force()
                elif kind == "menu":
                    if val == MENU_OPEN:
                        self.root.deiconify()
                        self.root.lift()
                    elif val == MENU_TOGGLE:
                        self.on_toggle()
                    elif val == MENU_START:
                        self.on_start()
                    elif val == MENU_STOP:
                        self.on_stop()
                    elif val == MENU_QUIT:
                        self.quit()
                        return
                elif kind == "cmd":
                    self._run_cmd(CMD_NAMES.get(val, ""))
        except queue.Empty:
            pass
        self.root.after(250, self._poll_queue)

    def on_close(self):
        """
        点 X = 真正关闭面板进程（不影响后台看护任务）。
        老板要能关掉面板；桌面「控制面板.bat」随时可再打开。
        """
        log("用户点 X 关闭面板")
        self.quit()

    def quit(self):
        try:
            self.tray.destroy()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        self.root.mainloop()


CMD_DIR = os.path.join(BASE, "cmd")


def send_cmd(name):
    """
    把指令发给已在运行的面板（跨进程）。
    用「命令文件」而不是 Win32 消息：消息通道依赖托盘隐藏窗口，
    而托盘窗口在部分环境下创建失败；文件通道零依赖，一定能通。
    """
    if name not in CMD_MAP:
        return False, "未知指令：%s（可用：%s）" % (name, "/".join(CMD_MAP))
    try:
        os.makedirs(CMD_DIR, exist_ok=True)
        path = os.path.join(CMD_DIR, "%s.request" % name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S"))
        return True, "已向控制面板发送指令：%s" % name
    except Exception as e:
        return False, "发送失败：%r" % (e,)


if __name__ == "__main__":
    _install_excepthook()
    # 命令行控制模式：control_panel.py --cmd pause|resume|toggle|start|stop|show
    # 这个模式不需要 tkinter，任何 python 都能跑
    if len(sys.argv) > 2 and sys.argv[1] == "--cmd":
        ok, msg = send_cmd(sys.argv[2].lower())
        print(msg)
        sys.exit(0 if ok else 1)
    if not TK_OK:
        msg = ("当前 python 没有 tkinter，无法打开图形面板。\n"
               "请用 C:\\Users\\71095\\AppData\\Local\\Programs\\Python\\Python313\\python.exe 运行，"
               "或直接双击桌面的「控制面板」图标。")
        print(msg)
        log(msg)
        sys.exit(3)
    try:
        Panel().run()
    except Exception:
        import traceback
        log("FATAL:\n" + traceback.format_exc())
        raise
