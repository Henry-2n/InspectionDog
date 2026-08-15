#!/usr/bin/env python3
# ============================================================
# 统一进程管理器 (零 ROS 版)
#
#   管理 4 个独立子进程，互不依赖:
#     1. yolo_detection.py  — 采集+YOLO+MJPEG推流 (最高优先级)
#     2. server.py          — Flask SSH 中继
#     3. lift_control.py    — 升降电机控制 (最低优先级)
#     4. gimbal_test.py     — 云台左右摆动测试
#
#   功能:
#     - CPU 优先级分配 (YOLO > Server > Motor)
#     - 异常退出自动重启 (仅 YOLO 和 Server)
#     - Ctrl+C 优雅关闭全部子进程
#     - 间隔启动避免瞬时 CPU 尖峰
# ============================================================

import os
import sys
import time
import signal
import subprocess

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import config

yolo_python = config.YOLO_PYTHON or sys.executable

# ---- 子进程定义 ----
PROCS = [
    {
        "name": "YOLO + MJPEG",
        "cmd": [yolo_python, os.path.join(ROOT, "yolo_detection.py")],
        "nice": -10,           # 最高优先级, GPU 推理不受打扰
        "auto_restart": True,
        "restart_delay": 3.0,
    },
    {
        "name": "Flask 中继",
        "cmd": [sys.executable, os.path.join(ROOT, "server.py")],
        "nice": 5,
        "auto_restart": True,
        "restart_delay": 2.0,
    },
    {
        "name": "升降电机",
        "cmd": [sys.executable, os.path.join(ROOT, "lift_control.py")],
        "nice": 10,            # 最低优先级, 秒级动作不影响 YOLO
        "auto_restart": False,
        "restart_delay": 2.0,
    },
    {
        "name": "云台控制",
        "cmd": [sys.executable, os.path.join(ROOT, "gimbal_test.py")],
        "nice": 5,
        "auto_restart": False,
        "restart_delay": 2.0,
    },
]

children = {}


def preexec_fn(nice_val):
    """设置子进程 nice 值 (Linux only, 负数需 root)"""
    def _fn():
        try:
            os.nice(nice_val)
        except PermissionError:
            pass
    return _fn


def start_proc(proc):
    """启动单个子进程"""
    nice = proc.get("nice", 0)
    use_shell = proc.get("shell", False)

    p = subprocess.Popen(
        proc["cmd"],
        cwd=ROOT,
        shell=use_shell,
        preexec_fn=preexec_fn(nice) if nice != 0 else None,
    )
    children[proc["name"]] = p
    print(f"[supervisor] 启动 [{proc['name']}]  PID={p.pid}  nice={nice}")
    return p


def stop_proc(name, p, graceful=True):
    """停止单个子进程"""
    if p is None or p.poll() is not None:
        return
    print(f"[supervisor] 停止 [{name}]...")
    if graceful:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            print(f"[supervisor] [{name}] 未响应, force kill")
            p.kill()
            p.wait()
    else:
        p.kill()
        p.wait()
    print(f"[supervisor] [{name}] 已退出")


def shutdown(sig=None, frame=None):
    """优雅关闭: 按优先级从低到高终止"""
    print("\n[supervisor] 收到退出信号, 关闭所有子进程...")

    # 先停云台, 再停电机, 再停 Flask, 最后停 YOLO
    order = ["云台控制", "升降电机", "Flask 中继", "YOLO + MJPEG"]
    for name in order:
        if name in children:
            stop_proc(name, children[name])

    sys.exit(0)


def main():
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    print("=" * 55)
    print("  农业AI机器人 · 进程管理器 (零 ROS)")
    print("=" * 55)
    print("  管理 4 个进程: YOLO+MJPEG | Flask中继 | 升降电机 | 云台控制")
    print("=" * 55)

    # 间隔启动
    for proc in PROCS:
        p = start_proc(proc)
        time.sleep(1.5)

    print(f"\n[supervisor] 全部就绪 ({len(children)} 进程)")
    print("[supervisor] 按 Ctrl+C 优雅关闭\n")

    # ---- 监控循环 ----
    while True:
        for proc in PROCS:
            name = proc["name"]
            p = children.get(name)
            if p is None:
                continue

            ret = p.poll()
            if ret is not None:
                print(f"[supervisor] [{name}] 退出 (code={ret})")
                if proc.get("auto_restart", False):
                    delay = proc.get("restart_delay", 2.0)
                    print(f"[supervisor] [{name}] {delay}s 后自动重启...")
                    time.sleep(delay)
                    start_proc(proc)
                else:
                    del children[name]

        time.sleep(2.0)


if __name__ == "__main__":
    main()
