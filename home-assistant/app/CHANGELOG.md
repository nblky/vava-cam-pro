# 0.2.0-dev.5

- HA OS 应用新增 `mode: local`，可由应用内 Server 直接接收摄像头控制、媒体和保活连接。
- 本地模式映射 TCP 16154/18154/20154 与 UDP 20154；远程模式继续使用 Agent UDP 3731。
- HA 镜像编译时启用本地摄像头模块，并补充两种部署和事件通知说明。

# 0.2.0-dev.4

- 原生 HA camera 按需 HLS：1080P H.264/AAC，复用共享取流，RAM 回环桥不向媒体 URL 写入长期令牌。
- 原生 select/switch/number：工作模式、自定义参数、画面方向、抗闪烁、音频和检测框；配置使用 SN 与 revision 守卫。
- 集成凭据新增独立直播/控制授权，旧凭据保留只读。缓存封面受录像密码锁定保护。
- 设置显示基站保存值、摄像头报告值和下发阶段；实际画面/发声效果仍需逐项实机验收。

# 0.2.0-dev.3

- 对讲观看租约失效时立即释放麦克风权限，旧连接关闭不影响后来建立的对讲。
- 启动时检查共享媒体缓冲分配，避免分配失败后留下不能服务的直播通道。
- 已有数据库或媒体而存储密钥缺失时拒绝生成替代密钥，保留恢复现场。
- 两个 HA 入口并行排空，为 Server 提交 NVR 尾段预留停止时间；超时强制退出后正确回收子进程。

# 0.2.0-dev.2

- 修复局域网 HTTP / HA Ingress 的封面缓存编号与下载 SHA-256 校验。
- 当前用户的观看封面保留在浏览器标签页会话中，刷新后恢复；退出登录清除。
- 封面失败在卡片下方显示原因，不再只留下空白画面。

# 0.2.0-dev.1

- Add scoped, revocable read-only integration credentials and an internal API on port 8081.
- Share station status in bounded RAM caches; add ordered event cursors and explicit pruning gaps.
- Provide a separate native integration package for HA 2026.11 / Marketplace and HA 2026.10 / HACS.

# 0.1.0-dev.1

- 初版 HA OS 应用包：现有 C Server、FFmpeg 与管理 Web。
- 可信 Ingress、显式用户角色/基站权限、独立录像解锁。
- 空设备启动、现有身份登记导入、独立持久媒体目录与冷备份。
- 原生 HA 实体、检测自动化、camera 卡片与 Marketplace/HACS 集成在后续阶段实现。
