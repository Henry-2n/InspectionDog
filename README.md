# 巡检机械狗项目（农业 AI 机器人）

基于 Jetson 的边缘计算巡检机器人，面向智慧果园场景。机械狗搭载 RTSP 摄像头、SIYI 云台和升降电机，运行 YOLO 目标检测，通过 MJPEG 视频流把现场画面实时回传，并提供 Web 控制台远程监控与调度各节点。

项目分两部分：

- **机载端（`机械狗端/`）**：运行在 Jetson / Linux 上，负责采集、检测、推流与执行机构控制。
- **远程控制端（`远程控制端/`）**：纯前端网页，浏览器直接打开即可，用于远程查看画面和启停节点。

> 平台说明：机载端代码依赖 Linux 特性（`os.nice` 进程优先级、`/dev/ttyUSB0` 串口、systemd、`os.setsid`、`DISPLAY` 等），**无法在 Windows 上运行**；远程控制端 `dashboard.html` 是纯静态 HTML，任何操作系统用浏览器打开即可。

## 1. 项目解决什么问题

传统果园巡检依赖人工，费时费力，且难以实时、量化地掌握果实成熟度、病虫害和坏果情况。本项目用机械狗代替人工，解决以下问题：

- 自动、持续采集果园实时画面，用 YOLO 做目标检测（果实成熟度 / 病虫害 / 坏果等，具体类别取决于 `best.engine` 模型）；
- 通过 MJPEG 视频流把现场画面实时回传到远程端；
- 提供 Web 控制台，远程一键启停各个节点（检测、云台、升降电机）；
- 云台左右摆动、升降电机带动机构，扩展巡检视野与作业范围。

## 2. 主要功能

### 机载端（机械狗端，Linux / Jetson）

| 模块 | 文件 | 功能 |
| --- | --- | --- |
| 检测 + 推流 | `yolo_detection.py` | RTSP 采集 → YOLO 推理 → 标注 → MJPEG 推流；提供 `/stream`、`/snapshot`、`/stats` 三个 HTTP 接口，零 ROS 依赖 |
| 控制中继 | `server.py` | Flask 服务器，本地 subprocess 执行命令；提供 `/api/status`、`/api/start_task`、`/api/stop_task` 等接口，以及 `/ws/logs` WebSocket 日志推送 |
| 升降电机 | `lift_control.py` | 串口 DTR/RTS 直驱 L298N，状态机循环（上 → 停 → 下 → 停） |
| 云台 | `gimbal_test.py` | SIYI A8 mini 云台左右摆动测试 |
| 进程管理 | `supervisor.py` | 统一管理上述 4 个子进程：CPU 优先级（nice）分配、异常退出自动重启（YOLO 与中继）、Ctrl+C 优雅关闭 |
| 自启动 | `auto_start.sh`、`tomato-boot.service` | 开机自启（脚本 / systemd 两种方式） |

### 远程控制端（浏览器）

`远程控制端/dashboard.html` —— 单文件 Web 控制台：

- 实时巡检画面（MJPEG 视频流）
- 节点控制中心：一键顺序启动 / 一键停止全部，单个节点独立启停
- 连接状态检测、健康检查（轮询 YOLO `/stats` 确认推理循环是否启动）
- 巡园记录、异常监测、数据统计展示

## 3. 安装方法

### 机载端（Jetson / Linux，需 Python 3 + CUDA GPU）

```bash
pip install -r requirements.txt
```

硬件与外部依赖：

- RTSP 摄像头
- SIYI A8 mini 云台（需自行准备 `siyiA8mini` SDK，`gimbal_test.py` 依赖其 `siyisdk`）
- L298N 电机驱动 + USB-TTL 串口
- Jetson（CUDA），用于 TensorRT 推理

> 注意：仓库未包含以下两个引用文件，需自行准备：
> - YOLO 模型 `best.engine`（TensorRT 引擎，或改用 `.pt`）
> - 云台 SDK `siyiA8mini`
>
> 设备相关配置集中在 `机械狗端/config.py`，见「7. 配置说明」。

### 远程控制端

无需安装。用浏览器打开 `远程控制端/dashboard.html`。机械狗 IP 集中在 `远程控制端/config.js`，见「7. 配置说明」。

## 4. 使用方法

### 机载端启动

```bash
cd 机械狗端

# 方式一：supervisor 统一管理（推荐）
python3 supervisor.py

# 方式二：自启动脚本
bash auto_start.sh          # supervisor 模式
bash auto_start.sh manual   # 手动依次启动（调试用）
```

### 远程控制端

1. 复制并填写前端配置（见「7. 配置说明」）；
2. 浏览器打开 `dashboard.html`；
3. 点击「重新检测」连接 Flask 中继（`server.py:5000`）；
4. 点击「一键顺序启动」启动检测 / 云台 / 升降电机各节点。

## 5. 输入输出示例

### 输入：控制 API（HTTP）

```bash
# 查看中继状态
curl http://192.168.1.100:5000/api/status
# → {"connected": true, "active_tasks": []}

# 启动任务（只传 task_id，命令由机载端 config.py 的 TASKS 解析）
curl -X POST http://192.168.1.100:5000/api/start_task \
  -H "Content-Type: application/json" \
  -d '{"task_id": "task1"}'
# → {"status": "success"}

# 停止任务
curl -X POST http://192.168.1.100:5000/api/stop_task \
  -H "Content-Type: application/json" \
  -d '{"task_id": "task1"}'
# → {"status": "success"}
```

### 输出：视频流 / 快照 / 统计

```bash
# MJPEG 视频流（浏览器 <img> 直接使用）
http://192.168.1.100:8080/stream

# 单帧 JPEG 快照
http://192.168.1.100:8080/snapshot

# 实时统计 JSON
curl http://192.168.1.100:8080/stats
# → {"fps": 15.2, "detections": 3, "frame_count": 120,
#    "uptime_sec": 60, "model": "best.engine", "imgsz": 640, "conf_thres": 0.25}
```

## 6. 接口说明（供二次开发）

### Flask 控制中继（`server.py`，端口由 `config.FLASK_PORT` 决定，默认 5000）

| 方法 | 路径 | 请求体 | 响应 | 说明 |
| --- | --- | --- | --- | --- |
| GET | `/api/status` | — | `{"connected": bool, "active_tasks": [...]}` | 查询中继状态与当前活动任务列表 |
| POST | `/api/connect` | — | `{"status": "success"}` | 兼容接口；本地模式无需连接 |
| POST | `/api/disconnect` | — | `{"status": "success"}` | 停止所有任务 |
| POST | `/api/start_task` | `{"task_id": str, "cmd": str(可选)}` | `{"status": "success"}` / `{"status": "running"}` / `{"status": "error", "msg": ...}` | 启动任务；未传 `cmd` 时按 `task_id` 从 `config.py` 的 `TASKS` 解析命令；同一 `task_id` 已运行则返回 `running` |
| POST | `/api/stop_task` | `{"task_id": str}` | `{"status": "success"}` | 停止指定任务（终止整个进程组） |
| WS | `/ws/logs` | — | 文本帧 `{"task": task_id, "log": msg}` | 实时推送子进程日志 |

说明：`cmd` 为 shell 命令字符串，由 `server.py` 以 `shell=True` 执行，运行目录为脚本所在目录。任务启动 / 停止后的日志经 WebSocket `/ws/logs` 广播给所有已连接客户端。

### MJPEG 检测服务（`yolo_detection.py`，端口由 `config.MJPEG_PORT` 决定，默认 8080）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/stream` | `multipart/x-mixed-replace` MJPEG 视频流，浏览器 `<img src>` 直接使用 |
| GET | `/snapshot` | 当前最新一帧 JPEG 快照（尚无帧时返回 503） |
| GET | `/stats` | JSON 统计：`fps`、`detections`、`frame_count`、`uptime_sec`、`model`、`imgsz`、`conf_thres` |
| GET | 其他路径 | 302 重定向到 `/stream` |

### WebSocket 日志

连接 `ws://<IP>:5000/ws/logs`，服务端按任务推送 JSON 字符串：

```json
{"task": "task1", "log": "[task1] >>> 启动...\n"}
```

> 注：当前 `dashboard.html` 未直接消费该日志，任务状态由 `/api/status` 与 YOLO `/stats` 健康检查驱动；`/ws/logs` 已就绪，可供扩展实时日志展示。

## 7. 配置说明（复现时按设备修改）

### 机载端：`机械狗端/config.py`

```bash
cd 机械狗端
cp config.example.py config.py
vim config.py
```

`config.py` 中的主要配置项：

| 配置项 | 说明 |
| --- | --- |
| `RTSP_URL` | RTSP 摄像头地址 |
| `MJPEG_HOST` / `MJPEG_PORT` | 机械狗本机 IP / MJPEG 推流端口 |
| `FLASK_HOST` / `FLASK_PORT` | Flask 中继监听地址 / 端口 |
| `MODEL_PATH` | YOLO 模型路径（`best.engine` 或 `.pt`） |
| `CONF_THRES` / `IMGSZ` / `DEVICE` / `MAX_FPS` / `JPEG_QUALITY` / `STREAM_FPS` | 推理与推流参数 |
| `YOLO_PYTHON` | 含 torch / ultralytics 的 Python 解释器路径；留空则用当前解释器 |
| `GIMBAL_IP` / `GIMBAL_PORT` / `GIMBAL_ID` | 云台连接参数 |
| `SERIAL_PORT` | 升降电机串口设备 |
| `TASKS` | 任务命令（按 `task_id` 定义，支持 `{root}` / `{python}` 占位符） |

### 远程端：`远程控制端/config.js`

```bash
cd 远程控制端
cp config.example.js config.js
```

修改 `CFG` 里的机械狗 IP：`pythonServer` / `yoloStats` / `videoStream`。

### systemd 服务：`机械狗端/tomato-boot.service`

systemd 的 `User=` / `WorkingDirectory=` 无法用环境变量替换，需手动改 `User` / `Group` / `WorkingDirectory` / `ExecStart` 为你的用户名与安装路径。

### 说明

`config.py` / `config.js` 含设备相关 IP / 路径 / 用户名，已被 `.gitignore` 忽略，不会提交到公开仓库；仓库中保留 `config.example.py` / `config.example.js` 作为模板。硬件依赖：RTSP 摄像头、SIYI A8 mini 云台、L298N + USB-TTL、Jetson（CUDA）；另需自行准备 YOLO 模型 `best.engine` 与云台 SDK `siyiA8mini`。

## 界面截图

![远程控制台](docs/dashboard.png)

> 截图说明：`dashboard.png` 由无头浏览器对 `dashboard.html` 静态渲染得到（后端不在线，视频区域显示占位、统计为模拟数据），仅用于展示界面布局。

## 目录结构

```
代码/
├── 机械狗端/                # 机载端（Linux / Jetson）
│   ├── supervisor.py        # 统一进程管理器
│   ├── server.py            # Flask 控制中继
│   ├── yolo_detection.py    # YOLO 检测 + MJPEG 推流
│   ├── lift_control.py      # 升降电机控制
│   ├── gimbal_test.py       # 云台摆动测试
│   ├── auto_start.sh        # 自启动脚本
│   ├── tomato-boot.service  # systemd 服务
│   ├── config.py            # 本机配置（gitignored）
│   └── config.example.py    # 配置模板
├── 远程控制端/
│   ├── dashboard.html       # Web 控制台
│   ├── config.js            # 前端配置（gitignored）
│   └── config.example.js    # 配置模板
├── docs/
│   └── dashboard.png        # 界面截图
├── requirements.txt         # Python 依赖
├── .gitignore
├── README.md
└── LICENSE
```

## 已知问题 / 说明

- `dashboard.html` 中的数据统计（果实总数、成熟比例、坏果数量、果径分布图表，以及温度 / 信号 / 电池）当前由前端 `rng()` 随机数模拟；**真实数据目前只有视频流（MJPEG）与任务控制 / 健康检查**。
- 云台命令默认去掉了原版 `source ~/.bashrc`（该行通常无法在非交互 shell 生效）；如需加载 SIYI SDK 环境变量，请在 `config.py` 的 `TASKS["task4"]["cmd"]` 中补回。
