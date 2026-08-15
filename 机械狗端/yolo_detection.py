#!/usr/bin/env python3
# ============================================================
# YOLO 实时检测 + 内置 MJPEG 推流 (零 ROS 依赖版)
#
#  数据流: RTSP摄像头 → 采集线程(零拷贝) → YOLO推理
#          → 按需标注 → JPEG编码 → MJPEG HTTP推流
#
#  全部在一个进程内完成，省去:
#    - roscore        (~200MB RAM, 1 进程)
#    - cv_bridge       (图像→ROS消息 编解码)
#    - web_video_server (ROS消息→MJPEG 转码)
#    - ROS 序列化/反序列化 (2 次多余拷贝)
#
#  对外接口:
#    http://<IP>:8080/stream     MJPEG 视频流 (浏览器 img 标签直接使用)
#    http://<IP>:8080/snapshot   单帧 JPEG 快照
#    http://<IP>:8080/stats      实时统计 JSON
#
#  配置项: 见本文件顶部 CONFIG 字典
# ============================================================

import os
import sys
import time
import json
import socket
import threading
import select
from http.server import HTTPServer, BaseHTTPRequestHandler

import cv2
from ultralytics import YOLO


# ============================================================
# 配置 —— 从 config.py 统一读取
# ============================================================
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config as _cfg

CONFIG = {
    "rtsp_url": _cfg.RTSP_URL,
    "mjpeg_host": _cfg.MJPEG_HOST,
    "mjpeg_port": _cfg.MJPEG_PORT,
    "model_path": _cfg.MODEL_PATH,
    "conf_thres": _cfg.CONF_THRES,
    "imgsz": _cfg.IMGSZ,
    "device": _cfg.DEVICE,
    "max_fps": _cfg.MAX_FPS,
    "jpeg_quality": _cfg.JPEG_QUALITY,
    "stream_fps": _cfg.STREAM_FPS,
}


# ============================================================
# 进程优先级
# ============================================================
try:
    os.nice(-10)
except PermissionError:
    pass


# ============================================================
# 颜色表 (BGR)
# ============================================================
COLORS = [
    (56, 56, 255), (151, 157, 255), (31, 112, 255),
    (29, 178, 255), (49, 210, 207), (10, 249, 72),
    (23, 204, 146), (134, 219, 61), (52, 147, 26),
]


# ============================================================
# RTSP 采集线程
# ============================================================
class RTSPCapture:
    """
    后台线程持续从 RTSP 拉流。
    使用 threading.Lock 做帧引用交换，不拷贝像素数据，
    主线程取帧时只是在 Lock 保护下拿走引用。
    """

    def __init__(self, rtsp_url):
        self.rtsp_url = rtsp_url

        # 强制 TCP 传输 + 最小缓冲，降低首帧延迟和花屏概率
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
            "rtsp_transport;tcp|fflags;nobuffer|"
            "analyzeduration;1000000|probesize;1000000|stimeout;3000000"
        )

        self._cap = cv2.VideoCapture(self.rtsp_url, cv2.CAP_FFMPEG)
        self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)   # FFmpeg 内部只缓冲 1 帧

        self._lock = threading.Lock()
        self._frame = None      # 最新帧引用 (BGR numpy array)
        self._ready = False     # 是否有可用帧
        self._running = True

        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        """采集线程主循环"""
        while self._running:
            if not self._cap.isOpened():
                time.sleep(0.2)
                continue

            ret, frame = self._cap.read()
            if ret and frame is not None:
                with self._lock:
                    self._frame = frame    # 引用赋值，零拷贝
                    self._ready = True
            else:
                # 读不到帧时短暂休眠，避免空转
                time.sleep(0.005)

    def get(self):
        """
        主线程调用：获取最新帧引用。
        返回 (ok, frame)。调用方不要修改 frame 内容。
        """
        with self._lock:
            if not self._ready or self._frame is None:
                return False, None
            return True, self._frame

    def release(self):
        self._running = False
        if self._thread.is_alive():
            self._thread.join(timeout=1.5)
        if self._cap.isOpened():
            self._cap.release()

    def reconnect(self):
        """断流重连"""
        self._cap.release()
        time.sleep(1)
        self._cap = cv2.VideoCapture(self.rtsp_url, cv2.CAP_FFMPEG)
        self._cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        with self._lock:
            self._ready = False
            self._frame = None


# ============================================================
# MJPEG 帧缓冲 (线程安全)
# ============================================================
class MJPEGBuffer:
    """
    存储最新一帧的 JPEG 字节。
    YOLO 主线程调用 update() 写入，
    HTTP 线程调用 get() 读取。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._jpeg = None
        self._frame_id = 0

    def update(self, jpeg_bytes):
        with self._lock:
            self._jpeg = jpeg_bytes
            self._frame_id += 1

    def get(self):
        with self._lock:
            return self._jpeg, self._frame_id


# ============================================================
# MJPEG HTTP 服务
# ============================================================
class MJPEGRequestHandler(BaseHTTPRequestHandler):
    """
    极简 HTTP 处理器，只支持三个路由:
      GET /stream    → multipart/x-mixed-replace MJPEG 流
      GET /snapshot  → 单张 JPEG
      GET /stats     → JSON 统计信息
    """

    # 类变量，由服务器在启动前注入
    mjpeg_buffer = None   # MJPEGBuffer 实例
    stats_dict = {}       # 统计信息 dict

    def log_message(self, format, *args):
        """抑制 HTTP 访问日志，减少控制台噪音"""
        pass

    def do_GET(self):
        if self.path == "/stream":
            self._handle_stream()
        elif self.path == "/snapshot":
            self._handle_snapshot()
        elif self.path == "/stats":
            self._handle_stats()
        else:
            # 根路径或未知路径 → 302 跳转到 /stream
            self.send_response(302)
            self.send_header("Location", "/stream")
            self.end_headers()

    def _handle_stream(self):
        """
        MJPEG 推流: 持续发送 multipart 响应，
        客户端断开连接时自动退出。
        """
        self.send_response(200)
        self.send_header("Content-Type",
                         "multipart/x-mixed-replace; boundary=FRAME")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        last_id = -1
        try:
            while True:
                jpeg, fid = self.mjpeg_buffer.get()

                # 等到有新帧才发送，避免重复推同一帧
                if jpeg is None or fid == last_id:
                    time.sleep(0.01)
                    continue

                last_id = fid
                self.wfile.write(b"--FRAME\r\n")
                self.wfile.write(b"Content-Type: image/jpeg\r\n")
                self.wfile.write(
                    f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
                )
                self.wfile.write(jpeg)
                self.wfile.write(b"\r\n")

                # 限速，接近目标推流帧率
                time.sleep(1.0 / CONFIG["stream_fps"])
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 客户端断开，正常退出
            pass

    def _handle_snapshot(self):
        """返回当前最新帧的单张 JPEG"""
        jpeg, _ = self.mjpeg_buffer.get()
        if jpeg is None:
            self.send_response(503)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"no frame available yet")
            return

        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(jpeg)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(jpeg)

    def _handle_stats(self):
        """返回 JSON 格式的实时统计"""
        body = json.dumps(self.stats_dict, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)


class MJPEGServer(threading.Thread):
    """
    MJPEG HTTP 服务线程。
    基于 Python 标准库 http.server，零第三方依赖。
    """

    def __init__(self, host, port, mjpeg_buffer, stats_dict):
        super().__init__(daemon=True)
        self.host = host
        self.port = port
        self._buffer = mjpeg_buffer
        self._stats = stats_dict

    def run(self):
        # 注入类变量
        MJPEGRequestHandler.mjpeg_buffer = self._buffer
        MJPEGRequestHandler.stats_dict = self._stats

        self._httpd = HTTPServer((self.host, self.port), MJPEGRequestHandler)
        print(f"[MJPEG] HTTP 服务已启动 → http://{self.host}:{self.port}/stream")
        self._httpd.serve_forever()

    def stop(self):
        if hasattr(self, '_httpd'):
            self._httpd.shutdown()


# ============================================================
# 主程序: YOLO 检测 + MJPEG 推流
# ============================================================
class YoloMJPEGApp:
    def __init__(self):
        # ---- 模型 ----
        print(f"[YOLO] 加载模型: {CONFIG['model_path']}")
        t0 = time.time()
        self.model = YOLO(CONFIG["model_path"])
        self.names = self.model.names
        print(f"[YOLO] 模型加载完成 ({time.time() - t0:.1f}s), "
              f"类别数={len(self.names)}")

        # ---- RTSP 采集 ----
        print(f"[RTSP] 连接: {CONFIG['rtsp_url']}")
        self.capture = RTSPCapture(CONFIG["rtsp_url"])

        # ---- MJPEG 缓冲 ----
        self.mjpeg_buffer = MJPEGBuffer()

        # ---- 统计 ----
        self.stats = {
            "fps": 0.0,
            "detections": 0,
            "frame_count": 0,
            "uptime_sec": 0,
            "model": CONFIG["model_path"],
            "imgsz": CONFIG["imgsz"],
            "conf_thres": CONFIG["conf_thres"],
        }
        self._fps_timer = time.time()
        self._fps_counter = 0

        # ---- MJPEG HTTP 服务 ----
        self.mjpeg_server = MJPEGServer(
            CONFIG["mjpeg_host"],
            CONFIG["mjpeg_port"],
            self.mjpeg_buffer,
            self.stats,
        )
        self.mjpeg_server.start()

        self._start_time = time.time()

    def run(self):
        """主循环: 取帧 → 推理 → 标注 → 编码 → 更新缓冲"""
        interval = 1.0 / CONFIG["max_fps"]

        print(f"[YOLO] 推理循环启动 (max_fps={CONFIG['max_fps']}, "
              f"imgsz={CONFIG['imgsz']})")
        print("-" * 60)

        try:
            while True:
                loop_start = time.time()

                # 1) 取帧
                ok, frame = self.capture.get()
                if not ok or frame is None:
                    time.sleep(0.1)
                    continue

                # 2) YOLO 推理
                results = self.model(
                    frame,
                    imgsz=CONFIG["imgsz"],
                    conf=CONFIG["conf_thres"],
                    device=CONFIG["device"],
                    verbose=False,
                )

                # 3) 按需标注: 有检出才拷贝帧画框，无检出直接用原帧
                boxes = results[0].boxes
                det_count = 0

                if boxes is not None and len(boxes) > 0:
                    annotated = frame.copy()
                    for box in boxes:
                        cls_id = int(box.cls[0])
                        conf_val = float(box.conf[0])
                        x1, y1, x2, y2 = map(int, box.xyxy[0])

                        label = f"{self.names[cls_id]} {conf_val:.2f}"
                        color = COLORS[cls_id % len(COLORS)]

                        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
                        cv2.putText(annotated, label, (x1, y1 - 5),
                                    cv2.FONT_HERSHEY_SIMPLEX,
                                    0.6, (255, 255, 255), 2)
                        det_count += 1
                else:
                    annotated = frame      # 零拷贝，直接引用原帧

                # 4) JPEG 编码
                ret, jpeg = cv2.imencode(".jpg", annotated,
                                         [cv2.IMWRITE_JPEG_QUALITY,
                                          CONFIG["jpeg_quality"]])
                if ret:
                    self.mjpeg_buffer.update(jpeg.tobytes())

                # 5) 更新统计
                self._fps_counter += 1
                self.stats["detections"] = det_count
                self.stats["frame_count"] = self._fps_counter
                self.stats["uptime_sec"] = int(time.time() - self._start_time)

                # 每秒更新一次 FPS 读数
                now = time.time()
                elapsed = now - self._fps_timer
                if elapsed >= 1.0:
                    self.stats["fps"] = round(
                        self._fps_counter / elapsed, 1
                    )
                    self._fps_counter = 0
                    self._fps_timer = now

                    # 打印实时统计（每 10 秒一次，减少刷屏）
                    if self.stats["frame_count"] % (CONFIG["max_fps"] * 10) < CONFIG["max_fps"]:
                        print(
                            f"[YOLO] FPS={self.stats['fps']:.1f}  "
                            f"检测数={det_count}  "
                            f"总帧={self.stats['frame_count']}  "
                            f"运行={self.stats['uptime_sec']}s"
                        )

                # 6) 帧率控制
                elapsed = time.time() - loop_start
                if elapsed < interval:
                    time.sleep(interval - elapsed)

        except KeyboardInterrupt:
            print("\n[YOLO] 收到 Ctrl+C，正在停止...")
        finally:
            self.shutdown()

    def shutdown(self):
        print("[YOLO] 关闭 MJPEG 服务...")
        self.mjpeg_server.stop()
        print("[YOLO] 释放 RTSP...")
        self.capture.release()
        print("[YOLO] 退出完成。")


# ============================================================
# 入口
# ============================================================
if __name__ == "__main__":
    print("=" * 60)
    print("  YOLO 实时检测 + MJPEG 推流 (零 ROS 依赖)")
    print("=" * 60)
    print(f"  RTSP: {CONFIG['rtsp_url']}")
    print(f"  MJPEG: http://{CONFIG['mjpeg_host']}:{CONFIG['mjpeg_port']}/stream")
    print(f"  模型: {CONFIG['model_path']}  |  "
          f"推理 {CONFIG['max_fps']}fps  |  "
          f"尺寸 {CONFIG['imgsz']}")
    print("=" * 60)

    app = YoloMJPEGApp()
    app.run()
