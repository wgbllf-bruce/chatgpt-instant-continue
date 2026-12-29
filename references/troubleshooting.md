# 故障排查与调参

## 快速自检清单

启动后先看这几条：

| 检查项 | 怎么看 | 正常值 |
|---|---|---|
| 进程在跑 | `Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'"` | 有 `auto_continue.py` 和 `run_watchdog.py` |
| 锁对会话 | 主日志 `已锁定目标会话:` | 念出来的标题 == 想要的标题 |
| 判定正确 | 主日志 `状态: IDLE(空闲)` / `BUSY(生成中)` | 交替出现 |
| 没抢鼠标 | 主日志 `[自检] 鼠标复位偏差` | 不出现该行 |
| 没粘按键 | 主日志 `[自检] !! 警告：修饰键仍按下` | 不出现该行 |
| **没卡死** | `worker_heartbeat.txt` 的内容时间 | **每 10 秒内更新**（这是判断看护是否还活着的关键信号） |

> ⚠️ **最重要的一条**：如果日志**长时间不再增长**（超过 2 分钟），而 `worker_heartbeat.txt` 也停止更新，
> 说明看护进程已挂死。主管会在 120 秒后自动强杀并重启它；
> 若主管也没反应，手动按下面「看护进程莫名消失 / 卡死」处理。

---

## 常见问题

### 1. 用户的滚轮变成缩放网页 / 点击像按着 Ctrl

**原因**：`pywinauto.type_keys()` 对中文输入走 Ctrl 组合路径，异常时 Ctrl 的 keyup 未发出，粘在键盘上。

**处理**：
1. 立即停止看护，Ctrl 键会自动释放（`GetAsyncKeyState` 高位会归零）
2. 确认脚本里没有 `type_keys` / `pywinauto.keyboard.send_keys`
3. 使用本 Skill 自带的 `win_input.paste_text()`（剪贴板 + Ctrl+V）

**验证是否还有残留**：
```python
import sys; sys.path.insert(0, r"<skill目录>\scripts")
import win_input as W
print(W.modifiers_down())   # 应为 []
```

### 2. 日志显示「输入框已有内容，本轮放弃」一直不续推

用户（或上一轮的残留）在输入框里有文字。脚本**故意不覆盖**，避免毁掉用户正在写的东西。

**处理**：让用户把输入框清空并发送/删掉；或确认那不是用户内容后手动清空。

### 3. 日志显示「检测到用户正在使用键盘，看护进入静默等待」

这是**正常保护**。脚本检测到修饰键按下或最近 4 秒有键盘活动，就不抢焦点。

**调整**：若用户完全不碰键盘却一直静默，把 `keyboard_idle_grace` 调大（默认 4.0 秒）。

### 4. 日志显示「最后一条回复在等待人类判断，停止续推」

这是**设计如此**。最后一条回复在提问、请求确认或要凭据。

**若确认可以继续**：改 `scripts/auto_continue.py` 的 `NEEDS_HUMAN_PATTERNS`，删掉误命中的那一条，然后重启看护。

### 5. 一直显示 BUSY，不发「继续」

模型还在生成，或「停止」按钮一直存在。

**检查**：`--poll-interval` 调小一点试试；若模型卡住不动，那是 ChatGPT 侧的问题。

### 6. 发了但没反应 / 消息没出去

检查主日志是否有：
- `输入框内容异常` —— 输入内容校验失败
- `发送后输入框仍有内容，可能未发出` —— 点了发送但没生效

**手动验证**：
```bash
python <skill目录>\scripts\auto_continue.py --target "关键字" --dry-run
```
dry-run 会打出最后一条回复摘要和判定结果，用来区分是「判定问题」还是「发送问题」。

### 7. 看护进程莫名消失

- 从交互式终端直接启动的，父进程退出时会被连带杀掉 → 用计划任务启动
- 计划任务方式：主管 `run_watchdog.py` 会自动把子进程拉起，看 `watchdog_stdout.log` 的 `重启次数`

### 7.1 看护进程还在，但日志长时间不再增长（卡死）

**症状**：进程列表里 `auto_continue.py` 还在，日志却停在某一行不动，任务实际已经不再推进。

**根因（已修复，v1.1）**：pywinauto 的 UIA 后端在 Chromium/Electron 输入框上执行
`ValuePattern.SetValue`（即 `set_edit_text`）**会永久阻塞**，整个看护进程从此静默死亡。

**定位方法（py-spy 抓堆栈，一击定位）**：
```bash
pip install py-spy
py-spy dump --pid <看护进程PID> --nonblocking
```
卡死时会看到类似：
```
EditWrapper.set_edit_text (pywinauto\controls\uia_controls.py:462)
_send_core (auto_continue.py:633)
```

**v1.1 的三层修复**：
1. **根治**：清空输入框改走原生键盘路径（`Ctrl+A` → `Backspace`），不再调用 `set_edit_text`
2. **兜底**：所有 UIA 调用都包在「独立线程 + 超时」里（`_uia_call`），单次卡顿只损失一轮，不杀死进程
3. **自愈**：worker 每轮写心跳文件 `worker_heartbeat.txt`，主管发现心跳停更 120 秒就强杀重启

> 第 3 层的超时基准取 `max(心跳文件 mtime, worker 启动时间)`。
> 若 worker 还没写出第一个心跳就卡死（心跳文件尚不存在），
> 基准会回退到启动时间——否则这种情况会被漏检。
> 超时值可用环境变量 `CICC_HEARTBEAT_TIMEOUT` 覆盖（默认 120 秒）。

**若你用的是旧版本**，手动恢复：
```powershell
# 结束卡死的 worker 与主管
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*auto_continue*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
# 重启计划任务
Restart-ScheduledTask -TaskName "ChatGptAutoContinue"
```

### 8. 会话切走后切不回来

日志 `侧边栏未找到目标会话 X，等待中...`

侧边栏里可能没有该会话，或它在「置顶」分组里名字带前缀。脚本已对「置顶聊天XXX」做了降权处理，但仍可能匹配不到。

**处理**：确认标题关键字是否正确（用更短的片段），或先手动点开该会话再启动。

---

## 调参速查

| 想要的效果 | 调什么 |
|---|---|
| 反应更快 | `--poll-interval 1 --stable-samples 2` |
| 更保守（宁可漏发不误发） | `--stable-samples 5 --settle 5` |
| 限定跑多久 | `--max-minutes 240`（4 小时） |
| 限定跑几轮 | `--max-turns 50` |
| 换个催促语 | `--message "请继续推进下一步"` |
| 用户打字时也照发 | 调小 `keyboard_idle_grace`（不建议） |

---

## 环境自检命令

```bash
# 依赖
python -c "import pywinauto, pyperclip; print('deps OK')"

# 按键状态
python -c "import sys; sys.path.insert(0, r'<skill目录>\scripts'); import win_input as W; print(W.modifiers_down())"

# 窗口可访问性
python -c "
from pywinauto import Desktop
for w in Desktop(backend='uia').windows():
    if 'ChatGPT' in (w.window_text() or ''):
        print('ChatGPT 窗口可见:', w.is_visible(), w.rectangle())
"
```

---

## 已知限制

1. **仅支持 ChatGPT 桌面客户端**（Electron 版），不支持网页版 —— 网页版没有「停止」按钮这个可靠信号
2. **依赖中文/英文界面文案**（「停止」「发送」「询问 ChatGPT」「ChatGPT 说：」）—— 客户端改语言后需要同步改代码里的常量
3. **会话标题需稳定** —— 客户端升级后 DOM 结构可能变化，`get_last_assistant_message` 依赖的 sr-only 角色标记可能失效，届时需重新探查（见下方「如何重新探查」）
4. **不处理 ChatGPT 弹出的模态框**（如登录墙、付费墙）—— 这些会阻断脚本，需要人工处理

### 如何重新探查 DOM 结构

若升级后判定失效，用这段脚本看对话区的角色标记还在不在：

```python
from pywinauto import Desktop
d = Desktop(backend="uia")
w = [x for x in d.windows() if "ChatGPT" in (x.window_text() or "")][0]
res = []
def walk(el, depth=0):
    if depth > 40: return
    try:
        i = el.element_info
        res.append((i.control_type, i.name or ""))
    except Exception: return
    try: ch = el.children()
    except Exception: return
    for c in ch: walk(c, depth+1)
walk(w)
for ct, name in res:
    if ct == "Text" and name.strip() in ("你说：", "ChatGPT 说："):
        print("找到角色标记:", name)
```

---

## 8. 怎么让脚本别抢我的鼠标？

脚本需要点击输入框和发送按钮，所以在工作时会移动鼠标。三种控制方式：

| 我想要 | 怎么做 | 效果 |
|---|---|---|
| **临时让开**（最常用） | 双击桌面 `暂停鼠标控制.bat` | 2 秒内交还鼠标键盘，但仍盯着任务状态 |
| **还给它** | 双击桌面 `恢复鼠标控制.bat` | 立刻重新接管，无需重启 |
| **只看状态** | 双击桌面 `鼠标控制状态.bat` | 弹窗显示当前状态，不做任何改动 |

命令行等价操作：

```bash
python scripts/mouse_control.py pause
python scripts/mouse_control.py resume
python scripts/mouse_control.py toggle
python scripts/mouse_control.py status
```

### 8.1 挂起和停止有什么区别

- **挂起（PAUSE）**：进程还活着，继续监控会话状态，但**一根手指都不动**。
  适合"我要用电脑，但不想让任务断掉"。
- **停止（STOP）**：进程直接退出，什么都不做。适合"这个任务到此为止"。

挂起状态下日志会出现：

```
>> 已挂起鼠标/键盘自动控制（PAUSE 标记已就位）：只读监控，不做任何点击与输入
[挂起] 目标会话='xxx' | 状态=IDLE(空闲) | 输入框=''
```

恢复后：

```
<< 已恢复鼠标/键盘自动控制：看护重新接管
```

### 8.2 我打字的时候它会抢我吗

不会。这是内置保护，共四层：

1. `PAUSE` 标记 —— 你主动挂起
2. **键盘活跃检测** —— 你正在打字时，看护进入静默等待（日志：`检测到用户正在使用键盘，看护进入静默等待`）
3. **输入框内容判定** —— 输入框里有内容且不像 AI 残留草稿，就不动手
4. **发送前二次确认** —— 最后一道路闸

第 2、3 层在挂起之前就已经生效，所以即使不挂起，你正常用电脑时它也会避让。

### 8.3 挂起后它会不会把输入框里的话删掉

不会。挂起期间脚本完全不写输入框。

即使在接管状态下，脚本删输入框也只删**它自己上一轮留下的 AI 回执残稿**（靠 SHA256 / 字节数 /
CRC / 回执编号等特征识别）。你自己打的字会被识别为用户输入并保留。

### 8.4 挂起状态怎么确认生效了

看主日志最后几行：

- 有 `>> 已挂起` → 已挂起
- 有 `<< 已恢复` → 已接管
- 有 `[挂起] 目标会话=...` → 挂起中且仍在监控

或者直接跑 `python scripts/mouse_control.py status`。

---

## 9. 图形控制面板的问题

### 9.1 双击「控制面板.bat」没反应

先确认用的是带 tkinter 的 Python：

```bash
"C:/Users/71095/AppData/Local/Programs/Python/Python313/python.exe" -c "import tkinter; print('ok')"
```

如果报 `No module named 'tkinter'`，说明这个 Python 没装 tkinter，换一个。
面板的报错都写在 `scripts/logs/panel.log`。

### 9.2 面板显示"控制面板没有在运行"

`--cmd` 命令通道需要一个**正在运行的面板实例**。
先双击桌面（或 scripts 目录）的 `控制面板.bat` 打开面板，再发命令。

### 9.3 窗口底部被裁切 / 按钮点不到

这是 DPI 缩放导致的：tkinter 的尺寸单位是**逻辑像素**，系统 120% 缩放时
物理尺寸只有 0.83 倍，看截图容易误判。面板已内置自适应（`_fit_window`），
若仍异常，勾选「窗口总在最前」再拖动窗口即可。

### 9.4 托盘图标没出现

托盘图标可能被 Windows 收进任务栏右侧的「^」折叠区。
托盘功能不影响主功能（点 X 最小化到任务栏同样能唤回）。
日志 `scripts/logs/panel.log` 里的 `Shell_NotifyIconW failed` 行会记录失败原因。

### 9.5 托盘窗口创建失败（ERROR_ALREADY_EXISTS 183 / INVALID_PARAMETER 87）

64 位下用 ctypes 调 Win32 有三个必踩的坑，本项目都已规避：

| 坑 | 症状 | 正确做法 |
|---|---|---|
| 没设 `restype`/`argtypes` | HWND 被截断成 32 位，句柄失效 | 每个 API 都要声明 |
| `ctypes.windll.user32` 与 `WinDLL(...)` 混用 | 参数声明挂在另一个对象上，完全不生效 | 全局只用一个对象 |
| `RegisterClassW` 配 `WNDCLASSEX` 结构 | 直接返回 87 | 用 `RegisterClassExW` |
| WndProc 里把 `lparam` 截断成 32 位 | `WM_NCCREATE` 的结构体指针被截，窗口创建失败 183 | 原样传递 64 位 lparam |
| `LoadIconW` 传整数 | 参数类型错误 | 用 `ctypes.cast(c_void_p(id), LPCWSTR)` 做 MAKEINTRESOURCE |

### 9.6 pythonw 启动的进程怎么排查报错

`pythonw.exe` 没有控制台，异常会被静默吞掉。改成前台运行看真实报错：

```bash
"C:/Users/71095/AppData/Local/Programs/Python/Python313/python.exe" scripts/control_panel.py
```

面板自己也装了全局异常钩子，异常会落到 `scripts/logs/panel.log`。

---

## 10. 输入框里输了「继续」但不点发送（多屏 + DPI 问题）

### 症状
日志出现 `发送后输入框仍有内容，可能未发出` / `!!! 发送失败，稍后重试`，
而输入框里留着「继续」，ChatGPT 一直不推进。

### 根因
系统 125% 缩放、双屏时，worker 若**非 DPI-aware**：UIA 返回的是物理像素坐标，
而 `SetCursorPos` 被 Windows 虚拟化缩放 1.25 倍，点击偏差到屏外 → 发送按钮点不到。
窗口放在副屏（负坐标）时问题最明显。

### 修复（已内置）
- `auto_continue.py` 开头（任何 UIA 调用之前）声明
  `SetProcessDpiAwarenessContext(Per-Monitor V2)`，让 UIA 与 `SetCursorPos`
  统一为物理坐标。**窗口放在主屏还是副屏都能正常点击，脚本绝不移动窗口。**
- 找发送按钮加 4 次短重试（0.5s 间隔），吸收粘贴后 UI 瞬时抖动。

### 重要：不要强行把窗口拉回主屏
早期版本曾加过 `ensure_window_on_primary()` 自动把窗口 MoveWindow 回主屏——
这是**错误做法**：用户会主动把 ChatGPT 放到任意屏幕（含副屏），强行拽回会
跟用户抢窗口，且反复 MoveWindow 会让坐标一直变、输入写不进去。已移除。
正确思路是「适应窗口所在屏」，而不是「挪动窗口」，DPI-aware 即可做到。

### 手动应急
若发送仍异常，重启计划任务（先结束残留的 `auto_continue.py` / `run_watchdog.py`
python 进程，再 `Start-ScheduledTask`）。

---

## 11. 屏幕常亮、长期不动键鼠，反而不自动「继续 / 发送」

### 症状
人离开电脑、屏幕一直亮着，任务其实已经生成完（IDLE），但看护长时间不发送
「继续」，日志停在「检测到用户正在使用键盘，看护进入静默等待」。

### 根因（三个叠加）
1. **`GetTickCount` 用错 DLL**：`win_input.seconds_since_last_input()` 调了
   `user32.GetTickCount()`，但该函数属于 `kernel32` → 抛异常 → 永远返回兜底值
   `999.0`，空闲检测形同虚设。
2. **修饰键卡住**：`user_using_keyboard()` 把「任一修饰键按下」当作「用户正在
   用快捷键」。远程桌面切换、输入法、历史 Ctrl 残留都可能让某个修饰键卡在按下
   状态，导致永远判定「用户正在用键盘」→ 看护永远静默等待。这正是「没人动反而
   不执行」的最可能机制。
3. **发送确认太急**：点击发送后只等 1.2 秒单次读输入框，ChatGPT 反应慢时误判
   「可能未发出」，触发不必要的重试。

### 修复（已内置）
- `seconds_since_last_input()` 改用 `kernel32.GetTickCount()`，空闲秒数恢复真值
- `user_using_keyboard()` 新增 `unattended_idle=45` 秒阈值：距上次输入 >= 45 秒
  即判定「长期无人操作」，即使修饰键显示按下也视为卡住，先 `release_modifiers()`
  自愈再放行。用户真正打字时（空闲 < 45 秒且按键活动）仍会避让。
- 发送确认改为轮询最多 6 秒，输入框清空即算成功，不再因反应慢误判

### 验收口径
空闲 > 45 秒、`user_using_keyboard()` 返回 False、心跳正常刷新，即无人值守链路健康。

---

## 12. 关掉主显示器后，副屏开着却失去自动控制

### 症状
双屏环境，把 ChatGPT 放在副屏；关掉主显示器（省电）后，副屏仍亮着，
但自动「继续 / 发送」停止工作。

### 根因
Windows 里「主显示器（Primary）」是一个逻辑角色，不是物理位置。当主显示器
被关闭/断开，Windows 会把剩余的副屏**提升为新的主显示器，并重排虚拟桌面坐标**
（例如副屏从负坐标 `(-1920,234,0,1314)` 被挪到 `(0,0,1920,1080)`）。
这个拓扑突变会让窗口残留在旧坐标、UIA 引用失效、DPI 变化 → 点击落空。

### 修复（已内置，v1.3）
`auto_continue.py` 新增 `online_monitors()` + `check_display_topology()`：
- 每轮检测在线显示器集合，变化时记日志、重新获取主窗口、重置稳定计数
- 只在「窗口完全落在所有在线显示器之外」时才把它救回最大的可见屏
  （`SW_RESTORE` + `MoveWindow`），窗口只要有部分可见就**绝不动它**，
  因此不会跟「用户主动把窗口放副屏」冲突

### 更省心的根治办法（推荐）
在 Windows「设置 → 系统 → 屏幕」里，把**你要保留常开的那块屏设为「主显示器」**。
这样关掉另一块屏时，Windows 是「关副屏」而非「关主屏」，不会触发主屏重指派
和坐标重排，从源头杜绝拓扑突变。前提是那块屏对口适用法律允许作为主显示器。

### 验收
日志出现 `显示器拓扑变化: [...] -> [...]` 且随后 `已锁定目标会话`、
`<<< 已发送` 即自愈成功；若窗口残留屏外会出现 `窗口跑出所有在线显示器，已救回可见屏`。

---

## 13. 卡在「正在思考」数小时不发送（BUSY 超时保护）

### 症状
看护心跳一直正常、进程活着，但日志长时间停在 `状态: BUSY(生成中)`，
几小时不发下一轮「继续」。

### 根因
不是看护故障，而是 **ChatGPT 客户端这一轮生成卡死**：UIA 显示「停止」按钮常驻、
文本停在「正在思考」/「分析出错」，实际已不再输出。看护遵守「BUSY 时不打断」，
于是无限等待。实测曾卡 5 小时（05:30 → 10:42）。

### 修复（已内置，v1.4）
- `auto_continue.py` 新增 `busy_timeout`（默认 1800 秒 = 30 分钟，可用
  `CICC_BUSY_TIMEOUT` 或 `--busy-timeout` 覆盖，0=关闭）
- BUSY 持续超过阈值，就点一次「停止生成」按钮打断卡死轮次，让它回归 IDLE
  后继续发「继续」；日志记 `BUSY 持续 xx 分钟，疑似生成卡死，尝试点「停止生成」打断`
- 若没点到停止按钮，稍后重试而不狂点

### 手动应急
不想等 30 分钟时，可直接点 ChatGPT 的「停止生成」按钮，看护会在下一个周期
自动发「继续」。

### 注意
30 分钟是保守阈值，避免误伤正常的长思考（本任务实测有 12 分钟的思考）。
若你的任务经常合法生成超过 30 分钟，可调大 `CICC_BUSY_TIMEOUT`。

---

## 14. 家里没人，却一直报「检测到用户正在使用键盘」

### 症状
人根本不在电脑前，日志却反复出现：
```
检测到用户正在使用键盘，看护进入静默等待（不抢焦点）
!!! 发送失败，稍后重试
```
于是「继续」发不出去，任务不推进。

### 根因（实测定位，脚本把自己当成了用户）
脚本用 **Ctrl+V** 粘贴「继续」。实测数据：

| 动作 | 效果 |
|---|---|
| 什么都不做 | idle 正常递增（6.11 → 10.11 秒） |
| 脚本执行 `paste_text('继续')` | **idle 立刻变成 0.06 秒** |
| 检查「曾按下」标志 | 被点亮的正是 **`0x56` = V 键**（脚本自己按的） |

即：`SendInput` 注入的输入**会被 Windows 记成真实用户输入**
（GetLastInputInfo 的 idle 被重置，V 键标志被点亮）。
于是脚本每粘贴一次，下一轮判定认为「用户正在打字」→ 放弃发送，
形成**自我打断的死循环**。此前加的 `unattended_idle=45` 也救不了，
因为脚本每轮都刷新 idle，永远达不到 45 秒。

### 修复（已内置，v1.5）
1. **显式操作闸门**：`self_op_begin()` / `self_op_end()` 成对包裹整个发送流程，
   闸门期间的用户活跃检测直接放行 —— 这段时间的输入 100% 是脚本自己造成的。
2. **时间戳精确豁免**：`mark_self_input()` 记录自操作前的「最近输入 tick」，
   `mark_self_input_done()` 记录自操作实际引发的最后一次输入 tick；
   判定时若最近输入落在这个区间内则豁免，**用户在此之后新按的键（tick 更大）
   不会被豁免**，保护照常生效。
3. **不再依赖可消费的按键标志**：`GetAsyncKeyState` 低位置 1 是「自上次调用以来
   按过」，读一次就被系统消费，导致真实用户按键被漏判。改用
   `last_input_tick()` 的新鲜度判断。

### 实测
- 脚本自己发送后 → `user_using_keyboard()` 返回 False（不再自我打断）
- 用户在之后真的按键 → 返回 True（保护仍生效）
- 生产运行 2 轮：`「检测到用户正在使用键盘」出现 0 次`，成功发送 2 次

---

## 15. 副屏黑屏后「看不见也推不动」（混合显卡冻结）

### 症状
ChatGPT 窗口放在副屏上，屏幕黑着、但进程和日志都正常。用户说"没继续"，
实际上日志显示脚本一直在发「继续」（实测 209 次）。副屏黑屏期间，
ChatGPT 前台渲染停滞，回复流也出不来。

### 根因（实测定位）
本机为混合显卡笔记本：
- 主屏 2560x1440 挂 **NVIDIA RTX 3050 独显**
- 副屏 1920x1080 挂 **Intel UHD 核显**

当独显接管输出或系统进入节能时，**核显那块屏的画面会冻结**：
- 进程活着、UIA 照常能读内容（所以看护日志一切正常）
- 但该屏像素不再刷新

**判定证据**（同一区域连续采样像素哈希）：
| 屏幕 | 3 次采样哈希 | 结论 |
|---|---|---|
| 副屏 | `311265f5f5d9` / `311265f5f5d9` / `311265f5f5d9` | **完全冻结** |
| 主屏 | `04729d4ae020` → `cc2f7547a751` | 正常刷新 |

### 修复（已内置，v1.6）
- 新增 `screen_is_rendering(monitor_rect, hwnd)`：整屏降采样后比对哈希，
  整屏静止时再比对 ChatGPT 窗口区域（生成中的回复会持续变化）
- 新增 `check_screen_rendering(win)`：窗口所在屏冻结时，自动迁移到正在渲染的屏
- 主循环低频巡检（每 60 秒一次），日志记
  `窗口所在屏幕画面已冻结（混合显卡/休眠），已迁移到正常渲染的屏幕 (x,y)`

注意：**不能用固定小块区域判断**——静态界面像素本来就不变，会误判成冻结。

### 实测
- 主屏 `True`（在渲染）、副屏 `False`（冻结），判定准确
- 演练：把窗口移回副屏复现故障 → 巡检自动检测并迁回主屏 `(580,270,1980,1170)`

### 根治建议（更省事）
把 ChatGPT 窗口放在**接独显的主屏**上，或在 BIOS/显卡控制里让两块屏都由
独显输出（Optimus 的 display mode）。这样副屏不会再冻结。

### 关键：显示器超时必须设为「永不」
冻结的**直接触发原因**是 Windows 的「在此时间后关闭显示」超时（本机实测
交流电 600 秒 = 10 分钟）。无人操作 10 分钟后屏幕关闭，核显那块屏就停止刷新。

```powershell
powercfg /change monitor-timeout-ac 0   # 接电源时永不关屏
powercfg /change monitor-timeout-dc 0   # 用电池时永不关屏
powercfg /query SCHEME_CURRENT SUB_VIDEO VIDEOIDLE   # 确认索引为 0x0
```
同时确认睡眠/休眠超时也是 0（`powercfg /query SCHEME_CURRENT SUB_SLEEP`），
否则睡眠唤醒会中断 ChatGPT 前台渲染。快速启动建议禁用，避免休眠丢会话。

### 无人值守加固（v1.6）
- 渲染巡检间隔从 60 秒收紧到 **30 秒**
- `_send_core` 发送前再查一次渲染状态：窗口所在屏冻结就**先迁移再发**，
  避免「消息发出去了但界面不刷新、回复也不出」

---

## 16. 会话长度上限自动换会话（在原有项目内）

### 为什么必须在项目内新建
ChatGPT 的**项目（Project）**里带资料、资产和文件。在项目外"开始新聊天"会丢掉
这些上下文。所以超限后必须点侧边栏的「**在 <项目名> 中开启新聊天**」，
而不是通用的「开始新聊天」。

### 超限提示藏得很深
提示「你已达到此对话的长度上限，你可以开始新聊天以继续对话。」在对话流里，
会被大量「继续」刷下去；加上 UIA 对话树是**虚拟滚动**（只读当前视口），
只看视口文本会漏掉。排查时必须点「滚动到底部」按钮再扫描。

### 配置（已在本机设置）
用户级环境变量：
```powershell
[Environment]::SetEnvironmentVariable('CICC_HANDOFF_PROJECT', '6.外公帮百宝箱', 'User')
[Environment]::SetEnvironmentVariable('CICC_HANDOFF_PREFIX', '【锦程帮】规划升学就业程序-', 'User')
```
- `CICC_HANDOFF_PROJECT`：项目名（侧边栏显示的名字），用于找「在 X 中开启新聊天」
- `CICC_HANDOFF_PREFIX`：新会话标题前缀，序号自动递增（当前最大 -6 → 新建 -7）

留空 `CICC_TARGET`（锁定当前会话）即可，因为 ChatGPT 会在首条回复后自动重命名
会话，绑定具体标题会失效。

### 自动换会话流程（v1.7，已内置）
检测到超限提示后：
1. 点「滚动到底部」让提示进入视口
2. 从侧边栏解析当前最大序号（`-6` → 6），算出下一个（7）
3. 点「在 6.外公帮百宝箱 中开启新聊天」（**项目内**，继承资料/资产/文件）
4. 写交接消息（含「请命名为【锦程帮】规划升学就业程序-7」指令）
5. 发送，重置看护状态，继续锁定新会话发「继续」

### 验收前提（实测通过）
- 序号解析 = 6 ✅
- 项目内新建按钮找到：`在 6.外公帮百宝箱 中开启新聊天` ✅
- 超限检测 False（当前会话未超限）✅
- 看护命令行带 `--handoff-project ... --handoff-prefix ...` ✅

### 会话改名后还能控制吗？（能，v1.8 已修）
老板问：新建的窗口后面改名了，看护还知道控制哪个吗？

**旧行为是坑**：原代码 `elif title != expected_title: return 0` —— 标题一变就退出。
用户手动改名、或 ChatGPT 在首条回复后自动重命名，都会导致看护停摆。

**修复（v1.8）**：「当前会话」模式下标题变化不再退出，改为**投票重锁**：
- 连续 3 次采样到同一个新标题 → 视为用户改名，`expected_title` 更新为新标题，
  继续控制同一会话（同时重置 reply 基线）
- 避免 UIA 瞬时抖动误判

**为什么用投票**：ChatGPT UIA 里没有会话 ID（Document 节点 automation_id 只有
`RootWebArea`），只能靠标题认会话。标题在生成前/后会变化（实测
`继续推进升学就业程序` ↔ `-6` 来回切），所以既不能一变就退出，也不能无脑接受。

### 实测
- 旧退出逻辑已不存在、新重锁逻辑存在、投票阈值 3 ✅
- 看护锁定 `-6`，15:41:59 发送「继续」、15:42:07 发送成功、转 BUSY ✅
