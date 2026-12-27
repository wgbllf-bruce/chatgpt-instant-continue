# chatgpt-instant-continue

> 让 ChatGPT 桌面客户端的「即时模式」长任务持续跑下去 —— 不用守着窗口敲「继续」。

ChatGPT 桌面客户端的 **Instant（即时）模式** 在每轮回答结束后就停下，不会自动接下一轮。
跑长任务（批量写脚本、连续调研、跑数据）时，常常在半夜卡在半路，需要人守着敲「继续」。

这个 Skill 提供一个后台看护进程：

- 锁定 ChatGPT 客户端的**指定会话**
- 检测「这一轮是否真的结束了」
- 判断「这一轮是否需要人类决策」
- **只在不需要人类判断时**自动发送一条「继续」
- 全程**不抢你的鼠标、不占用你的键盘**

---

## ⚠️ 先看这个：什么任务能用

**只适用于「人类不需要判断和鉴别内容」的任务。**

### ✅ 适合

| 场景 | 为什么可以 |
|---|---|
| 批量跑数据、写脚本、改代码 | 路径确定，AI 自己能判断对错 |
| 连续调研、检索、整理资料 | 只需要收集，不需要取舍 |
| 按既定规格批量产出内容 | 标准已给定 |
| 自动化测试、构建、跑批 | 成功失败机器能自己判定 |
| 已有明确验收标准的执行链 | 每步产出会自检 |

### ❌ 不适合（开了会跑偏，必须人工）

| 场景 | 风险 |
|---|---|
| 需要你选方案、做取舍 | AI 会自己拍板，可能选错方向 |
| 需要你审批、拍板、确认 | 会越过你的决策权 |
| 涉及花钱、充值、采购 | 会产生真实费用 |
| 需要账号密码、验证码、授权 | 拿不到凭据就空转或卡死 |
| 内容需要你亲自判断质量好坏 | AI 会自我肯定，看着完成实则不对 |
| 需要对外发布（发消息、发邮件、上线） | 会未经审核就发出去 |
| 方向本身不清晰的任务 | 「继续」只会让它在错方向上跑得更远 |

**原则：「不需要人类判断」= 每一步的成败 AI 自己能验证，且下一步做什么不需要你选。**

做不到这一点就别用。宁可让它停在那一轮等你。

---

## 它怎么判断「该停了」

每次回复结束后，脚本会读最后一条 ChatGPT 回复并判断：

| 回复形态 | 动作 |
|---|---|
| 「已完成，数据校验通过。下一步继续接入」 | ✅ 继续 |
| 「请问你希望用 A 还是 B？」 | 🛑 停 |
| 「需要你确认是否发布」 | 🛑 停 |
| 「请提供账号密码」 | 🛑 停 |
| 「需要充值才能继续」 | 🛑 停 |
| 「你确认后我再继续」 | 🛑 停 |
| 「本轮不需要你确认，我继续推进」 | ✅ 继续（否定表述已排除） |

其他保护：

- 输入框里有字 → 不动（你在打字，绝不覆盖）
- 你正在用键盘 → 静默等待（不抢焦点）
- 会话被切走 → 自动切回
- 达到轮数/时长上限 → 自动停

---

## 安装

### 方式一：作为 WorkBuddy Skill（推荐）

把整个 `chatgpt-instant-continue/` 目录放进：

- **Windows**：`C:\Users\<你的用户名>\.workbuddy\skills\chatgpt-instant-continue\`
- **macOS / Linux**：`~/.workbuddy/skills/chatgpt-instant-continue/`

然后在 WorkBuddy 里说「用 chatgpt-instant-continue 盯着 XX 会话」即可。

### 方式二：直接当脚本用

```bash
pip install pywinauto pyperclip
python scripts/auto_continue.py --target "我的长任务"
```

---

## 使用

### 先干跑一次看看

```bash
python scripts/auto_continue.py --target "我的长任务" --dry-run
```

`--dry-run` 只检测不发送，会打印：
- 锁定的会话标题
- 当前状态（生成中 / 空闲）
- 最后一条回复摘要
- 是否判定为「需要人类决策」

**确认判定正确后再正式启动。**

### 正式跑

前台跑（关掉窗口即停）：

```bash
python scripts/auto_continue.py --target "我的长任务" --max-turns 50
```

后台跑（Windows，开机自启 + 崩溃自动重启）：

```powershell
$pyw = "$env:LOCALAPPDATA\Programs\Python\Python313\pythonw.exe"
$skill = "<skill目录>\scripts\run_watchdog.py"
$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$skill`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "ChatGptAutoContinue" -Action $action -Trigger $trigger `
    -Settings $settings -Description "ChatGPT 即时模式自动续推" -Force
Start-ScheduledTask -TaskName "ChatGptAutoContinue"
```

目标会话用环境变量传给主管：

```powershell
[Environment]::SetEnvironmentVariable("CICC_TARGET", "我的长任务", "User")
```

### 停止

```bash
# 创建停止标记，脚本下次轮询时优雅退出
type nul > "<skill目录>\scripts\STOP"

# 或停止计划任务
Stop-ScheduledTask -TaskName "ChatGptAutoContinue"
```

### 随时暂停 / 恢复鼠标控制

脚本会移动你的鼠标、点击输入框和发送按钮。需要用电脑时**随时挂起**：
它立刻交还鼠标键盘，同时继续盯着任务状态；恢复时无需重启任何东西。

```bash
python scripts/mouse_control.py pause    # 挂起：不碰鼠标键盘，只读监控
python scripts/mouse_control.py resume   # 恢复：重新接管鼠标键盘
python scripts/mouse_control.py toggle   # 切换
python scripts/mouse_control.py status   # 查看当前状态
```

Windows 下有三个一键脚本，双击即可（会弹窗告诉你当前状态）：
`暂停鼠标控制.bat` / `恢复鼠标控制.bat` / `鼠标控制状态.bat`

| 状态 | 行为 |
|---|---|
| 完全接管 | 正常点击、输入、发送、必要时切会话 |
| 挂起观察 | 只读监控状态，**绝不移动鼠标、绝不点击、绝不输入** |
| 完全停止 | 看护进程退出，什么都不做 |

挂起 2 秒内生效（一个轮询周期）。保护是叠加的：主动挂起 → 你打字时静默避让
→ 输入框有内容就不动手 → 发送前再确认一次。

### 图形控制面板

不想敲命令的话，双击 `scripts/启动控制面板.bat`（Windows），或者：

```bash
python scripts/control_panel.py
```

面板会显示当前控制状态（绿=接管 / 橙=暂停 / 灰=停止）、任务状态、看护进程、
已发送轮数和心跳，并提供三个按钮：**暂停控制 / 开始控制**、**启动看护**、**停止看护**。

- 状态每 1.2 秒自动刷新，任务状态由后台线程读取，不卡界面
- 点右上角 X 只是最小化到任务栏（不会退出），托盘图标也能唤回
- 重复启动不会开多个窗口
- 面板本身不依赖第三方库：界面用 tkinter，托盘用 Windows 原生 Shell_NotifyIcon

也可以从命令行控制面板（适合手机远程）：

```bash
python scripts/control_panel.py --cmd pause    # 暂停
python scripts/control_panel.py --cmd resume   # 恢复
python scripts/control_panel.py --cmd toggle   # 切换
python scripts/control_panel.py --cmd show     # 唤到前台
```

---

## 命令参考

```bash
python scripts/auto_continue.py [选项]
```

| 选项 | 默认 | 说明 |
|---|---|---|
| `--target KEY` | 空（守当前会话） | 锁定会话标题关键字；被切走会自动切回 |
| `--message MSG` | `继续` | 每轮发送的内容 |
| `--max-turns N` | 0（不限） | 最大续推轮数 |
| `--max-minutes N` | 0（不限） | 最大运行时长（分钟） |
| `--poll-interval N` | 2 | 轮询间隔（秒） |
| `--stable-samples N` | 3 | 判定「已完成」需要的连续采样次数 |
| `--cooldown N` | 10 | 每次发送后的冷却（秒） |
| `--settle N` | 3 | 判定完成后额外等待（秒） |
| `--dry-run` | 关 | 只检测不发送 |
| `--no-restore-mouse` | 关 | 不还原鼠标/剪贴板（调试用） |
| `--force` | 关 | **无条件续推**：本轮结束就发「继续」，不判断是否需要人类决策 |

### `--force` 无条件续推模式

默认模式是保守的：AI 若在提问、请求确认或要凭据，脚本会**停下来等你**。
这是推荐行为。

若你明确希望它一路跑到底（例如已经确认过方向、只想让它把活干完），
加 `--force`：

```bash
python scripts/auto_continue.py --target "我的长任务" --force
```

后台方式通过环境变量开启：

```powershell
[Environment]::SetEnvironmentVariable("CICC_FORCE", "1", "User")
```

**开启后**：只要本轮结束就发「继续」，AI 会自问自答继续跑。
命中提问信号时仍会在日志里留痕（`[强制续推] 检测到回复像在提问...`），
方便你事后判断它是不是在瞎猜。

**注意**：输入框保护仍然生效 —— 你在打字时它不会抢焦点、不会覆盖你的输入。
但如果 AI 在做需要你拍板的决策（选方案、花钱、要凭据），它会自己往下走，
结果是否可用需要你自己把关。

---

## 不干扰你：几个踩过的坑

这个 Skill 最重要的部分不是「发继续」，而是**发的时候不把你的电脑搞乱**。

| 坑 | 现象 | 解决方案 |
|---|---|---|
| **Ctrl 粘滞** | `type_keys` 对中文走 Ctrl 组合路径，异常时 Ctrl 没释放 → 之后滚鼠标滚轮变成缩放网页、点啥都像按着 Ctrl | 完全不用 `type_keys`，改用「剪贴板 + Ctrl+V」，keydown/keyup 严格配对，且每次输入后在 `finally` 里强制释放所有修饰键 |
| **鼠标被抢走** | 点击输入框时鼠标飞走，打断你正在做的事 | 点击前 `SetCursorPos` 瞬移到目标，操作后精确复位（实测偏差 0 像素） |
| **剪贴板被占** | 你的剪贴板内容被顶掉 | 操作前保存原内容，操作后还原 |
| **React 不响应** | UIA 直接设值、SendInput 注入 Unicode，发送按钮都不渲染 | **只有剪贴板粘贴**能让 React 正确响应 |
| **抢焦点** | 你在打字时它插进来 | 检测到键盘活动就完全静默；输入框有内容时放弃本轮 |

底层实现见 `scripts/win_input.py`，每个坑都写了注释说明原因。

---

## 原理速览

判定「这一轮结束了」靠三个信号同时满足：

1. 窗口内**不存在**名为「停止」的按钮（= 模型不在生成）
2. 输入框为空（无残留、无占位符）
3. 连续 N 次采样都满足以上（默认 3 次 ≈ 6 秒）

最后一条回复的内容，通过对话区里 sr-only 的角色标记「ChatGPT 说：」定位提取。

---

## 已知限制

1. **仅支持 ChatGPT 桌面客户端**（Electron 版），不支持网页版 —— 网页版没有「停止」按钮这个可靠信号
2. **依赖中英文界面文案**（「停止」「发送」「询问 ChatGPT」「ChatGPT 说：」）—— 客户端改语言后需要同步改代码里的常量
3. **会话标题需稳定** —— 客户端升级后 DOM 结构可能变化，届时需重新探查（见 `references/troubleshooting.md`）
4. **不处理 ChatGPT 弹出的模态框**（登录墙、付费墙）—— 这些会阻断脚本，需要人工处理
5. **仅支持 Windows** —— 依赖 Windows UI Automation

---

## 目录结构

```
chatgpt-instant-continue/
├── SKILL.md                        # Skill 主文档（含完整适用性判断）
├── README.md                       # 本文件
├── LICENSE                         # MIT
├── scripts/
│   ├── auto_continue.py            # 主看护脚本（含判定逻辑）
│   ├── run_watchdog.py             # 后台主管：守护主脚本，崩溃/卡死自动重启
│   ├── win_input.py                # 安全输入层（键盘/鼠标/剪贴板还原）
│   ├── mouse_control.py            # 鼠标/键盘控制开关（暂停/恢复/状态）
│   ├── control_panel.py            # 图形控制面板（tkinter + 原生托盘）
│   ├── 启动续推.bat                 # 前台启动（Windows）
│   ├── 停止续推.bat                 # 停止（Windows）
│   ├── 启动控制面板.bat              # 打开图形面板（Windows）
│   ├── 暂停鼠标控制.bat              # 挂起自动操作（Windows）
│   ├── 恢复鼠标控制.bat              # 恢复自动操作（Windows）
│   └── 鼠标控制状态.bat              # 查看当前状态（Windows）
└── references/
    └── troubleshooting.md          # 故障排查与调参
```

日志写在 `scripts/logs/`。

> **存活自检**：`scripts/worker_heartbeat.txt` 每轮循环刷新一次。
> 如果主日志长时间不再增长、而心跳文件也停了，说明看护进程卡死了
> （`pywinauto` 在 Chromium 输入框上的 `set_edit_text` 会永久阻塞）。
> 主管会在 120 秒后自动强杀并重启；排查方法见
> `references/troubleshooting.md` 第 7.1 节（含 `py-spy` 抓堆栈定位法）。

---

## 依赖

```bash
pip install pywinauto pyperclip
```

---

## License

MIT
