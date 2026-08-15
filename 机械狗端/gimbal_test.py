#!/usr/bin/env python3
# ============================================
# SIYI A8 mini 云台测试程序
# 功能: 控制云台左右摆动，测试通信链路
# 依赖: siyiA8mini SDK (需放置在 Python 路径中)
# ============================================

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config

from siyiA8mini import siyisdk

# ---- 云台连接参数 ----
GIMBAL_IP   = config.GIMBAL_IP
GIMBAL_PORT = config.GIMBAL_PORT
GIMBAL_ID   = config.GIMBAL_ID


def main():
    siyi = siyisdk.SIYISDK(GIMBAL_IP, GIMBAL_PORT, GIMBAL_ID)

    try:
        print("云台开始左右摆动（Ctrl+C 停止）")
        while True:
            siyi.turn_to(70, 0)
            time.sleep(1.5)

            siyi.turn_to(-70, 0)
            time.sleep(1.5)

    except KeyboardInterrupt:
        print("\n已停止摆动")
    finally:
        siyi.close()


if __name__ == '__main__':
    main()
