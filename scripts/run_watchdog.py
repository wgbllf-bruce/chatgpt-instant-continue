# -*- coding: utf-8 -*-
"""
run_watchdog.py —— 看护主管（supervisor）

职责：
  1) 用 pythonw 无窗口方式常驻，脱离启动它的终端/会话
  2) 拉起 auto_continue.py 并守护它：意外退出（非主动停止）时自动拉起
  3) 统一写日志，便于事后排查

注意：必须以「独立进程」方式启动（计划任务 / 登录启动项），
      直接从交互式终端跑，父进程退出时子进程会被连带杀掉。
"""

import os
import sys
import time
import subprocess
import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(BASE, "auto_continue.py")
LOG = os.path.join(BASE, "watchdog_stdout.log")
STOP_FILE = os.path.join(BASE, "STOP")

PY = sys.executable
PYW = os.path.join(os.path.dirname(PY), "pythonw.exe")
if not os.path.exists(PYW):
    PYW = PY

# 默认参数：锁定会话由调用方通过环境变量覆盖
TARGET = os.environ.get("CICC_TARGET", "")
MESSAGE = os.environ.get("CICC_MESSAGE", "继续")
MAX_TURNS = os.environ.get("CICC_MAX_TURNS", "0")
MAX_MINUTES = os.environ.get("CICC_MAX_MINUTES", "0")
# 无条件续推模式：设为 1 时，本轮结束就发「继续」，不判断是否需要人类决策
FORCE = os.environ.get("CICC_FORCE", "0")


def w(msg):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = "[%s] [SUP] %s" % (ts, msg)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def main():
    w("=" * 50)
    w("看护主管启动  python=%s" % PY)
    args = [PYW, SCRIPT,
            "--message", MESSAGE,
            "--max-turns", MAX_TURNS,
            "--max-minutes", MAX_MINUTES,
            "--poll-interval", "2",
            "--stable-samples", "3",
            "--cooldown", "10"]
    if TARGET:
        args += ["--target", TARGET]
    if FORCE == "1":
        args += ["--force"]

    restarts = 0
    while True:
        if os.path.exists(STOP_FILE):
            w("检测到 STOP 文件，主管退出。")
            try:
                os.remove(STOP_FILE)
            except Exception:
                pass
            return
        try:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write("\n=== worker launch %s (restart #%d) ===\n"
                        % (time.strftime("%Y-%m-%d %H:%M:%S"), restarts))
                f.flush()
                p = subprocess.Popen(args, stdout=f, stderr=subprocess.STDOUT,
                                     cwd=BASE,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            w("看护子进程已启动 pid=%s" % p.pid)
            rc = p.wait()
            w("看护子进程退出，退出码=%s" % rc)
        except Exception as e:
            w("拉起失败: %s" % e)
            time.sleep(10)
            continue

        if os.path.exists(STOP_FILE):
            w("退出由 STOP 触发，主管结束。")
            return
        restarts += 1
        if restarts > 500:
            w("重启次数过多，主管退出。")
            return
        wait = min(60, 5 * restarts)
        w("%d 秒后重新拉起看护..." % wait)
        time.sleep(wait)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        w("主管被中断。")
    except Exception:
        import traceback
        w("主管异常:\n" + traceback.format_exc())
