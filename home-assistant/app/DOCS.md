# VAVA Home Server（开发预览）

应用运行管理 Web、Server 及 FFmpeg，支持两种接入方式：`mode: remote` 由 OpenWrt `vava-agent` 连接摄像头，`mode: local` 由 HA 应用内的本地 Server 直接接收摄像头的控制、媒体和保活连接。两种模式共用管理 Web、事件、封面和 HA 原生集成；不能同时为同一摄像头启用两个 Server。

此应用包不能通过 Marketplace/HACS 安装。HA 原生实体、按需直播和设置使用另一份独立集成包。

## 安装与首次配置

从开发主仓库执行 `python3 tools/export_home_assistant.py dist/ha-app`，将导出目录内的 `vava-home` 放到 HA 的本地应用目录。刷新应用商店后安装 VAVA Home Server。本地构建需要下载 Debian 依赖及 libcoap 源码。当前版本为开发预览，实际验证情况见开发仓库 `docs/HOME_ASSISTANT.md`。

应用可以空设备启动。首次使用，在应用配置中添加明确批准的 HA 用户：

```yaml
ingress_users:
  - user_id: 0123456789abcdef0123456789abcdef
    role: admin
    stations: '*'
```

示例 ID 是占位符，需替换为 HA 用户资料中的用户 ID；不要填写访问令牌。`role` 为 admin/operator/viewer。非管理员可用逗号分隔基站 ID 限制权限。未登记用户或缺少身份头时拒绝访问，不会把首次访问者自动提升为管理员。修改授权后重启本应用生效，已有连接会断开。默认侧边栏仅对 HA 管理员显示；这不代替后端授权。

Ingress 使用 HA 登录，不要求另建 VAVA 密码。录像解密密码仍按每个 VAVA 观看会话单独输入；刷新页面会创建新会话，需要重新解锁。应用没有公开 Web 端口。

## 选择接入模式

默认配置是 `mode: remote`，适合已经运行 HomeWRK/OpenWrt Agent 的设备。保持 `device_keys_file` 指向原 Server 的密钥表，并把 Agent 的目标改为 HA 主机的 UDP 3731。

如果不再使用基站，先在应用配置中改为 `mode: local`，然后保存并重启应用。此模式会启动 `vava-server --local`，在 HA 主机上开放摄像头所需的 TCP 16154、18154、20154 以及 UDP 20154；不读取 `device_keys_file`，也不监听旧的 Agent UDP 3731。将摄像头的服务器地址填写为 HA 主机局域网 IPv4，确保家庭网络允许摄像头访问这四个端口。首次登记在 VAVA Web 的“摄像头配对”中打开窗口，再按相机的配对键操作；应用数据目录中的 `state/cameras` 保存登记、策略和事件状态。

HA OS 的应用端口映射必须保留上述本地模式端口，且宿主端口要与容器端口相同：摄像头协议使用固定的 16154、18154 和 20154，不能通过配网页填写自定义端口。若宿主机已有其他服务占用这些端口，应先停用冲突服务或把本地 Server 放到另一台主机；不要只修改映射端口。`control_port`、`media_port`、`alive_port` 仅供隔离测试使用，正常部署保持默认值且三者必须不同。

## 接入现有基站

把原 Server 的 `devices.keys` **私密复制**到 HA `/share/vava-home/devices.keys`，在配置中填写 `device_keys_file: /share/vava-home/devices.keys`，再重启应用。文件内容必须是现有基站身份与原 PSK，不能重新随机生成，否则基站无法连接。应用仅导入空表或一致的表；不会覆盖已有不同的登记。后续启动保留此导入文件，或将该配置清空。不要把密钥写进 YAML、日志、Git 或截图。

确认应用正常运行后，再把 OpenWrt Agent 的服务器目标改为 **HA 主机 LAN IP + 映射 UDP 端口（默认3731）**。一次只连接一个 Server，保留原目标以便回退。应用不更改配对、摄像头 Wi-Fi、USB 档案或 Agent 密钥。迁移现有 Server 数据库/录像库需停机一致备份，本版不自动复制或合并旧库。

## 存储与录像

- `/data/vava-home`：数据库、登记、加密密钥；包含在应用冷备份中。
- 默认 `/media/vava-home/event-clips`：云副本与按需调取缓存，各自语义沿用原平台。
- 默认 `/media/vava-home/nvr`：NVR 两分钟分段录像，独立于浏览器“录像到本机”。
- `event_quota_mb` 和 `nvr_quota_mb` 是各库配额，预留至少128 MiB可用空间。`live_transcode` 控制多档画质转换，受 HA 主机 CPU 能力影响。
- `/media` 必须由 Supervisor 正常挂载、可写。目录不可用、符号链接或空间不足时拒绝启动，不回退到容器层。
- `/media` 同时属于 HA 媒体目录。关闭文件加密后，具有 HA 媒体或文件系统访问权限的用户可能直接读取文件；VAVA 的页面权限不替代 HA 媒体权限。需要密码保护的 NVR 应开启文件加密。
- 媒体目录不会被应用备份自动打包；HA 的媒体备份策略需另行设置。数据库与存储密钥缺一不可，丢失密钥无法恢复加密内容。
- 默认不开启 NVR、不启流、不唤醒摄像头；健康检查只检查本应用。

应用正常停止时释放直播并等待 Server 收尾。不要用 HA 访问令牌代替录像密码。卸载前按需导出配置、密钥和媒体；此包不自动删除基站录像。

## 备份与恢复

应用冷备份包含 `/data/vava-home`，**不包含 `/media` 视频**。先停止应用，再对数据和媒体作同一时点的备份；保留隐藏文件、目录结构、文件权限与 UID/GID 10001。媒体目录中的索引、描述和视频应一起保存，不能只复制 MP4 或加密文件。原生集成的专用令牌和配置由 HA Core 另行备份。

恢复时先停止应用，恢复同一套数据库、`devices.keys`、完整 `record-keys` 与媒体目录，再启动。`record-keys` 包括 `active` 和所有历史 `.key`，轮换后的旧密钥不能省略；NVR 的密码封装配置也属于数据库备份。若配置了 `device_keys_file`，该导入文件须与已恢复登记一致，或清空导入选项以使用持久登记。

只有全新空库可以自动创建存储密钥。已有状态/媒体且密钥目录为空时，启动会拒绝生成替代密钥，并提示恢复原 `record-keys`；新密钥不能解开旧录像。密钥损坏或与已加密归档不匹配也不会使旧文件变成可播放内容。不要通过清空数据库、删除索引或重建密钥消除启动错误。

恢复完成后核对 Server 身份、基站登记、片段数量和实际解密回放；录像密码仍需用户输入，浏览器的旧解锁会话不会恢复。已通过隔离目录的密钥缺失/复制恢复、加密格式回归，以及将真实应用冷备份与媒体副本恢复到无网络容器后的启动/停止和身份/密钥核对；HA OS 整机恢复、介质断电恢复仍待实机验收。

### 两种部署方式

**整个服务部署到 HA OS**：导出并安装 `home-assistant/app` 生成的本地应用。选择 `mode: remote` 时，应用内运行 Server、Ingress Web、事件存储和 FFmpeg，读取 `/share/vava-home/devices.keys`，并让 OpenWrt Agent 连接 HA 主机的 UDP 3731。选择 `mode: local` 时，不使用 Agent 或 `devices.keys`，应用直接接收摄像头的 TCP 16154/18154/20154 和 UDP 20154；把摄像头服务器地址填写为 HA 主机 LAN IPv4，并保留这些固定端口。两种模式都不要把管理 Web 或摄像头端口暴露到公网。

**服务运行在 Mac、NAS 或其他主机**：在 Server Web 的“外部集成”创建专用令牌，按需勾选“直播和缓存封面”“摄像头设置”，再在 HA 安装 `custom_components/vava_home`，填写外部 Server 的 HTTPS 或可信内网地址和令牌。HA 只访问该 Server 的状态、事件、最新缓存封面和按需直播；不会在 HA 内重复实现摄像头协议。

### 在线画面、最新封面和通知

原生 HA `camera` 实体使用按需 HLS。打开 more-info 或 Picture Entity 卡片时才唤醒摄像头，关闭后释放观看租约；不要启用 `preload_stream` 或常显直播卡片，否则电池摄像头会持续工作。实体的静态画面只调用 Server 的缓存 `snapshot` 接口，不因刷新仪表盘而唤醒摄像头。Server 没有缓存时显示无图，事件原片仍可在 VAVA Web 的事件短片页查看。

事件通过 `vava_home` 的 `event` 实体进入 HA。它会发送 `movement`、`human` 或 `unclassified` 事件；手机推送由 HA 自动化完成，例如：

```yaml
automation:
  - alias: VAVA 摄像头检测通知
    triggers:
      - trigger: state
        entity_id: event.vava_home_camera_detection
    conditions:
      - condition: template
        value_template: "{{ trigger.to_state.attributes.event_type in ['movement', 'human'] }}"
    actions:
      - action: notify.mobile_app_your_phone
        data:
          title: VAVA 摄像头
          message: "{{ trigger.to_state.attributes.event_type }} 检测事件"
```

实体 ID 会因设备名称变化，请在 HA 开发者工具中替换为实际的 `event.*` ID。通知自动化不会主动打开直播。

## HA 原生集成、实时画面和通知

开发主仓库执行 `python3 tools/export_home_assistant.py --integration dist/ha-integration`，单独导出 `custom_components/vava_home` 与 `hacs.json`；不要将本应用仓库作为 Marketplace 集成仓库。正式商店发布与安装验证尚未完成，开发验证可将 `custom_components/vava_home` 复制到 HA 配置目录并重启 Core。

1. 在 VAVA 管理 Web 的“外部集成”创建只读令牌，可限制允许访问的基站。令牌只显示一次，Server 仅存摘要；不要使用 HA 长期访问令牌或 Web 登录密码代替。
2. HA 的“设备与服务”添加 **VAVA Home**，本机应用地址填写 `http://local-vava-home:8081`，输入刚创建的专用令牌。外置 Server 则填其明确的 HTTP(S) 地址，跨不可信网络使用 HTTPS。
3. 该 8081 listener 仅在应用内部网络开放，无主机端口映射，仍须令牌鉴权，仅有状态/事件读取能力。8099 为 Ingress，8080 仅容器回环，均不作为此集成地址。
4. 集成每 5 秒共享轮询 Server 缓存，不为状态/电量开直播。提供电量、最后报告、休眠状态、连接/充电、存储摘要与检测事件；首次接入跳过历史。自动化可使用检测事件实体的 movement / human 事件，未知类型为 unclassified。
5. 撤销令牌立即阻止读取；HA 支持重新鉴权与重新配置地址。同一 Server UUID 不重复建集成，换地址不会静默连接另一 Server。HA 配置会保存此专用令牌，应保护 HA 备份；不会保存录像密码。

观看封面在当前浏览器标签页会话保留，刷新后恢复；关闭标签页或换设备后从已有事件短片取首帧。封面不主动唤醒摄像头。


## dev.4 原生 camera 与设置

应用与独立集成都需升级到dev.4。外部集成凭据默认仍只读，按需单独授权直播/缓存封面和摄像头配置。HA原生卡片通过Stream/HLS播放共享1080P源；关闭后的停止时机遵循HA空闲超时。缓存封面不会唤醒摄像头；密码保护的录像仍需管理Web当前会话解锁，集成令牌不能绕过。

设置实体区分持久保存值、摄像头报告与下发阶段，不把回显等同于实际效果。详见独立集成README及主仓库docs/HOME_ASSISTANT.md。首次部署应用不会自动为其他HA用户创建高权限集成凭据。
