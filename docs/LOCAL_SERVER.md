# VA-HS03 在 Mac 上独立运行

2026 年 12 月 18 日。适用对象为原厂 LiteOS 1.4.0.54 加 L5 配网修改的摄像头。相机保留原有 STM8 和 Hi1131 固件。L5 提供手机配网页和可设置的服务器 IPv4。仅有原版固件的摄像头仍沿用原版专用网络配对方式。

## 在 Mac 上使用

首次使用先按下方[构建和迁移](#构建和迁移)安装。以下双击入口位于仓库的 `tools/macos/` 目录，启动服务使用系统 Python 3，预览需要 `ffplay`。

1. 双击 `打开VAVA本地服务.command`。它复用已有进程，或启动服务并打开 `http://127.0.0.1:18080/`。全新安装在网页创建管理员。若安装时已经提供 `initial-password`，初始用户名为 `admin`，双击 `复制VAVA初始密码.command` 后粘贴密码。改过密码后请用新密码。浏览器和 RTSP 在本机回环地址监听。
2. 点击相机卡片观看。首页封面来自最近的事件短片，没有短片也能点击观看。关闭最后一个观看窗口后，若没有录像或设置等任务，服务等 15 秒发出休眠请求。只打开概览或检查状态不会唤醒相机。
3. 在“摄像头设置 → 名称与设备信息”点“手动唤醒”。单独唤醒不会打开播放器，相机上线时仍可能短暂上传视频。请求休眠后看状态是否变成已观察到休眠。只剩保活连接时仍可唤醒。刚重启服务时网页先就绪，实测一次等了约 73 秒相机才重新连齐三路。
4. 也可双击 `HS03本机预览.command` 观看第一台摄像头，或在本机播放器中打开 `rtsp://127.0.0.1:18554/camera/0/1`。此地址提供 H.264 视频，网页观看支持音视频。`停止VAVA本地服务.command` 正常关闭服务。停止前先结束观看、录像和配对。

### 时区与摄像头画面时间

本机启动脚本会读取 Mac 当前时区，把 UTC 偏移传给相机校时。中国标准时间会使用 `+28800` 秒。这个值用于原厂相机的 OSD 和内部 RTC，不是网页的显示格式。更改 Mac 时区后重启本地服务，并让相机重新唤醒或打开一次直播，才会收到新的校时包。原厂 App 的时区设置同样作用于基站校时和计划时间。

从旧预览程序迁入的相机无需重新配对，原始登记保留在旧目录。迁入的 PIR 为手动控制，服务不会为了接管设备主动改写布防档位。空闲休眠独立开启。**需要 PIR 事件录像时，在“布防与休眠”中明确选择布防策略，保存并核对 MCU 报告。** 手动模式在本机没有自动布防目标，也不会自动触发策略录像。需要长期运行时保持 Mac 在线，并在路由器上固定相机所用的 Mac 地址对应的 IPv4。本次没有配置开机自启。

“摄像头设置 → 图像与日夜 → 红外补光灯”决定暗处是否允许补光。关闭后，滤光片仍会随光感自动切换，画面也可能转为黑白。相机上报的开关值无法说明灯此刻是否点亮或滤片所在位置。**检查光感时保持直播播放。** 主控关断后 STM8 会跳过常规测光，此时遮光可能没有反应。详见 [实机记录](VALIDATION.md)。

## 新增相机或更换无线网络

打开“本地服务 → 摄像头配对”，开启 180 秒登记窗口。按住相机电源键约 5 秒松开。手机连接免密热点 `HS03-Local`，在手机上手动设地址 `192.168.43.2/24`、网关 `192.168.43.1`，打开 `http://192.168.43.1/`。填入家庭 2.4 GHz WPA2 网络和 Mac 的局域网 IPv4。手机收到提交确认后切回家庭网络，等待管理页显示登记完成和相机重启上线。详细长度限制及各阶段的状态见 [App 与配对](HS03_APP.md)。

- Wi-Fi 密码由手机提交给相机。Mac 负责在同一局域网内登记相机的序列号和 MAC。绑定地址要与 `camera-ip` 文件中的地址一致。跨 VLAN、客户端隔离或邻居表不可用可能阻止识别。
- 同一序列号和 MAC 重新登记会保留已有位置、设置和历史视频。新登记的相机按日常模式启用 PIR 托管、检测确认和 15 秒空闲休眠。上述原预览登记单独按手动模式导入。
- 管理员“仅移除服务器登记”会清除本机登记、名称、策略、已保存相机参数。保留历史录像和摄像头 Wi-Fi、服务器地址。再次使用要重新登记。恢复出厂与清除相机配对是另外的操作。切换路由器时可直接重新登记。

## 连接与数据

相机主动连接 Mac 上的 TCP 16154（控制）、18154（媒体）、20154（保活）。唤醒通过已建立的 TCP 保活连接和发往相机 UDP 20154 的单播协作完成。单机服务把相机协议处理放在 `vava-server` 进程内，不用在路由器上安装 Agent 或开放上游 UDP 3731。`/api/v1/devices` 返回 `transport=local`。设备列表中的 `local` 表示服务端相机接入模块，实际相机在线情况看各自连接及上报时间。

应用目录是 `~/Library/Application Support/VAVA Local/`。`app` 是已安装程序及 Web，`data` 包含账户、配置和录像，`camera-ip` 只含服务监听的 LAN IPv4，`service.log` 用于排查启动问题。首次登录凭据由安装时创建的 `initial-password` 提供。账号已存在时，重启不会重设密码。新目录没有初始密码文件时，首次打开管理页可创建管理员。

| 路径 | 用途 |
| --- | --- |
| `data/state/cameras/` | 登记、PIR 策略、偏好、事件队列和本机相机控制套接字 |
| `data/state/cameras/recordings/` | PIR 事件原片与索引，配置上限 4096 MiB，位置在 Mac 上 |
| `data/recordings/` | 摄像头上传的事件原片和按需调取缓存，配额 10240 MiB；JPEG 缩略图由 Web 接口从本地原片按需生成，并由网页会话缓存 |
| `data/nvr-recordings/` | 旧版本可能留下的持续录像目录；本地直连服务不读取或更新 |
| `data/record-keys` | 归档密钥。备份时和数据一起妥善保管，丢失后可能无法读回录像 |

运行 `python3 -B tools/local_mac.py status` 可查看本机状态和上次上报的电量。充电时根据同一心跳按[原厂充电曲线](HS03_BATTERY.md)估算，括号内保留相机原报值。待机保活不会刷新电量。15% 低电提示、90 秒上报过期与 180 秒离线提示的依据见 [原厂基站行为](HS03_BASE.md)。PIR 的模式配置、当前档位和视觉检测是三类报告。事件消息由本机事件日志接收，事件原片保存在 Mac 本地录像目录；网页查看时，封面由本机从原片按需生成并缓存。扬声器仍需实际听测。详见 [原厂 App 控制项](HS03_APP.md)。

本地直连部署不启用独立 NVR、云存储上传、NAS 备份或外部复制队列。旧版本留下的 `data/nvr-recordings/` 或 `data/state/external-copy.sqlite3` 仅作为回滚数据保留，新服务不会打开或更新它们；网页也不会显示这些入口。

## 构建和迁移

以下命令在服务仓库根目录下执行。这台 Apple Silicon Mac 已有 CMake、Clang、OpenSSL 3、SQLite、FFmpeg 开发库、pkg-config 和 FFmpeg 命令行程序。这里只安装 vava-server 子目录的产物。构建细节见 [项目构建说明](../README.md#构建与验证)。

```sh
cmake -S . -B build-hs03-local -DCMAKE_BUILD_TYPE=Debug -DVAVA_BUILD_LOCAL=ON -DBUILD_TESTING=ON \
  -DOPENSSL_SSL_LIBRARY=/opt/homebrew/opt/openssl@3/lib/libssl.dylib \
  -DOPENSSL_CRYPTO_LIBRARY=/opt/homebrew/opt/openssl@3/lib/libcrypto.dylib \
  -DOPENSSL_INCLUDE_DIR=/opt/homebrew/opt/openssl@3/include
cmake --build build-hs03-local -j 6
ctest --test-dir build-hs03-local --output-on-failure -R '^(agent-l5|local-server|hs03-power|web-state)$' -j 3
vava_root="$HOME/Library/Application Support/VAVA Local"
cmake --install build-hs03-local/vava-server --prefix "$vava_root/app.next"
```

新安装时以当前用户创建私有应用目录（0700），把 `app.next` 改名为 `app`。创建仅本用户可读写的 `camera-ip`，填写本机固定的 LAN IPv4，运行 `python3 -B tools/local_mac.py open`。如需迁移旧预览，仅在首次启动前创建 `data/state`（0700），停止旧进程后执行以下命令。将 `OLD_PREVIEW_RUN` 替换为旧预览私有 `run` 目录的绝对路径。

```sh
"$vava_root/app/bin/vava-server" --import-preview OLD_PREVIEW_RUN "$vava_root/data/state/cameras"
```

导入仅适用于有完整 `registry.bin`、没有 `policies.bin` 的旧预览目录。目标必须尚不存在。已有策略的正式部署请原样保留完整数据。升级前先停止观看和录像，停止服务后将现用 `app` 移到一个未占用的备份目录，再将 `app.next` 改名为 `app`。保留 `data`、`camera-ip` 以及原有账号。若新版启动失败，停止新进程后换回备份的程序目录。旧预览和新服务器使用相同的相机端口，同一时刻只运行一个。

实机结果与未覆盖项目见 [验收记录](VALIDATION.md)。
