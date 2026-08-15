#!/usr/bin/env python3
# ============================================
# 升降电机控制程序 (优化版)
#   - threading.Event 替代忙等轮询，零 CPU 等待
#   - 低进程优先级 (nice 10)，不影响 YOLO 推理
# ============================================

import os
import sys
import time
import threading
import serial

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config

try:
    os.nice(10)  # 低优先级，让出 CPU 给 YOLO
except PermissionError:
    pass

# ---- 硬件配置 ----
SERIAL_PORT = config.SERIAL_PORT

# USB-TTL 电平定义（低电平有效）
PIN_HIGH = False
PIN_LOW  = True

# ---- 全局状态 ----
_STOP_EVENT = threading.Event()
_EXIT_EVENT = threading.Event()
ser = None


def motor_stop():
    if ser and ser.is_open:
        ser.dtr = PIN_LOW
        ser.rts = PIN_LOW


def motor_down():
    if ser and ser.is_open:
        ser.dtr = PIN_HIGH
        ser.rts = PIN_LOW


def motor_up():
    if ser and ser.is_open:
        ser.dtr = PIN_LOW
        ser.rts = PIN_HIGH


def interruptible_sleep(seconds):
    """Event.wait 阻塞等待，零 CPU 占用，可被 stop/exit 瞬间唤醒"""
    return not _STOP_EVENT.wait(timeout=seconds) and not _EXIT_EVENT.is_set()


def motor_control_thread():
    """升降状态机：上→停→下→停→循环"""
    while not _EXIT_EVENT.is_set():
        if not _STOP_EVENT.is_set():
            motor_up()
            if not interruptible_sleep(1.8):
                motor_stop()
                continue

            motor_stop()
            if not interruptible_sleep(3.0):
                continue

            motor_down()
            if not interruptible_sleep(1.8):
                motor_stop()
                continue

            motor_stop()
            if not interruptible_sleep(3.0):
                continue
        else:
            motor_stop()
            _STOP_EVENT.wait(timeout=0.5)


def main():
    global ser

    print("=" * 45)
    print("  Jetson DTR/RTS 直驱 L298N 升降控制")
    print("=" * 45)

    try:
        ser = serial.Serial(port=SERIAL_PORT, baudrate=115200, timeout=1)
        if ser.is_open:
            print(f"[OK] 串口已连接: {SERIAL_PORT}")
            motor_stop()
    except Exception as e:
        print(f"[FAIL] 串口打开失败: {e}")
        sys.exit(1)

    t = threading.Thread(target=motor_control_thread, daemon=True)
    t.start()

    print("\n[*] 电机自动运行中，按 Ctrl+C 停止\n")

    try:
        while not _EXIT_EVENT.is_set():
            _EXIT_EVENT.wait(timeout=1.0)
    except KeyboardInterrupt:
        print("\n[*] 收到停止信号...")
    finally:
        _EXIT_EVENT.set()
        _STOP_EVENT.set()
        t.join(timeout=2.0)
        motor_stop()
        if ser and ser.is_open:
            ser.close()
        print("[*] 退出完成。")


if __name__ == '__main__':
    main()
