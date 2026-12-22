# 原厂 HS03 在普通 Linux 上配对

适用原厂应用 1.4.0.54。此工具通过本机 Agent 收取相机的配对申请，供操作者确认后才发送目标 Wi-Fi 设置。相机需要保持原厂系统。已运行 OpenIPC 的相机不会发送这套申请。

## 先选好网络

| 希望的用法 | 配对时 | 日常使用 |
| --- | --- | --- |
| 相机接现有家庭 Wi-Fi | 临时热点接入软件基站，供相机访问 `172.26.168.1` | 在家庭网关设 `172.26.168.1/32` 的下一跳为 Linux 主机家庭网 IP。Linux 主机持续持有固定地址，相机与主机在同一局域网且允许互访。部分路由器禁止从 LAN 收包再从同一个 LAN 转出，需要实测 |
| 不改家庭路由器 | 临时热点接入隔离的相机网络 | 在同一相机网络长期提供独立的 2.4 GHz WPA2 AP，例如接在软件基站第二个网口的普通 AP。正式 SSID 可用 `VAVA-` 前缀。Linux 主机另一个接口接家里供 NAS 或 HA 使用 |

这两种用法都需要同一个 Agent 完成临时和正式配对。相机拿到 SSID 后先尝试切网，再访问 `172.26.168.1`，通过正式应答才保存设置。即便只做初次配网，也要先准备好正式网络。原厂普通配对没有基站地址字段。上层平台地址可在 Agent 的 `--server-host` 设置，需同时提供 `--device-id` 和 `--server-key-file`。

## 主机准备

1. 使用运行 Linux 的主机。试验包包含 ARM64 glibc 程序，在 Ubuntu 24.04 ARM64 上用 Clang 构建，依赖 `libssl.so.3` 和 `libcrypto.so.3`。其他架构可从项目根目录用 `CC=clang cmake -S . -B build-linux -DVAVA_BUILD_SERVER=OFF -DBUILD_TESTING=OFF`，再运行 `cmake --build build-linux --target vava-agent vavactl`。交互工具使用 Python 3。使用主机网络，需要从 `/proc/net/arp` 看到相机真实的单播 MAC。普通容器端口映射可能看不到它。
2. 预先设置一个独立网桥 `br-hs03`，保持地址 `172.26.168.1/24`。临时 AP 的 DHCP 只服务这座网桥，例如分配 `172.26.168.50` 到 `172.26.168.99`，掩码 `/24`，网关 `172.26.168.1`。使用独立正式 AP 时将其也接到这个网桥并关闭 AP 自身的 DHCP。不要把家庭主网桥接进这个 DHCP 范围。原厂 `/16` 也可试。关闭临时热点后保留 Linux 上的固定地址。
3. 相机需可访问 Agent 的 TCP 16154、18154、20154。Agent 向相机发送 UDP 20154 唤醒。实测前先检查互访和回程，原厂基站若仍在运行，应避免同一网络内地址冲突。家庭网络示例为网关 `192.0.2.1`、NAS `192.0.2.10`、相机 `192.0.2.42`，路由只需在网关设 `172.26.168.1/32 via 192.0.2.10`。以上地址只用于隔离测试。
4. 选择一个临时热点来源。外部 AP 通过工具的 `--show-ap` 查看本次临时 SSID 和密码，由操作者启停，Agent 不负责关闭外部 AP。可选脚本 `tools/hs03_pair_ap.py` 只启动和关闭专用临时 AP，使用已命名为 `hs03pair0` 的独立空闲无线接口、上述网桥、systemd、iproute2、`/usr/sbin/hostapd` 和 `hostapd_cli`。脚本固定 2.4 GHz 信道 6，要求该网卡有 AP 模式。脚本不建网桥、不启动 DHCP、不提供正式 AP。已预留服务名 `vava-hs03-pair.service`。仅在准备好这些条件的 Linux 主机上，将脚本以 root 所有且模式 0755 安装，并给 root 运行的 Agent 加上 `--ap-helper /opt/hs03/tools/hs03_pair_ap.py`。临时参数来自标准输入，关闭时删除配置，瞬态服务最长运行 330 秒。脚本的系统接口目前只做过模拟测试。

## 操作

以下例子在解压后的目录运行。准备一个仅自己可读写的 `state` 目录。如果只想识别 MAC，可省略 `--ssid` 和 `--password-file`。需要正式配对时准备权限 0600 的 `wifi.key`，内容为正式网络口令一行。将 `Home IoT` 换成正式 SSID。现有 Agent 支持 SSID 1–31、口令 8–31 个可打印 ASCII 字符。先用测试网络，旧式临时配对不提供强设备身份验证。

```sh
./vava-agent --state-dir ./state --bind 172.26.168.1 --ssid 'Home IoT' --password-file ./wifi.key
```

在同一主机另一个终端运行下列其中一条。第一条只识别且显示完整 MAC。第二条可选择设备并下发配置。两次操作会分别开窗口，可能需要再次按相机配对键。实际配网直接运行第二条即可。外部 AP 配合 `--show-ap` 使用。使用自动管理的临时热点时可以省掉该选项。

```sh
python3 tools/pair_camera.py --socket ./state/control.sock --identify-only --show-mac --show-ap
python3 tools/pair_camera.py --socket ./state/control.sock --show-ap
```

进入窗口后按相机配对键，核对相机序列号尾号，输入设备编号并回车。工具默认隐藏部分标识。号码只绑定这次连接，断线重连后需核对新号码。候选为空时检查热点、DHCP、路由、邻居表、旧配对记录或 MAC 限定。已在该 Agent 完成登记的设备不会自动覆盖旧记录。只识别模式不发正式 Wi-Fi，不登记相机，设备端可能结束配对或等待重试。

在 `waiting_formal_connection` 停留说明已经收到临时应答，需检查正式 Wi-Fi、固定地址和 MAC。`completed` 表示 Agent 收到正式确认。重启后是否保存、PIR 和无线保活能否长期工作还需要真机验证。旧 `pair-open`、Web 和 LuCI 保持原有自动发放逻辑，新确认流程只在本机工具开放。测试包不包含上层 Server，也不会修改主路由器。
