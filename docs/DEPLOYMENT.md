# 部署与运维

使用 L5 配网固件的 VA-HS03 可直接连接 [Mac 单机服务](LOCAL_SERVER.md)。在配网页填写 Mac 的局域网 IPv4，`vava-server --local` 负责接入摄像头。其余章节介绍独立 Agent 与 Server 的部署方式，二者也可在同一设备上运行，需分别配置存储、端口及状态目录。

## 部署入口与验证范围

| 目标 | 入口 | 当前验证范围 |
| --- | --- | --- |
| Mac 单机服务 | [使用、构建与迁移](LOCAL_SERVER.md) | 实机接入、保活、唤醒、Web 与 RTSP 播放、回睡、服务重启后重新连接。见[验收记录](VALIDATION.md) |
| HomeWRK Agent | [Agent / LuCI 说明](../vava-station/README.md) | ARM64 / musl 手工部署、配对、事件与媒体已有实测 |
| 其他 OpenWrt Agent | `tools/export_openwrt.py --component agent` | 源码导出、主机构建和 helper 模拟；目标 SDK 编译/安装待验 |
| Linux / NAS 原生 Server | [Server 说明](../vava-server/README.md) | 主机构建、启动与权限回归；具体 NAS 系统待验 |
| Docker Server | `vava-server/deploy/docker` | Dockerfile / Compose 已提供；Server 镜像构建和 NAS 容器运行未验收 |
| OpenWrt Server | `tools/export_openwrt.py --component server` | 包源码及模板已提供；目标 SDK 与性能待验 |
| 独立 Web | `tools/export_web.py` | 源码导出与客户端回归；跨域需配置精确 origin 与 HTTPS |

Docker 曾用于 Linux 构建测试，不能据此声称 Server 的产品镜像已验收。原 HS003 的板级、分区、驱动、恢复串口与容量适配均未完成，不宣称可装入 16 MiB Flash / 64 MiB RAM。

## 首次部署顺序

1. 按根 [README](../README.md) 安装 C17 / CMake / OpenSSL / SQLite 依赖。完整浏览器直播还需 FFmpeg 5+ 开发库、pkg-config 和运行时 ffmpeg；只安装 CLI 不会启用持续媒体库模块。
2. 在新的私有部署目录运行 `tools/provision_server.py`，生成每基站 PSK 与录像密钥；不生成 Web 默认账号或密码。不要向已有目录重复初始化以替代升级。
3. Server 以部署用户运行，配置、数据库和密钥归该用户所有；默认 HTTP 只监听回环，远程管理使用受信任 HTTPS。首次打开网页，自行创建管理员用户名、密码并确认，完成后自动登录。在受信任本机/VPN/受限入口完成初始化，再开放远程访问；未初始化时，能访问 Web 的人可以创建第一个管理员。
4. Agent 配置基站 ID、Server 域名/IP、UDP 端口和匹配的私有 PSK 文件。安装后先执行 `vava-agent --transport-check`，确认目标 OpenSSL 具有 DTLS 1.2 / PSK 能力。
5. 在路由器配置 TF/USB 的持久挂载及录像密钥，准备支持 2.4 GHz 的专用 AP 与防火墙区域；摄像头固定网段不能与现有网络冲突。
6. 在 LuCI 启用 Agent，核对时钟、存储和 Server 连接。首次配对后在 Server 摄像头设置中明确配置工作模式。

Agent 的安装包默认停用，不能假定安装后已接管网络。录像写外部介质，不写路由器内部 Flash。只做本地配对可显式选择独立模式，云与远程管理需要 Server 配置。

OpenSSL 可能导出 DTLS 函数但裁掉所需协议/PSK。正式包要求目标依赖支持相应能力；不要替换路由器其他系统服务共用的 libssl 来掩盖不兼容。

## 首次账号与已有部署

新安装没有固定的 `admin` 或共享密码。用户名为 1–63 位英文字母、数字、下划线或短横线；密码为 12–128 位可打印 ASCII 字符，区分大小写。网页先读取初始化状态，再显示“创建管理员账号”或普通登录页；创建成功后立即登录。登录密码与录像解锁密码是不同用途。

日常修改密码：登录后点击右上角“账户 → 修改密码”，输入原密码和两遍新密码。成功后当前账号的全部旧会话失效，需使用新密码重新登录；其它账号仍可保持登录。录像解锁密码保持独立。

账号保存到私有 `state/web.sqlite3`，只保存随机盐和 PBKDF2-HMAC-SHA256（600000 轮）摘要，不保存明文登录密码。一次初始化标志与首个管理员在同一事务提交，重启后不会再次出现创建入口。账号、会话和此标志随状态目录一起备份；不要删除数据库来重置密码。

已有部署升级后仍使用原账号密码，不要求重新注册，也不会覆盖它们。自动化/兼容部署仍可显式指定 `VAVA_ADMIN_PASSWORD_FILE`（OpenWrt 为 `bootstrap`，CLI 为 `--web-admin-password-file`），从当前部署用户拥有的 0600 文件创建初始 `admin`；这个可选参数只在尚未初始化时生效。未指定时使用网页创建流程，初始化工具不再生成此文件。已有数据库即使没有有效管理员也不会开放公开创建入口，需要管理员离线恢复备份。

## 启动与检查

OpenWrt 使用 `/etc/init.d/vava-agent` / procd，日志通过系统日志查看；`vavactl` 仅对本机控制 socket 操作。LuCI“运行状态”显示服务、摄像头、时钟、存储及配对状态；这些值不写回 UCI。

Server 可用原生启动器、systemd 或 Compose。配置示例在 [server.env.example](../vava-server/deploy/server.env.example)；完整参数以对应组件说明和可执行程序 `--help` 为准。云上传和 NAS 开关默认关闭，必须分别配置并完成真实存储端验收。

## 备份与升级

升级前备份 Agent 的 UCI 配置、`/etc/vava` 私有密钥、`/etc/vava-state` 持久状态以及外部存储；[maintenance.py](../tools/maintenance.py) 仅用于 Agent 配置备份/恢复。

Server 应先正常停止，再整体复制设备登记/PSK、完整状态目录、事件归档目录和 NVR 目录（包括录像索引）。状态目录中的 `record-vault.pem`、旧事件密钥环及外部复制任务数据库都必须保留；录像密码由用户另行保管。恢复时使用原部署用户和私有文件权限。不要只复制仍在写入的 SQLite 主文件而遗漏 WAL，也不要用 Agent 维护工具替代 Server 的整目录备份。

新旧实例不能同时占用摄像头端口、同一状态目录或归档目录。停止服务后替换匹配目标 ABI 的程序，保留状态与密钥；重启后核对原配对、设置、片段数、时间和存储。升级不自动重新配对、格式化磁盘或生成新密钥。

模板、主机模拟和手工部署不替代正式安装包验收。待验清单见 [VALIDATION](VALIDATION.md)，产品能力与限制见 [FEATURES](FEATURES.md)。

## 方案一：Server 部署在家庭内网

Agent 与 Server 通过局域网 UDP 3731 通信。摄像头一路 1080P 到内网 Server；内网 NVR 按原编码保存，多个观看端复用源。Server 用 libx264 提供 720P / 360P，外网浏览器只接收选定档位。推荐有持续录像和远程观看需求时使用此方案。

通过 VPN 或 HTTPS 反向代理提供远程 Web；不把摄像头专用网段、Agent 控制 socket 暴露到外网。HTTPS 证书、登录凭据、精确跨域 origin 与局域网规则单独配置。Server 使用有足够 CPU 和磁盘的小主机/NAS；低性能路由器可设 `VAVA_LIVE_TRANSCODE=0`，此时仅 1080P，不提供独立低档位。

## 方案二：Server 部署在外网

Agent 主动连接外部 Server 域名与 UDP 3731，不要求把摄像头原厂端口映射出来。Web 单独通过受信任 HTTPS 访问，使用每基站独立 PSK 和自己的账户会话。

**共享源为 1080P，因此每路源会先占用家庭上行，再由外部 Server 转码。远端降到 360P 只能减少 Server 到观看端流量，不能减少家庭到 Server 的上行。** 先测家庭上行稳定吞吐、丢包、往返时延和四路总量；带宽不足时优先采用内网 Server，再向外复制片段。当前未实现 Agent 侧转码或自动降低 NVR 原始画质来节省此段上行。

Server NVR、事件云副本和外部复制分别配置；持续 NVR 会持续占用上行并唤醒摄像头，不能按低功耗 PIR 流量估算。外部复制使用 HTTPS，与 Agent 的自有 UDP 媒体链分开。

## 新版媒体与存储参数

启动器支持 `VAVA_LIVE_TRANSCODE=1|0`、`VAVA_NVR_DIR`、`VAVA_NVR_QUOTA_MB`。对应 CLI 为 `--live-transcode`、`--nvr-dir`、`--nvr-quota-mb`；事件归档沿用 `VAVA_FILE_QUOTA_MB`。两个目录应位于持久磁盘，不放路由器内部 Flash。FFmpeg 开发库新增 libswscale；低画质编码器要求可用的 libx264。HTTPS 外部复制需 libcurl，关闭构建选项 `VAVA_EXTERNAL_CURL` 时界面显示不可用。

本分支新增共享源控制要求同步升级 Agent 与 Server；只升级 Server 时保留旧兼容直播链路。2026-11-13 已同步手工部署 HomeWRK ARM64 / musl Agent、LuCI 文件与本机原生 Server，部署前备份程序、配置、配对、密钥和 Server 数据，升级后校验 17 个路由器文件哈希。正式 OpenWrt SDK 安装包、Docker Server 产品镜像仍未验收。

本次发现实际 U 盘为 exFAT，而既有 fstab 指向另一张 ext4 盘的 UUID。仅修正当前介质的 UUID、类型、挂载点和权限掩码，未格式化或改分区；Agent 恢复存储及事件队列。exFAT 必须配置私有 `uid/gid` 和 `fmask/dmask`，不能依赖 `chmod` 获得逐文件权限。短片写入、认证读出和索引成功不代表断电可靠性已验收，介质故障仍需独立测试。
