#!/bin/bash
# ============================================================
# 农业AI机器人 · 机载端自启动脚本 (零 ROS)
#
# 用法:
#   bash auto_start.sh          → supervisor 统一管理 (推荐)
#   bash auto_start.sh manual   → 手动依次启动 (调试用)
# ============================================================

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE="${1:-auto}"

if [ "$MODE" = "manual" ]; then
    echo "========== 手动模式 =========="
    echo "[1/1] 启动 Flask 中继 (server.py)"
    python3 "$DIR/server.py" &
    sleep 1
    wait
else
    echo "========== supervisor 管理模式 =========="
    python3 "$DIR/supervisor.py"
fi
