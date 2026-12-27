---
name: chatgpt-instant-continue
version: 1.0.0
description: ChatGPT 桌面客户端「即时模式」长任务持续推进看护。当用户说「让 ChatGPT 自己继续跑」「帮我盯着 ChatGPT 一轮结束就发继续」「过夜自动推进 ChatGPT 任务」「ChatGPT 即时模式停在一轮了」，或需要在 ChatGPT 客户端固定窗口持续推进一个长任务时使用。自动检测一轮是否结束、判断是否需要人类决策，只在无需人类判断时发送「继续」，不干扰用户鼠标与键盘。适用于纯执行型长任务；需要人类判断、审批、决策、付费或提供凭据的任务不适用。
agent_created: true
---

# ChatGPT 即时模式自动续推看护

## 这个 Skill 解决什么

ChatGPT 桌面客户端的「即时模式」在每轮回答结束后就停下，不会自动接下一轮。
长任务（跑数据、写代码链、做调研、连续产出）因此经常在半夜卡在半路，
需要人守着窗口敲「继续」。

本 Skill 提供一个后台看护进程：

- 锁定 ChatGPT 客户端的一个**指定会话**
- 检测「这一轮是否真的结束了」
- 判断「这一轮是否需要人类决策」
- **只在不需要人类判断时**自动发送一条「继续」
- 全程不抢用户鼠标、不占用用户键盘

---

## ⚠️ 使用前必读：适用性判断

**这个 Skill 只适用于「人类不需要判断和鉴别窗口内容」的任务。**

### 适用（可以放心开）

| 场景 | 为什么可以 |
|---|---|
| 批量跑数据、写脚本、改代码 | 路径确定，AI 自己能判断对错 |
| 连续调研、检索、整理资料 | 只需要收集，不需要取舍 |
| 按既定规格批量产出内容（文案、脚本、条目） | 标准已给定 |
| 自动化测试、构建、跑批 | 成功失败机器能自己判定 |
| 已有明确验收标准的执行链 | 每步产出会自检 |

### 不适用（开了会跑偏，必须人工）

| 场景 | 风险 |
|---|---|
| 需要你选方案、做取舍 | AI 会自己拍板，可能选错方向 |
| 需要你审批、拍板、确认 | 会越过你的决策权 |
| 涉及花钱、充值、采购 | 会产生真实费用 |
| 需要账号密码、验证码、授权 | 拿不到凭据就空转或卡死 |
| 内容需要你亲自判断质量好坏 | AI 会自我肯定，产出看着完成实则不对 |
| 需要对外发布（发消息、发邮件、上线） | 会未经审核就发出去 |
| 方向本身不清晰的任务 | 「继续」只会让它在错方向上跑得更远 |

### 关键原则

**「不需要人类判断」= 每一步的成败 AI 自己能验证，且下一步做什么不需要你选。**

如果做不到这一点，不要用本 Skill。宁可让它停在那一轮等你。

---

## 运行流程

### 第 1 步：先做适用性判断（不可跳过）

在启动看护之前，必须先判断这次任务是否适用。判断依据来自用户描述的任务内容：

- 若任务含有「选/定/拍板/决定/要不要/选哪个」这类需要人选的环节 → **不适用**
- 若任务含有「花/买/充值/付费/采购」→ **不适用**
- 若任务需要账号、密码、验证码、登录、授权 → **不适用**
- 若任务要对外发送或发布 → **不适用**
- 若验收标准需要人眼看（好不好看、对不对味、有没有说服力）→ **不适用**

**不适用时，明确告诉用户为什么**，并给出替代做法：
让人自己在 ChatGPT 里说一句「继续」，或把任务拆成「AI 做完一段 → 你验收 → 再跑下一段」。

### 第 2 步：确认目标会话

需要拿到**会话标题里的关键字**（部分匹配即可），例如 `我的长任务 - 2` → 用 `我的长任务`。

获取方式：看 ChatGPT 窗口左上角的会话标题。

若用户没说，可先跑一次 `--dry-run` 看当前锁定的是哪个会话。

### 第 3 步：先跑 dry-run 验证

```bash
python scripts/auto_continue.py --target "关键字" --dry-run
```

dry-run 只检测不发送，日志会打出：
- 当前锁定的会话标题
- 当前状态（生成中 / 空闲）
- 最后一条回复摘要
- 是否判定为「需要人类决策」

**确认判定正确后再正式启动。** 如果 dry-run 判定"需要人类决策"却仍想跑，
用 `--max-turns` 限制轮数，并告知用户风险。

#### 何时用 `--force`（无条件续推）

只有当用户**明确说**「不管什么就发继续」「一路跑到底别停」时才加 `--force`。
它会绕过「需要人类决策就停」的保护，让 AI 自问自答继续跑。

用 `--force` 前必须向用户说明：AI 在遇到需要拍板的环节时不会停下来，
会自己选一条路走下去，结果是否可用需要用户自己把关。

环境变量方式：`CICC_FORCE=1`。

### 第 4 步：正式启动

推荐用后台方式（脱离终端，关闭聊天窗口也不受影响）：

**Windows 计划任务（推荐，开机自启 + 崩溃自动重启）：**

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

目标会话通过环境变量传给主管：

```powershell
[Environment]::SetEnvironmentVariable("CICC_TARGET", "我的长任务", "User")
```

**前台快速试用（关掉窗口即停）：**

```bash
python scripts/auto_continue.py --target "关键字" --max-turns 20
```

### 第 5 步：停止

```bash
# 方式一：创建停止标记，脚本下次轮询时优雅退出
type nul > "<skill目录>\scripts\STOP"

# 方式二：停止计划任务
Stop-ScheduledTask -TaskName "ChatGptAutoContinue"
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
| `--force` | 关 | 无条件续推：本轮结束就发「继续」，不判断是否需要人类决策 |

---

## 判定逻辑（脚本内部）

### 何时算「这一轮结束了」

三个信号同时满足：

1. 窗口内**不存在**名为「停止」的按钮（= 模型不在生成）
2. 输入框为空（无残留、无占位符）
3. 连续 `stable_samples` 次采样都满足以上（默认 3 次 ≈ 6 秒）

### 何时停下（不续推）

按优先级：

| 条件 | 说明 |
|---|---|
| 最后一条回复在**问问题** | 命中问号结尾或问询信号词 |
| 最后一条回复在**等人类指示** | 「等你回复」「请确认」「需要你提供」等信号词 |
| 涉及**付费/凭据/授权** | 「需要充值」「请提供账号」等 |
| 输入框有内容 | 用户正在打字，绝不覆盖 |
| 用户正在用键盘 | 检测到修饰键按下或近期键盘活动，静默等待 |
| 会话被切走 | 连续多次判定后尝试切回；找不到目标则等待 |
| 达到上限 | 轮数或时长 |

最后一条回复通过对话区里 sr-only 的角色标记「ChatGPT 说：」定位并提取文本。

### 「需要人类决策」的信号词

问询类：`？` `请问` `是否需要` `要不要` `请确认` `需要你` `由你决定` `请选择` `请告知` `你决定`
等待类：`等你回复` `等您确认` `需要你回复` `请回复` `再继续` `我先停` `暂停在这里`
权限类：`需要付费` `需要充值` `需要登录` `需要验证码` `需要你提供`
验收类：`请你验收` `需要你验收`

（完整列表见 `scripts/auto_continue.py` 的 `NEEDS_HUMAN_PATTERNS`）

---

## 不干扰用户的设计（重要）

这一层是本 Skill 能安全在用户操作电脑时运行的前提，改动时务必保持：

| 风险 | 对策 |
|---|---|
| **Ctrl 粘滞** | 绝不用 pywinauto 的 `type_keys`（对中文会走 Ctrl 组合路径，异常时 Ctrl 不释放，用户滚轮会变成缩放网页）。改用「剪贴板 + Ctrl+V」，keydown/keyup 严格配对，且每次输入后在 `finally` 中强制释放所有修饰键 |
| **鼠标被抢走** | 点击前把指针瞬移到目标位置，操作后用 `SetCursorPos` 精确复位（实测偏差 0 像素） |
| **剪贴板被占用** | 操作前保存原内容，操作后还原 |
| **抢走输入焦点** | 检测到用户正在用键盘时完全静默；输入框有内容时放弃本轮 |
| **React 不响应** | UIA 直接设值与注入 Unicode 事件都不会触发 React，**只有剪贴板粘贴**能让发送按钮渲染出来 |

底层实现见 `scripts/win_input.py`，每个坑都有注释说明原因。

---

## 文件说明

```
chatgpt-instant-continue/
├── SKILL.md
├── scripts/
│   ├── auto_continue.py     # 主看护脚本（含判定逻辑）
│   ├── run_watchdog.py      # 后台主管：守护主脚本，崩溃/卡死自动重启
│   └── win_input.py         # 安全输入层（键盘/鼠标/剪贴板还原）
└── references/
    └── troubleshooting.md   # 故障排查与调参
```

日志写在 `scripts/logs/`：
- `auto_continue_<时间戳>.log` —— 主日志
- `watchdog_stdout.log` —— 主管日志（含重启记录）

另有 `scripts/worker_heartbeat.txt` —— **存活心跳**，每轮循环刷新一次。
日志长时间不增长时，先看这个文件的时间：它停了就是看护卡死了，
主管会在 120 秒后自动强杀重启（详见 `references/troubleshooting.md` 第 7.1 节）。

---

## 依赖

```bash
pip install pywinauto pyautogui pyperclip
```

pywinauto 用于读取窗口控件树，pyperclip 用于剪贴板。
两者都已随 WorkBuddy 环境安装。

---

## 交付时必须告诉用户

启动看护后，向用户说明：

1. **锁定了哪个会话**（把实际标题念出来）
2. **判定逻辑是什么**（一轮结束 + 不需人类决策 → 发「继续」）
3. **什么时候会停**（问问题 / 等确认 / 你在打字 / 达到上限）
4. **怎么停**（停止标记文件或停止计划任务）
5. **风险提醒**：若这个任务其实需要人类判断，明确说出来，并建议改为「分段跑 + 人工验收」
