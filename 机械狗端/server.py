#!/usr/bin/env python3
# ============================================
# Flask 控制中继服务器 (本地 subprocess 版)
#   去掉 paramiko SSH，直接用 subprocess 在本地
#   执行命令，由 supervisor 管理本进程生命周期
# ============================================

import os
import sys
import time
import select
import threading
import json
import subprocess
import signal

from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_sock import Sock

# 加载统一配置（与脚本同目录的 config.py）
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import config

try:
    os.nice(5)
except PermissionError:
    pass

app = Flask(__name__)
CORS(app)
sock = Sock(app)


class RobotState:
    connected = True          # 本地模式始终就绪
    active_workers = {}
    ws_clients = []


state = RobotState()


def broadcast_log(task_id, msg):
    packet = json.dumps({"task": task_id, "log": msg})
    dead = []
    for ws in state.ws_clients:
        try:
            ws.send(packet)
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in state.ws_clients:
            state.ws_clients.remove(ws)


def read_output(worker):
    """读子进程输出线程，select 阻塞等待"""
    while worker.running:
        try:
            readable, _, _ = select.select([worker._fd], [], [], 0.5)
            if worker._fd in readable:
                data = os.read(worker._fd, 4096)
                if data:
                    broadcast_log(worker.task_id,
                                  data.decode('utf-8', errors='ignore'))
                else:
                    break
        except Exception:
            break


class LocalWorker(threading.Thread):
    def __init__(self, task_id, cmd):
        super().__init__()
        self.task_id = task_id
        self.cmd = cmd
        self.running = True
        self._proc = None
        self._fd = None
        self._reader = None

    def run(self):
        try:
            broadcast_log(self.task_id, f"\n[{self.task_id}] >>> 启动...\n")

            self._proc = subprocess.Popen(
                self.cmd,
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                preexec_fn=os.setsid,
                cwd=ROOT,
            )
            self._fd = self._proc.stdout.fileno()

            # 启动读输出线程
            self._reader = threading.Thread(
                target=read_output, args=(self,), daemon=True
            )
            self._reader.start()

            # 等待进程结束
            self._proc.wait()

        except Exception as e:
            broadcast_log(self.task_id, f"\n[{self.task_id}] 错误: {e}\n")

        broadcast_log(self.task_id, f"\n[{self.task_id}] >>> 任务已停止。\n")
        if self.task_id in state.active_workers:
            del state.active_workers[self.task_id]

    def stop(self):
        self.running = False
        if self._proc and self._proc.poll() is None:
            try:
                # 杀掉整个进程组（包括子进程的子进程）
                os.killpg(os.getpgid(self._proc.pid), signal.SIGTERM)
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
                    self._proc.wait(timeout=2)
                except Exception:
                    pass


# ---- API ----

@app.route('/api/status', methods=['GET'])
def get_status():
    return jsonify({
        "connected": state.connected,
        "active_tasks": list(state.active_workers.keys())
    })


@app.route('/api/connect', methods=['POST'])
def connect():
    """保留接口兼容性 — 本地模式无需连接"""
    state.connected = True
    broadcast_log("system", ">>> 本地中继就绪。\n")
    return jsonify({"status": "success"})


@app.route('/api/disconnect', methods=['POST'])
def disconnect():
    """停止所有任务"""
    for worker in list(state.active_workers.values()):
        worker.stop()
    broadcast_log("system", ">>> 所有任务已停止。\n")
    return jsonify({"status": "success"})


@app.route('/api/start_task', methods=['POST'])
def start_task():
    task_id = request.json.get('task_id')
    cmd = request.json.get('cmd')

    # 未显式传 cmd 时，按 task_id 从 config.TASKS 解析命令
    if cmd is None and task_id in config.TASKS:
        python_bin = config.YOLO_PYTHON or sys.executable
        cmd = config.TASKS[task_id]["cmd"].format(
            root=ROOT, python=python_bin
        )
    if not cmd:
        return jsonify({"status": "error", "msg": "未知任务或缺少命令"})

    if task_id in state.active_workers:
        return jsonify({"status": "running"})

    worker = LocalWorker(task_id, cmd)
    state.active_workers[task_id] = worker
    worker.start()
    return jsonify({"status": "success"})


@app.route('/api/stop_task', methods=['POST'])
def stop_task():
    task_id = request.json.get('task_id')
    if task_id in state.active_workers:
        state.active_workers[task_id].stop()
    return jsonify({"status": "success"})


@sock.route('/ws/logs')
def ws_logs(ws):
    state.ws_clients.append(ws)
    try:
        while True:
            ws.receive()
    except Exception:
        if ws in state.ws_clients:
            state.ws_clients.remove(ws)


if __name__ == '__main__':
    print("=" * 45)
    print("  农业AI机器人 · 控制中继服务器 (本地模式)")
    print(f"  监听: {config.FLASK_HOST}:{config.FLASK_PORT}")
    print("=" * 45)
    app.run(host=config.FLASK_HOST, port=config.FLASK_PORT)
