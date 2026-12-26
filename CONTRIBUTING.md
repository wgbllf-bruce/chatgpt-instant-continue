# 贡献指南

感谢参与。这个 Skill 的核心价值在于**不干扰用户**和**知道什么时候该停**，改动时请特别小心这两点。

## 开发环境

```bash
pip install pywinauto pyperclip
```

本地自测（CI 跑的就是这三项）：

```bash
# 语法检查
python -c "import ast;[ast.parse(open(f,encoding='utf-8').read()) for f in ['scripts/auto_continue.py','scripts/win_input.py','scripts/run_watchdog.py']];print('OK')"

# 判定逻辑自测
python -c "
import sys, os
sys.path.insert(0, 'scripts')
src = open('scripts/auto_continue.py', encoding='utf-8').read()
ns = {'__name__':'t','__file__':os.path.abspath('scripts/auto_continue.py')}
exec(compile(src.replace('if __name__ == \"__main__\":','if False:'),'a.py','exec'), ns)
f = ns['needs_human_decision']
cases = [('本轮完成。',False),('请问你希望用A还是B？',True),('本轮不需要你确认。',False)]
assert not [t for t,e in cases if f(t)[0]!=e]
print('PASS')
"
```

## 🚨 两条不能碰的红线

### 1. 绝不要引入 `type_keys` / `pywinauto.keyboard.send_keys`

pywinauto 的 `type_keys()` 给中文输入时走 Ctrl 组合路径（模拟 IME 选词），
一旦中途异常，**Ctrl 的 keyup 不会发出**，会粘在用户的键盘上。

用户侧表现：之后所有操作都像按着 Ctrl —— 鼠标滚轮变成缩放网页、点击行为全乱。

**正确做法**：用 `win_input.paste_text()`（剪贴板 + Ctrl+V）。
它保证 keydown/keyup 严格配对，且在 `finally` 中强制释放所有修饰键。

```python
# ❌ 禁止
edit.type_keys("继续")

# ✅ 正确
win_input.paste_text("继续")
```

### 2. 不要在输入层里单独用 `set_edit_text` 或 SendInput Unicode

React 只认真实粘贴。UIA 直接设值、SendInput 注入 Unicode 事件，
**发送按钮都不会渲染**，消息发不出去。

`auto_continue.py` 的 `_send_core()` 是唯一正确的写入路径，别绕过它。

## 改判定逻辑

「需要人类决策」的判定在 `auto_continue.py` 的 `needs_human_decision()`。

改动时注意：

- 命中 `NEEDS_HUMAN_PATTERNS` 里的词 → 判定为需要人，停
- 命中 `NEGATION_MARKERS` 里的否定表述（如「不需要你确认」）→ 先剔除再匹配，
  否则「本轮不需要你确认」会被「需要你」误伤
- 回复以问号结尾 → 判定为需要人，停

加新词条时，请同时在 `SKILL.md` 的信号词列表里补上，并加测试用例。

## 保持「零干扰」

| 约束 | 位置 |
|---|---|
| 鼠标指针操作后必须精确复位 | `auto_continue.py` 的 `send_message()` → `restore()` |
| 剪贴板操作前后必须保存/还原 | 同上 |
| 异常路径也必须释放修饰键 | `win_input.py` 的 `release_modifiers()` |
| 用户正在用键盘时完全不动作 | `auto_continue.py` 的 `user_using_keyboard()` 检查 |

改完后请实测：操作前后鼠标坐标应完全一致（偏差 0 像素）。

## 提 PR 前检查

- [ ] 本地三项自测通过
- [ ] 没引入 `type_keys` / `send_keys`
- [ ] 新增的判定词条有对应测试用例，且在 `SKILL.md` 里同步
- [ ] 没包含任何本地路径、用户名或个人信息
- [ ] `README.md` 与实际行为一致
