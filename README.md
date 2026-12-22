# VAVA Home

本项目让 VAVA 摄像头继续在局域网内工作。`dev-ha` 包含本地服务、管理网页、分机版和 Home Assistant 支持。VA-HS03 的 L5 配网页与线刷源码在同仓库 `dev-hs03-liteos` 分支的 `firmware/hs03/`。当前 Mac 版已通过 VA-HS03 的网页观看、画质切换、回睡和再次唤醒测试，使用原厂 LiteOS 1.4.0.54 加 L5 配网修改。具体操作见 [Mac 本地服务](docs/LOCAL_SERVER.md)。

| 运行方式 | 相机如何联网 | 主机运行什么 |
| --- | --- | --- |
| [Mac 单机](docs/LOCAL_SERVER.md) | L5 相机用手机设置家庭 Wi-Fi 和服务器 IPv4 | `vava-server --local` 接管保活、唤醒、录像、Web 和本机 RTSP |
| [分机部署](docs/DEPLOYMENT.md) | 未改机的原厂相机通过专用无线网络配对 | OpenWrt 上的 `vava-agent` 连接独立的 `vava-server` |

参考 [手机 App 控制项](docs/HS03_APP.md) 与 [原厂基站行为](docs/HS03_BASE.md) 了解哪些设置收到回显、哪些有相机独立报告、哪些经过实机核验。本仓库提供服务和界面源码，摄像头的 L5 配网修改另行制作。

## 功能边界

单机模式把摄像头侧处理嵌入 Server，事件原片保存在 Mac，按需生成缩略图。单机版不启用 NVR、云存储、NAS 或外部复制。以下分工及 HomeWRK 实测记录描述分机部署。

- Agent：专用 Wi-Fi、配对、摄像头配置、低功耗唤醒与休眠、事件短片加密归档、索引和删除；NAS 为每台基站的私有设置。
- Server：用户与权限、基站管理、摄像头控制、实时观看、事件消息、基站短片按需调取及独立云存储。
- 观看时的“录像到本机”由用户点击后开始，保存到观看设备；基站事件短片、TF 调取缓存、NAS 备份和云存储分别管理。

分机版支持一路取流、多端独立画质、关键帧缓存、播放器有限重连，以及约两分钟分段的 NVR。NVR可选密码加密；录像和事件短片按 Web 登录会话解锁。事件云上传、NVR 持续录像、额外 HTTPS 存储副本各自配置。内网与外网两种部署方式见 [部署](docs/DEPLOYMENT.md)，存储关系与密码备份见 [存储](docs/STORAGE.md)。2026-11-13 已同步部署 HomeWRK Agent / LuCI 与本机 Server，通过真实摄像头一路上游、双画质观看及 121.2 秒 NVR 分段解码；密码加密、外部复制已有自动测试，目标环境的完整验收范围见 [验证](docs/VALIDATION.md)。

已完成 HomeWRK 配对、事件落盘、回放及实时音视频等实测。工作模式的真实效果、云存储、NAS 新事件自动备份/断网长测、恢复出厂、对讲发声等仍有验收缺口；代码和菜单存在不代表已通过实机测试。逐项状态见 [功能与验证状态](docs/FEATURES.md)，测试方法和待验标准见 [验证](docs/VALIDATION.md)。

## 界面截图

概述：基站与摄像头状态、实时观看入口和存储摘要。

![VAVA Home 概述](docs/截图/页面1.png)

事件短片：按摄像头和时间筛选，展示检测类型，支持回放、下载与删除。

![VAVA Home 事件短片](docs/截图/页面2.png)

## 项目结构

```text
vava-cam-pro/                      # 一个 Git 仓库
├── vava-server/                   # 管理服务、Web、Linux/Docker/OpenWrt 部署
├── vava-station/                  # 摄像头侧服务，构建为 vava-agent
│   └── openwrt/
│       ├── vava-agent/            # Agent 本体包、procd、UCI、AP/NTP 助手
│       └── luci-app-vava-agent/   # LuCI 设置页、状态与配对入口
├── myvava-sdk/                    # 两端共用的 CoAP/DTLS-PSK 协议
├── home-assistant/                # HA OS 应用和原生集成
├── shared/                        # 有界命令解析、媒体封装和摄像头协议
├── tests/                        # 单元、模拟摄像头与端到端测试
├── tools/                        # 导出、初始化、维护、演示与校验
└── docs/                         # 当前功能状态、架构、使用与验收
```

分机模式下 Server 与 Agent 可在不同设备运行；Agent 主动连接 Server 的可配置 UDP 端口（默认 3731）。浏览器通过 Server 的 HTTP(S) API 管理设备。原厂摄像头连接 Agent 的本地 16154 / 18154 / 20154 端口；摄像头固件固定的基站地址为 `172.26.168.1`。不使用原厂账号、PPCS 或原厂云。

## 构建与验证

需要 CMake ≥ 3.16、C17 编译器、OpenSSL。Server 另需 SQLite ≥ 3.31，外部 HTTPS 存储使用 libcurl ≥ 7.85。完整实时媒体链路需要 pkg-config 和 FFmpeg 开发库：libavformat / libavcodec ≥ 59、libswresample ≥ 4、libavutil ≥ 57、libswscale ≥ 6（FFmpeg 5+）；缩略图、回放适配和对讲还需要 FFmpeg 命令行程序。只有 `ffmpeg` 可执行文件不足以编译连续直播功能。缺少开发库或设置 `-DVAVA_LIVE_AV=OFF` 时仍可构建管理服务，但不提供该直播链路。

固定哈希的 libcoap 源码已随仓库提供，不需要下载浮动依赖。Agent 不需要 SQLite、FFmpeg、Python 或 Node。建议使用 Clang 构建主机版本；OpenWrt 使用目标 SDK 的工具链。

Debian 12+ / Ubuntu 24.04+ 的完整开发环境：

```sh
sudo apt-get update
sudo apt-get install build-essential clang cmake pkg-config libssl-dev libsqlite3-dev \
  libavformat-dev libavcodec-dev libswresample-dev libavutil-dev libswscale-dev libcurl4-openssl-dev \
  ffmpeg python3-venv nodejs
```

```sh
CC=clang cmake -S . -B build -DCMAKE_BUILD_TYPE=MinSizeRel -DBUILD_TESTING=OFF
cmake --build build -j4
# 产物：build/vava-station/vava-agent、vavactl；build/vava-server/vava-server
```

只编译 Server：加 `-DVAVA_BUILD_AGENT=OFF`；只编译 Agent：加 `-DVAVA_BUILD_SERVER=OFF`。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
CC=clang cmake -S . -B build-test -DPython3_EXECUTABLE="$PWD/.venv/bin/python"
cmake --build build-test -j4
ctest --test-dir build-test --output-on-failure -j2
```

完整测试还需 Node.js ≥ 18（CI 使用 22）、FFmpeg/ffprobe（含 libx264）。摄像头模拟器验证传输与状态机，不能替代真实工作模式、灵敏度、对讲和功耗验收。历史实机结论与本次验证分别保留。

## 部署

- [Mac 单机服务与手机配网](docs/LOCAL_SERVER.md)
- [Home Assistant 应用与原生集成](docs/HOME_ASSISTANT.md)
- [Server 原生、NAS、Docker 与路由器部署](vava-server/README.md)
- [Agent 与 LuCI OpenWrt 软件包](vava-station/README.md)
- [组件与接口边界](docs/ARCHITECTURE.md)
- [功能实现与逐项验证状态](docs/FEATURES.md)
- [部署与运维](docs/DEPLOYMENT.md)
- [管理界面设计与功能语义](docs/UI.md)
- [验证记录](docs/VALIDATION.md)
- [摄像头控制](docs/CAMERA_CONTROL.md)
- [实时观看](docs/LIVE.md)
- [存储边界](docs/STORAGE.md)
- [管理 API](docs/API.md)
- [全部文档导航](docs/README.md)
- [开发与 Git 上传说明](CONTRIBUTING.md)
- [安全边界](SECURITY.md)

前端源码位于 `vava-server/web`，可通过 `python3 tools/export_web.py /path/to/new-web --api-base https://server.example` 单独导出。Server 中设置一个精确的 `--web-origin` 即可允许独立前端。

仓库只分发当前 Agent / Server 系统的源码、测试与使用文档。原厂固件、App 研究、旧平台设计和迁移资料已归档到仓库外；运行数据、密钥、录像、抓包与构建产物不随源码分发。原厂历史录像只读导入属于当前产品的可选功能，与旧研究文档分开。

## 参考与致谢

- [i-nvr](https://gitee.com/indsvr/i-nvr) — 作者：indsvr。参考其媒体分发、播放器恢复与时间轴回放的设计思路；当前未引入其源码或将其作为运行依赖。

项目自有代码的开源许可证尚未指定；第三方代码的现有许可保留在 [libcoap / OpenSSL 声明](myvava-sdk/THIRD_PARTY_NOTICES.txt) 与 [minimp4 说明](third_party/minimp4/README.md)，FFmpeg 等系统依赖沿用各自许可。
