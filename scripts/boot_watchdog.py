# -*- coding: utf-8 -*-
"""
boot_watchdog.py —— 从 watchdog_config.json 读取配置，设置 CICC_* 环境变量后
直接进入 run_watchdog.py 主流程（单进程，无窗口）。

用于被 WMI / 计划任务等「外部守护」方式拉起，避免交互终端退出时连带被杀。
"""
import os
import sys
import json
import runpy

BASE = os.path.dirname(os.path.abspath(__file__))


def main():
    # 清掉残留的旧 CICC_*（防止串入旧多会话配置）
    for k in [k for k in os.environ if k.upper().startswith("CICC_")]:
        os.environ.pop(k, None)
    with open(os.path.join(BASE, "watchdog_config.json"), encoding="utf-8") as f:
        for k, v in json.load(f).items():
            os.environ[str(k)] = str(v)
    runpy.run_path(os.path.join(BASE, "run_watchdog.py"), run_name="__main__")


if __name__ == "__main__":
    main()
