# -*- coding: utf-8 -*-
"""
机载端统一配置模板（config.example.py）
------------------------------------
使用前复制为 config.py 并按你的实际设备修改：

    cp config.example.py config.py

config.py 已被 .gitignore 忽略，不会提交到公开仓库。
"""

# ---- 网络 ----
RTSP_URL = "rtsp://192.168.1.100:8554/main.264"   # RTSP 摄像头地址
MJPEG_HOST = "192.168.1.100"                       # 机械狗本机 IP（MJPEG 推流）
MJPEG_PORT = 8080
FLASK_HOST = "0.0.0.0"                             # Flask 中继监听地址
FLASK_PORT = 5000

# ---- YOLO 推理 ----
MODEL_PATH = "best.engine"     # TensorRT 引擎或 .pt 模型路径
CONF_THRES = 0.25
IMGSZ = 640
DEVICE = 0                     # 0=GPU
MAX_FPS = 20
JPEG_QUALITY = 60
STREAM_FPS = 15

# YOLO 推理进程使用的 Python 解释器（需已安装 torch / ultralytics）
# 留空则使用 supervisor 当前解释器（sys.executable）
YOLO_PYTHON = ""   # 例: "/home/YOUR_USERNAME/anaconda3/envs/tomato/bin/python"

# ---- 云台 SIYI A8 mini ----
GIMBAL_IP = "192.168.1.100"
GIMBAL_PORT = 37260
GIMBAL_ID = 1024

# ---- 升降电机 ----
SERIAL_PORT = "/dev/ttyUSB0"

# ---- 任务命令（远程控制端按 task_id 触发，由 server.py 执行）----
# 占位符：{root} = server.py 所在目录；{python} = YOLO_PYTHON 或 sys.executable
TASKS = {
    "task1": {
        "title": "YOLO 检测 + MJPEG 推流",
        "cmd": "{python} {root}/yolo_detection.py",
    },
    "task3": {
        "title": "升降电机控制",
        "cmd": "python3 {root}/lift_control.py",
    },
    "task4": {
        "title": "云台控制",
        "cmd": "bash -c 'export DISPLAY=:0 && python3 {root}/gimbal_test.py'",
    },
}
