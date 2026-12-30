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
# 子进程心跳文件：worker 每轮循环写一次，主管据此判断它是否还活着
HEARTBEAT = os.path.join(BASE, "worker_heartbeat.txt")
# 心跳超过这个秒数没更新，就认为 worker 挂死，重启它
# 可用 CICC_HEARTBEAT_TIMEOUT 覆盖（测试时调小，生产保持 120）
HEARTBEAT_TIMEOUT = int(os.environ.get("CICC_HEARTBEAT_TIMEOUT", "120"))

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
# BUSY 超时（秒）：ChatGPT 卡在「正在思考」超过此秒数就点停止打断，0=关闭
BUSY_TIMEOUT = os.environ.get("CICC_BUSY_TIMEOUT", "1800")
# 会话超限自动换会话：项目名 + 标题前缀（只变序号，继承项目资料）
HANDOFF_PROJECT = os.environ.get("CICC_HANDOFF_PROJECT", "")
HANDOFF_PREFIX = os.environ.get("CICC_HANDOFF_PREFIX", "")
HANDOFF_MESSAGE = os.environ.get("CICC_HANDOFF_MESSAGE", "")
# 多会话配置（JSON）：一个看护进程轮流管理多个会话
SESSIONS = os.environ.get("CICC_SESSIONS", "")


def w(msg):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = "[%s] [SUP] %s" % (ts, msg)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def ensure_panel():
    """
    保证控制面板 GUI 常驻。老板通过面板的暂停/继续按钮控制看护；
    若面板意外退出，这里用脱离进程组的方式重新拉起，避免「面板死了但
    看护还在跑，点暂停没反应」的老毛病。
    """
    try:
        import psutil
        for p in psutil.process_iter(["name", "cmdline"]):
            cl = " ".join(p.info.get("cmdline") or [])
            if "control_panel.py" in cl and (p.info.get("name") or "").lower().startswith("python"):
                return  # 面板还活着
    except Exception:
        pass
    panel = os.path.join(BASE, "control_panel.py")
    if not os.path.exists(panel):
        return
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | \
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | \
                getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen([PYW, panel], cwd=BASE, creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
        w("控制面板未运行，已重新拉起")
    except Exception as e:
        w("拉起控制面板失败: %s" % e)


def main():
    w("=" * 50)
    w("看护主管启动  python=%s" % PY)
    args = [PYW, SCRIPT,
            "--message", MESSAGE,
            "--max-turns", MAX_TURNS,
            "--max-minutes", MAX_MINUTES,
            "--poll-interval", "2",
            "--stable-samples", "3",
            "--cooldown", "10",
            "--busy-timeout", BUSY_TIMEOUT]
    if TARGET:
        args += ["--target", TARGET]
    if FORCE == "1":
        args += ["--force"]
    if os.environ.get("CICC_IGNORE_USER_INPUT", "") == "1":
        args += ["--ignore-user-input"]
    if HANDOFF_PROJECT:
        args += ["--handoff-project", HANDOFF_PROJECT]
    if HANDOFF_PREFIX:
        args += ["--handoff-prefix", HANDOFF_PREFIX]
    if HANDOFF_MESSAGE:
        args += ["--handoff-message", HANDOFF_MESSAGE]
    if SESSIONS:
        args += ["--sessions", SESSIONS]

    restarts = 0
    while True:
        if os.path.exists(STOP_FILE):
            w("检测到 STOP 文件，主管退出。")
            try:
                os.remove(STOP_FILE)
            except Exception:
                pass
            return
        # 启动新 worker 前清掉旧心跳，避免误判
        try:
            if os.path.exists(HEARTBEAT):
                os.remove(HEARTBEAT)
        except Exception:
            pass
        try:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write("\n=== worker launch %s (restart #%d) ===\n"
                        % (time.strftime("%Y-%m-%d %H:%M:%S"), restarts))
                f.flush()
                p = subprocess.Popen(args, stdout=f, stderr=subprocess.STDOUT,
                                     cwd=BASE,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            w("看护子进程已启动 pid=%s" % p.pid)
            ensure_panel()
            # 不用 p.wait() 阻塞等待，改为轮询：
            #   - 进程自然退出 → 正常重启
            #   - 心跳超时     → 判定挂死，强杀后重启
            rc = None
            launched_at = time.time()
            while True:
                rc = p.poll()
                if rc is not None:
                    break
                if os.path.exists(STOP_FILE):
                    w("检测到 STOP 文件，主动结束 worker pid=%s" % p.pid)
                    try:
                        p.terminate()
                        p.wait(timeout=5)
                    except Exception:
                        pass
                    rc = p.poll()
                    break
                # 心跳检查
                # 基准取「心跳文件 mtime」与「worker 启动时间」的较晚者。
                # 若 worker 还没写出第一个心跳（启动即卡死），心跳文件不存在，
                # 此时必须回退到启动时间，否则 age 永远算成 0，最危险的情况反而漏检。
                try:
                    hb_mtime = os.path.getmtime(HEARTBEAT)
                except Exception:
                    hb_mtime = 0.0
                base = max(hb_mtime, launched_at)
                age = time.time() - base
                if age > HEARTBEAT_TIMEOUT:
                    w("!! worker 心跳超时 %.0fs，判定挂死，强杀 pid=%s"
                      % (age, p.pid))
                    try:
                        p.kill()
                    except Exception:
                        pass
                    try:
                        p.wait(timeout=5)
                    except Exception:
                        pass
                    rc = p.poll()
                    w("worker 已被强制终止")
                    break
                time.sleep(3)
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
