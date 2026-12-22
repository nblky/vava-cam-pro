/* VAVA Home management shell; camera configuration and media behavior are independent of presentation.
 * A saved station preference, a transport echo and a hardware effect differ. */
(() => {
'use strict';
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const haIngress=globalThis.VAVA_CONFIG?.haIngress===true;
const connectionStorageKey=haIngress?'vavaConnection:'+VavaAPI.normalizeBase(globalThis.VAVA_CONFIG.apiBase):'vavaConnection';
const loginHintStorageKey=haIngress?connectionStorageKey+':loginHint':'vavaLoginHint';
const cameraName=d=>d?.profile?.name||`摄像头 ${(d?.slot??0)+1}`;
function nameArgument(value) {
  const bytes=new TextEncoder().encode(value);
  if([...value].length>32 || bytes.length>96 || /[\u0000-\u001f\u007f-\u009f\u2028-\u202e\u2066-\u2069\ud800-\udfff]/u.test(value))
    throw Error('名称最多 32 个字符、96 个 UTF-8 字节，不能包含控制字符。');
  return bytes.length?Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join(''):'-';
}
function mergeDraft(draft, source) {
  const d = draft || {base:{}, values:{}, dirty:new Set(), conflicts:new Set()};
  for (const [k, value] of Object.entries(source)) {
    const v = String(value ?? '');
    if (!d.dirty.has(k)) { d.base[k]=v; d.values[k]=v; d.conflicts.delete(k); }
    else if (d.base[k] !== v) d.conflicts.add(k);
    else d.conflicts.delete(k);
  }
  return d;
}
function editDraft(d, k, value) {
  d.values[k]=String(value);
  if (d.values[k] === d.base[k]) { d.dirty.delete(k); d.conflicts.delete(k); }
  else d.dirty.add(k);
}
function commitDraft(d, sent) {
  for (const [k, v] of Object.entries(sent)) {
    d.base[k]=String(v); d.conflicts.delete(k);
    if (d.values[k]===String(v)) d.dirty.delete(k);
  }
}
function discardDraft(d, source) {
  d.dirty.clear();d.conflicts.clear();return mergeDraft(d,source);
}
const validPercent=n=>Number.isInteger(n)&&n>=0&&n<=100;
const validReportTime=t=>Number.isSafeInteger(t)&&t>0&&Number.isFinite(new Date(t).getTime());
const externalPower=p=>p===1?true:p===0?false:null;
function batteryLevel(report,raw) {
  if(!validPercent(raw))return null;
  const charging=externalPower(report.power_raw);
  const estimated=charging===true&&raw<100&&validPercent(report.charge_percent)&&report.charge_percent<100;
  return {percent:estimated?report.charge_percent:raw,charging,estimated};
}
const batteryLabel=b=>`${b.percent}%`;
function batteryReading(d) {
  const age=d?.heartbeat_age_ms;
  if(!Number.isFinite(age)||age< -1)return null;
  const last=d.battery_samples?.[0];
  // A restored sample is historical only. It must never mask a new, invalid report.
  const restored=age===-1&&d.paired===true&&validReportTime(last?.at_ms);
  if(age<0&&!restored)return null;
  const level=batteryLevel(restored?last:d,restored?last.percent:d.battery_raw);
  if(!level)return null;
  const fresh=!restored&&d.heartbeat_current===true&&age<15000;
  // Older agents omit battery_low. An explicit null on a new server means unknown.
  const low=fresh&&level.charging===false&&(own(d,'battery_low')?d.battery_low===true:level.percent<=15);
  return {...level,fresh,low};
}
const batteryPower=battery=>battery.charging===true?(battery.percent===100?'已充满':'充电中'):battery.charging===false?'电池供电':'供电状态未知';
function batteryReportTime(d,snapshot) {
  if (!batteryReading(d) || snapshot?.clock_valid!==true || !Number.isFinite(snapshot.unix_seconds)) return null;
  const last=d.battery_samples?.[0];
  if(validReportTime(last?.at_ms)&&(d.heartbeat_age_ms===-1||
     (last.percent===d.battery_raw&&last.power_raw===d.power_raw)))return last.at_ms;
  if(d.heartbeat_age_ms<0)return null;
  const milliseconds=snapshot.unix_seconds*1000-d.heartbeat_age_ms;
  return validReportTime(milliseconds)?milliseconds:null;
}
function batteryTimeText(milliseconds) {
  return milliseconds===null?'报告时间未知':new Date(milliseconds).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
}
function telemetry(d,snapshot) {
  const battery=batteryReading(d);
  if(!battery)return '尚无电量报告';
  if(battery.charging){
    const label=`${batteryLabel(battery)} · ${battery.fresh?'':'上报时'}${batteryPower(battery)}`;
    return battery.fresh?label:`${label} · ${batteryTimeText(batteryReportTime(d,snapshot))}`;
  }
  return `${battery.low?'低电量':'电量'} ${battery.percent}% · ${batteryTimeText(batteryReportTime(d,snapshot))}`;
}
function batteryCell(d,snapshot) {
  const battery=batteryReading(d),reportedAt=batteryReportTime(d,snapshot);
  const charging=battery?.charging===true;
  const time=reportedAt===null?'报告时间未知':`<time datetime="${new Date(reportedAt).toISOString()}" title="${esc(new Date(reportedAt).toLocaleString())}">${esc(batteryTimeText(reportedAt))}</time>`;
  const icon=`<svg class="battery-symbol" viewBox="0 0 26 14" aria-hidden="true"><rect x="1" y="1" width="21" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M24 5v4" stroke="currentColor" stroke-width="2"/>${battery?`<rect x="3" y="3" width="${battery.percent*0.17}" height="8" rx="0.5" fill="currentColor"/>`:''}</svg>`;
  const bolt=charging?'<svg class="charging-mark" viewBox="0 0 10 14" aria-hidden="true"><path d="M6 0 0 8h4l-1 6 7-9H6z" fill="currentColor"/></svg>':'';
  const detail=charging?(battery.fresh?batteryPower(battery):`上报时${batteryPower(battery)}<br>${time}`):
    battery?.low?`<strong>低电量</strong><br>${time}`:time;
  const source=battery?.estimated?'按原厂充电曲线估算':battery?'相机上报':'尚无电量报告';
  return `<div class="battery-status${charging?' charging':battery?.low?' low':''}" aria-label="${esc(telemetry(d,snapshot))}" title="${source}">${icon}${bolt}<span>${battery?batteryLabel(battery):'暂无数据'}</span></div>${battery?`<div class="cell-sub">${detail}</div>`:''}`;
}
function batteryHistory(d,snapshot) {
  const samples=Array.isArray(d?.battery_samples)?d.battery_samples.slice(0,8):[];
  const rows=samples.filter(s=>validReportTime(s?.at_ms)).map(s=>{
    const level=batteryLevel(s,s.percent);
    const supply=externalPower(s.power_raw);
    const when=snapshot?.clock_valid===true?new Date(s.at_ms).toLocaleString('zh-CN',{hourCycle:'h23'}):'报告时间未知';
    const raw=value=>Number.isSafeInteger(value)?value:'—';
    return `<tr><td>${esc(when)}</td><td>${level?batteryLabel(level):'未知'}</td><td>${level?s.percent+'%':'未知'}</td><td>${supply===true?'外接电源':supply===false?'电池':'未知'}</td><td>${raw(s.voltage_raw)}</td><td>${raw(s.temperature_raw)}</td></tr>`;
  }).join('');
  return `<h2>电量与供电</h2><p>${esc(telemetry(d,snapshot))}</p>
    <p class="hint">充电时按原厂充电曲线估算电量。电池供电、已报满电或缺少有效电压时，显示相机上报值。闪电表示上报时接有外部电源。待机保活不更新电量，插拔电源后以下一次心跳为准。</p>
    ${rows?`<div class="table-wrap"><table><thead><tr><th>上报时间</th><th>显示电量</th><th>相机上报</th><th>供电</th><th>电压原值</th><th>温度原值</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="hint">最近 8 条记录，按时间倒序。显示电量、上报电量和供电均未变化时仅保留最后一次上报。电压、温度为固件原值，缺失时显示“—”。</p>`:''}`;
}
// Sleep closes media/control while the camera retains its ALIVE socket.
// Use the station's current connections, never pairing or a stale sleep report.
function cameraOnline(d,stationOnline=true) {
  return stationOnline===true&&d?.paired===true&&Array.isArray(d.connections)&&d.connections.some(v=>v===true);
}
function presenceText(camera) {
  const age=camera?.presence_age_ms;
  if(age===-1)return '尚无状态报告';
  if(!Number.isSafeInteger(age)||age<0)return '';
  const ago=age<120000?`${Math.floor(age/1000)} 秒`:age<3600000?`${Math.floor(age/60000)} 分钟`:
    age<86400000?`${Math.floor(age/3600000)} 小时`:`${Math.floor(age/86400000)} 天`;
  return `${camera.presence_stale===true?'报告过期 · ':''}上次报告 ${ago}前`;
}
function presenceBadge(d,stationOnline=true) {
  // A stale status can coexist with a live socket. Only the service raises offline alerts.
  const connected=cameraOnline(d,stationOnline);
  const pending=connected&&(d.presence_stale===true||d.presence_age_ms===-1);
  return `<span class="camera-connectivity ${pending?'pending':connected?'online':'offline'}"><span class="connection-dot" aria-hidden="true"></span>${pending?'已连接，状态待确认':connected?'在线':'离线'}</span>`;
}
function reportedSetting(group,key,reports={},operations={}) {
  let source,field,operation=key,convert=v=>v,valid=()=>true;
  if(group==='pir') {
    source='pir_config_42';operation='pir-mode';
    field={mode:'mode_raw',sensitivity:'sensitivity_raw',wait:'wait_seconds_raw',record:'record_seconds_raw'}[key];
    valid=v=>Number.isInteger(v)&&(key==='mode'?v>=0&&v<=2:key==='sensitivity'?v>=1&&v<=3:key==='wait'?v>=0&&v<=120&&v%5===0:v>=5&&v<=60&&v%5===0);
    if(key==='mode')convert=v=>['battery','monitor','custom'][v];
  } else if(group==='arming') {
    if(key!=='level')return null;
    source='pir_level_30';field='level_raw';operation='pir-level';valid=v=>Number.isInteger(v)&&v>=0&&v<=3;
  } else if(key==='detection-box') {
    source='algorithm_203';field='pd_rect_raw';valid=v=>Number.isInteger(v)&&v>=0&&v<=1;
  } else if(key==='volume') {
    source='volume_37';field='volume_raw';valid=v=>Number.isInteger(v)&&v>=0&&v<=100;
  } else {
    source='first_connect';field={mirror:'mirror_raw',ir:'ir_raw',antiflicker:'antiflicker_wire_raw',osd:'osd_raw','playback-audio':'audio_playback_raw',quality:'live_quality_raw'}[key];
    if(!field)return null;
    valid=v=>Number.isInteger(v)&&v>=0&&v<=(key==='mirror'?3:key==='quality'?2:1);
    if(key==='antiflicker')convert=v=>v===0?50:60;
  }
  const report=reports[source];if(!report?.values||!own(report.values,field))return null;
  const raw=report.values[field],comparable=valid(raw);
  // Writing a work mode can also set the PIR level. An earlier MCU report cannot verify that write.
  const writes=source==='pir_level_30'?['pir-level','pir-mode']:[operation];
  const olderThanRequest=report.current_connection===true&&writes.some(k=>{
    const op=operations[k];
    return op?.current_connection===true&&Number.isFinite(op.sent_age_ms)&&op.sent_age_ms>=0&&report.age_ms>op.sent_age_ms;
  });
  return {source,raw,value:comparable?String(convert(raw)):null,comparable,current:report.current_connection,
    age:report.age_ms,olderThanRequest};
}
function sleepPolicy(p,local=false) {
  if(!p||!Number.isInteger(p.idle_seconds)||p.idle_seconds<0)return '休眠策略未知';
  if(p.enabled===false)return '设备已停用';
  if(!p.managed&&!local)return '未托管，自动休眠关闭';
  return p.idle_seconds>0?`空闲 ${p.idle_seconds} 秒后请求休眠`:'自动休眠关闭';
}
function localCameraActions(client,status,d) {
  const role=client?.user?.role,local=client?.local===true&&status?.network?.local_pairing===true&&d?.paired===true;
  return {wake:local&&(role===2||role===3),forget:local&&role===3};
}
function forgetResult(reply) {
  return reply?.ok===true&&reply.camera_reset_sent===false&&reply.recordings_preserved!==false;
}
function armRetryBlock(policy,draftMode,local=false) {
  if(policy?.managed!==true)return '手动 PIR 未启用布防托管。请先选择持续布防、持续撤防或按每周计划并保存，才能重试下发。'+(local?'空闲休眠可单独设置。':'');
  if(draftMode==='diagnostic')return '已选择手动 PIR。保存后将停止布防托管，取消更改可继续下发原策略。';
  return '';
}
function pirSummary(policy,settings={},local=false) {
  const {reports,operations}=settings;
  const mode=reportedSetting('pir','mode',reports,operations);
  const sensitivity=reportedSetting('pir','sensitivity',reports,operations);
  const level=reportedSetting('arming','level',reports,operations);
  const levels=['撤防','高','中','低'];
  const age=r=>!r?'尚无报告':!r.current?'历史连接':r.olderThanRequest?'早于最近下发':'本次连接';
  const report=r=>age(r)+(Number.isFinite(r?.age)&&r.age>=0?` · ${Math.floor(r.age/1000)} 秒前`:'');
  const modeLabel=mode?.comparable?['续航优先','最佳监控','自定义'][mode.raw]:mode?'未知模式':'—';
  const levelLabel=v=>v===0?'撤防':levels[v]?`布防 · ${levels[v]}灵敏度`:'未知档位';
  const target=policy?.managed?policy.target_level:null;
  const mismatch=Number.isInteger(target)&&target>=0&&target<=3&&level?.comparable===true&&
    level.current===true&&Number.isFinite(level.age)&&level.age>=0&&!level.olderThanRequest&&level.raw!==target;
  return {mode:modeLabel+(sensitivity?.comparable?` · ${levels[sensitivity.raw]}灵敏度`:''),modeTime:report(mode),
    target:policy?.managed?levelLabel(target):'手动 PIR，未托管布防',level:level?levelLabel(level.raw):'—',levelTime:report(level),
    mismatch,sleep:sleepPolicy(policy,local)};
}
function pirStatusHTML(policy,settings) {
  const s=pirSummary(policy,settings,state?.network?.local_pairing===true);
  return `<dl class="kv pir-status"><dt>工作模式报告</dt><dd>${esc(s.mode)}<small>${esc(s.modeTime)}</small></dd>
    <dt>布防目标</dt><dd>${esc(s.target)}</dd><dt>MCU 档位报告</dt><dd>${esc(s.level)}<small>${esc(s.levelTime)}</small></dd>
    <dt>休眠策略</dt><dd>${esc(s.sleep)}</dd></dl>${s.mismatch?'<p class="info warning">最近一次 MCU 报告与布防目标不同。请在“布防与休眠”核对下发状态。</p>':''}`;
}
const recordingTrigger=trigger=>({pir_first_connect:'PIR 触发',manual:'手动'})[trigger]||'未知来源';
const recordingEnd=reason=>({manual_stop:'手动结束',duration_reached:'达到时长',control_disconnected:'控制连接断开',camera_disabled:'设备停用',disarmed:'策略撤防',first_frame_timeout:'等待首帧超时',service_shutdown:'服务停止',control_send_failed:'控制发送失败',record_queue_failed:'录像入队失败',storage_failed:'存储失败'})[reason]||reason;
function settingEffectLimitation(key,camera) {
  const identity=camera?.identity_report;
  if(key==='osd'&&identity?.seen===true&&identity.hardware==='VA-HS03'&&identity.firmware==='1.4.0.54')
    return '此原厂固件实测无法通过 OSD 开关关闭 VAVA 标志和日期时间；配置回显不代表画面生效。';
  return '';
}
function groupSettingKeys(group,fields,desired,camera) {
  return (group==='pir'?['pir-mode']:fields.map(f=>f.key)).filter(k=>own(desired.values,k)&&!settingEffectLimitation(k,camera));
}
function configurationFieldLocked(group,key,values,policy={},camera) {
  if(settingEffectLimitation(key,camera))return true;
  if(group!=='arming')return false;
  return (key==='level'&&policy.level_source==='work_mode') ||
    (key==='record'&&values['camera-duration']==='1');
}
function reconcilePolicyDraft(d,policy) {
  const restore=(key,value)=>{
    d.values[key]=d.base[key]=String(value);
    d.dirty.delete(key);d.conflicts.delete(key);
  };
  if(policy.level_source==='work_mode')restore('level',policy.level);
  if(d.values['camera-duration']==='1')restore('record',policy.record_seconds);
}
async function collectMedia(reader, expected, limit, onProgress, signal) {
  let received=0;const chunks=[];
  const abort=()=>{reader.cancel().catch(()=>{});};
  signal.addEventListener('abort',abort,{once:true});
  try {
    if(expected!==null && (!Number.isSafeInteger(expected) || expected<0))throw Error('下载长度无效。');
    if(expected!==null && expected>limit)throw Error('录像超过网页 64 MiB 下载上限，请使用 vavactl 流式下载。');
    for(;;) {
      if(signal.aborted)throw new DOMException('已取消下载','AbortError');
      const {done,value}=await reader.read();
      if(signal.aborted)throw new DOMException('已取消下载','AbortError');
      if(done)break;
      received+=value.byteLength;
      if(received>limit)throw Error('下载超过网页 64 MiB 上限，请使用 vavactl 流式下载。');
      if(expected!==null && received>expected)throw Error('下载长度不符，未保存文件。');
      chunks.push(value);onProgress(received,expected);
    }
    if(!received || (expected!==null && received!==expected))throw Error('下载不完整，未保存文件，请重试。');
    return new Blob(chunks,{type:'video/h264'});
  } finally {
    signal.removeEventListener('abort',abort);await reader.cancel().catch(()=>{});
  }
}
const pairingLabels={idle:'尚未开始',opening_ap:'正在启动临时热点',waiting_camera:'等待摄像头进入配对模式',credentials_sent:'已下发正式网络信息',waiting_formal_connection:'等待摄像头连接正式网络',waiting_confirmation:'等待摄像头确认',completed:'配对完成',cancelled:'已取消',expired:'已超时',interrupted:'已中断',failed:'配对未完成'};
const localPairingLabels={...pairingLabels,opening_ap:'正在开启登记窗口',waiting_camera:'等待摄像头通过家庭 Wi-Fi 连接',credentials_sent:'已分配摄像头编号',waiting_formal_connection:'等待摄像头正式登记',waiting_confirmation:'等待摄像头确认保存',completed:'登记完成'};
function pairingTarget(network) {
  const local=network?.local_pairing===true;
  const address=network?.camera_bind;
  const parts=typeof address==='string'?address.split('.'):[];
  const [a,b]=parts.map(Number);
  // Reverse proxies, HA Ingress and wildcard binds don't identify a LAN destination.
  const privateHost=parts.length===4&&parts.every(x=>/^(0|[1-9]\d{0,2})$/.test(x)&&Number(x)<=255)&&
    (a===10||a===172&&b>=16&&b<=31||a===192&&b===168)&&parts[3]!=='0'&&parts[3]!=='255';
  return {local,host:local&&privateHost?address:'',seconds:local?180:120};
}
function pairingSteps(host) {
  return `<ol class="pairing-steps"><li>按住摄像头电源键约 5 秒后松开。用手机连接免密热点 <strong>HS03-Local</strong>，选择保持连接。</li>
    <li>手动设置手机 IP <strong>192.168.43.2</strong>，子网掩码 255.255.255.0（前缀 24），网关 192.168.43.1。</li>
    <li>在手机浏览器打开 <strong>http://192.168.43.1/</strong>，填写家庭 2.4 GHz WPA2 网络、密码和${host?`服务器地址 <strong>${esc(host)}</strong>`:'服务器在家庭网络中的 IPv4 地址'}，不带端口。</li>
    <li>“相机已收到”仅表示表单已提交。手机切回家庭网络，相机会尝试登记一次。以这里的“登记完成”为准。</li></ol>`;
}
function pairingPhase(phase,local) {
  return (local?localPairingLabels:pairingLabels)[phase]||'';
}
function localPairingHint(p,host) {
  if(!p || !['waiting_camera','credentials_sent','waiting_formal_connection','waiting_confirmation','expired'].includes(p.phase))return '';
  const reasons={
    mac_unavailable:'服务器收到请求，但无法确认相机的 MAC 地址。请让相机和服务器处于同一网段，并检查设备隔离设置。',
    identity_conflict:'相机的序列号和网络地址与已有登记不匹配。请核对正在配对的相机，保留原设备记录。',
    camera_busy:'该相机正在直播或录像，请等结束后再配对。',
    slots_full:'已登记 4 台相机，无法再添加新设备。',
    invalid_request:'服务器收到的登记信息格式不正确。请确认相机运行的是 L5 固件。',
    offer_expired:'相机未在规定时间内完成第二步登记。',
    request_rejected:'服务器未接受本次登记请求。请只让一台相机进入配对模式。'
  };
  if(own(reasons,p.diagnostic))return reasons[p.diagnostic];
  if(p.phase==='expired') {
    if(p.slot>=0)return '服务器已分配编号，但没有完成登记。请先查看相机列表；若未上线，再重新配网。';
    return '服务器未能确认有效的登记请求。请核对 2.4 GHz Wi-Fi 名称、密码和服务器地址'+(host?' '+host:'')+'，重新打开配对窗口后再用手机提交。';
  }
  if(p.phase==='waiting_camera')return '若提交约 30 秒后仍在等待，请核对家庭 Wi-Fi 和服务器地址，再让相机进入配对模式重新提交。';
  return '服务器已收到相机请求。请保持相机供电，等待确认。';
}
function createPairingFlow({client,onChange=()=>{},onStatus=()=>{},onDismiss=()=>{},now=()=>performance.now()}) {
  const stationId=client.stationId,controller=new AbortController();
  let generation=0,inFlight=null,boot;
  const d={...pairingTarget(),requesting:false,closing:false,accepted:false,resumed:false,operation:null,id:null,deadline:0,error:'',unavailable:false,cancelRequested:false,closed:false};
  const emit=()=>{if(!d.closed)onChange({...d,remainingSeconds:d.operation?.active&&d.operation.phase!=='opening_ap'?Math.max(0,Math.ceil((d.deadline-now())/1000)):null});};
  const messages={camera_slots_full:'已登记 4 台摄像头，请先移除不再使用的摄像头。',pair_operation_active:'已有配对任务正在进行，请重新读取进度。',pair_ap_busy_or_helper_failed:'临时热点开启失败，请检查基站网络后重试。',camera_removal_active_or_unconfirmed:'还有摄像头恢复或删除操作，请先核对其结果。',device_boot_changed:'服务已重启，请关闭对话框后重新查看配对状态。',camera_pairing_changed:'配对任务已由其他操作更新，请关闭后重新查看。'};
  const message=e=>messages[e.code]||e.message||'无法确认服务响应，请重新读取状态。';
  const call=async(name,args=[])=>{
    const j=await client.command(name,args,{stationId,expectedBoot:boot,signal:controller.signal});
    if(!j.ok)throw Object.assign(Error(j.error||'请求失败'),{code:j.error});return j;
  };
  const read=async()=>{const at=now(),s=await call('status');if(!s.pairing?.id)throw Error('服务未返回有效配对状态。');return {s,at};};
  function dismiss(){if(d.closed)return;d.closed=true;++generation;controller.abort();onDismiss();}
  function receive({s,at}) {
    const p=s.pairing;
    if(p.id!==d.id){d.accepted=false;d.operation=null;throw Object.assign(Error('配对任务已变化'),{code:'camera_pairing_changed'});}
    onStatus(s);d.operation=p;d.deadline=at+Math.max(0,Number(p.remaining_ms)||0);d.unavailable=false;
    if(d.cancelRequested&&!p.active&&p.phase==='cancelled'){dismiss();return;}
  }
  async function poll() {
    if(d.closed||d.requesting||d.closing||!d.accepted||(d.operation&&!d.operation.active))return;
    if(inFlight)return inFlight;
    const gen=generation;
    const pending=(async()=>{try{const reply=await read();if(gen!==generation||d.closed)return;receive(reply);}
      catch(e){if(gen!==generation||d.closed)return;d.unavailable=true;if(['device_boot_changed','camera_pairing_changed'].includes(e.code)){d.accepted=false;d.error=message(e);}}
      finally{if(gen===generation)emit();}})();
    inFlight=pending;try{await pending;}finally{if(inFlight===pending)inFlight=null;}
  }
  async function start() {
    if(d.closed||d.requesting||d.closing)return;
    ++generation;d.requesting=true;d.error='';d.unavailable=false;d.accepted=false;d.operation=null;d.cancelRequested=false;d.resumed=false;boot=undefined;emit();
    try {
      await inFlight;if(d.closed)return;const before=await read();if(d.closed)return;boot=client.deviceBoot?.(stationId);Object.assign(d,pairingTarget(before.s.network));onStatus(before.s);
      if(before.s.pairing.active){d.id=before.s.pairing.id;d.accepted=true;d.resumed=true;receive(before);}
      else {
        const reply=await call('pair-open',[String(d.seconds)]);
        if(!/^[a-f0-9]{16}$/.test(reply.operation_id)||reply.operation_id==='0000000000000000')throw Error('配对请求结果未确认，请重新读取状态。');
        d.id=reply.operation_id;d.accepted=true;
      }
    }catch(e){d.error='开启失败：'+message(e);}
    finally{d.requesting=false;emit();}
    if(d.accepted)await poll();
  }
  async function cancel() {
    if(d.closed||d.requesting||d.closing)return;
    ++generation;d.closing=true;d.error='';emit();
    try {
      await inFlight;const before=await read();receive(before);
      if(d.closed)return;
      if(!before.s.pairing.active){emit();return;}
      d.cancelRequested=true;await call('pair-close');
      receive(await read());
    }catch(e){d.error='关闭失败：'+message(e);}
    finally{d.closing=false;emit();}
  }
  return {start,poll,tick:emit,close:()=>d.accepted&&(!d.operation||d.operation.active)?cancel():dismiss(),dismiss};
}
// These models are also exercised without a browser by tests/web-state.cjs.
if (typeof document === 'undefined') {
  if (typeof module !== 'undefined') module.exports={cameraName, nameArgument, mergeDraft, editDraft, commitDraft, discardDraft, batteryReading, batteryReportTime, batteryCell, telemetry, cameraOnline, presenceText, presenceBadge, reportedSetting, pirSummary, sleepPolicy, armRetryBlock, localCameraActions, forgetResult, settingEffectLimitation, groupSettingKeys, configurationFieldLocked, reconcilePolicyDraft, recordingTrigger, recordingEnd, collectMedia,pairingTarget,pairingSteps,pairingPhase,localPairingHint,createPairingFlow};
  return;
}
const $=id=>document.getElementById(id);
const management=globalThis.MYVAVA_MANAGEMENT;
const sourcePageWarning=location.protocol==='file:'&&!haIngress
if(management)$('navigation').hidden=true;
const markupCache=new WeakMap();
function stableHTML(el,value){if(markupCache.get(el)!==value){el.innerHTML=value;markupCache.set(el,value);}}
const fmtBytes=n=>n>=1073741824?(n/1073741824).toFixed(1)+' GiB':n<1048576?(n/1024).toFixed(1)+' KiB':(n/1048576).toFixed(1)+' MiB';
const cameraIcon='<svg class="camera-icon" viewBox="0 0 64 64" fill="none" aria-hidden="true"><rect x="6" y="13" width="41" height="38" rx="10" stroke="currentColor" stroke-width="2"/><circle cx="26" cy="32" r="11" stroke="currentColor" stroke-width="2"/><circle cx="26" cy="32" r="4" fill="currentColor"/><path d="m47 25 11-6v26l-11-6" stroke="currentColor" stroke-width="2"/></svg>';
const names={overview:'概述',live:'观看与控制',recordings:'本地录像',camera:'摄像头设置',station:'基站设置'};
if(management)Object.assign(names,{live:'实时观看',recordings:'事件短片',events:'事件消息',tasks:'操作记录',integrations:'外部集成',account:'账户与授权','archive-policy':'云存储留存','event-clip':'TF 卡视频回放','tf-clip':'TF 卡视频回放','tf-cache':'TF 回放缓存','storage-policy':'TF 留存策略','nas-settings':'基站 NAS','nas-policy':'NAS 备份设置','storage-services':'云存储设置','cloud-settings':'云存储设置','cloud-storage':'云存储视频','legacy-recordings':'原厂历史导入','server-recordings':'NVR','nvr-settings':'NVR设置','external-storage':'外部服务器存储'});
const subtitles={overview:'查看当前基站、摄像头与事件存储的运行情况。',live:'通过本地 RTSP 观看，按需唤醒摄像头。',recordings:'在基站保存、下载和管理录像。',camera:'按摄像头独立配置，保存后跟踪下发状态。',station:'配对、存储与服务状态，集中管理。'};
if(management)Object.assign(subtitles,{live:'按需观看；录像按钮将音视频保存到当前手机或电脑。',recordings:'基站 TF 卡上的事件短片，独立于云存储。',events:'查看检测、设备与视频事件。',tasks:'查询已提交操作及其确定或未知结果。',integrations:'为 Home Assistant 创建只读状态与事件凭据。',account:'管理登录账户和基站访问范围。','archive-policy':'仅管理云上传短片的期限与容量。','event-clip':'原片保存在基站存储中。','tf-clip':'原片保存在基站存储中。','tf-cache':'用于 TF 视频回放的临时缓存。','storage-policy':'控制 TF 配额循环清理和待同步原片保护。','nas-settings':'基站独立挂载 NAS，备份事件短片。','nas-policy':'选择当前摄像头是否备份到 NAS。','storage-services':'选择当前摄像头是否上传到云存储。','cloud-settings':'选择当前摄像头是否上传到云存储。','cloud-storage':'已上传到自有服务器的事件短片。','legacy-recordings':'通过离线工具导入的原厂历史文件。','server-recordings':'独立保存到当前 Server 的分段录像。','nvr-settings':'按摄像头启用 NVR与加密。','external-storage':'将事件短片和录像分别复制到其他服务器。'});
const stateLabels={recovering_keepalive:'正在恢复保活连接',offline:'离线',awake:'已唤醒',receiving_video:'正在接收视频',keepalive_connected:'保活连接',sleep_observed:'已报告休眠',waking:'正在唤醒',sleep_requested:'已请求休眠',pair_offered:'配对中',pair_pending:'等待配对确认'};
const deliveryLabels={quality_requires_media_idle:'等待停止观看和事件短片保存完成',detection_box_requires_media_idle:'等待停止观看和事件短片保存完成',detection_box_firmware_not_verified:'该型号或固件尚未验证检测框写控制',valid_current_algorithm_report_203_required:'等待本次连接的有效算法配置报告',unmanaged:'未启用策略托管',retry_pending:'等待自动重试',setting_in_progress:'等待当前设置完成',retry_exhausted:'自动重试已用尽',waiting_transition:'等待设备状态切换',rate_limited:'下发频率已限制',waking:'正在唤醒',camera_disabled:'摄像头已停用',apply_deadline_expired:'等待下发超时，需要手动重试',quality_requires_idle_disarmed_camera:'旧版基站需停止观看、录像与布防',managed_policy_required:'需要先启用布防托管',operation_id_exhausted:'请求编号已用尽，需要重启服务',explicit_apply_required:'等待手动下发',explicit_retry_required:'下发中断，需要手动重试',echo_observed_effect_unknown:'收到回显，实际效果待核验',waiting_control:'等待控制连接',waiting_pir_report:'等待 PIR 配置报告',waiting_idle_for_quality:'等待媒体空闲',queued:'等待下发',sent:'已发送，等待回显',echo_observed:'收到匹配回显',echo_timeout:'等待回显超时',timeout:'下发超时',disconnected:'连接已断开',queue_timeout:'发送排队超时',idle:'无待下发设置',waiting_connection:'等待摄像头连接',waiting_camera:'等待摄像头连接',waiting_echo:'等待回显',stored:'已保存',not_requested:'未请求下发',never_requested:'未请求下发',none:'尚未下发',saved_not_applied:'已保存，尚未下发',complete:'下发队列已完成'};
const deliveryLabel=x=>deliveryLabels[x]||x||'尚未下发';
Object.assign(deliveryLabels,{new_value_pending:'新值等待上一请求完成',waiting_other_setting:'等待其他设置完成',preferences_cleared_in_flight_unchanged:'已保存的值已清除'});
const errors={pir_level_owned_by_work_mode:'灵敏度由摄像头工作模式决定，请在工作模式页面修改。',plan_not_found:'计划条目已不存在，请刷新。',invalid_camera_name:'名称最多 32 个字符、96 个 UTF-8 字节，不能包含控制字符。',profile_write_failed:'无法保存名称，请检查状态目录。',configuration_conflict:'配置已被其他请求修改。草稿已保留，请核对新值后再次保存。',enable_requires_managed_policy:'更改设备启停需要策略托管，不能同时选择手动诊断模式。',camera_identity_changed:'槽位对应的摄像头已改变，请刷新后重新选择。',invalid_policy_value:'策略参数超出允许范围。',invalid_pir_custom_parameters:'自定义 PIR 参数不合法，请检查范围和步长。',quality_requires_idle:'更改画质需要先停止观看、录像并撤防。',record_start_unavailable:'当前无法开始录像，请检查连接、启用状态和存储配额。',camera_disabled:'摄像头已停用。',use_rtsp_or_local_media_client:'请使用 RTSP 或本地媒体客户端。'};
Object.assign(errors,{
  managed_policy_required:'手动 PIR 下无法重试布防。请先启用布防托管并保存。',
  camera_busy_stop_live_or_settings:'请先停止观看，等待摄像头完成设置、唤醒或休眠后再移除登记。',
  pair_operation_active:'请先关闭配对窗口或等待配对结束。',
  camera_removal_active_or_unconfirmed:'上一次移除尚未完成或结果未知。请先核对操作记录。',
  recording_must_finish_before_forget:'请等待录像保存完成后再移除登记。',
  removal_state_unavailable_or_unresolved:'服务器无法保存移除操作，请检查存储和操作记录。',
  local_commit_pending:'移除登记尚未完成。请刷新并核对操作记录，无需重复提交。',
  factory_reset_required_use_remove:'当前版本不支持仅移除服务器登记。',
  use_sdk_media_or_file_channel:'当前版本不支持手动唤醒，请通过实时观看唤醒摄像头。',
  no_usable_control_or_keepalive:'摄像头没有可用的控制或保活连接。请检查供电及网络。',
  sleep_transition_in_progress:'摄像头正在休眠，请稍后再试。',
  active_task_or_transition:'请先停止观看，等待摄像头完成当前操作后再休眠。',
  control_and_keepalive_required:'请求休眠需要控制和保活连接同时在线。'
});
const opts=(...rows)=>rows;
const groups={
 general:{title:'名称与设备信息',desc:'给摄像头命名，查看设备实际报告的版本。',kind:'profile',fields:[
  {key:'name',type:'text',label:'摄像头名称',hint:'最多 32 个字符、96 个 UTF-8 字节。留空恢复默认名称。保存不会唤醒摄像头。'}]},
 image:{title:'图像与日夜',desc:'画面方向、红外补光灯和抗闪烁。',kind:'settings',note:'水印和抗闪烁为扩展配置；原厂 VA-HS03 摄像头设置页面隐藏水印入口。',fields:[
  {key:'mirror',label:'画面方向',hint:'调整摄像头的安装朝向。',options:opts(['0','正常'],['1','水平镜像'],['2','垂直翻转'],['3','镜像并翻转'])},
  {key:'ir',label:'红外补光灯',hint:'开启后，光线不足时自动补光。关闭补光后，滤光片仍会根据光感自动切换，夜间画面仍可能变为黑白。',options:opts(['0','关闭'],['1','开启'])},
  {key:'antiflicker',label:'抗闪烁',hint:'根据拍摄环境的交流电频率选择。',options:opts(['50','50 Hz'],['60','60 Hz'])},
  {key:'osd',label:'水印配置',hint:'协议配置与画面效果分别核验；支持情况以具体型号和固件实测为准。',options:opts(['0','关闭'],['1','开启'])}]},
 video:{title:'视频画质',desc:'使用原固件已有的直播画质档位。',kind:'settings',note:'设置页保存固定档位，等待观看和事件短片结束后下发。观看页支持切档和自动选择；切档时播放器会短暂重新连接。',fields:[
  {key:'quality',label:'直播画质',hint:'此款摄像头实测为 1080p / 720p / 360p；原厂目标码率 1000 / 700 / 400 kbps。',options:opts(['0','高 · 1080p'],['1','中 · 720p'],['2','低 · 360p'])}]},
 audio:{title:'音频扩展配置',desc:'控制摄像头的声音播放配置。',kind:'settings',note:management?'实时观看、事件短片和本机录像支持摄像头音频。此处音量控制与扬声器实际发声仍需实机验证。':'原厂 VA-HS03 摄像头设置页面隐藏音频入口。本地 RTSP 和录像目前仅含视频；音量、对讲解码与发声仍需实机验证。',fields:[
  {key:'playback-audio',label:'声音播放',hint:'控制摄像头端的声音播放。麦克风采集不受此项控制。',options:opts(['1','允许'],['0','关闭'])},
  {key:'volume',label:'扬声器音量配置',hint:'原固件配置范围为 0–100。',min:0,max:100,step:1}]},
 pir:{title:'摄像头工作模式',desc:'选择续航优先、最佳监控或自定义。',kind:'pir',note:'续航优先：中灵敏度、短片 10 秒、再触发间隔 20 秒。最佳监控：高灵敏度、短片 20 秒、再触发间隔 0 秒。工作模式决定灵敏度，每周计划决定何时布防。',fields:[
  {key:'mode',label:'工作模式',hint:'选择预设，或自行指定参数。',options:opts(['battery','续航优先'],['monitor','最佳监控'],['custom','自定义'])},
  {key:'sensitivity',label:'灵敏度',hint:'自定义模式使用所选档位；计划撤防后，再次布防仍恢复此档位。',options:opts(['1','1 · 高'],['2','2 · 中'],['3','3 · 低']),custom:true},
  {key:'record',label:'短片长度（秒）',hint:'5–60 秒，步长 5 秒。默认按此工作模式保存事件短片。',min:5,max:60,step:5,custom:true},
  {key:'wait',label:'再触发间隔（秒）',hint:'5–120 秒，步长 5 秒。这是两次触发之间的间隔。',min:5,max:120,step:5,custom:true}]},
  arming:{title:'布防与休眠',desc:'根据策略计算布防目标，并在空闲时请求摄像头休眠。',kind:'policy',fields:[
  {key:'enabled',label:'设备启用',hint:'更改启停会启用策略托管。停用会结束观看、录像并撤防。',options:opts(['1','启用'],['0','停用'])},
  {key:'mode',label:'布防策略',hint:'计划模式依据每周计划和时区响应 PIR。持续布防不代表持续录像。',options:opts(['off','持续撤防'],['on','持续布防'],['schedule','按每周计划'],['diagnostic','手动 PIR · 停止布防托管'])},
  {key:'level',label:'布防灵敏度',hint:'保存工作模式后自动跟随该模式；尚未保存时可设置兼容档位。',options:opts(['1','高'],['2','中'],['3','低'])},
  {key:'record',label:'指定短片时长（秒）',hint:'仅选择“手动指定时长”时生效，5–120 秒。',min:5,max:120,step:1},
  {key:'idle',label:'空闲休眠（秒）',hint:'0 为关闭。启用布防托管后，在没有观看、录像或待处理设置时开始计时。',min:0,max:3600,step:1},
  {key:'timezone',label:'计划时区（UTC 分钟偏移）',hint:'中国标准时间为 +480；固定偏移，不自动处理夏令时。',min:-720,max:840,step:1}]},
 time:{title:'时间与时区',desc:'设置这台摄像头布防计划使用的时区。',kind:'policy-time',note:'时区只影响按周布防计划的计算，不会修改摄像头的硬件时钟。修改后会随策略配置保存并在下一次策略计算时生效。',fields:[
  {key:'timezone',label:'计划时区（UTC 分钟偏移）',hint:'中国标准时间为 +480；固定偏移，不自动处理夏令时。',min:-720,max:840,step:1}]},
 schedule:{title:'每周计划',desc:'最多 10 条，支持跨午夜和全天。'},
 detection:{title:'检测框与检测报告',desc:'控制画面上的检测框标记。',kind:'settings',note:'当前支持 VA-HS03 / 1.4.0.54。等待有效检测配置报告和媒体空闲后下发，避免干扰事件短片。关闭画框不等于关闭移动侦测。',fields:[
  {key:'detection-box',label:'检测框显示',hint:'沿用原厂 App 的检测设置，灵敏度固定为 75。检测到目标时显示标记。',options:opts(['0','关闭'],['1','开启'])}]},
 streams:{title:'流地址与设备',desc:'本地访问与设备操作。'}
};
if(management){
  groups.arming.fields.splice(4,0,
    {key:'camera-duration',label:'PIR 录像时长来源',hint:'跟随当前连接的有效 PIR 报告；报告缺失时以 10 秒为回退，并保留 10 秒收尾期限。',options:opts(['1','跟随摄像头工作模式'],['0','手动指定时长'])},
    {key:'confirm-detection',label:'PIR 短片保留规则',hint:'检测确认指原始 result=1 报告，并不等于已经识别人形。无确认短片在收尾时清除。',options:opts(['1','收到检测报告后保留'],['0','每次 PIR 唤醒都保留'])});
}
const stationGroups={pairing:'摄像头配对',storage:'存储',...(management?{nas:'NAS 存储'}:{}),network:'网络与访问',time:'时间',diagnostics:'诊断'};
let key='', apiClient=null, state=null, selected='', page='overview', section='general', stationSection='pairing';
let baseOnline=null,lastRefreshError='',busy=false, refreshing=null, settingsSeq=0, recordsSeq=0, recordsPage=0, session=0;
const settingsCache=new Map(), drafts=new Map(), planDrafts=new Map();
let downloadJob=null, recordsRequest=null, pairingDialog=null;
const device=()=>state?.devices.find(d=>String(d.slot)===selected);
const localServer=()=>apiClient?.local===true;
const canControl=()=>!management||apiClient?.user?.role>1;
const localTitles={station:'本地服务', 'tf-clip':'事件短片回放','event-clip':'事件短片回放','tf-cache':'短片回放缓存','storage-policy':'事件短片留存'};
const localSubtitles={overview:'查看直连摄像头、布防与本地存储状态。',station:'登记摄像头，管理本地存储、网络与时间。',recordings:'查看保存在本地服务器的事件短片。',account:'管理登录账户与访问范围。','tf-clip':'事件原片保存在本地服务器。','event-clip':'事件原片保存在本地服务器。','tf-cache':'回放时临时保存的事件短片。','storage-policy':'限制事件短片占用的空间，保护待同步原片。'};
// A direct Mac deployment has one event archive.  Keep the navigation focused
// on features that have a local implementation; the legacy NVR/cloud/NAS
// pages remain available to remote base-station deployments.
const localHiddenPages=new Set(['server-recordings','nvr-settings','cloud-storage','cloud-settings','storage-services','archive-policy','legacy-recordings','external-storage','nas-settings','nas-policy','integrations']);
const localPageVisible=p=>!localServer()||!localHiddenPages.has(p);
const managedPage=()=>page==='station'?({nas:'nas-settings','nas-backup':'nas-policy'}[stationSection]||page):page;
const identity=d=>d?`${d.slot}:${d.serial}`:'';
const cache=()=>settingsCache.get(identity(device()));
let noticeSerial=0,noticeTimer=0;
const notice=(s,error=false)=>{
  const serial=++noticeSerial;
  clearTimeout(noticeTimer);noticeTimer=0;
  $('notice').textContent=s;$('notice').hidden=!s;$('notice').classList.toggle('error',error);
  // Successful mutations are acknowledged in the banner, then the banner
  // clears itself. Error messages remain until the user or a later operation
  // explicitly replaces them, so a save cannot leave a stale success notice
  // covering the next settings state.
  if(s&&!error) noticeTimer=setTimeout(()=>{if(serial===noticeSerial)notice('');},5000);
};
const cameraCommand=(d,command,tail='',revision=null)=>{if(!d)throw Error('请先选择已配对摄像头。');return `if-serial ${d.serial} ${revision===null?'':`if-revision ${revision} `}${command} ${d.slot}${tail?' '+tail:''}`;};
async function api(command,options={}) {
  const ctl=new AbortController(), timer=setTimeout(()=>ctl.abort(),management?45000:8000);
  try {
    const r=await apiClient.commandLineRaw(command,{...options,signal:ctl.signal});
    if(r.status===401)throw Error('管理密钥无效或已更换，请退出后重新连接。');
    const j=await r.json(); if(!r.ok || !j.ok){const e=Error(errors[j.error]||j.error||'请求失败');e.code=j.error;throw e;} return j;
  } catch(e) { if(e.name==='AbortError')throw Error('请求超时，请刷新确认状态后再重试。'); throw e; }
  finally { clearTimeout(timer); }
}
function showPairingDialog() {
  if(pairingDialog)return;
  notice('');const source=apiClient,gen=session,stationId=source.stationId;
  const dialog=document.createElement('dialog');dialog.className='pairing-dialog';
  dialog.setAttribute('aria-labelledby','pairingTitle');dialog.setAttribute('aria-describedby','pairingIntro');
  dialog.innerHTML='<h2 id="pairingTitle">摄像头配对</h2><p id="pairingIntro"></p><p id="pairingPhase" role="status"></p><p id="pairingCountdown" class="pairing-countdown" aria-live="off" hidden></p><p id="pairingSerial" hidden></p><p id="pairingUnavailable" role="status" hidden>暂时无法读取配对状态，正在重试。切换网络后请回到本页查看进度。</p><p id="pairingError" class="pairing-error" role="alert" hidden></p><div id="pairingSteps"></div><div class="row pairing-actions"><button id="pairingRetry" class="primary" hidden>重试</button><button id="pairingDismiss">取消配对</button></div>';
  const el=id=>dialog.querySelector('#'+id);let ticks=0,timer;
  const flow=createPairingFlow({client:source,
    onStatus:s=>{if(gen===session&&apiClient===source&&source.stationId===stationId){state=s;updateShell();updateStatusPanels();}},
    onChange:d=>{
      const p=d.operation,working=d.requesting||d.closing,active=d.accepted&&(!p||p.active);
      const result={completed:d.local?localPairingLabels.completed:'摄像头配对成功。',cancelled:'配对窗口已关闭。',expired:'配对窗口已超时，请重新打开后再试。',interrupted:'配对已中断，请重新打开后再试。',failed:'配对失败，请检查摄像头和网络后重试。'};
      const intro=d.local?'服务器登记窗口已开启。':(d.resumed?'配对窗口已开启。':`已请求 ${d.seconds} 秒配对窗口。`)+'请让摄像头进入配对模式。';
      el('pairingIntro').textContent=d.requesting?'正在请求配对窗口…':p&&!p.active?(result[p.phase]||'当前没有配对任务。'):d.accepted?intro:'未能确认配对请求。';
      el('pairingPhase').textContent=d.closing?'正在关闭配对窗口…':p?.active?(pairingPhase(p.phase,d.local)||p.phase):d.accepted&&!p?'正在同步本次配对状态…':'';
      const hint=d.local?localPairingHint(p,d.host):'';
      const completed=d.local?'相机会自动重启。关闭此窗口后，可在概览查看相机是否上线。':'上线后可在摄像头设置中选择工作模式和布防策略。';
      const steps=active?(d.local?(p?.slot>=0?'':pairingSteps(d.host)):'<p class="hint">请将摄像头放在基站附近，并让它进入配对模式。</p>'):p?.phase==='completed'?'<p class="hint">'+completed+'</p>':'';
      stableHTML(el('pairingSteps'),(hint?`<p role="status" class="${p.diagnostic?'info warning':'hint'}">${esc(hint)}</p>`:'')+steps);
      el('pairingCountdown').hidden=d.remainingSeconds===null||d.closing;
      el('pairingCountdown').textContent=d.remainingSeconds?(d.local&&p?.phase==='waiting_camera'?'窗口剩余 ':'剩余 ')+d.remainingSeconds+' 秒':'正在确认配对结果…';
      el('pairingSerial').hidden=!p?.serial;el('pairingSerial').textContent=p?.serial?'摄像头 SN：'+p.serial:'';
      el('pairingUnavailable').hidden=!d.unavailable;el('pairingError').hidden=!d.error;el('pairingError').textContent=d.error;
      el('pairingDismiss').textContent=active?'取消配对':'关闭';el('pairingDismiss').disabled=working;
      el('pairingRetry').hidden=working||active||(!d.error&&!['expired','interrupted','failed'].includes(p?.phase));
    },
    onDismiss:()=>{clearInterval(timer);dialog.close();dialog.remove();pairingDialog=null;refreshAfterWrite().catch(()=>{});}
  });
  pairingDialog=flow;document.body.append(dialog);dialog.showModal();
  el('pairingDismiss').onclick=()=>flow.close();el('pairingRetry').onclick=()=>flow.start();
  dialog.addEventListener('cancel',e=>{e.preventDefault();flow.close();});
  timer=setInterval(()=>{flow.tick();if(++ticks%2===0)flow.poll();},1000);
  flow.start();
}
function getSource(group,d,j) {
  if(group==='general')return {name:d.profile?.name??''};
  if(group==='arming') {const p=d.policy;return {enabled:p.enabled?'1':'0',mode:p.managed?p.mode:'diagnostic',level:p.level,record:p.record_seconds,idle:p.idle_seconds,timezone:p.utc_offset_minutes,...(management?{'camera-duration':p.camera_duration?'1':'0','confirm-detection':p.confirm_detection?'1':'0'}:{})};}
  if(group==='time') return {timezone:d.policy?.utc_offset_minutes??''};
  if(group==='pir') {const p=j?.desired.values['pir-mode']; return {mode:p?['battery','monitor','custom'][p.mode]:'',sensitivity:p?.sensitivity??'',wait:p?.wait_seconds??'',record:p?.record_seconds??''};}
  return Object.fromEntries(groups[group].fields.map(f=>[f.key,j?.desired.values[f.key]??'']));
}
function getDraft(group,d=device(),j=cache()) {
  const id=identity(d)+'/'+group;
  const v=mergeDraft(drafts.get(id),getSource(group,d,j)); drafts.set(id,v); return v;
}
function dirtyTotal() {return [...drafts.values()].reduce((n,d)=>n+d.dirty.size,0)+[...planDrafts.values()].filter(d=>d.dirty).length;}
function groupDirty(group) {return group==='schedule'?!!planDrafts.get(identity(device()))?.dirty:!!drafts.get(identity(device())+'/'+group)?.dirty.size;}
function currentArmRetryBlock(d) {return armRetryBlock(d?.policy,drafts.get(identity(d)+'/arming')?.values.mode,state?.network?.local_pairing===true);}
function updateRail() {
  const q=$('search').value.toLowerCase().trim(), camera=page==='camera';
  const rows=camera?Object.entries(groups).map(([id,g])=>[id,g.title,[g.title,g.desc,...(g.fields||[]).flatMap(f=>[f.label,f.key,f.hint])].join(' ')]):Object.entries(stationGroups).filter(([id])=>!localServer()||id!=='nas').map(([id,title])=>[id,title,title]);
  const markup=rows.filter(r=>r[2].toLowerCase().includes(q)).map(([id,title])=>`<button data-section="${id}" class="${id===(camera?section:stationSection==='nas-backup'?'nas':stationSection)?'active':''}" ${id===(camera?section:stationSection==='nas-backup'?'nas':stationSection)?'aria-current="page"':''}>${title}${camera&&groupDirty(id)?'<span class="dot" aria-label="有未保存草稿">•</span>':''}</button>`).join('')||'<p class="hint">没有匹配的配置。</p>';
  stableHTML($('sections'),markup);
}
function updateContext() {
  const d=device(), contextual=['camera','live','cloud-settings','storage-services','nas-policy'].includes(managedPage())||(!management&&page==='recordings');
  $('cameraSelect').hidden=!contextual;document.querySelector('label[for="cameraSelect"]').hidden=!contextual;
  $('cameraContext').hidden=!contextual||!d;
  if(d) $('cameraContext').innerHTML=`<span><strong>${esc(cameraName(d))}</strong> · ${esc(d.serial)} · ${esc(stateLabels[d.state]||d.state)}${presenceText(d)?' · '+esc(presenceText(d)):''}</span><span>${d.policy.enabled?'已启用':'已停用'} · ${!d.policy.managed?'手动 PIR · 未托管布防':d.policy.desired_armed?'策略要求布防':'策略要求撤防'} · ${esc(telemetry(d,state))}</span>`;
}
function updateShell() {
  $('version').textContent=state?.version||'—';
  const local=localServer();
  if(management){
    const label=local?'接入方式':'当前基站';
    document.querySelector('label[for="stationSelect"]').textContent=label;
    $('stationSelect').setAttribute('aria-label',label);
    document.querySelector('[data-page="station"]').textContent=local?localTitles.station:names.station;
    document.querySelectorAll('#navigation [data-page]').forEach(button=>{
      button.hidden=local&&localHiddenPages.has(button.dataset.page);
    });
  }
  $('connection').textContent=local?(baseOnline===false?'本地相机服务离线':'本地相机服务已连接'):baseOnline===false?'基站离线 · 服务器已连接':'基站已连接'; $('connection').className=baseOnline===false?'badge warn':'badge good';
  if(!state){$('cameraSelect').innerHTML='<option value="">暂无摄像头状态</option>';$('cameraSelect').disabled=true;updateContext();return;}
  const optionsMarkup=state.devices.length?state.devices.map(d=>`<option value="${d.slot}">${esc(cameraName(d))} · ${esc(d.serial)}</option>`).join(''):'<option value="">尚无摄像头</option>';
  stableHTML($('cameraSelect'),optionsMarkup);
  $('cameraSelect').value=selected; $('cameraSelect').disabled=!state.devices.length;
  updateContext();
}
async function refresh() {
  if(!key)return;
  if(refreshing)return refreshing;
  const gen=session;
  refreshing=(async()=>{
    const wasOnline=baseOnline;
    if(management){
      const directory=await apiClient.devices(AbortSignal.timeout(8000));if(gen!==session)return;
      stableHTML($('stationSelect'),directory.devices.map(d=>`<option value="${esc(d.id)}">${(d.transport??directory.transport)==='local'?'本地直连':esc(d.id)} · ${d.online?'在线':'离线'}</option>`).join(''));
      $('stationSelect').value=apiClient.stationId;
      baseOnline=!!directory.devices.find(d=>d.id===apiClient.stationId)?.online;
      if(!baseOnline){updateShell();if(wasOnline!==false&&management.requiresStation(page))render();lastRefreshError='';return;}
    }
    let j;try{j=await api('status');}catch(e){
      if(management&&e.code==='device_offline'&&gen===session){baseOnline=false;updateShell();if(wasOnline!==false&&management.requiresStation(page))render();return;}throw e;
    }
    if(gen!==session)return;const old=identity(device());state=j;baseOnline=true;lastRefreshError='';
    if(!state.devices.some(d=>String(d.slot)===selected))selected=String(state.devices[0]?.slot??'');
    updateShell();
    if(old!==identity(device())||wasOnline===false) {settingsSeq++;recordsSeq++;recordsPage=0;if(!management||management.requiresStation(page))render();}
    else updateStatusPanels();
    if(!management||page==='camera')await loadSettings();
  })();
  try {await refreshing;} finally {refreshing=null;}
}
async function refreshAfterWrite(){if(refreshing)await refreshing.catch(()=>{});await refresh();}
async function loadSettings() {
  const d=device();if(!d || !d.paired || baseOnline===false)return;
  const seq=++settingsSeq, gen=session, id=identity(d);
  const j=await api(cameraCommand(d,'settings'));
  if(gen!==session || seq!==settingsSeq || id!==identity(device()))return;
  settingsCache.set(id,j);
  for(const [g,meta] of Object.entries(groups))if(meta.fields)getDraft(g,d,j);
  if(page==='camera' && groups[section].fields) {
    if(!$('settingsForm'))renderCamera();else syncForm();
  }
  if(page==='camera' && section==='detection')renderDetection();
  updateDelivery();updateRail();
}
let overviewPreviewCleanup=()=>{},liveDialog=null;
function closeLiveDialog(restore=true) {
  if(!liveDialog)return Promise.resolve();
  const current=liveDialog;liveDialog=null;
  // invalidate captures the last displayed frame before detaching the player.
  const stopped=management.invalidate();current.dialog.close();current.dialog.remove();
  if(restore&&page==='overview'&&state)renderOverview();
  if(current.trigger?.isConnected)current.trigger.focus();
  return stopped;
}
async function openLiveDialog(camera,trigger) {
  if(liveDialog||!camera?.paired)return;
  const dialog=document.createElement('dialog');dialog.className='live-dialog';dialog.setAttribute('aria-labelledby','liveDialogTitle');
  dialog.innerHTML=`<header class="live-dialog-head"><div><h2 id="liveDialogTitle">${esc(cameraName(camera))}</h2><p class="serial">${esc(camera.serial)}</p></div><button type="button" class="live-dialog-close" aria-label="关闭实时观看">×</button></header><p class="live-dialog-notice" role="alert" hidden></p><div class="live-dialog-content"></div>`;
  const current={dialog,trigger};liveDialog=current;document.body.append(dialog);dialog.showModal();
  dialog.querySelector('.live-dialog-close').onclick=()=>{void closeLiveDialog().catch(e=>notice(e.message,true));};
  dialog.addEventListener('cancel',e=>{e.preventDefault();void closeLiveDialog().catch(e=>notice(e.message,true));});
  const localNotice=(text,error=false)=>{if(liveDialog!==current)return;const el=dialog.querySelector('.live-dialog-notice');el.hidden=!text;el.textContent=text;el.classList.toggle('error',error);};
  try{await management.render('live',{client:apiClient,content:dialog.querySelector('.live-dialog-content'),notice:localNotice,camera,autoStart:true,embedded:true});}
  catch(e){if(e.name!=='AbortError')localNotice(e.message,true);}
}

function render() {
  void closeLiveDialog(false);
  overviewPreviewCleanup();overviewPreviewCleanup=()=>{};
  if(!key||!apiClient)return;
  // Navigation may have replaced content without using stableHTML.
  markupCache.delete($('content'));
  const nasPage=management&&page==='station'&&['nas','nas-backup'].includes(stationSection);
  const local=localServer(),title=local&&localTitles[page]||names[page];
  $('pageTitle').textContent=nasPage?(local?'本地服务':'基站设置')+' · '+(stationSection==='nas'?'NAS 存储':'NAS 摄像头备份'):title;
  $('pageSubtitle').textContent=nasPage?(local?'管理本地服务器的 NAS 连接与备份任务。':'当前基站：'+apiClient.stationId+'。NAS 配置与备份任务仅对这台基站生效。'):local&&localSubtitles[page]||subtitles[page];
  $('breadcrumb').textContent='设备管理 / '+(title||'概述');
  $('railHint').textContent=page==='station'?(local?'相机通过家庭 Wi-Fi 直接连接本机；事件短片和事件消息保存在本机。':'配对、TF 存储、NAS 与时间均属于当前选中的基站。网络与访问参数在部署配置中设置。'):'每台摄像头独立保存设置。切换页面会保留未保存草稿。';
  const navigationPage=management?({'tf-clip':'recordings','event-clip':'recordings','tf-cache':'recordings','storage-policy':'recordings','cloud-settings':'cloud-storage','storage-services':'cloud-storage','archive-policy':'cloud-storage','legacy-recordings':'cloud-storage','nas-settings':'station','nas-policy':'station','nvr-settings':'server-recordings','external-storage':'cloud-storage'}[page]||page):page;
  document.querySelectorAll('[data-page]').forEach(b=>{b.classList.toggle('active',b.dataset.page===navigationPage);if(b.dataset.page===navigationPage)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});
  const withRail=page==='camera'||page==='station'; $('rail').hidden=!withRail; $('layout').classList.toggle('with-rail',withRail);
  updateContext();updateRail();
  if(management){management.invalidate();if(baseOnline===false&&management.requiresStation(page)){$('content').innerHTML='<section class="card"><h2>相机服务当前离线</h2><p>此功能需要相机服务在线。<a href="#cloud-storage">已上传的云存储视频</a>和<a href="#events">已接收的事件</a>仍可查看。</p></section>';return;}if(management.pages.includes(managedPage())){management.render(managedPage(),{client:apiClient,content:$('content'),notice,camera:device(),cameras:state?.devices||[],api,onReauthenticate:passwordReauthenticate,validatePasswordChange:passwordChangeReady}).catch(e=>{if(e.name!=='AbortError')notice(e.message,true);});return;}}
  if(!state){$('content').innerHTML='<section class="card">相机服务离线。已上传的云存储视频、事件与操作记录仍可查看。</section>';return;}
  if(page==='overview')renderOverview();
  else if(page==='station')renderStation();
  else if(!device())$('content').innerHTML='<section class="card empty"><h2>尚无已配对摄像头</h2><p>先打开配对窗口，添加摄像头。</p><button data-action="goto-pair" class="primary">前往配对</button></section>';
  else if(!device().paired)$('content').innerHTML='<section class="card empty">配对尚未完成，请等待摄像头确认。</section>';
  else if(page==='camera')renderCamera();
  else if(page==='live')renderLive();
  else if(page==='recordings')renderRecordings();
}
// Status polling patches text and controls in place. In particular, it must
// preserve the decoded preview image and any in-flight thumbnail request.
function patchOverview(container,html) {
  const grid=container.querySelector('.camera-dashboard-grid');
  if(!grid||!markupCache.has(container)){stableHTML(container,html);return;}
  const template=document.createElement('template');template.innerHTML=html;
  const fresh=template.content;
  for(const selector of ['.stats','.station-cameras>.panel-head','.overview-grid>.card:last-child','.station-note']){
    const old=container.querySelector(selector),next=fresh.querySelector(selector);
    if(old&&next)stableHTML(old,next.innerHTML);
  }
  const previous=new Map([...grid.querySelectorAll('[data-camera-identity]')].map(el=>[el.dataset.cameraIdentity,el]));
  const rows=[...fresh.querySelectorAll('[data-camera-identity]')];
  if(rows.length){
    grid.querySelector('.empty')?.remove();
    rows.forEach((next,index)=>{
      const old=previous.get(next.dataset.cameraIdentity),row=old||next;
      if(old){for(const selector of ['.camera-card-top','.camera-card-bottom'])stableHTML(old.querySelector(selector),next.querySelector(selector).innerHTML);previous.delete(next.dataset.cameraIdentity);}
      if(grid.children[index]!==row)grid.insertBefore(row,grid.children[index]||null);
    });
    for(const el of previous.values())el.remove();
  }else {if(previous.size)markupCache.delete(grid);stableHTML(grid,fresh.querySelector('.camera-dashboard-grid').innerHTML);}
}
function renderOverview() {
  const host=localServer()?'服务器':'基站';
  const ds=state.devices,s=state.storage,paired=ds.filter(d=>d.paired),awake=ds.filter(d=>cameraOnline(d,baseOnline));
  const quota=s.quota_bytes>0?Math.min(100,s.bytes/s.quota_bytes*100):0;
  const quotaText=quota>0&&quota<0.1?'&lt; 0.1':quota.toFixed(1).replace(/\.0$/,'');
  const oldContent=$('content').firstElementChild;
  const rows=ds.map(d=>`<article class="camera-card camera-dashboard" data-camera-identity="${esc(identity(d))}"><div class="camera-card-top"><div><h3>${esc(cameraName(d))}</h3><p class="serial">${esc(d.serial)}</p></div><div class="camera-card-actions"><a class="camera-clips" href="#recordings/${esc(d.serial)}/${d.slot}" aria-label="${esc(cameraName(d))} 的事件短片" title="事件短片"><svg viewBox="0 0 28 28" fill="none" aria-hidden="true"><path d="M11 4h11a3 3 0 0 1 3 3v15a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3h1M9 2l4 5M11 11l7 4-7 4z" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></a><button class="camera-settings" data-open="camera" data-slot="${d.slot}" aria-label="${esc(cameraName(d))} 的设置" title="摄像头设置"><svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M18.94 9.74L21.29 10.02L21.29 13.98L18.94 14.26L18.50 15.31L19.97 17.17L17.17 19.97L15.31 18.50L14.26 18.94L13.98 21.29L10.02 21.29L9.74 18.94L8.69 18.50L6.83 19.97L4.03 17.17L5.50 15.31L5.06 14.26L2.71 13.98L2.71 10.02L5.06 9.74L5.50 8.69L4.03 6.83L6.83 4.03L8.69 5.50L9.74 5.06L10.02 2.71L13.98 2.71L14.26 5.06L15.31 5.50L17.17 4.03L19.97 6.83L18.50 8.69Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><circle cx="12" cy="12" r="3.2" stroke="currentColor" stroke-width="1.8"/></svg></button></div></div><button class="camera-cover clip-preview" data-camera-preview="${esc(d.serial)}" data-open="live" data-slot="${d.slot}" aria-label="观看 ${esc(cameraName(d))}">最近事件画面</button><div class="camera-card-bottom"><div class="camera-state">${presenceBadge(d,baseOnline)}<span>${esc(stateLabels[d.state]||d.state)}${d.recording.active?' · 正在保存事件短片':''}</span>${presenceText(d)?`<span class="${d.presence_stale?'report-stale':''}">${esc(presenceText(d))}</span>`:''}${d.policy?.enabled?`<span class="sleep-policy">${esc(sleepPolicy(d.policy,state.network?.local_pairing===true))}</span>`:''}</div><div class="camera-battery">${batteryCell(d,state)}</div></div><p class="camera-preview-time hint">历史事件预览 · 点击画面实时观看</p></article>`).join('');
  patchOverview($('content'),`<div class="stats"><article class="card stat"><p>已配对摄像头</p><div class="value">${paired.length}<small>/ 4 台</small></div><p class="stat-foot">${Math.max(0,4-ds.length)} 个可用槽位</p></article><article class="card stat"><p>已连接摄像头</p><div class="value">${awake.length}<small>台</small></div><p class="stat-foot">其中 ${awake.filter(d=>d.state==='sleep_observed'&&!d.presence_stale).length} 台已报告休眠</p></article><article class="card stat"><p>事件短片</p><div class="value">${s.records}<small>段</small></div><p class="stat-foot">${s.active?`${s.active} 路正在保存`:'当前没有正在保存的短片'}</p></article><article class="card stat"><p>录像配额使用</p><div class="value">${quotaText}<small>%</small></div><p class="stat-foot">${host}${s.available?'存储可用':'存储暂不可用'}</p></article></div>
  <div class="overview-grid"><section class="card station-cameras"><div class="panel-head"><h2>${localServer()?'本地摄像头':esc(apiClient?.stationId||'当前基站')}</h2>${ds.length<4?'<a class="panel-add-camera" href="#station/pairing">＋ 添加摄像头</a>':'<span class="hint">4 / 4 台</span>'}</div><div class="camera-dashboard-grid">${rows||'<p class="empty">尚未添加摄像头。点击上方“添加摄像头”打开配对窗口，再让摄像头进入配对模式。</p>'}</div></section>
  <section class="card"><div class="panel-head"><h2>${host}本地存储</h2><span class="badge ${s.available?'good':'warn'}">${s.available?'可用':'未就绪'}</span></div><div class="storage-panel"><h3>事件短片</h3><div class="storage-usage">${fmtBytes(s.bytes)}<small> / ${fmtBytes(s.quota_bytes)}</small></div><p class="hint">录像占用 / 录像配额</p><div class="meter"><span style="width:${quota}%"></span></div><p class="hint">配额是录像使用上限，不代表磁盘总容量。</p><p class="hint">${s.encrypted?'新短片加密保存':'新短片未启用加密'} · 本机录像保存到观看设备</p><div class="storage-links"><a href="#recordings">查看事件短片 <span>›</span></a>${localServer()?'':'<a href="#cloud-storage">查看云存储视频 <span>›</span></a><a href="#station/nas">'+host+'的 NAS 设置 <span>›</span></a>'}</div></div></section></div>
  <div class="station-note"><span class="badge ${state.clock_valid?'good':'warn'}">${host}${state.clock_valid?'时间已确认':'时间尚未确认'}</span><span>${state.clock_valid?'每周布防计划可按配置运行':'每周计划暂时保持撤防'}</span><a href="#station/time">时间设置 ›</a></div>`);
  if(management){if(oldContent!==$('content').firstElementChild){overviewPreviewCleanup();overviewPreviewCleanup=management.fillCameraPreviews(apiClient,$('content'),ds,s);}else overviewPreviewCleanup.update?.(ds,s);}
}

function formField(f,d) {
  const val=d.values[f.key]??'', options=f.options;
  const limitation=settingEffectLimitation(f.key,device());
  const hint=f.key==='idle'&&state.network?.local_pairing===true?'0 为关闭。手动控制 PIR 时也能自动休眠。没有观看、录像或待处理设置时开始计时。':f.hint;
  const control=limitation?`<input id="field-${f.key}" data-field="${f.key}" type="text" value="当前固件无法关闭" disabled>`:f.type==='text'?`<input id="field-${f.key}" data-field="${f.key}" type="text" maxlength="64" value="${esc(val)}" placeholder="例如：前门摄像头">`:options?`<select id="field-${f.key}" data-field="${f.key}"><option value="">未保存 · 请选择</option>${options.map(([v,t])=>`<option value="${v}" ${val===v?'selected':''}>${t}</option>`).join('')}</select>`:`<input id="field-${f.key}" data-field="${f.key}" type="number" min="${f.min}" max="${f.max}" step="${f.step}" value="${esc(val)}" placeholder="未保存">`;
  return `<div class="field ${d.dirty.has(f.key)?'dirty':''}" data-row="${f.key}" ${f.custom&&d.values.mode!=='custom'?'hidden':''}><div><label for="field-${f.key}">${f.label}</label><p class="hint" id="hint-${f.key}">${hint}</p></div><div class="field-value">${control}<span class="source" id="source-${f.key}"></span><span class="observed" id="observed-${f.key}"></span></div></div>`;
}
function renderCamera() {
  const d=device(); if(!d)return;
  if(section==='schedule'){renderSchedule();return;}
  if(section==='streams'){renderStreams();return;}
  if(!cache()) { $('content').innerHTML='<section class="card empty">正在读取摄像头配置…</section>';return; }
  const g=groups[section], draft=getDraft(section);
  $('content').innerHTML=`<section class="card"><div class="form-head"><h2>${g.title}</h2><p>${g.desc}</p></div>${g.note?`<div class="info warning">${g.note}</div>`:''}${['arming','pir'].includes(section)?'<div id="pirStatus"></div>':''}<div id="prerequisite"></div><form id="settingsForm" autocomplete="off">${g.fields.map(f=>formField(f,draft)).join('')}<div class="savebar"><span id="dirtyCount"></span><button type="button" data-action="discard">取消更改</button><button type="submit" class="primary" id="saveSettings">保存更改</button></div></form><div id="delivery" class="delivery"></div><details><summary>配置与回显诊断</summary><pre id="settingsJson"></pre></details></section>`;
  $('settingsForm').addEventListener('input',onField);
  $('settingsForm').addEventListener('change',onField);
  $('settingsForm').addEventListener('submit',saveSettings);
  if(section==='general'){
    $('delivery').remove();$('settingsJson').parentElement.remove();
    $('content').insertAdjacentHTML('beforeend','<section class="card" id="batteryHistory"></section><section class="card"><h2>设备报告</h2><div id="deviceInfo"></div></section>');
    updateDeviceInfo();
  }
  if(section==='detection'){
    $('content').insertAdjacentHTML('beforeend','<section class="card" id="detectionReport"></section>');renderDetection();
  }
  for(const f of g.fields)$('field-'+f.key).setAttribute('aria-describedby','hint-'+f.key);
  syncForm();updateDelivery();
}
function onField(e) {
  const k=e.target.dataset.field;if(!k)return;
  const d=getDraft(section);editDraft(d,k,e.target.value);
  syncForm();updateRail();if(section==='arming')updateDelivery();
}
function syncForm() {
  if(!$('settingsForm'))return;
  const g=groups[section],d=getDraft(section);
  const currentPolicy=device().policy;
  if(section==='arming')reconcilePolicyDraft(d,currentPolicy);
  for(const f of g.fields) {
    const limitation=settingEffectLimitation(f.key,device());
    const locked=configurationFieldLocked(section,f.key,d.values,currentPolicy,device());
    if(limitation){d.values[f.key]=d.base[f.key];d.dirty.delete(f.key);d.conflicts.delete(f.key);}
    const el=$('field-'+f.key);if(locked||document.activeElement!==el)el.value=limitation?'当前固件无法关闭':d.values[f.key]??'';
    el.disabled=busy;const row=document.querySelector(`[data-row="${f.key}"]`);row.classList.toggle('dirty',d.dirty.has(f.key));
    if(f.custom){row.hidden=d.values.mode!=='custom';el.disabled=busy||row.hidden;}
    if(locked||!canControl())el.disabled=true;
    $('source-'+f.key).textContent=d.dirty.has(f.key)?(d.conflicts.has(f.key)?'保存值已变化，草稿已保留':'未保存的更改'):(d.base[f.key]===''?'尚未保存此项，摄像头默认值未知':'保存值');
    if(limitation)$('source-'+f.key).textContent=limitation;
    if(section==='arming'&&f.key==='level'&&currentPolicy.level_source==='work_mode')$('source-'+f.key).textContent='跟随摄像头工作模式；请在工作模式中修改';
    if(section==='arming'&&f.key==='record'&&d.values['camera-duration']==='1')$('source-'+f.key).textContent='当前跟随摄像头，此指定值不参与录制';
  }
  $('dirtyCount').textContent=d.dirty.size?`${d.dirty.size} 项未保存${d.conflicts.size?' · 已保存的配置有变化，保存前请核对':''}`:'没有未保存的更改';
  $('saveSettings').disabled=busy||!canControl()||!d.dirty.size;
  if(g.kind==='profile'){
    $('source-name').textContent=d.dirty.has('name')?(d.conflicts.has('name')?'名称已被其他请求更改，草稿已保留':'未保存的名称'):(d.base.name?'已保存的名称':'使用默认名称');
    $('observed-name').textContent='';updateDeviceInfo();return;
  }
  const deviceNow=device(),j=cache();
  if($('pirStatus'))stableHTML($('pirStatus'),pirStatusHTML(currentPolicy,j?.settings));
  for(const f of g.fields) {
    const report=reportedSetting(section,f.key,j?.settings.reports,j?.settings.operations),el=$('observed-'+f.key);
    if(!report){el.textContent=section==='arming'&&f.key!=='level'?'':f.key==='quality'?'暂无可独立核验画质的报告':'尚未收到此项配置报告';continue;}
    const text=section==='arming'&&report.value==='0'?'撤防':settingEffectLimitation(f.key,deviceNow)?`协议值 ${report.raw}（不代表画面效果）`:report.comparable?(f.options?.find(([v])=>v===report.value)?.[1]||report.value):`原始值 ${report.raw}（未解释）`;
    const source=section==='arming'?'MCU 档位报告':'摄像头报告';
    const age=report.age<60000?`${Math.floor(report.age/1000)} 秒前`:`${Math.floor(report.age/60000)} 分钟前`;
    let detail=!report.current?'历史连接报告':report.olderThanRequest?'早于最近下发':'本次连接报告';
    const saved=String(getSource(section,deviceNow,j)[f.key]??'');
    if(section!=='arming'&&saved!==''&&report.comparable&&report.current&&!report.olderThanRequest)
      detail+=report.value===saved?' · 与保存值一致':' · 与保存值不同';
    el.textContent=`${source} · ${text} · ${age} · ${detail}`;
  }
  stableHTML($('prerequisite'),section==='pir'&&!deviceNow.policy.managed?'<div class="info warning">当前由你手动控制 PIR。下发工作模式前，请先到“布防与休眠”选择布防策略并保存，再回到这里下发。<div class="row" style="margin-top:10px"><button data-action="goto-arming">前往布防与休眠</button></div></div>':'');
}
async function saveSettings(ev) {
  ev.preventDefault();if(busy||!canControl())return;
  const group=section,g=groups[group],d=device(),j=cache(),draft=getDraft(group,d,j);
  if(!draft.dirty.size)return;
  if(draft.conflicts.size&&!confirm('部分配置已被其他请求改变。是否用当前草稿覆盖这些字段？'))return;
  const sent=Object.fromEntries([...draft.dirty].filter(k=>!configurationFieldLocked(group,k,draft.values,d.policy,d)).map(k=>[k,draft.values[k]]));
  if(!Object.keys(sent).length){notice('当前更改的字段由工作模式控制，不需要单独保存。');return;}
  let command;
  if(g.kind==='profile') {
    try {command=cameraCommand(d,'name',nameArgument(draft.values.name),d.profile.revision);}
    catch(e){notice(e.message,true);return;}
  } else if(g.kind==='pir') {
    const v=draft.values;if(!v.mode){notice('请选择 PIR 工作模式。',true);return;}
    if(v.mode==='custom'&&['sensitivity','wait','record'].some(k=>v[k]==='')){notice('请填写完整的自定义 PIR 参数。',true);return;}
    command=cameraCommand(d,'configure-pir',v.mode+(v.mode==='custom'?` ${v.sensitivity} ${v.wait} ${v.record}`:''),j.desired.revision);
  } else {
    if(Object.values(sent).some(v=>v==='')){notice('请选择有效值。清空输入不会删除已保存的配置。',true);return;}
    const policyGroup=g.kind==='policy'||g.kind==='policy-time';
    command=cameraCommand(d,policyGroup?'policy-config':'configure-many',Object.entries(sent).map(([k,v])=>`${k}=${v}`).join(' '),policyGroup?d.policy.revision:j.desired.revision);
  }
  busy=true;settingsSeq++;syncForm();let saved=false;
  try {
    const out=await api(command);saved=true;commitDraft(draft,sent);
    if(out.desired) {
      j.desired=out.desired;
      if(g.kind==='pir') {const source=getSource(group,d,j);Object.assign(draft.base,Object.fromEntries(Object.entries(source).map(([k,v])=>[k,String(v)])));Object.assign(draft.values,draft.base);draft.dirty.clear();draft.conflicts.clear();}
    }
    if(out.policy)d.policy=out.policy;
    if(out.profile)d.profile=out.profile;
    notice(g.kind==='profile'?'摄像头名称已保存。':`${cameraName(d)}：配置已保存。${g.kind==='policy'?(d.policy.managed?'布防状态将由策略计算；回显不代表设备已执行。':'已取消布防托管，不能据此判断摄像头是否撤防。'):g.kind==='policy-time'?'时区会用于下一次布防计划计算。':out.desired?.items?.['pir-mode']?.phase==='managed_policy_required'&&g.kind==='pir'?'请先启用布防托管，再下发本组。':'等待下发或摄像头回显，尚不能据此确认实际效果。'}`);
    await refreshAfterWrite();
  } catch(e) {if(e.code==='configuration_conflict')await refreshAfterWrite().catch(()=>{});notice(saved?'已保存，但刷新状态失败：'+e.message:e.message,true);}
  finally {busy=false;if($('settingsForm')){syncForm();updateDelivery();}updateRail();}
}
function updateDelivery() {
  if(!$('delivery'))return;
  const j=cache(),d=device(),g=groups[section];
  if(!j||!d)return;
  const policy=g.kind==='policy',policyTime=g.kind==='policy-time',keys=groupSettingKeys(section,g.fields||[],j.desired,d);
  if(policyTime){
    stableHTML($('delivery'),`<h3>时区设置状态</h3><p class="hint">当前计划时区为 UTC ${Number(d.policy.utc_offset_minutes)>=0?'+':''}${Number(d.policy.utc_offset_minutes)||0} 分钟。保存后已写入摄像头策略配置；它只影响按周布防计划的计算。</p>`);
    if($('settingsJson'))$('settingsJson').textContent=JSON.stringify(d.policy,null,2);
    return;
  }
  const retryBlock=policy?currentArmRetryBlock(d):'';
  const blocked=busy||!canControl()||!!retryBlock||(section==='pir'&&!d.policy.managed);
  const rows=keys.map(k=>{
    const item=j.desired.items?.[k],phase=item?.phase||'explicit_apply_required';
    const label=k==='pir-mode'?'PIR 工作模式':g.fields.find(f=>f.key===k).label;
    const history=item?.operation_id&&!item.current_connection?' · 历史连接':'';
    return `<li><div><strong>${esc(label)}</strong><span>${esc(deliveryLabel(phase)+history)}</span></div><button data-setting-retry="${k}" aria-label="重新下发${esc(label)}" ${blocked?'disabled':''}>重新下发</button></li>`;
  }).join('');
  const policyText=policy&&(retryBlock||`当前目标为${d.policy.desired_armed?'布防，档位 '+d.policy.level:'撤防，档位 0'}。${d.policy.level_source==='work_mode'?'灵敏度跟随工作模式。撤防为 0，重新布防恢复模式档位。':'尚未保存工作模式，使用兼容布防档位。'}`);
  stableHTML($('delivery'),`<h3>${policy?'布防下发状态':'本组下发状态'}${policy?` <span class="badge">${esc(deliveryLabel(d.policy.delivery))}</span>`:''}</h3>
    <p class="hint">${policy?'策略保存后会重新计算目标状态。':'只展示本组已保存项。重新下发会发送保存值。'} 回显及配置报告不证明硬件实际生效，报告也不是实时查询。</p>
    ${policy?`<p class="hint">${esc(policyText)}</p>`:`<ul class="delivery-items">${rows||'<li class="hint">本组尚无已保存设置。</li>'}</ul>`}
    <div class="row" style="margin-top:14px"><button data-action="${policy?'retry-arm':'retry-settings'}" ${blocked||(!policy&&!keys.length)?'disabled':''}>${policy?'重试布防下发':'重新下发本组保存值'}</button></div>`);
  if($('settingsJson'))$('settingsJson').textContent=JSON.stringify(policy?d.policy:j,null,2);
}
function reportAge(report) {
  if(!report || report.age_ms<0)return '尚未收到报告';
  return `${report.current_connection?'本次连接':'历史报告'} · ${Math.floor(report.age_ms/1000)} 秒前`;
}
function updateDeviceInfo() {
  if(!$('deviceInfo')||!device())return;
  const d=device(),r=d.identity_report;
  stableHTML($('batteryHistory'),batteryHistory(d,state));
  stableHTML($('deviceInfo'),`<dl class="kv"><dt>序列号</dt><dd>${esc(d.serial)}</dd><dt>摄像头商品型号</dt><dd>${esc(r?.retail_model||'尚未确认')}</dd><dt>内部硬件标识</dt><dd>${esc(r?.hardware||'尚无有效报告')}</dd><dt>摄像头固件版本</dt><dd>${esc(r?.firmware||'尚无有效报告')}</dd><dt>MCU 固件版本</dt><dd>${esc(r?.mcu_firmware||'尚无有效报告')}</dd><dt>信息来源</dt><dd>${r?.seen?'摄像头上线报告 · '+esc(reportAge(r)):'尚未收到摄像头上线报告'}</dd><dt>网络地址</dt><dd>${esc(d.ip)}</dd>${presenceText(d)?`<dt>状态报告</dt><dd>${esc(presenceText(d))}</dd>`:''}</dl><p class="hint">内部硬件标识不等同于商品型号。断线后的版本信息保留为历史报告；仅心跳重连不会把它标为新报告。</p>${management?localActionPanel(d):''}`);
}
function renderDetection() {
  if(!$('detectionReport'))return;
  const d=device(),r=cache()?.settings.reports.algorithm_203,v=r?.values;
  const flag=n=>n===0?'关闭（报告值 0）':n===1?'开启（报告值 1）':n===undefined?'尚无报告':`未知值 ${n}`;
  const event=d.last_detection;
  stableHTML($('detectionReport'),`<h2>检测配置报告</h2><dl class="kv"><dt>检测框参数</dt><dd>${esc(flag(v?.pd_rect_raw))}</dd><dt>报告时间</dt><dd>${esc(reportAge(r))}</dd></dl><details><summary>原始算法配置报告</summary><pre>${esc(JSON.stringify(r??null,null,2))}</pre></details><h3>最近检测报告</h3><p>${event?esc(reportAge(event)):'尚未收到检测报告'}</p>${event?`<dl class="kv"><dt>结果原始值</dt><dd>${event.result_raw}</dd><dt>类型原始值</dt><dd>${event.type_raw}</dd></dl>`:''}<p class="hint">报告不直接视为一次新的移动报警。手机和邮件通知尚未提供。</p>`);
}
function localActionPanel(d) {
  const actions=localCameraActions(apiClient,state,d);
  if(!actions.wake)return '';
  const identityTag=`data-camera="${esc(identity(d))}"`;
  return `<div class="row" style="margin-top:16px"><button data-action="wake" ${identityTag}>手动唤醒</button><button data-action="sleep" ${identityTag}>请求休眠</button></div>
    <p class="hint">唤醒仅请求摄像头恢复工作。打开实时观看也会自动唤醒。休眠后仍可通过保活连接唤醒。</p>
    ${actions.forget?`<div class="row" style="margin-top:16px"><button data-action="forget" ${identityTag} class="danger">仅移除服务器登记</button></div>
    <p class="hint">移除本机登记、名称、布防计划及已保存的摄像头设置。保留历史录像和相机内的 Wi-Fi、服务器地址等配置。再次使用时需重新登记。</p>`:''}`;
}
function renderStreams() {
  const d=device();
  const controls=management&&localServer()?localActionPanel(d):`<div class="row">${management?'':'<button data-action="wake">唤醒</button>'}<button data-action="sleep" ${canControl()?'':'disabled'}>请求休眠</button></div>`;
  const legacyForget=management?'':'<section class="card"><h3>移除配对记录</h3><p class="hint">移除登记记录和已保存设置。摄像头会保留自身配置。重新使用时需要再次配对。</p><div class="row" style="margin-top:16px"><button data-action="forget" class="danger">移除这台摄像头</button></div></section>';
  $('content').innerHTML=`<section class="card"><h2>流地址与设备</h2>${streamInfo(d)}<dl class="kv"><dt>设备序列号</dt><dd>${esc(d.serial)}</dd><dt>摄像头地址</dt><dd>${esc(d.ip)}</dd><dt>关联方式</dt><dd>${d.association==='neighbor_mac'?'邻居表 MAC 关联':'主机模拟 · IP 关联'}</dd><dt>设备状态</dt><dd id="deviceState">${esc(stateLabels[d.state]||d.state)}</dd></dl>${controls}</section>${legacyForget}`;
}
function streamInfo(d) {
  if(management)return '<div class="info">摄像头媒体由管理服务器转发。</div>';
  if(!state.rtsp.enabled)return '<div class="info warning">RTSP 服务尚未启用，请在基站部署配置中启用后重启服务。</div>';
  const url=`rtsp://${location.hostname}:${state.rtsp.port}/camera/${d.slot}/1`;
  return `<p class="hint">使用 VLC、ffplay 或 NVR 打开主视频流：</p><code class="stream-address">${esc(url)}</code><p class="hint">${state.rtsp.authentication?'使用部署时配置的 RTSP 用户名和密码。':'RTSP 当前未配置认证。'} 当前为 H.264 视频，不含音轨。</p>`;
}
function renderLive() {
  const d=device();$('content').innerHTML=`<div class="watch-grid"><section class="card"><div class="watch-stage">${cameraIcon}<div><h2>通过本地播放器观看</h2><p class="hint">将下方 RTSP 地址加入 VLC 或 NVR。浏览器内实时播放尚未提供。</p></div><span class="badge" id="liveState">${esc(stateLabels[d.state]||d.state)}</span></div><div style="margin-top:20px">${streamInfo(d)}</div></section><section class="card"><div class="form-head"><h2>${esc(cameraName(d))}</h2><p>${esc(d.serial)}</p></div><dl class="kv"><dt>观看请求</dt><dd id="liveRequested"></dd><dt>已收视频帧</dt><dd id="frameCount"></dd><dt>基站录像</dt><dd id="recordState"></dd></dl><div class="row"><button data-action="live" class="primary">开始观看</button><button data-action="stop">停止观看请求</button><button data-action="wake">唤醒</button><button data-action="sleep">休眠</button></div><div class="info">RTSP 客户端连接也会自动请求视频。停止这里的观看请求不会断开仍在观看的 RTSP 客户端。</div><div class="row"><button data-action="snapshot">下载单帧</button><button data-action="record-start">保存到基站</button><button data-action="record-stop">结束基站录像</button></div><p class="hint" style="margin-top:15px">录像保存到基站存储，完成后可到录像页下载。单帧为 H.264 关键帧数据，可用随附媒体工具转换为 JPEG。</p></section></div>`;updateStatusPanels();
}
function planState() {
  const id=identity(device());if(!planDrafts.has(id))planDrafts.set(id,{index:'0',days:'12345',start:'09:00:00',end:'18:00:00',allDay:false,dirty:false});return planDrafts.get(id);
}
const timeOf=s=>[Math.floor(s/3600),Math.floor(s/60)%60,s%60].map(v=>String(v).padStart(2,'0')).join(':');
const daysText=mask=>['日','一','二','三','四','五','六'].filter((_,i)=>mask&(1<<i)).map(s=>'周'+s).join('、');
function renderSchedule() {
  const p=planState();
  $('content').innerHTML=`<section class="card"><div class="form-head"><h2>每周布防计划</h2><p>开始时刻包含、结束时刻不包含；跨午夜的时段归属于开始日。</p></div><div id="scheduleStatus" class="info"></div><div class="table-wrap"><table><thead><tr><th>编号</th><th>重复</th><th>时段</th><th>操作</th></tr></thead><tbody id="plans"></tbody></table></div><form class="plan-editor" id="planForm"><h3>新建 / 编辑条目</h3><div class="row"><label>条目编号<select id="planIndex">${Array.from({length:10},(_,i)=>`<option value="${i}" ${String(i)===p.index?'selected':''}>${i+1}</option>`).join('')}</select></label><label>开始<input type="time" step="1" id="planStart" value="${p.start}" required></label><label>结束<input type="time" step="1" id="planEnd" value="${p.end}" required></label></div><div class="weekdays">${['日','一','二','三','四','五','六'].map((s,i)=>`<label><input type="checkbox" data-day="${i}" ${p.days.includes(String(i))?'checked':''}>周${s}</label>`).join('')}<label><input type="checkbox" id="planAllDay" ${p.allDay?'checked':''}>全天</label></div><p id="planHint" class="hint"></p><div class="row end"><button type="button" data-action="plan-discard">取消草稿</button><button type="submit" class="primary">保存条目</button></div></form><p class="hint" style="margin-top:18px">计划时区和布防模式在“布防与休眠”设置；保存时段不会自动切换到计划布防。</p></section>`;
  const update=()=>{p.index=$('planIndex').value;p.start=$('planStart').value;p.end=$('planEnd').value;p.allDay=$('planAllDay').checked;p.days=[...document.querySelectorAll('[data-day]:checked')].map(e=>e.dataset.day).join('');p.dirty=true;syncPlanEditor();updateRail();};
  $('planForm').oninput=update;$('planForm').onchange=update;
  $('planForm').onsubmit=async e=>{
    e.preventDefault();if(busy)return;const d=device(),sent={...p};if(!sent.days){notice('请至少选择一个重复日。',true);return;}
    if(d.policy.plans.some(x=>String(x.index)===sent.index)&&!confirm(`替换计划条目 ${Number(sent.index)+1}？`))return;
    const hm=s=>s.length===5?s+':00':s;
    if(await action(cameraCommand(d,'plan',sent.allDay?`all-day ${sent.index} ${sent.days}`:`set ${sent.index} ${sent.days} ${hm(sent.start)} ${hm(sent.end)}`,d.policy.revision),'每周计划条目已保存。')) {
      if(['index','days','start','end','allDay'].every(k=>p[k]===sent[k]))p.dirty=false;
      if(identity(device())===identity(d)){syncPlanEditor();updateRail();}
    }
  };
  syncPlanEditor();updateSchedule();
}
function syncPlanEditor() {
  if(!$('planHint'))return;const p=planState();
  for(const el of $('planForm').querySelectorAll('input,select,button'))el.disabled=busy;
  $('planStart').disabled=$('planEnd').disabled=busy||p.allDay;
  $('planHint').textContent=busy?'正在保存并刷新计划…':p.dirty?'此条目有未保存草稿。':'选择条目编号后保存；已有同编号条目会被替换，停用状态保持不变。';
}
function updateSchedule() {
  if(!$('plans'))return;const p=device().policy;
  $('scheduleStatus').textContent=`${p.clock_valid?'时钟已确认':'时钟未确认，计划保持撤防'} · UTC ${p.utc_offset_minutes>=0?'+':''}${p.utc_offset_minutes/60} · 当前${p.managed&&p.mode==='schedule'?'使用每周计划':'未使用每周计划'}`;
  stableHTML($('plans'),p.plans.length?p.plans.map(q=>`<tr><td>${q.index+1}${q.enabled===false?' · 已停用':''}</td><td>${daysText(q.days_mask)}</td><td>${q.all_day?'全天':timeOf(q.start_seconds)+' – '+timeOf(q.end_seconds)+(q.start_seconds>q.end_seconds?'（次日）':'')}</td><td><div class="row">${q.enabled===undefined?'':`<button data-plan-toggle="${q.index}" data-enabled="${q.enabled?0:1}">${q.enabled?'停用':'启用'}</button>`}<button data-plan-edit="${q.index}">编辑</button><button data-plan-delete="${q.index}" class="danger">删除</button></div></td></tr>`).join(''):'<tr><td colspan="4" class="empty">暂无计划。添加时段后，在布防策略中选择“按每周计划”。</td></tr>');
  for(const el of $('plans').querySelectorAll('button'))el.disabled=busy;
  syncPlanEditor();
}
function renderRecordings() {
  $('content').innerHTML='<section class="card"><div class="section-heading" style="margin-top:0"><div><h2>基站录像</h2><p class="hint">PIR 事件短片和手动保存到基站的片段，按时间倒序。</p></div><button data-action="records-refresh">刷新列表</button></div><div class="row"><button data-action="record-start" class="primary">手动保存到基站</button><button data-action="record-stop">结束基站录像</button><span id="recordState" class="badge"></span></div><div class="table-wrap"><table><thead><tr><th>时间（浏览器时区）</th><th>来源</th><th>大小 / 帧数</th><th>结束原因</th><th>操作</th></tr></thead><tbody id="records"><tr><td colspan="5" class="empty">正在读取…</td></tr></tbody></table></div><div class="pagination"><button data-action="records-prev">上一页</button><span id="recordPage"></span><button data-action="records-next">下一页</button></div><p class="hint" style="margin-top:20px">下载为 H.264 视频，目前不含音轨。配额满后停止新录像；下载后可删除不需要的文件。</p></section>';
  updateStatusPanels();loadRecords().catch(e=>notice(e.message,true));
}
async function loadRecords() {
  const d=device(),target=$('records');if(!d||!target)return;
  const gen=session,p=recordsPage,id=identity(d);
  if(recordsRequest?.seq===recordsSeq&&recordsRequest.gen===gen&&recordsRequest.id===id&&recordsRequest.page===p&&recordsRequest.target===target)return;
  const seq=++recordsSeq,ticket={seq,gen,id,page:p,target};recordsRequest=ticket;
  try {
  const j=await api(cameraCommand(d,'record-list',String(p)));
  if(seq!==recordsSeq||gen!==session||id!==identity(device())||$('records')!==target)return;
  const last=Math.max(0,Math.ceil(j.total/16)-1);
  if(p>last){recordsPage=last;return loadRecords();}
  $('recordPage').textContent=`第 ${p+1} 页 · 共 ${j.total} 段`;
  document.querySelector('[data-action="records-prev"]').disabled=p===0;
  document.querySelector('[data-action="records-next"]').disabled=p>=7||(p+1)*16>=j.total;
  stableHTML($('records'),j.records.length?j.records.map(r=>`<tr><td>${esc(new Date(r.unix_seconds*1000).toLocaleString())}</td><td>${esc(recordingTrigger(r.trigger))}</td><td>${fmtBytes(r.bytes)} / ${r.frames}</td><td>${esc(recordingEnd(r.end_reason))}</td><td><div class="row"><button data-record-download="${r.id}">下载</button><button data-record-delete="${r.id}" class="danger">删除</button></div></td></tr>`).join(''):'<tr><td colspan="5" class="empty">这一页没有录像。</td></tr>');
  } catch(e) {if(seq===recordsSeq&&gen===session&&$('records')===target)throw e;}
  finally {if(recordsRequest===ticket)recordsRequest=null;}
}
function renderStation() {
  const {local:enroll,host,seconds}=pairingTarget(state.network),local=localServer();
  const service=local?'服务器':'基站';
  if(stationSection==='pairing'&&enroll) {
    const active=state.pairing?.active===true,full=state.devices.length>=4;
    $('content').innerHTML=`<section class="card"><div class="form-head"><h2>添加直连摄像头</h2><p>适用于装有 L5 配网固件的 HS03。摄像头通过家庭 Wi-Fi 连接服务器，最多 4 台。</p></div>
      <dl class="kv"><dt>服务器地址</dt><dd>${host?esc(host):'填写家庭网络中相机可访问的服务器 IPv4 地址'}</dd><dt>登记状态</dt><dd id="pairState"></dd></dl>
      <p class="hint" id="localPairHint" role="status" hidden></p>
      <div class="row"><button id="localPairOpen" data-action="pair-open" class="primary" ${management&&apiClient.user.role<=1?'disabled':''}>${active?'查看配对进度':'打开配对窗口'}</button></div>
      <p class="hint">${full?'已登记 4 台，仅支持原摄像头重新配网。':''}先打开 ${seconds} 秒登记窗口，再按下列步骤操作。相机热点约 2 分钟后自动关闭。</p>
      ${pairingSteps(host)}<p class="hint">无线密码只在摄像头页面填写。网络名称最长 31 字节，密码为 8–31 个可打印的 ASCII 字符。</p></section>`;
  }
  else if(stationSection==='pairing')$('content').innerHTML=`<section class="card"><div class="form-head"><h2>摄像头配对</h2><p>最多支持 4 台摄像头，统一连接到基站专用 AP。</p></div><dl class="kv"><dt>摄像头 AP</dt><dd>${esc(state.network.ssid)}</dd><dt>AP 管理</dt><dd>${state.ap_managed?'已配置 AP 管理助手':'未配置 AP 管理助手'}</dd><dt>配对状态</dt><dd id="pairState"></dd></dl>${!state.ap_managed?'<div class="info warning">当前只能打开协议配对窗口，不能自动创建配对热点。OpenWrt 部署时需要启用随附的 AP 管理助手。</div>':''}<div class="row"><button data-action="pair-open" class="primary" ${management&&apiClient.user.role<=1?'disabled':''}>打开配对窗口</button></div><p class="hint" style="margin-top:18px">打开 120 秒配对窗口后，让摄像头进入配对模式。进度和倒计时将在对话框中显示；有正在进行的配对时，此入口查看当前进度。</p></section>`;
  else if(stationSection==='storage')$('content').innerHTML=`<section class="card"><h2>${service}录像存储</h2><div id="storageStats"></div><div class="info">录像保存在${service}配置的目录中。配额限制针对录像文件，不代表磁盘剩余空间；磁盘不足也会使录像失败。</div><h3>清理孤立文件</h3><p class="hint">清理未完成、未提交的录像残留。仅在没有录像或下载时执行；已提交录像请到录像页逐段删除。</p><div class="row" style="margin-top:18px"><button data-action="storage-cleanup">清理录像残留</button></div></section>`;
  else if(stationSection==='network'&&local)$('content').innerHTML=`<section class="card"><h2>网络与访问</h2>
    <p class="muted">摄像头主动连接这台服务器。请为服务器保留固定的局域网地址。</p>
    <dl class="kv"><dt>相机连接地址</dt><dd>${esc(host||'本机的局域网 IPv4 地址')}</dd><dt>监听地址</dt><dd>${esc(state.network.camera_bind)}</dd>
    <dt>控制 / 媒体 / 保活</dt><dd>TCP ${esc(state.ports.join(' / '))}</dd><dt>管理网页</dt><dd>${esc(apiClient.baseUrl||location.origin)}</dd></dl>
    <div class="info">${enroll?'更换家庭网络或服务器地址时，需通过相机临时热点重新配网。':''}唤醒休眠中的摄像头还需要局域网允许 UDP 唤醒包。</div></section>`;
  else if(stationSection==='network')$('content').innerHTML=`<section class="card"><h2>网络与访问</h2><p class="muted">${management?'管理网页由服务器提供，基站负责连接摄像头与服务器。':'这里显示服务实际监听配置。'}</p><dl class="kv"><dt>摄像头侧监听</dt><dd>${esc(state.network.camera_bind)}</dd><dt>摄像头 AP 名称</dt><dd>${esc(state.network.ssid)}</dd><dt>控制 / 媒体 / 保活</dt><dd>${state.ports.join(' / ')}</dd>${management?`<dt>当前管理服务器</dt><dd>${esc(apiClient.baseUrl||location.origin)}</dd><dt>当前基站</dt><dd>${esc(apiClient.stationId)}</dd><dt>服务器连接</dt><dd>由基站主动发起加密 UDP 连接；地址与端口在部署配置中设置。</dd>`:`<dt>管理服务</dt><dd>${esc(state.http.bind)}:${state.http.port} · ${state.http.authentication?'管理密钥认证':'未启用认证'}</dd><dt>RTSP 服务</dt><dd>${state.rtsp.enabled?esc(state.rtsp.bind)+':'+state.rtsp.port:'未启用'} · ${state.rtsp.authentication?'账号认证':'未配置账号认证'}</dd>`}</dl><div class="info">AP、地址、端口和访问凭据由 OpenWrt 的 vava-agent 配置管理。网页当前只读展示这些项目。</div></section>`;
  else if(stationSection==='time')$('content').innerHTML=`<section class="card"><h2>${service}时间</h2><dl class="kv"><dt>${service}系统时间</dt><dd id="stationTime"></dd><dt>时钟可信状态</dt><dd id="clockState"></dd><dt>服务运行时间</dt><dd id="uptime"></dd></dl><div class="info warning">“确认时钟”只标记当前时钟可信，不会设置系统时间。请先校准${service}系统时间。网页时间按当前浏览器时区显示。每台摄像头的计划另有 UTC 偏移。</div><div class="row"><button data-action="clock-valid" class="primary">确认时钟已校准</button><button data-action="clock-invalid">标记时钟不可信</button></div></section>`;
  else $('content').innerHTML='<section class="card"><h2>服务诊断</h2><p class="hint">状态中不包含管理密钥或 AP 密码。设备序列号和内网地址仍属于你的设备信息。</p><div id="resourceStats"></div><details open><summary>服务状态 JSON</summary><pre id="stateJson"></pre></details></section>';
  updateStatusPanels();
}
function updateStatusPanels() {
  if(!state || (management&&management.pages.includes(managedPage())))return;
  if(page==='overview'){renderOverview();return;}
  updateDeviceInfo();
  const d=device(),s=state.storage;
  const text=(id,value)=>{if($(id))$(id).textContent=value;};
  if(d) {text('liveRequested',d.live_requested?'已请求':'未请求');text('frameCount',d.video_frames);text('liveState',stateLabels[d.state]||d.state);text('deviceState',stateLabels[d.state]||d.state);text('recordState',d.recording.failed?'录像失败：'+(d.recording.reason||'写盘失败'):d.recording.active?'正在录像 · '+d.recording.frames+' 帧':d.recording.finishing?'正在完成写盘…':'未录制');}
  text('localPairOpen',state.pairing?.active?'查看配对进度':'打开配对窗口');
  if($('localPairHint')) {
    const hint=localPairingHint(state.pairing,pairingTarget(state.network).host);
    $('localPairHint').hidden=!hint;text('localPairHint',hint);
  }
  text('pairState',pairingPhase(state.pairing?.phase,state.network?.local_pairing)||(state.pair_window_ms>0?'配对窗口已开启':'配对窗口已关闭'));

  text('stationTime',new Date(state.unix_seconds*1000).toLocaleString());text('clockState',state.clock_valid?'已标记为可信':'尚未确认');text('uptime',Math.floor(state.uptime_seconds/3600)+' 小时 '+Math.floor(state.uptime_seconds%3600/60)+' 分钟');
  text('stateJson',JSON.stringify(state,null,2));
  if($('storageStats'))$('storageStats').innerHTML=`<dl class="kv">${management?`<dt>${localServer()?'服务器存储':'TF 存储'}</dt><dd>${s.available?'可用':'不可用 · 配对与控制继续运行'}</dd>${s.error?`<dt>存储状态</dt><dd>${esc(s.error)}</dd>`:''}`:''}<dt>已用 / 配额</dt><dd>${fmtBytes(s.bytes)} / ${fmtBytes(s.quota_bytes)}</dd><dt>已提交录像</dt><dd>${s.records} 段</dd>${management?`<dt>新录像加密</dt><dd>${s.encrypted?'AES-256-GCM · 已启用':'未启用'}</dd>${s.encrypted?`<dt>当前密钥编号</dt><dd>${esc(s.key_id)}</dd>`:''}`:''}<dt>正在写入</dt><dd>${s.active} 路 · 队列 ${fmtBytes(s.queued_bytes)}</dd></dl><div class="meter"><span style="width:${Math.min(100,s.bytes/s.quota_bytes*100)}%"></span></div>`;
  if($('resourceStats'))$('resourceStats').innerHTML=`<dl class="kv"><dt>连接数量</dt><dd>${state.resources.clients} / 32</dd><dt>输出队列内存</dt><dd>${fmtBytes(state.resources.tx_allocated)}</dd><dt>媒体缓冲内存</dt><dd>${fmtBytes(state.resources.media_allocated)}</dd></dl>`;
  updateSchedule();updateDelivery();
  if(page==='recordings')loadRecords().catch(e=>notice(e.message,true));
}
async function action(command,message,options={}) {
  if(busy)return false;busy=true;settingsSeq++;let saved=false;const gen=session;
  updateSchedule();
  try {
    const j=await api(command,options);
    if(options.localForget&&!forgetResult(j))throw Error('移除结果未能确认。请刷新并核对操作记录，无需重复提交。');
    saved=true;if(gen!==session)return false;notice(message||'请求已接受。');await refreshAfterWrite();return j;
  }
  catch(e){if(e.code==='configuration_conflict')await refreshAfterWrite().catch(()=>{});if(gen===session)notice((saved?'请求已接受，但刷新失败：':'')+e.message,true);return saved;}
  finally {busy=false;if($('settingsForm')){syncForm();updateDelivery();}updateSchedule();}
}
async function download(command,name,label) {
  if(downloadJob){notice('已有下载任务，请完成或取消后再下载。',true);return;}
  const ctl=new AbortController(),job={controller:ctl,name,label};downloadJob=job;
  let idleTimer,timedOut=false;
  const resetDeadline=()=>{clearTimeout(idleTimer);idleTimer=setTimeout(()=>{timedOut=true;ctl.abort();},30000);};
  const progress=(received,total)=>{
    resetDeadline();$('downloadLabel').textContent=label+' · '+name;
    $('downloadSize').textContent=fmtBytes(received)+(total===null?'':(' / '+fmtBytes(total)));
    if(total){$('downloadProgress').max=total;$('downloadProgress').value=received;}
    else $('downloadProgress').removeAttribute('value');
  };
  notice('');$('downloadPanel').hidden=false;progress(0,null);
  try {
    const r=await apiClient.commandLineRaw(command,{signal:ctl.signal});
    if(r.status===401)throw Error('管理密钥无效或已更换。');
    if(!r.ok||r.headers.get('content-type')!=='video/h264') {
      const j=await r.json();throw Error(errors[j.error]||j.error||'未返回媒体数据。');
    }
    const length=r.headers.get('content-length'), expected=length===null?null:Number(length);
    progress(0,expected);
    const blob=await collectMedia(r.body.getReader(),expected,64*1024*1024,progress,ctl.signal);
    const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=name;a.click();
    setTimeout(()=>URL.revokeObjectURL(url),30000);notice(label+(expected===null?'：数据已接收，已交给浏览器保存。':'：接收长度校验通过，已交给浏览器保存。'));
  } catch(e) {notice(timedOut?'下载连续 30 秒没有收到数据，已取消，请重试。':ctl.signal.aborted?'下载已取消。':e.message,!ctl.signal.aborted||timedOut);}
  finally {clearTimeout(idleTimer);if(downloadJob===job){downloadJob=null;$('downloadPanel').hidden=true;}}
}
function goto(p,sub) {const hash='#'+p+(sub?'/'+sub:'');if(location.hash===hash)route();else location.hash=hash;}
function route() {
  let [p,sub]=location.hash.slice(1).split('/');
  if(management&&(p==='nas-settings'||p==='nas-policy')){sub=p==='nas-settings'?'nas':'nas-backup';p='station';history.replaceState(null,'','#station/'+sub);}
  if(management&&p==='live'){p='overview';history.replaceState(null,'','#overview');}
  if(management&&localServer()&&localHiddenPages.has(p)){p='overview';sub='';history.replaceState(null,'','#overview');}
  if(management&&localServer()&&p==='station'&&(sub==='nas'||sub==='nas-backup')){sub='pairing';history.replaceState(null,'','#station/pairing');}
  page=own(names,p)?p:'overview';
  if(page==='camera'&&own(groups,sub))section=sub;
  if(page==='station'&&(own(stationGroups,sub)||(management&&sub==='nas-backup')))stationSection=sub;
  $('search').value='';recordsSeq++;render();if(page==='camera'&&key)loadSettings().catch(e=>notice(e.message,true));
}
$('content').addEventListener('click',async e=>{
  const b=e.target.closest('button');if(!b||b.disabled)return;
  try {
    if(b.dataset.open){selected=b.dataset.slot;settingsSeq++;recordsSeq++;recordsPage=0;updateShell();if(management&&b.dataset.open==='live'){await openLiveDialog(device(),b);return;}goto(b.dataset.open);await loadSettings();return;}
    const d=device();
    if(b.dataset.settingRetry){await action(cameraCommand(d,'apply-settings',b.dataset.settingRetry,cache().desired.revision),'已请求重新下发所选设置。');return;}
    if(b.dataset.planEdit!==undefined){const p=planState();if(p.dirty&&!confirm('丢弃当前计划草稿，读取这个条目？'))return;const q=d.policy.plans.find(q=>q.index===Number(b.dataset.planEdit));if(!q)return;Object.assign(p,{index:String(q.index),days:Array.from({length:7},(_,i)=>i).filter(i=>q.days_mask&(1<<i)).join(''),start:timeOf(q.start_seconds),end:timeOf(q.end_seconds),allDay:q.all_day,dirty:false});renderSchedule();updateRail();return;}
    if(b.dataset.planToggle!==undefined){await action(cameraCommand(d,'plan',`enable ${b.dataset.planToggle} ${b.dataset.enabled}`,d.policy.revision),b.dataset.enabled==='1'?'计划已启用。':'计划已停用，时段仍保留。');return;}
    if(b.dataset.planDelete!==undefined){if(confirm('删除这个每周计划条目？'))await action(cameraCommand(d,'plan','delete '+b.dataset.planDelete,d.policy.revision),'计划条目已删除。');return;}
    if(b.dataset.recordDownload){await download(cameraCommand(d,'record-get',b.dataset.recordDownload),b.dataset.recordDownload+'.h264',`摄像头 ${d.slot+1} · ${d.serial}`);return;}
    if(b.dataset.recordDelete){if(confirm('永久删除这段本地录像？')){await action(cameraCommand(d,'record-delete',b.dataset.recordDelete),'录像已删除。');await loadRecords();}return;}
    const a=b.dataset.action;
    if(a==='goto-pair'){goto('station','pairing');return;}
    if(a==='goto-arming'){goto('camera','arming');return;}
    if(a==='retry-settings'){const keys=groupSettingKeys(section,groups[section].fields,cache().desired,d);if(keys.length)await action(cameraCommand(d,'apply-settings',keys.join(' '),cache().desired.revision),'已请求重新下发本组保存值。');return;}
    if(a==='discard'){const draft=getDraft(section);discardDraft(draft,getSource(section,device(),cache()));notice('');renderCamera();updateRail();return;}
    if(a==='plan-discard'){planDrafts.delete(identity(d));notice('');renderSchedule();updateRail();return;}
    if(a==='records-refresh'){await loadRecords();return;}
    if(a==='records-prev'||a==='records-next'){recordsPage=Math.max(0,Math.min(7,recordsPage+(a==='records-prev'?-1:1)));await loadRecords();return;}
    if(a==='snapshot'){await download(cameraCommand(d,'snapshot'),`camera-${d.slot+1}-snapshot.h264`,`摄像头 ${d.slot+1} · ${d.serial}`);return;}
    if(a==='pair-open'){showPairingDialog();return;}
    if(a==='clock-valid'){if(confirm('已通过 NTP 或其他方式核对系统时间？此操作不会修改系统时钟。'))await action('clock-valid 1','系统时钟已标记为可信。');return;}
    if(a==='clock-invalid'){await action('clock-valid 0','时钟已标记为不可信，计划模式将保持撤防。');return;}
    if(a==='storage-cleanup'){if(confirm('清理未提交的录像残留文件？')){const j=await action('storage-cleanup','清理完成。');if(j&&typeof j==='object')notice('已清理 '+fmtBytes(j.removed_bytes)+' 残留文件。');}return;}
    if(management&&(['forget','wake'].includes(a)||(a==='sleep'&&localServer()))){
      const actions=localCameraActions(apiClient,state,d),id=identity(d);
      if(busy||b.dataset.camera!==id||!actions[a==='sleep'?'wake':a])return;
      const options={stationId:apiClient.stationId,expectedBoot:apiClient.deviceBoot(),localForget:a==='forget'};
      if(a==='forget'&&!confirm(`仅移除 ${cameraName(d)}（${d.serial}）的服务器登记？\n\n本机将清除名称、布防计划、已保存的摄像头设置和当前草稿。历史录像保留。\n\n相机不会恢复出厂设置，Wi-Fi 和服务器地址保留。再次使用需重新登记。`))return;
      b.disabled=true;
      try{
        const message={wake:'已请求唤醒，请查看摄像头状态。',sleep:'已请求休眠，请等待相机报告。',forget:'已移除服务器登记，保留历史录像和相机自身配置。'}[a];
        if(await action(cameraCommand(d,a),message,options)&&a==='forget'){
          settingsCache.delete(id);planDrafts.delete(id);
          for(const key of drafts.keys())if(key.startsWith(id+'/'))drafts.delete(key);
          goto('overview');
        }
      }finally{b.disabled=false;updateDeviceInfo();}
      return;
    }
    if(a==='forget'){if(confirm(`移除 ${cameraName(d)}（${d.serial}）及其已保存设置？`)){if(await action(cameraCommand(d,'forget'),'摄像头配对记录已移除。'))goto('overview');}return;}
    if(a==='retry-arm'&&(!canControl()||currentArmRetryBlock(d)))return;
    const cmds={'retry-arm':['arm','retry','已请求重试布防下发。'],'record-start':['record','start','已请求保存到基站，等待视频帧。'],'record-stop':['record','stop','已请求结束录像。']};
    if(cmds[a]){const [cmd,tail,msg]=cmds[a];await action(cameraCommand(d,cmd,tail),msg);if(page==='recordings')await loadRecords();return;}
    if(['live','stop','wake','sleep'].includes(a))await action(cameraCommand(d,a),'摄像头 '+(d.slot+1)+'：'+({live:'已请求观看。',stop:'已停止手动观看请求。',wake:'已请求唤醒。',sleep:'已请求休眠。'}[a]));
  } catch(err){notice(err.message,true);}
});
$('navigation').onclick=e=>{const b=e.target.closest('[data-page]');if(b)goto(b.dataset.page);};
$('sections').onclick=e=>{const b=e.target.closest('[data-section]');if(!b)return;goto(page,b.dataset.section);};
$('search').oninput=updateRail;
$('cameraSelect').onchange=async()=>{selected=$('cameraSelect').value;settingsSeq++;recordsSeq++;recordsPage=0;render();try{await loadSettings();}catch(e){notice(e.message,true);}};
$('refresh').onclick=async()=>{const button=$('refresh');button.disabled=true;try{await refresh();
  if(management){if(['recordings','server-recordings','nvr-settings','cloud-storage','legacy-recordings','events','tasks'].includes(page))render();}
  else if(page==='recordings')await loadRecords();
  notice(baseOnline===false?'相机服务离线，已上传的云视频与事件仍可查看。':'状态已刷新。当前观看与未提交的设置已保留。');
}catch(e){notice(e.message,true);}finally{button.disabled=false;}};
async function connect(candidate,base=$('apiBase').value,resume=false) {
  key=management&&!resume?'':candidate;session++;notice('');$('connect').disabled=true;
  try {
    if(management&&!resume){const login=await management.login(base,$('username').value,candidate);key=login.token;}
    apiClient=(management||VavaAPI).createClient({baseUrl:base,token:key});
    const capabilities=await apiClient.capabilities({signal:AbortSignal.timeout(8000)});
    if(capabilities.api_version!=='1')throw Error('API 版本不兼容。');
    try{await refresh();}catch(e){if(!management||e.status===401)throw e;notice(e.message,true);$('connection').textContent='服务器连接异常';$('connection').className='badge warn';}
    if(!state&&!management)throw Error('尚未读到基站状态。');
    sessionStorage.setItem(connectionStorageKey,JSON.stringify({base:apiClient.baseUrl,token:key}));
  } catch(e){
    key='';apiClient=null;$('connection').textContent='未连接';$('connection').className='badge';
    if(resume&&!haIngress&&management&&e.status!==401&&e.status!==403){
      // A connection failure does not invalidate the tab's saved session.
      $('resumeError').hidden=false;
      return;
    }
    sessionStorage.removeItem(connectionStorageKey);
    if(resume&&!haIngress)await showLogin('登录已失效，请重新登录。');
    else $('authStatus').textContent=({invalid_credentials:'账号或密码错误。',login_rate_limited:'登录过于频繁，请稍后重试。'})[e.code]||e.message;
    return;
  }
  finally{$('connect').disabled=management&&!['setup','login'].includes(authForm.mode);}
  $('token').value='';$('confirmPassword').value='';$('login').hidden=true;
  document.body.classList.add('authenticated');$('workspace').hidden=false;
  $('logout').hidden=haIngress;$('accountMenu').hidden=haIngress;$('accountUsername').textContent=apiClient.user?.name||'';
  $('navigation').hidden=false;route();
}
const authForm=management?.createAuthForm({elements:{title:$('authTitle'),description:$('authDescription'),username:$('username'),password:$('token'),confirmField:$('confirmPasswordField'),confirm:$('confirmPassword'),status:$('authStatus'),base:$('apiBase'),submit:$('connect'),retry:$('authRetry')},onLogin:connect});
$('loginForm').onsubmit=e=>{e.preventDefault();if(authForm)authForm.submit();else connect($('token').value.trim());};
function passwordChangeReady(){
  if(dirtyTotal())throw Error('请先保存或放弃未提交的设置，再修改密码。');
  if(downloadJob||management.hasLocalRecording())throw Error('请先完成下载或结束本机录像，再修改密码。');
}
async function passwordReauthenticate({changed}){
  const hint={base:apiClient.baseUrl,username:apiClient.user.name,message:changed?'密码已修改，请使用新密码重新登录。':'修改结果未能确认，请重新登录。可先尝试新密码。'};
  session++;key='';sessionStorage.removeItem(connectionStorageKey);sessionStorage.setItem(loginHintStorageKey,JSON.stringify(hint));
  downloadJob?.controller.abort();downloadJob=null;drafts.clear();planDrafts.clear();
  try{await closeLiveDialog(false);}catch{}
  try{await management.invalidate();}catch{}
  location.reload();
}
$('changePassword').onclick=()=>{
  $('accountMenu').open=false;
  try{passwordChangeReady();management.showPasswordDialog({client:apiClient,validate:passwordChangeReady,onReauthenticate:passwordReauthenticate,trigger:$('accountToggle')});}catch(e){notice(e.message,true);}
};
document.addEventListener('click',e=>{if(!$('accountMenu').contains(e.target))$('accountMenu').open=false;});
$('accountMenu').addEventListener('keydown',e=>{if(e.key==='Escape'){$('accountMenu').open=false;$('accountToggle').focus();}});
$('logout').onclick=async()=>{if((dirtyTotal()||downloadJob)&&!confirm('退出会清除未保存草稿并取消下载，是否继续？'))return;downloadJob?.controller.abort();if(management)try{await management.finishLocalRecording();management.invalidate();await apiClient.logout();management.clearViewingFrames(apiClient);}catch(e){notice(e.message,true);return;}session++;key='';apiClient=null;sessionStorage.removeItem(connectionStorageKey);drafts.clear();planDrafts.clear();location.reload();};
if(management)$('stationSelect').onchange=async()=>{if(dirtyTotal()&&!confirm('切换基站会清除未保存草稿，是否继续？')){$('stationSelect').value=apiClient.stationId;return;}const id=$('stationSelect').value;$('stationSelect').disabled=true;try{await management.finishLocalRecording();management.invalidate();apiClient.select(id);location.reload();}catch(e){$('stationSelect').disabled=false;$('stationSelect').value=apiClient.stationId;notice(e.message,true);}};
$('downloadCancel').onclick=()=>downloadJob?.controller.abort();
$('theme').onclick=()=>{const t=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=t;localStorage.setItem('vavaTheme',t);};
const theme=localStorage.getItem('vavaTheme');if(theme==='light'||theme==='dark')document.documentElement.dataset.theme=theme;
window.addEventListener('hashchange',route);
window.addEventListener('beforeunload',e=>{if(dirtyTotal()||downloadJob||management?.hasLocalRecording()){e.preventDefault();e.returnValue='';}});
setInterval(()=>{if(!$('workspace').hidden&&key&&!busy&&!pairingDialog)refresh().catch(e=>{$('connection').textContent=management?'服务器连接异常':'连接异常';$('connection').className='badge warn';if(e.message!==lastRefreshError){lastRefreshError=e.message;notice(e.message,true);}});},5000);
sessionStorage.removeItem('vavaKey'); // Old credentials had no station address association.
$('apiBase').value=globalThis.VAVA_CONFIG?.apiBase||'';
let loginHint=null;
try{loginHint=JSON.parse(sessionStorage.getItem(loginHintStorageKey)||'null');if(loginHint&&typeof loginHint.base==='string'&&typeof loginHint.username==='string'){$('apiBase').value=loginHint.base;$('username').value=loginHint.username;}else loginHint=null;}catch{}
sessionStorage.removeItem(loginHintStorageKey);
async function showLogin(message=loginHint?.message){
  if(sourcePageWarning)message='这是源码文件页面，不能直接使用。请打开 http://127.0.0.1:18080/（或通过 HA Ingress）再登录。';
  $('resumeError').hidden=true;
  await authForm?.refresh();
  if(message&&authForm?.mode==='login')$('authStatus').textContent=message;
  $('connection').textContent='未连接';$('login').hidden=false;
}
function restoreSession(){
  $('resumeError').hidden=true;$('connection').textContent='正在连接…';
  let saved;
  try{saved=JSON.parse(sessionStorage.getItem(connectionStorageKey)||'null');}catch{}
  if(typeof saved?.base!=='string'||typeof saved.token!=='string'||!saved.token){
    sessionStorage.removeItem(connectionStorageKey);return showLogin();
  }
  $('apiBase').value=saved.base;
  return connect(saved.token,saved.base,true);
}
$('resumeRetry').onclick=restoreSession;
$('resumeLogin').onclick=()=>{sessionStorage.removeItem(connectionStorageKey);return showLogin();};
async function ingressConnect(){
  $('login').hidden=false;
  $('authTitle').textContent='连接 Home Assistant';$('authDescription').textContent='正在验证当前用户的 VAVA 权限。';
  $('loginForm').hidden=false;for(const child of $('loginForm').children)child.hidden=true;
  $('authStatus').hidden=false;$('authRetry').hidden=false;
  $('authRetry').onclick=()=>ingressConnect();
  try{
    const base=VavaAPI.normalizeBase(globalThis.VAVA_CONFIG.apiBase);
    const response=await fetch(base+'/api/v1/ingress',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',cache:'no-store',redirect:'error'});
    const data=await response.json();if(!response.ok||!data.ok)throw Error(data.error||'HA 用户认证失败');
    await connect(data.token,base,true);
  }catch(e){$('authStatus').textContent=e.message;}
}
if(haIngress){sessionStorage.removeItem(connectionStorageKey);ingressConnect();}
else restoreSession();
})();
