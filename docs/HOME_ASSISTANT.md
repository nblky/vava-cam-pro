# Home Assistant 部署与集成方案

## 当前两种部署路径

1. **整个服务部署在 HA OS**：安装 `home-assistant/app` 导出的 `vava-home` 本地应用。`mode: remote` 运行 VAVA Server、Ingress 管理 Web、事件存储和按需媒体，并接收 OpenWrt Agent 的 UDP 3731；`mode: local` 则由同一应用直接接收摄像头的 TCP 16154/18154/20154 与 UDP 20154，不需要基站。远程模式需要把原有 `devices.keys` 放到 `/share/vava-home/devices.keys`；本地模式不读取该文件。
2. **Server 在 Mac/NAS/其他主机**：Server Web 的“外部集成”创建专用令牌，勾选所需的状态与事件、直播和封面、摄像头设置权限；把 `custom_components/vava_home` 导入 HA，URL 填外部 Server 的 HTTPS 或可信内网地址，输入令牌。HA 通过该 API 获取状态、事件、最新缓存封面和按需 HLS 画面。

两种路径都使用同一份 `vava_home` 原生集成。在线画面按需启动，关闭后释放租约；不要在 HA 仪表盘启用 preload 或常显直播。事件实体只负责把摄像头通知交给 HA，手机推送需要由 HA 自动化调用 `notify.mobile_app_*`。


核对日期：2026-11-14。分支 **`dev-ha`** 继承 `dev-nvr` 的工作区修改。HA OS 应用和原生集成已实现，并部署到目标 **Core 2026.11.1 / HA OS 18.4 / amd64**。当前应用为 `0.2.0-dev.5`，原生集成为 `0.2.0-dev.7`。已加载基站与两台摄像头，共39个登记实体（37个默认启用）；dev.7已修复原生弹窗静止封面，并实现按需原生 camera、设置实体和事件实体；媒体浏览、商店发布与整机恢复仍需单独验收。

应用运行现有 C Server、FFmpeg 和完整管理 Web，通过 HA Ingress 登录。HomeWRK 的 Agent 已连接目标 HA Server，两台摄像头配对、名称、配置和基站录像保留。旧本机 Server 的数据库、云副本及 NVR 文件仍保留，**没有自动合并到 HA 的新库**。摄像头继续使用原固件，不涉及原厂 OTA / TCP 9001 升级。

## 当前可用入口与安装包

目标 HA 已启用侧边栏 **VAVA Home**、应用开机启动及看门狗。通过 HA 登录进入，无需另建 VAVA 登录密码；只有应用配置中明确登记的 HA 用户可访问。录像密码仍与 HA 登录分开。

源码入口是 [应用配置](../home-assistant/app/config.yaml)、[生命周期](../home-assistant/app/run.py)、[Ingress 代理](../home-assistant/app/ingress.py) 和 [安装说明](../home-assistant/app/DOCS.md)。导出本地应用仓库：

```sh
python3 tools/export_home_assistant.py dist/ha-app
```

输出目录必须尚不存在。导出产物的 `vava-home` 是自包含构建上下文，包含当前 Server 源码、Web、固定版本 libcoap 归档及文件摘要；不读取 `run/`、设备密钥或录像。当前使用本地构建，不依赖尚未发布的镜像，也尚未创建应用发布仓库。镜像构建使用 Clang，与现有 CI 一致。

## dev.7 原生弹窗静止封面修复

用户反馈直播画面停在旧时间，而Agent仍在接收新视频。核对现场相同版本的frontend `20261028.5` 后确认：原生 `ha-hls-player` 从master的 `CODECS` 判断是否有视频；dev.5/6为缩短启动直接返回媒体清单，导致它报告无视频，`ha-camera-stream` 退回旧JPEG封面。独立HLS测试页与媒体API可解码，不能证明这条原生UI分支正常。

dev.7在首个小分片就绪后，用真实初始化段生成标准master（`#EXT-X-STREAM-INF`、H.264/AAC `CODECS`），再引用Core原有LL-HLS媒体清单。复用Core stream token鉴权、35秒有界等待及停止生命周期；没有改全局HLS路由，也没有把长期凭据放进URL。dev.6对VAVA禁用自动WebRTC provider的修复保留。

现场同时发现250 ms / 32 KiB探测在音频晚到时可能被Core永久丢弃AAC轨；已改为1.5秒 / 512 KiB的有界探测，并增加音频晚1.2秒到达的实际编码源回归。两版Core各8测试通过；此调整会比dev.5/6的最短探测多等待少量输入，优先保证音视频完整。

隔离Core 2026.11.1 + 精确frontend 20261028.5的原生more-info弹窗已显示移动测试图：`video.currentTime` 从4.619秒推进到24.772秒，640×360、`readyState=4`、未暂停，画面位置同步变化。这是完整原生UI验证，使用合成源和隔离账户；生产两台真实摄像头的连续HLS验证另记于 [VALIDATION](VALIDATION.md#2026-11-14-dev7-原生弹窗静止封面)，不能据此声称用户浏览器已验收。

升级只替换原生集成并重启Core，应用/Server仍为dev.4，Agent未重启。关闭旧摄像头弹窗、刷新HA后重新打开，避免旧会话保留封面回退状态。

关闭原生弹窗没有独立stop消息，依靠HLS请求停止来识别最后一位观看者离开。VAVA已将默认约30秒空闲等待改为5秒，初次唤醒另有40秒provider启动预算；回收时主动取消该Stream专属的RAM媒体连接，解除阻塞读取。空闲后重新观看创建新Stream并撤销旧源URL，避免旧worker延迟清理误删新provider；旧Stream从Core注册表移除，防止反复观看积累对象。其他观看端/NVR仍有订阅时，Server共享上游会继续运行，这是预期行为。不要给电池摄像头启用preload或常显live卡片。

## dev.6 原生弹窗播放链路修复

用户在真正的HA“实时画面”弹窗遇到go2rtc WebRTC启动失败（RTSP DESCRIBE 404、streams 429）。dev.5现场查询 `camera/capabilities` 返回 `hls` 和 `web_rtc`：Core会根据源地址自动选择已注册的WebRTC provider，旧的 `_attr_frontend_stream_type='hls'` 不控制该能力解析。此前测试只有HLS媒体链路，漏掉了provider存在时的前端选择，dev.5的测试页首帧不能证明该弹窗可用。

dev.6在VAVA实体的Core provider选择钩子明确拒绝自动WebRTC接管，保留dev.5的按需LL-HLS。没有禁用全局go2rtc，也不更改其他摄像头。HA应用/Server仍为dev.4。

实际Core 2026.10.0 / 2026.11.1各6测试通过。新增测试在真实Core注册支持HTTP的WebRTC provider，核对注册早于/晚于VAVA实体时均只返回HLS，普通HTTP摄像头仍获得WebRTC；通过真实鉴权WebSocket读取原生弹窗使用的 `camera/capabilities`，旧WebRTC请求立即被拒绝，不取流。HLS音视频、短分片、停止回收和非LL兼容回归保留。

现场已部署dev.6，真实HA两台能力返回均为仅HLS，首个可播小分片约3.48–3.64秒，1080P H.264/AAC解码通过；未直接登录客户端原生弹窗作视觉验收。

升级后关闭已有播放弹窗并刷新HA，以重新读取摄像头能力；不能让旧前端会话继续使用缓存的WebRTC选择。真正HA弹窗的客户端视觉和首帧耗时与API验证分开记录，见 [VALIDATION](VALIDATION.md#2026-11-14-dev6-原生弹窗误选webrtc)。

## dev.5 原生直播启动

HA 默认 LL-HLS 约6秒一个完整分片，通用 master playlist 等到首个完整分片后才返回；这与电池摄像头唤醒、输入格式探测叠加。优化前现场从 `camera/stream` 请求到播放清单约9.61秒。

原生集成现在只对 VAVA 源创建独立 Stream 设置：目标1秒完整分片、至多0.5秒小分片，完整分片仍以实际关键帧边界结束；限制已知 fMP4 H.264/AAC 的探测时间，并声明输入不可 seek。LL-HLS 通过 Core 原有带 token 的媒体清单请求首个 part，避免通用 master 的整段等待；HA 全局和其他摄像头设置不变。HA 显式关闭 LL-HLS 时保留普通 master 入口。没有预加载、常开摄像头或额外转码。

- 实际 Core 2026.10.0 / 2026.11.1 各5测试通过：包含按真实速率发送的编码源、首个独立小分片 H.264/AAC 解码、全局配置隔离、停止后的上游回收。
- 现场已部署 integration dev.5，App/Server 仍为 dev.4。实机摄像头首媒体约3.20秒，HA首个可播小分片约3.70秒；两台小分片1080P H.264/AAC完整解码。
- 独立浏览器测试页读取真实 HA HLS，两台冷启动首帧约5.19–5.78秒，已有上游时约0.23秒；它不是已登录的HA原生卡片UI计时。冷启动阶段出现非致命缓冲恢复，随后时间持续推进；弱网、长时间和 casting 尚待验收。
- HA 登录页阻止了本次原生卡片视觉计时；不把媒体端点或独立测试页数字当作所有客户端的首帧保证。休眠唤醒仍占主要耗时，历史事件封面不代表已经开始直播。

## 本阶段验证与待验收项

| 项目 | 本次结果 |
| --- | --- |
| 自动测试 | `sdk-ha-api`、`home-assistant`、`sdk-web`、`sdk-nvr-web`、`web-state`、`json-state`、`deployment` 七组通过；事件旧库迁移专项通过。实际 Core 2026.10.0 / 2026.11.1 各3项原生集成测试通过；未重新运行全部测试组 |
| Ingress 边界 | 自动测试覆盖来源检查、伪造用户/桥接头、Origin、角色及跨用户会话拒绝、子路径配置、媒体租约头透传和客户端断开后的上游释放 |
| 录像解锁 | 自动测试确认不同 HA 用户、不同观看会话互不继承解锁；未替现场用户设置录像密码，真实 HA 加密录像与恢复待验 |
| amd64 容器 | 镜像构建、空表启动、UID 10001 运行、媒体真实挂载检查、正常停止/重启及数据库/密钥持久化通过 |
| HA OS 应用 | 本地商店安装、空设备启动、登记导入、重建与重启通过；Ingress HTML / config.js / 登录 / 业务 API 经真实 Core → Supervisor 链路返回200 |
| HomeWRK | 现有身份/PSK认证连接，2台摄像头仍登记；状态和22段基站录像目录可读取，单次状态+目录约0.81–0.99秒 |
| 按需直播 | 经真实 Ingress 三次收到720P H.264/AAC（48kHz）fMP4并解码；首媒体约3.3–3.8秒。断开后Agent观看数归零、live_requested=false |
| 冷启动限制 | 首轮直播有一次30秒未完成取样，后续三次正常；尚未稳定复现原因，不能据此宣告冷启动/弱网长期稳定性通过 |
| HA Web 封面刷新 | HTTP下WebCrypto缺失导致的空白已修复；浏览器实测两台事件JPEG显示，观看后刷新保留640×360观看帧，另一台仍读取480×270事件首帧；未因概览开直播 |
| TF 调取与封面 | 1,388,568字节样本调取/下载/生成JPEG合计约1.78秒，摘要一致，H.264/AAC解码通过；属于TF调取缓存，不是云上传验收 |
| 原生只读集成 | 目标Core加载配置、Server→基站→两台摄像头设备关系、17实体、电量86%/83%、休眠仍在线、存储可用及重新加载通过；已收到真实movement与human检测，事件身份与基站日志匹配，后续轮询未重复触发 |
| 恢复保护 | dev.3 对已有数据缺密钥拒绝重建；真实冷备份的数据与媒体在无网络容器启动/停止，Server UUID、登记与存储密钥一致；未覆盖现场库 |
| 未完成 | 原生媒体浏览、Marketplace/HACS实际安装与hassfest、HA OS整机恢复/真实加密NVR恢复/断电、24小时媒体与功耗、aarch64实机验证 |

未重新开启现场云上传、NAS 或 NVR，也未删除历史片段。HA 新库只包含本阶段明确调取的缓存及运行数据。为加载及调试原生集成重启过 HA Core，未重启 OS；VAVA 应用当前为0.2.0-dev.4，原生集成为0.2.0-dev.7，升级前创建应用冷备份与同一停止期间的媒体副本。真实应用备份的隔离恢复已验，HA OS整机恢复及真实加密NVR恢复仍待验收。临时SSH访问在完成后清理。现场地址、用户ID、访问令牌及原片只保存在分发目录之外。

## 原生集成接入

应用 `0.2.0-dev.3` 补充直播对讲租约回收、缺失存储密钥保护和双入口并行停止。自动测试与现场验收分开记录，见 [VALIDATION](VALIDATION.md#直播租约密钥保护与停止流程)。冷备份只包含应用数据，媒体须另存同一时点副本；恢复步骤见 [应用说明](../home-assistant/app/DOCS.md#备份与恢复)。不要为了启动旧录像库而生成新密钥。

1. 在VAVA管理Web“外部集成”创建限定基站的集成令牌。默认只读，可分别勾选直播和摄像头配置权限。Server只保存令牌SHA-256摘要，最多32个，管理员可撤销；令牌不能登录Web或解锁密码保护的录像。旧凭据不会自动提权。
2. 将单独导出的 `custom_components/vava_home` 安装到HA配置目录并重启Core；正式发布前此为开发安装方式。
3. 在“设备与服务”添加VAVA Home，本机应用填 `http://local-vava-home:8081`；外部Server填可达的HTTP(S)地址和专用令牌。HA配置保存令牌，需保护其备份。
4. 同一持久Server UUID不重复创建配置。地址变更支持重新配置，令牌撤销进入重新鉴权；集成卸载停止协调器并清理监听器。

导出独立集成包：

```sh
python3 tools/export_home_assistant.py --integration dist/ha-integration
```

本版实体读取Server缓存，初次加载可能等到下一次合并状态刷新才出现摄像头。现场已核对重新加载后仍为4个设备、17实体，没有重复登记；两台摄像头观看数为0，仍休眠。现场随后分别收到movement与human通知并映射到HA event实体；这些是瞬时检测事件，不代表持续有人。充电字段来自真实上报，本次现场值均为未充电，正在充电的HA变化尚未现场验收。

## 目标环境连接核对

2026-11-14 已通过目标 HA 的 REST 与 WebSocket API 读取配置及 Supervisor 信息：

| 项目 | 实际结果 |
| --- | --- |
| Core | `2026.11.1`，正常运行，非安全模式 |
| Home Assistant OS | `18.4`，OVA 虚拟机 |
| Supervisor | `2026.11.0`，stable，supported / healthy 均为 true |
| 架构 | `amd64`；首台实机优先验证此架构 |
| 媒体组件 | 已加载 camera、stream、go2rtc、ffmpeg、media_source |
| 商店 | 已加载 Marketplace；Supervisor 有本地应用仓库入口 |
| 部署入口 | 使用既有 Terminal & SSH 将应用导出包放入本地应用目录 |

访问令牌具有管理员权限；认证和管理接口读取均已验证。Core 的 HTTP `/api/hassio/` 仅代理有限路径，Supervisor 信息需通过已鉴权 WebSocket 的 `supervisor/api` 获取，不能将这些 HTTP 路径返回 401 误判为令牌无效。访问地址、令牌和用户身份不写入分发文档或源码。

本节记录初次环境检查；当前部署及验证范围以dev.4节和VALIDATION为准。原生集成状态以对应实测记录为准，不能把 Ingress 直播等同于 HA 原生 camera 能力。

## 推荐结构：Server 应用 + 原生集成

```mermaid
flowchart LR
    C[原固件低功耗摄像头] <-->|原厂本地协议 / 专用 Wi-Fi| A[HomeWRK vava-agent]
    C <-->|本地模式 TCP 16154/18154/20154| L[HA 应用内 vava-server --local]
    A <-->|现有 CoAP / DTLS-PSK UDP| S[HA 应用内 vava-server --remote]
    H[HA 网页与手机客户端] -->|HA Ingress| W[VAVA Home 管理 Web]
    W --> S
    W --> L
    I[HA vava_home 原生集成] <-->|分项授权 API / 缓存状态 / 事件 / 媒体与设置| S
    I <-->|同一 API| L
    I --> E[设备、状态实体、检测事件]
```

| 部分 | 职责 | 安装入口 |
| --- | --- | --- |
| VAVA Home Server 应用 | 现有 C Server、FFmpeg、数据库、NVR、事件副本、VAVA Web、进程管理 | 设置 → 应用 → 应用商店，添加自定义应用仓库 |
| VAVA Home 集成，domain `vava_home` | 已实现只读设备/状态/检测事件；dev.4 增加设置与原生媒体 | 2026.11+ Marketplace；兼容版使用 HACS |
| OpenWrt Agent / LuCI | `mode: remote` 下负责摄像头配对、控制、唤醒/休眠、基站短片、NAS；`mode: local` 不需要它 | 远程模式保留 HomeWRK 插件；本地模式在 HA 应用中开启 `vava-server --local` |

Python 集成不加载 C Server、不编译 FFmpeg、不处理原厂摄像头协议，也不在 HA Core 事件循环内做解码或大量文件 I/O。Server 可仍部署在独立 NAS / Docker；集成应同时支持“手动连接本机 HA 应用”和“手动连接外部 Server”；自动发现尚未实现，不硬依赖 Supervisor。

## Marketplace 与 HACS：同一份集成，两个发布渠道

用户提供的官方文档已确认：从 **2026.11** 起，Marketplace 内置并接管 HACS，沿用相同目录、仓库及 `hacs.json`。2026.11+ 不再安装 HACS 自定义集成本身；兼容 HACS 是让我们的集成包可被旧版 HACS 安装，不是在新版 HA 里装两个商店。

有一项必须处理的发布限制：**Marketplace 拒绝包含 HA OS 应用的仓库**；集成要求 `custom_components/<domain>/`，一个仓库一个集成。因此不把现有 C 工程、应用配置和集成混装成一个 Marketplace 仓库。

建议源码继续放在 `vava-cam-pro` 的 `dev-ha`，由导出工具生成两个干净的发布目录，后续发布到两个独立 GitHub 仓库，名称另定：

```text
vava-cam-pro/                         # 开发主仓库，保留现有 C 工程
├── home-assistant/                   # 应用、原生集成及两种导出均已实现
│   ├── app/                         # 已实现：HA 应用配置、入口、Ingress 代理
│   └── integration/
│       ├── hacs.json
│       └── custom_components/vava_home/
├── tools/export_home_assistant.py    # 已实现：应用与独立集成仓库导出
└── docs/HOME_ASSISTANT.md

应用发布仓库/                         # 导出产物，不提交摄像头固件/运行数据
├── repository.yaml
└── vava-home/                        # config.yaml、DOCS、CHANGELOG 等

集成发布仓库/                         # 同时用于 Marketplace 和 HACS
├── hacs.json
├── README.md
└── custom_components/vava_home/      # Python、manifest、translations、brand
```

集成必须自包含，不依赖安装目录外的主仓库文件。`manifest.json` 设置版本、文档、问题地址、codeowners、config_flow 等；版本与发布 tag 一致。提供完整英文和中文翻译，不调用 Marketplace/HACS 私有接口；商店只负责安装和升级。

兼容目标先定为 **2026.11.1 + Marketplace** 和 **2026.10.x + HACS**，已分别通过实际 Core 的 Python API 与配置流程测试，`hacs.json` 最低 HA 版本设为2026.10.0；未代表商店安装已验收。不能用“支持 HACS”代替“支持所有历史 HA 版本”。正式公开发布前还需确定项目自有代码许可；当前 README 已注明许可证未指定。

## 当前代码能复用什么、缺什么

| 领域 | 已有基础 | `dev-ha` 需要补充 |
| --- | --- | --- |
| 部署 | Debian Docker、SQLite、FFmpeg、独立数据目录 | 应用配置、amd64 镜像/生命周期/挂载检测已实现；aarch64及备份恢复待验 |
| Web | 静态资源已经使用相对路径；API client 接受路径前缀 | Ingress动态配置已注入API前缀，保留Cookie、Origin校验及流式取消；普通部署行为保留 |
| 嵌入与认证 | 自有账户、角色/基站 ACL、Bearer 会话 | 可信Ingress代理及HA用户映射已实现；仅该入口使用 `frame-ancestors 'self'`，普通入口仍为 `'none'` |
| HA 长期连接 | 有 Web 登录 token | 已实现独立只读凭据、基站授权与撤销、重新鉴权；不保存管理员密码反复登录 |
| 状态 | Agent 已提供心跳、电量、充电、设置和状态 | 已实现Server缓存快照/鲜度；每基站至多32 KiB RAM，30秒合并刷新，90秒stale；HA实体共享5秒轮询 |
| 事件 | Agent 有持久 spool，Server 有事务存储与事件去重 | 已实现升序after游标、持久裁剪水位/gap、首次跳过历史、重连补齐；本版采用有界轮询，SSE推送未实现 |
| 实时媒体 | `live_hub` 已支持一路 1080P 上游、多端及 GOP 缓存 | HA 标准媒体出口、鉴权、按需租约和释放；`POST live` 的 `shared-v2` 私有记录流不能直接交给 HA 播放器 |
| 短片 / NVR | 基站调取、云副本、NVR 已有各自接口 | HA 浏览入口与来源标识；加密录像先在 Ingress 中按用户会话解锁，不静默提供已解密公共 URL |
| 初始接入 | 原有配置工具和基站 PSK 登记 | 已支持零设备启动及私密文件导入；空表时拒绝所有未知DTLS身份，不生成虚拟基站 |

对应代码：[Web/鉴权入口](../vava-server/src/server_web.c)、[认证状态](../vava-server/src/web_auth.h)、[启动与设备表](../vava-server/src/server.c)、[事件存储](../vava-server/src/task_store.h)、[共享媒体](../vava-server/src/live_hub.c)、[Web API base](../vava-server/web/management.js)、[现有容器](../vava-server/deploy/docker/Dockerfile)。

## HA OS 应用的运行边界

- 复用当前 Server 及其依赖，优先构建 **amd64 / aarch64** 多架构镜像。应用导出包现在包含 `shared/`、`myvava-sdk/`、`vava-server/` 和本地模式所需的 `vava-station/`，从自包含上下文在 HA 本地构建；公开多架构镜像仍待发布。
- 远程模式的 Agent UDP 端口默认是 **3731**，由 HA 应用映射到 HA 主机；HomeWRK 配置目标为 HA 主机 LAN IP/域名及该端口。不要填容器私有地址。
- 本地模式额外映射固定的 TCP **16154/18154/20154** 与 UDP **20154**，摄像头配网时服务器地址填 HA 主机 LAN IP。摄像头协议使用固定端口，不要把宿主端口改成其他值；该模式不接管 HomeWRK AP，也不要求 HA 主机有 Wi-Fi。
- 默认不启用 host network、特权模式、Docker socket 或宿主全盘权限。远程模式只映射 Agent UDP；本地模式再映射固定的摄像头 TCP/UDP 端口。Ingress 和集成 API 使用受控内部网络，API 不因处于内部网络而免鉴权。
- `/data` 保存 Server 身份、设备登记、数据库、密钥与配置；短片和 NVR 使用明确配置的 `/media/vava-home/` 子目录。媒体路径不可写、空间不足或外部介质消失时停止录像并报告，不回退写入容器层或 HA 系统盘其他路径。
- 配额仍独立管理云副本、调取缓存和 NVR；新增总可用空间保护。现有 Agent NAS 仍是每个基站自己的配置，不改成 HA 应用的全局 NAS 开关。
- 进程由 Supervisor 管理，正确处理停止信号、终结 NVR 尾段和 SQLite 提交；存活/就绪探测不向摄像头发指令。冷备份先停服务；媒体备份作为显式策略，不能默认把数百 GB 录像塞进 HA 配置备份。
- 第一次接入支持安全导入当前 Server 所需的身份/密钥/配置；同一基站同一时刻只连接一个目标 Server，不同时启动两个 NVR 去争用原摄像头。迁移验证完成后再停旧实例，保留可回退的数据备份。

## Ingress 与集成凭据分开

Ingress代理监听8099，拒绝Supervisor以外来源；独立集成listener监听应用内部网络8081，无主机端口映射。C Web只监听容器回环8080，并要求每次请求提供本次运行生成的桥接密钥和已批准的用户身份；桥接密钥仅置于tmpfs，既不放进网页，也不接受浏览器传入值。C侧会话仍单独鉴权并匹配当前HA身份，账号由HA配置管理。8081只转发显式列出的状态/事件、设置任务、按需直播和缓存图像路由；拒绝Origin、查询参数和其余路径，只有设置任务允许有界POST请求体。直播与控制各自校验授权；不能暴露C回环端口代替它。

Ingress 用于人在 HA 中打开完整 VAVA 管理页面；集成凭据用于后台实体与自动化。两者均不能替代录像密码。

1. Ingress 入口只接受 Supervisor 的受信来源（官方当前为 `172.30.32.2`），校验 `X-Ingress-Path`，支持动态子路径、流式响应及取消传播。不可全局关闭 Origin/CSRF 或把 iframe 权限放成任意来源。
2. 使用 Supervisor 提供的 `X-Remote-User-Id` 标识用户，但**这些头没有管理员角色保证，且可能缺失**。缺失时拒绝；通过显式批准的 HA 用户 ID → VAVA 角色/基站映射授权，不把首次请求者自动提升为管理员。`panel_admin` 或隐藏菜单不能代替后端权限。
3. 受信 Ingress 代理和普通集成 API 使用分离入口，后者不接受外部伪造的 `X-Remote-*` 来跳过 Bearer 验证。普通 Docker/原生部署继续使用现有 VAVA 登录。
4. 集成使用可撤销、可限制基站和操作的专用令牌，配置流程支持重新鉴权。令牌保存在 HA 配置存储并须保护备份；不保存 VAVA 管理员密码或录像解密密码，不记录令牌和 DTLS PSK。
5. 录像密码继续由用户临时输入，解锁绑定明确的当前用户/会话。HA 不能因后台集成已连接就全局解锁。第一版加密录像留在 Ingress 页面解锁查看；原生媒体浏览只有在用户鉴权和解锁传递均完成后才开放内容。

## 原生设备、实体与设置

一条集成配置对应一个 Server 实例；Server 需有持久实例 UUID。设备登记分为“基站”和“摄像头”，摄像头通过 `via_device` 关联基站。实体 unique ID 绑定 Server 实例和摄像头 SN，**不使用可复用槽位或名称作为身份**。移除摄像头不删除录像，也不让新摄像头继承旧实体。

| HA 内容 | 第一阶段映射 | 语义 |
| --- | --- | --- |
| sensor | 已实现电量、已报告状态、最后电量报告时间、基站片段占用/数量；Wi-Fi/版本实体待实现 | 只读已报告状态；缺失为未知，不填 0；休眠不定时唤醒 |
| binary_sensor | 摄像头连接可用、充电状态、基站存储故障 | “在线”与“已报告休眠”分别表示；电量与充电是不同字段 |
| event | 已实现movement / human / unclassified，携带摄像头、原事件身份与时间；face通知待确认 | 一次检测事件，不冒充持续有人或身份识别 |
| 可选检测 binary_sensor | 移动/人形/人脸事件脉冲 | 明确复位时长、旧事件处理；没有持续占用证据时不宣称 occupancy |
| select / switch / number | 工作模式、已确认支持的图像/夜视/布防设置、自定义灵敏度/短片长度/再触发间隔 | 由能力决定是否创建；保留 revision、SN、任务完成与报告状态 |
| camera | 按需直播、缓存封面 | 封面刷新不自动开流；标准媒体出口完成后才宣告 STREAM 能力 |
| button / action | 后续添加配对等明确操作 | 第一版不把恢复出厂、解绑、批量删除等危险操作暴露为普通开关 |

自定义工作模式仍为高/中/低灵敏度、短片 5–60 秒、再触发 5–120 秒；只在自定义模式允许对应设置，不把再触发间隔当直播超时。原固件已核实无效果的水印开关不作为“可用功能”重新暴露。具体硬件验收仍以 [功能状态](FEATURES.md) 为准。

集成使用异步客户端和统一协调器，重连与资源清理由配置项统一管理；实体属性读取内存，不各自发网络请求。设置实体写配置先读 revision，单基站串行执行，任务完成后重新读取设置；超时/unknown 不盲目重试副作用。集成卸载要关闭订阅、定时器和观看租约。

## 事件与自动化

当前使用每5秒共享轮询与升序游标补齐，仅读取 Server 已保存的事件，不改变 Agent 自有 UDP，也不唤醒摄像头。首次接入从快照tip开始，重连按游标补齐；每站每轮最多2页、每页32条。超过30秒的检测不触发自动化，有有效设备时间时同时核对设备时间。所有站本轮成功后才提交游标。日志裁剪或源序列缺口显示诊断问题实体。SSE是后续优化，当前没有长期事件连接。

专用检测事件仅接受已确认的 `camera_report_200/result_raw=1`：原始type1为movement，type5为human，其他为unclassified；尚未确认原始人脸通知类型，不伪造face自动化。PIR唤醒和短片提交不重复触发检测。断线重启后的初次接入不重放旧自动化。

后续改为SSE时继续遵守以下边界：

- 初次接入取得状态快照与一致游标边界，旧历史仅用于展示，不触发“刚检测到人”。新事件从游标之后接收，避免快照与订阅之间丢事件。
- 去重身份保留 `Server 实例 + 基站 + origin + sequence`，另带持久 journal 游标、设备时间/接收时间及 `clock_valid`。检测与短片提交是不同事件，不能重复触发同一次人体检测。
- 重连补齐可以恢复消息历史，但过期检测不重触发灯光等自动化；本版最大事件年龄为30秒。源端时间无效时按接收时间处理并标注，不能显示伪造时间。
- 裁剪导致游标失效、队列溢出或 Agent 上报 gap 时，明确告知并重新同步快照，不默默跳过；过期数据不伪装为实时状态。
- 推送有界队列、心跳、超时和退避；使用独立事件连接预算。当前 Web 只有 16 个 worker，不能把长期 SSE 连接无限放进现有控制 worker 池。
- 推送不可用时可退回有界、低频的 Server 缓存轮询；不通过反复开流检测摄像头在线。

## 直播、回放和录像的 HA 语义

HA 2026.11.1 的 Camera 支持标准流 URL 经 `stream` 转成 HLS，或原生 WebRTC；它不能直接消费我们的 `application/vnd.myvava.live-v2`。

第一阶段以 **按需标准流出口 → HA stream/HLS** 为兼容基线，复用 `live_hub` 的现有上游，后续再验证 go2rtc 的 WebRTC 提供器。具体标准出口和鉴权方式需要媒体实现验证；不得为了获得一个 URL 就把长期 token 拼进地址或去掉认证。不先另写一套自有 WebRTC 信令。

- Web、HA 观看和 NVR 共同消费同一个摄像头上游，互不覆盖需求；HA 停止观看只释放自己的租约。HA 流重连、预加载和无人观看后的实际释放需要测试，不承诺前端关闭即毫秒级休眠。
- 默认关闭 HA 预加载，`use_stream_for_stills` 不开启；仪表盘缩略图读取缓存，不以获取封面为由启动摄像头。缓存不存在或受录像解锁保护时给出明确无图/锁定结果。
- HA 原生卡片的画质和自动策略由 HA 的媒体链决定，不自动继承 VAVA Web 的“720P 起步、4 秒观察”。完整画质菜单继续在 Ingress；原生档位需单独定义与验收。
- dev.4 声明并验证 HLS STREAM；不声明双向音频，Web 对讲可用不代表 HA 对讲已经接通。
- 基站事件短片、Server 云副本、NVR 三种来源继续分开。可规划 `media_source` 浏览，但媒体解析必须保留用户权限、录像锁和按需调取进度，不把 TF 调取缓存列成云存储。
- VAVA Web “录像到本机”仍保存到观看设备；NVR 仍是 Server 两分钟分段录像。HA 的 `camera.record` 是第三种由 HA 发起、由 HA 保存的动作，不能重命名成上述任一种，也不隐式开启 NVR。
- NVR 会持续唤醒原低功耗摄像头，安装集成和打开 HA 仪表盘不能默认开启它。

## 实施顺序与验收

| 阶段 | 交付 | 必须验收 |
| --- | --- | --- |
| 1. 应用部署 | 多架构镜像、配置、Ingress、首次接入/迁移、持久目录、健康和备份 | HA OS 启停/升级/恢复；真实 HomeWRK DTLS 重连；Web 资源/API/媒体子路径；不覆盖现有配对密钥 |
| 2. 集成与事件 | 专用令牌、缓存状态/增量推送、config flow、设备/传感器/检测事件 | 2026.11.1 Marketplace 与 2026.10.x HACS；不重复实体；在线休眠、电量/充电；断线无重复自动化、不丢 gap 提示 |
| 3. 设置与媒体 | 支持的设置实体、按需 HA 直播、缓存封面 | SN/revision 冲突、unknown 任务；Web+HA+NVR 一路上游；无人观看后释放；24 小时仪表盘不反复唤醒 |
| 4. 回放与交付 | 来源分明的原生媒体入口、用户解锁、两个发布导出、文档 | 跨用户权限/423 锁定；介质故障；录像保留；卸载清理；HA/Server 重启与备份恢复 |

阶段 1 让完整管理平台可在 HA OS 中使用；阶段 2 让事件真正服务自动化；阶段 3 才宣告 HA 原生摄像头直播可用。现阶段不批量添加只有图标、没有业务链路或未经验证的 HA 功能。

验证分层：Server/客户端契约与模拟事件测试、实际 HA 版本的集成测试、hassfest + HACS 校验、应用镜像/导出布局检查，最后是真实 HA OS + HomeWRK + 摄像头验收。旧 NVR 分支的实测不能作为 HA 实测记录。

## 官方依据

下列链接于 2026-11-14 读取；API 实现另外核对 Core `2026.11.1`（tag 指向 `d8a0dc698c8946b44e455d904000db563cfbf1ba`）。

- [HACS 与 Marketplace 的迁移说明](https://hacs.xyz/docs/marketplace/)
- [Marketplace 概述](https://contributors.home-assistant.io/marketplace/)
- [集成发布](https://contributors.home-assistant.io/marketplace/guides/integrations/)、[仓库结构与应用仓库限制](https://contributors.home-assistant.io/marketplace/reference/repository-structure/)
- [`hacs.json`](https://contributors.home-assistant.io/marketplace/reference/hacs-json/)、[校验规则](https://contributors.home-assistant.io/marketplace/reference/validation/)
- [HA OS 应用](https://contributors.home-assistant.io/apps/)、[配置](https://contributors.home-assistant.io/apps/reference/configuration/)
- [Ingress、可信来源及用户头](https://contributors.home-assistant.io/apps/guides/ingress/)、[应用发现](https://contributors.home-assistant.io/apps/guides/services-discovery/)
- [Camera 实体与 HLS/WebRTC](https://contributors.home-assistant.io/core/entities/camera/)
- [2026.11.1 Camera 实现](https://github.com/home-assistant/core/blob/2026.11.1/homeassistant/components/camera/entity.py)、[Marketplace 集成实现](https://github.com/home-assistant/core/blob/2026.11.1/homeassistant/components/marketplace/repositories/integration.py)

## dev.4 原生 camera 与设置实体

原生集成与 Server 应用均升级为 `0.2.0-dev.4` 后，使用明确勾选“直播”和“配置”的集成凭据重新配置 HA 集成。状态/事件继续共用 5 秒缓存；设置按摄像头最多每 30 秒读取一次；读取短暂失败时保留上次值最多90秒，显示刷新错误与缓存年龄，过期后不可用。实体属性不单独发请求。设置读取不会唤醒摄像头。Agent每基站仅有一个任务槽，撞上状态刷新返回device_busy时，只对明确未接受的settings读取等待重试；写入或超时不重试。每次写入先重读 revision，使用摄像头 SN 和一次性请求键；超时或未知结果不自动重发。

- `camera`：按需 1080P H.264/AAC → HA Stream HLS，可放入原生 Picture Entity 卡片。dev.7在最后一次媒体请求后约5秒回收本集成的观看连接；摄像头是否休眠还取决于其他观看/NVR/事件任务。卸载主动关闭流和RAM代理；预加载会保持观看。
- 封面只从 Server 已缓存事件文件提取，最多每 15 秒刷新；没有缓存或录像库密码锁定时返回无图，不唤醒摄像头、不绕过密码。HA 原生封面暂不持久保存最后观看帧。
- `select`：工作模式、灵敏度、画面方向、抗闪烁。IR 只保留协议策略 0/1，实体默认禁用，尚未冒充“自动/常开”标签。
- `number`：短片 5–60 秒、再触发 5–120 秒（均步长 5）、音量 0–100。灵敏度和前两个数值只在自定义模式可用。
- `switch`：摄像头声音播放、检测框；仍受 Agent 的型号/固件、媒体空闲和有效算法报告检查。未满足时明确失败，不伪报成功。水印与上游直播画质不在这批设置实体中暴露。
- 设置属性分别提供 `station_saved_value`、`camera_reported_value`、`revision`、`delivery`。协议回显不证明画面或发声效果，`physical_effect_verified` 不据此置为真。

独立 HTTP 媒体出口使用专用 Bearer 头；HA 媒体 URL 只含 RAM 生成的随机回环地址，不包含长期密钥。原生画质固定 1080P，不继承 Web 的自动画质策略。HA 原生对讲、历史媒体浏览与 HA `camera.record` 独立验收尚未完成。
