# -*- coding: utf-8 -*-
"""
launch_watchdog.py —— 按 watchdog_config.json 里的环境变量启动看护主管（脱离终端）。

用法：
    python launch_watchdog.py            # 读同目录 watchdog_config.json 启动
    python launch_watchdog.py --show     # 只看配置，不启动

配置项（全部是可选的 CICC_* 环境变量，原样传给 run_watchdog.py）：
    CICC_TARGET / CICC_MESSAGE / CICC_FORCE / CICC_IGNORE_USER_INPUT
    CICC_HANDOFF_PROJECT / CICC_HANDOFF_PREFIX / CICC_HANDOFF_MESSAGE
"""
import os
import sys
import json
import subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(BASE, "watchdog_config.json")
RUN = os.path.join(BASE, "run_watchdog.py")


def main():
    if not os.path.exists(CFG):
        print("缺少配置文件: %s" % CFG)
        return 1
    with open(CFG, encoding="utf-8") as f:
        cfg = json.load(f)
    if "--show" in sys.argv:
        for k, v in cfg.items():
            print("%s = %s" % (k, (str(v)[:120] + ("…" if len(str(v)) > 120 else ""))))
        return 0
    # 已有看护在跑就不重复拉起
    try:
        import psutil
        for p in psutil.process_iter(["cmdline"]):
            cl = " ".join(p.info.get("cmdline") or [])
            if "run_watchdog.py" in cl:
                print("已有看护在运行 pid=%s，先停止再启动" % p.pid)
                return 0
    except Exception:
        pass
    # 先清掉当前 shell 里可能残留的旧 CICC_* 变量（否则会串进多会话模式）
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CICC_")}
    env.update({str(k): str(v) for k, v in cfg.items()})
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = py
    flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
             | getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    p = subprocess.Popen([pyw, RUN], cwd=BASE, env=env, creationflags=flags,
                         stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True)
    print("已启动看护主管 pid=%s" % p.pid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
