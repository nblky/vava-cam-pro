# 管理 API

[Mac 单机模式](LOCAL_SERVER.md)的 `/api/v1/devices` 中，`local` 表示进程内的相机接入模块，`transport` 为 `local`。本机浏览器访问 `http://127.0.0.1:18080/`。本地和分机部署共用下面的会话及任务接口，只有分机部署使用 Agent 到 Server 的 UDP 转发。

API 由 `vava-server` 提供。前端可单独部署在其他机器；它访问 Server HTTPS，不直接连接基站摄像头端口或原厂云。Agent 只有本机受文件权限保护的控制 socket 与自有 UDP 协议。精确请求校验以 [server_web.c](../vava-server/src/server_web.c)、[api.c](../shared/api.c) 为准；本页不是完整 OpenAPI schema。

## 认证与权限

`GET /api/v1/setup` 无需登录，返回 `{ok:true,setup_required:true|false}`。仅首次安装为 true。`POST /api/v1/setup` 接收严格的 `{username,password}`，原子创建唯一首个管理员（全基站授权）并永久关闭初始化；成功后调用 `/login` 获取会话。用户名为 1–63 位字母、数字、下划线或短横线；密码为 12–128 位可打印 ASCII 字符。非法字段/凭据返回 400，已初始化返回 409，创建尝试最少间隔 500 ms，过快返回 429。初始化接口继承 Origin/JSON 校验，不能修改或覆盖已有账号，账号删除也不会重新开放。首次创建需在受信任入口完成。

`POST /api/v1/login` 接收 `username`、`password`，返回自有会话 token。后续请求发送 `Authorization: Bearer TOKEN`，POST 使用 `Content-Type: application/json`。不要把 token 放 URL。`GET /api/v1/session` 查询，`POST /api/v1/logout` 撤销；改密码为 `POST /api/v1/password` 的 `old_password` / `new_password`。修改需有效会话并验证原密码；成功返回 `reauthenticate:true`，撤销该账号的全部旧会话，其他账号的会话不受影响。新密码为 12–128 位可打印 ASCII 字符；401 原密码错误与 401 `session_required`（会话失效）需区分，429 时稍后重试。响应丢失不要自动重发，重新登录确认。

三类角色为 viewer、operator、admin，并按基站 ACL 过滤。只读用户不能修改设置或对讲，但允许读取短片及为回放创建受控 TF 调取。恢复、删除摄像头、留存清理等高权限操作由管理员执行。`/api/v1/users` 的 GET / POST 为管理员接口；其主导航入口目前未开放。

独立前端在 Server 配置精确 `--web-origin`；支持受控预检，不使用任意来源通配放行。跨机器使用受信任 HTTPS。修改密码、停用用户或改授权会撤销相关会话，不能仅靠隐藏菜单做权限控制。

## 接口入口

下表中的 `D` 为基站 ID，文件 ID 为十六位十六进制，epoch / boot 为三十二位十六进制。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /api/v1/devices` | 授权基站、当前 boot、Server epoch、请求键前缀与在线状态 |
| `POST /api/v1/devices/D/commands` | 提交白名单 Agent 命令，返回任务身份 |
| `GET /api/v1/devices/D/tasks/EPOCH/ID` | 查询持久任务及结果 |
| `GET /api/v1/devices/D/lookup/REQUEST_KEY` | 响应丢失后恢复同一次提交 |
| `GET /api/v1/devices/D/history?before=ID` | 操作历史 |
| `GET /api/v1/devices/D/events?before=ID&category=detection&serial=SN` | 分页事件，可选类别/摄像头过滤 |
| `POST /api/v1/devices/D/events/read` | `through` 已读游标，按用户/基站保存 |
| `GET /api/v1/media-capabilities` | Server 连续媒体能力 |
| `POST /api/v1/devices/D/live` | 认证媒体流，含 `boot`、`slot`、`serial`、`talk`、`format` |
| `POST /api/v1/devices/D/live/LEASE/talk` | 当前会话所属租约的 AAC 下行 |
| `GET /api/v1/devices/D/files?storage=cloud&serial=SN&page=0&from=START&to=END` | 按来源/摄像头/时间交集过滤后统计与分页；时间成对可选 |
| `GET /api/v1/devices/D/record-timeline?storage=cloud&from=START&to=END&serial=SN` | 独立于分页的整日元数据摘要；来源也可为 `server_recording` / `legacy_import` |
| `GET /api/v1/devices/D/files/ID/info` | 文件身份、来源、加密、时间和检测元数据 |
| `GET /api/v1/devices/D/files/ID/download` | 认证解密下载 |
| `GET /api/v1/devices/D/files/ID/playback` | 媒体适配播放 |
| `GET /api/v1/devices/D/files/ID/thumbnail` | JPEG 缩略图 |
| `POST /api/v1/devices/D/files/ID/delete` | 显式删除该 Server 对象，JSON 空对象 |
| `GET / POST /api/v1/archive-policy` | 管理员 Server 云留存策略 |

文件 `storage` 可为 `cloud`、`tf_export`、`tf_preview`、`legacy_import`。不能省略过滤后再把所有对象展示为云存储；TF 与云的播放选择不互相隐式回退。

## 任务请求

```json
{
  "boot": "<本次读取的基站 boot>",
  "epoch": "<本次读取的 Server epoch>",
  "request_key": "<当前前缀与随机后缀组成的 32 位十六进制键>",
  "command": {
    "command": "configure-many",
    "args": ["0", "mirror=1"],
    "camera_serial": "CAMERA_SN",
    "expected_revision": 12
  }
}
```

先读取 capabilities / status 和对应设置域 revision，再提交。`args` 为字符串数组；未知字段、非法参数与命令拒绝。任务受理不等于设置保存，更不等于摄像头生效。轮询任务完成后解析 `result`；网络响应丢失使用原 `request_key` lookup，不生成新键重发副作用操作。

任务可为 queued、dispatched、completed、expired、unknown。unknown 表示执行结果无法确认，必须核对实际状态，不能当成普通失败自动重放。切换页面或基站后，旧任务仍属于原基站，取消浏览器等待也不等于撤销已执行命令。

## 常用 Agent 命令

| 领域 | 命令 |
| --- | --- |
| 查询 | `status`、`capabilities`、`settings`、`policy` |
| 配对 | `pair-open`、`pair-close`；任务进度在状态中读取 |
| L5 本机控制 | `wake`、`sleep` 由操作员或管理员发起。`forget` 限管理员，只清除本地登记和相关配置，保留相机网络设置及历史录像。三者均向 `/api/v1/devices/local/commands` 提交槽位和 `camera_serial`。`forget` 成功回执含 `camera_reset_sent:false` |
| 名称 / 设置 | `name`、`configure-many`、`configure-pir`、`apply-settings` |
| 布防 / 计划 | `policy-config`、`plan`，使用策略域 revision |
| 摄像头维护 | `reset`、`remove`、`remove-confirm`，管理员权限及身份保护 |
| TF | `record-query`、`record-timeline`、`record-timeline-all`、`record-info`、`record-delete`、`record-export`、`record-preview` |
| 传输任务 | `export-list`、`upload-list`、`upload-task`、`nas-list`、`nas-task` |
| 基站 NAS | `nas-status`、`nas-config`、`nas-control` |
| 本地留存 | `storage-policy`、`storage-policy-set` |

`nas-status` 的 `archive_formats:["mp4"]` 表示新任务只导出 MP4，`format:mp4-h264-aac` 为 NAS 输出格式，`source_format:mpegts-h264-aac` 为基站原片格式。旧版本可返回 `["ts","mp4"]`；已有历史副本不随格式声明变更。

普通配置、策略、名称的 revision 不可混用。TF 游标需同时绑定基站 boot 和 storage generation；介质变化必须重置游标。分页不是冻结快照。能力协商后再使用新命令；不要向摄像头发送原 App 的数字命令编号。

建议复用 [api-client.js](../vava-server/web/api-client.js) 的请求封装及 [management.js](../vava-server/web/management.js) 中任务、短片调取和身份保护逻辑。独立前端可用 `tools/export_web.py` 导出。

## 整日时间轴与时间筛选

Server 的 `record-timeline` 必须显式指定来源；不能查询 TF 缓存来冒充基站时间轴。基站索引通过只读任务命令 `record-timeline SLOT GENERATION FROM TO` 查询单摄像头，必须携带 `camera_serial`；`record-timeline-all GENERATION FROM TO` 查询全部历史摄像头。首次代次可为 0，返回的非零 `storage_generation` 用于后续查询；介质变化应重新读取。能力字段为 `record_timeline`，旧 Agent 不应调用。

`FROM/TO` 为 Unix 秒，要求 `0 < FROM < TO`，摘要范围最多 48 小时，适配 23/24/25 小时的本地自然日。响应固定划分 288 个等宽区间，只输出非空区间：

```json
{"ok":true,"storage":"tf","storage_generation":123,"from":1794499200,"to":1794585600,"bin_count":288,"total":70,"unknown_clock":1,"buckets":[[120,3,3],[121,1,4]]}
```

每个三元组为 `[区间序号, 与该区间重叠的片段数, 类别位掩码]`。掩码 1=移动、2=人形、4=人脸、8=未知、16=NVR；多种类别按位合并。`total` 为范围内相交的完整片段数，不能累加区间计数代替；`unknown_clock` 单列当前来源/摄像头中无法放入日期的片段，不猜测其拍摄日。Server 来源代次为 0。

列表时间筛选和摘要都采用半开区间 `[from,to)` 的时间交集，跨午夜且尚未结束的片段也包括在内。NVR 摘要只计完整分段；未提交/删除中对象不算可播放录像。摘要仅读取索引/元数据，不传视频、不逐页查询整个目录；查询与后续列表不是冻结快照。

以上接口继承 viewer 读取权限、基站 ACL 和录像密码会话解锁；不解锁返回 423。无效/重复查询参数返回 400，不支持的来源不可隐式回退。

## 错误和媒体

401 表示会话无效，403 表示权限或租约不匹配，409 可能为并发/文件占用冲突，429 为登录限流，503 为暂时不可用。HTTP 200 内仍需检查业务 `ok` 和任务状态；保留具体错误码用于展示及处理。

`live` 的 `format` 接受 `ts`、`mp4`、`mse-v2`；`mse-v2` 是自有有界记录流，不是直接把网络 chunk 当 MP4 分片。连续切档通过受当前租约约束的 `live-quality` 命令，不能用普通写设置绕过权限。停止观看应取消接收以释放租约；详见 [实时观看](LIVE.md) 与 [SDK](../myvava-sdk/PROTOCOL.md)。

API 自动测试见 [sdk_web.py](../tests/sdk_web.py)、[sdk_record_api.py](../tests/sdk_record_api.py)、[sdk_web_media.py](../tests/sdk_web_media.py) 和前端测试。真实云存储、NAS及硬件效果的限制见 [功能状态](FEATURES.md)。

## 独立 LuCI 片段接口

LuCI 不需要启动 Server HTTP API。登录 OpenWrt 后通过 rpcd `file.exec` 调用固定只读 helper `/usr/libexec/vava-agent-records`，支持 `cameras PAGE`、`all BEFORE GEN FROM TO`、`camera SLOT SN BEFORE GEN FROM TO`。首次查询 `BEFORE=0000000000000000`、`GEN=0`；时间为 `0 0` 表示全部。后续使用返回的 `next_before` 和 `storage_generation`。二进制下载使用 LuCI `fs.exec_direct(..., 'blob')` 和同一只读 helper 的 `download SLOT SN ID GEN`；需要 `cgi-io:exec` 及该固定 helper 的执行权限。

删除通过独立的写权限 helper `/usr/libexec/vava-agent-record-delete SLOT SN ID GEN`；它不在只读 ACL 内。两种 helper 均校验参数，不接受文件路径或任意命令。最终命令为 `if-serial SN record-delete SLOT ID GEN` / `if-serial SN record-get SLOT ID GEN`；非零代次必须与当前存储一致。CLI 省略代次的旧形式继续兼容；Server 的任务仍另外使用 boot 保护。Agent 的存储代次使用启动随机值并在介质重挂载时递增，保持在 JSON 安全整数范围内，不能假定从 1 开始。

## dev-nvr 媒体与录像接口

所有下列路径均位于 `/api/v1`，继承 Bearer 登录和基站 ACL。新增接口不经过原厂账号/P2P。能力以 `GET /media-capabilities` 为准。

| 接口 | 作用 |
| --- | --- |
| `GET /media-capabilities` | `shared_live`、`transcode`、`server_recording`、可用档位与自动策略参数 |
| `GET /media-diagnostics` | 管理员查看共享源/订阅数、缓存/队列、慢消费者统计 |
| `POST /devices/D/live` | 新格式 `shared-v2`，body 同原格式，增加 `quality:0|1|2`；返回 `X-Myvava-Lease` |
| `POST /devices/D/live/LEASE/quality` | `{quality:0|1|2}`，仅影响拥有该租约的观看端，不写摄像头持久配置 |
| `GET /recording-vault` | 是否已设置、当前会话是否解锁 |
| `POST /recording-vault/setup` | 管理员一次设置 `{password}`，12–128 字符 |
| `POST /recording-vault/unlock` | `{password}`，只解锁当前登录会话；全局最少间隔 1 秒 |
| `POST /recording-vault/lock` | `{}`，清除当前解锁 |
| `GET /devices/D/nvr` | 每摄像头录像配置、revision、active/error；`quota_scope:server` 表示所有基站共用 NVR 配额，`reserved_bytes` 含活动分段预留 |
| `POST /devices/D/nvr` | operator/admin：`{serial,slot,revision,enabled,encrypted}`；加密需先设置录像密码 |
| `POST /devices/D/nvr/forget` | operator/admin：`{serial,revision}`；只移除已停用且工作线程已释放的配置，保留全部录像及索引 |
| `GET /devices/D/nvr-recordings` | 支持 `serial`、`before`（返回的十六进制序列游标）、成对 `from/to` Unix 秒；每页 32 条 |
| `GET /devices/D/nvr-recordings/ID/info` | 原编码 TS 的长度、SHA-256、时间、加密和分段状态 |
| `GET /devices/D/nvr-recordings/ID/playback` | 已认证解密并适配为浏览器 MP4 |
| `GET /devices/D/nvr-recordings/ID/download` | 已认证解密 TS；客户端按 info 的 SHA-256 验证 |
| `GET /devices/D/nvr-recordings/ID/thumbnail` | 已有录像生成 JPEG，不唤醒摄像头 |
| `POST /devices/D/nvr-recordings/ID/delete` | operator/admin；活动分段或被读取时 409 |
| `GET /devices/D/external-storage` | 管理员查看目的地及最近 32 项复制任务；不返回令牌 |
| `POST /devices/D/external-storage` | 管理员：`{revision,url,token,cloud,nvr}`；空 token 保留旧值；独立事件/录像复制 |

配置冲突返回 409，加密未设置或当前录像访问未解锁返回 423，能力未编译返回 501。设置密码后，文件列表/信息/媒体和 `record-*` 查询/调取均需解锁；API 不接受通过 URL 携带录像密码。外部存储接收协议与密钥备份边界见 [STORAGE](STORAGE.md)。

外部存储提交仍需匹配当前 revision；提交后的地址、两个开关和有效令牌均未改变时返回成功并保留原 revision，已有上传/重试任务继续。空 token 表示保留已有令牌，不能用重复保存来重置复制资格。

NVR 最多保存 4 个录像配置（整个 Server），停用并移除不再使用的配置后可登记新摄像头。新配置的请求 revision 为 0，后续使用返回值；版本号不保证连续，删除重建也不会复用旧版本号。轮询状态不能替换正在编辑表单的 revision，冲突后应重新读取再修改。

## HA / 外部系统只读集成 API

这组接口与普通Web会话分开，仅接受专用令牌 `Authorization: Bearer TOKEN`，不能使用Web token或HA长期令牌替代。管理员通过普通Web会话管理：

| 方法与路径 | 请求与结果 |
| --- | --- |
| `GET /api/v1/integration-credentials` | 凭据名称、ID、基站范围与创建时间，不含令牌 |
| `POST /api/v1/integration-credentials` | `{name,stations}`，返回 `{id,token,scope:"state_events_read",shown_once:true}` |
| `POST /api/v1/integration-credentials/revoke` | `{id}`，立即撤销 |

`stations` 使用现有基站ACL语法；管理员可创建最多32个凭据。256-bit随机令牌仅显示一次，数据库只保存SHA-256摘要；创建者必须仍为启用的管理员。此令牌不能登录Web、提交任务、观看媒体、控制摄像头或解锁录像。人类管理操作仍走普通鉴权及Origin规则。

| 只读路径 | 内容 |
| --- | --- |
| `GET /api/v1/integration` | `api:1`、持久`instance` UUID、过滤后的`devices` |
| `GET /api/v1/integration/D/state` | `station`、`online`、`cache_age_ms`、`stale`、`cursor`、`status_json` |
| `GET /api/v1/integration/D/events/AFTER` | `cursor`、`tip`、`gap`、`more`、升序`events`，每页至多32条 |

`status_json` 为已有Agent状态JSON的**字符串或null**，客户端先解析外层，再解析该字段。每站缓存上限32 KiB RAM；有读取需求时至多每30秒合并刷新一次，已有任务繁忙则等待；90秒未刷新或基站离线标为stale。Agent重启清除旧缓存。读取本接口不会开直播，也不会为每个HA实体单独发起状态任务。

`AFTER`为16位十六进制持久日志游标。首次取状态记录其`cursor`，从该位置之后消费，不将历史检测当作实时自动化。日志写入、裁剪和水位更新同事务；超出保留范围返回`gap:true`、空事件及新游标，客户端需显示诊断问题并重建基线。正常页按ID升序，`cursor`是本页最后一条或原位置，`tip`是水位；不可把普通`before`历史分页接口当成此增量协议。源端`sequence_gap`及`journal_gap`也需提示。客户端仅在成功处理后推进游标，并按原事件身份去重。

HA集成本版每5秒共享轮询，每站每轮最多2页。只触发30秒内已确认的`camera_report_200/result_raw=1`通知；原始type1=movement，type5=human，其他=unclassified。PIR/录像提交不作为第二个检测，尚未证实的人脸原始通知不猜测。

这些只读接口拒绝非GET、Origin或请求体；HA应用的8081内部listener还拒绝query和所有非白名单路由，并限制8并发、8秒上游请求及64 KiB响应。它没有宿主端口映射；外置Server直接使用其受保护HTTP(S)入口。Ingress 8099、Web回环8080与集成8081不可混用。

## HA 原生媒体与配置（dev.4）

集成凭据 `permissions` 为位掩码：1 状态/事件与设置读取，2 按需媒体，4 摄像头配置写入；必须包含 1，默认 1，旧数据库迁移保留 1。创建时可选 1/3/5/7；凭据仍不能充当 Web session，也不能解锁录像库。所有以下路由拒绝浏览器 Origin，执行基站 ACL。

| 路由 `/api/v1/integration` 后缀 | 方法 | 权限/行为 |
| --- | --- | --- |
| `/STATION/commands` | POST | 仅 settings、configure、configure-pir；封装同 Web 命令，写入必需 expected_revision 和 control 位，不支持 reset/删除/升级/任意命令 |
| `/STATION/tasks/EPOCH/ID` | GET | 仅上述设置任务；校验任务基站与命令类型 |
| `/STATION/cameras/SLOT/SN/live` | GET | media 位；标准连续 fMP4 H.264/AAC，复用 live_hub 的 1080P 上游，撤销凭据每秒检查并关闭租约 |
| `/STATION/cameras/SLOT/SN/snapshot` | GET | media 位；已有 Server 缓存事件的 JPEG，不发起基站片段调取；无缓存404，密码录像库配置后423 |

设置结果仍区分持久保存、下发阶段、摄像头回显和实际效果。请求超时可能已执行，调用方应重新读取，不能无条件重发副作用命令。原生集成监听器对 JSON 设置请求限制2047字节、JSON响应64KiB、JPEG1MiB、并发媒体4路；C服务原有总体媒体预算继续生效。
