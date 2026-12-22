const test=require('node:test');
const assert=require('node:assert/strict');
const {cameraName,nameArgument,mergeDraft,editDraft,commitDraft,discardDraft,batteryReading,batteryReportTime,telemetry,cameraOnline,reportedSetting,settingEffectLimitation,groupSettingKeys,configurationFieldLocked,reconcilePolicyDraft,recordingTrigger,recordingEnd,collectMedia}=require('../vava-server/web/app.js');
const {createPairingFlow,pairingTarget,pairingSteps,pairingPhase,localPairingHint,pirSummary,sleepPolicy,batteryCell,presenceBadge,presenceText}=require('../vava-server/web/app.js');
const {localCameraActions,forgetResult,armRetryBlock}=require('../vava-server/web/app.js');
test('manual PIR cannot retry an arming target even before a mode change is saved',()=>{
 assert.match(armRetryBlock({managed:false},'on',true),/手动 PIR.*空闲休眠可单独设置/);
 assert.doesNotMatch(armRetryBlock({managed:false},'diagnostic'),/单独设置/);
 assert.match(armRetryBlock({managed:true},'diagnostic'),/停止布防托管/);
 for(const mode of ['on','off','schedule'])assert.equal(armRetryBlock({managed:true},mode),'');
});
test('only a paired local camera permits an operator to wake and an admin to forget',()=>{
 const actions=(role,local=true,local_pairing=true,paired=true)=>localCameraActions({user:{role},local},{network:{local_pairing}},{paired});
 assert.deepEqual(actions(3),{wake:true,forget:true});assert.deepEqual(actions(2),{wake:true,forget:false});
 for(const value of [actions(1),actions(3,false),actions(3,true,false),actions(3,true,true,false),actions('3'),localCameraActions()])
  assert.deepEqual(value,{wake:false,forget:false});
});
test('forget requires a completed receipt explicitly ruling out a reset',()=>{
 assert.equal(forgetResult({ok:true,camera_reset_sent:false,recordings_preserved:true}),true);
 for(const result of [{ok:true},{ok:true,operation_id:'002'},{ok:true,camera_reset_sent:true},{ok:false,camera_reset_sent:false},{ok:true,camera_reset_sent:false,recordings_preserved:false},null])
  assert.equal(forgetResult(result),false);
});
function pairingFixture(network){
 let time=0,p={id:'0000000000000001',phase:'completed',active:false,remaining_ms:0},failure=null,readHook=null;
 const calls=[],states=[];let dismissed=0;
 const client={stationId:'BASE_A',deviceBoot:()=> 'boot-a',command:async(name,args,options)=>{
  calls.push({name,args,options});
  if(name==='status')return readHook?readHook():{ok:true,network,pairing:{...p}};
  if(failure)throw Error(failure);
  if(name==='pair-open'){p={id:'0000000000000002',phase:'opening_ap',active:true,remaining_ms:150000};return {ok:true,operation_id:p.id,window_seconds:120};}
  if(name==='pair-close'){p={...p,phase:'cancelled',active:false,remaining_ms:0};return {ok:true};}
  throw Error('unexpected '+name);
 }};
 const flow=createPairingFlow({client,now:()=>time,onChange:d=>states.push(d),onDismiss:()=>dismissed++});
 return {flow,calls,states,get current(){return states.at(-1);},get dismissed(){return dismissed;},set:p0=>p=p0,
  fail:s=>failure=s,hold:fn=>readHook=fn,advance:ms=>{time+=ms;flow.tick();}};
}
test('Server pairing requests 120 seconds and starts a live countdown after AP readiness',async()=>{
 const x=pairingFixture();await x.flow.start();
 assert.deepEqual(x.calls.find(c=>c.name==='pair-open').args,['120']);assert.equal(x.current.remainingSeconds,null);
 x.set({id:x.current.id,phase:'waiting_camera',active:true,remaining_ms:120000});await x.flow.poll();
 assert.equal(x.current.remainingSeconds,120);x.advance(1000);assert.equal(x.current.remainingSeconds,119);
 x.advance(119000);assert.equal(x.current.remainingSeconds,0);assert.equal(x.current.operation.active,true);
 x.set({id:x.current.id,phase:'expired',active:false,remaining_ms:0});await x.flow.poll();assert.equal(x.current.operation.phase,'expired');
});
test('L5 pairing offers a server registration window without asking the user for an AP helper',async()=>{
 const x=pairingFixture({local_pairing:true,camera_bind:'192.168.12.34'});await x.flow.start();
 assert.deepEqual(x.calls.find(c=>c.name==='pair-open').args,['180']);
 assert.equal(x.current.local,true);assert.equal(x.current.host,'192.168.12.34');
 const steps=pairingSteps(x.current.host);assert.match(steps,/HS03-Local/);assert.match(steps,/192\.168\.12\.34/);
 assert.match(steps,/192\.168\.43\.2/);assert.doesNotMatch(steps,/OpenWrt|<input/);
 assert.match(pairingPhase('credentials_sent',true),/编号/);assert.match(pairingPhase('credentials_sent',false),/网络/);
 x.set({id:x.current.id,phase:'waiting_confirmation',active:true,remaining_ms:23000});await x.flow.poll();
 assert.equal(x.current.remainingSeconds,23);assert.equal(x.current.operation.active,true);
 assert.doesNotMatch(pairingPhase(x.current.operation.phase,true),/完成/);
 x.set({id:x.current.id,phase:'completed',active:false,serial:'L5A'});await x.flow.poll();
 assert.match(pairingPhase(x.current.operation.phase,true),/登记完成/);
});
test('L5 distinguishes timeouts before and after assignment, without guessing a Wi-Fi failure',()=>{
 const host='192.168.12.34',p={phase:'expired',slot:-1};
 assert.match(localPairingHint(p,host),/192\.168\.12\.34/);
 assert.match(localPairingHint({...p,slot:1},host),/已分配编号/);
 const rejected={...p,diagnostic:'mac_unavailable'};
 assert.match(localPairingHint(rejected,host),/MAC/);
 assert.match(localPairingHint({...p,phase:'waiting_camera',diagnostic:'identity_conflict'},host),/已有登记/);
 assert.equal(localPairingHint({...rejected,phase:'completed'},host),'');
 assert.equal(localPairingHint({...p,diagnostic:'unknown'},host),localPairingHint(p,host));
});
test('L5 setup only suggests a concrete, private LAN IPv4, never a proxy, wildcard or public address',()=>{
 for(const bind of ['0.0.0.0','127.0.0.1','172.32.1.2','172.15.1.2','10.0.0.256','10.000.0.2','192.168.10.1:80','8.8.8.8','host','::1','',null,undefined])
  assert.equal(pairingTarget({local_pairing:true,camera_bind:bind}).host,'');
 for(const bind of ['10.0.0.2','172.16.0.1','172.31.14.9','192.168.1.2'])
  assert.equal(pairingTarget({local_pairing:true,camera_bind:bind}).host,bind);
 assert.equal(pairingTarget({camera_bind:'192.168.1.2'}).local,false);
 assert.doesNotMatch(pairingSteps(''),/0\.0\.0\.0/);
});
test('Server pairing resumes the existing window without reopening or extending it',async()=>{
 const x=pairingFixture();x.set({id:'0000000000000005',phase:'waiting_camera',active:true,remaining_ms:45000});
 await x.flow.start();assert.equal(x.current.resumed,true);assert.equal(x.current.remainingSeconds,45);
 assert.ok(!x.calls.some(c=>c.name==='pair-open'));assert.ok(x.calls.every(c=>c.options.stationId==='BASE_A'));
});
test('Server cancellation closes its dialog automatically after the backend confirms cancellation',async()=>{
 const x=pairingFixture();await x.flow.start();await x.flow.close();assert.equal(x.dismissed,1);
 assert.equal(x.calls.filter(c=>c.name==='pair-close').length,1);await x.flow.poll();x.advance(1000);assert.equal(x.dismissed,1);
});
test('Server cancellation failure keeps progress visible and permits an explicit retry',async()=>{
 const x=pairingFixture();await x.flow.start();x.fail('connection lost');await x.flow.close();
 assert.equal(x.dismissed,0);assert.match(x.current.error,/关闭失败/);assert.equal(x.current.closing,false);
 x.fail(null);await x.flow.close();assert.equal(x.dismissed,1);assert.equal(x.calls.filter(c=>c.name==='pair-close').length,2);
});
test('a late status poll cannot revive cancelled pairing or hide a completed camera',async()=>{
 const x=pairingFixture();await x.flow.start();let release,entered;
 const ready=new Promise(r=>entered=r),gate=new Promise(r=>release=r),old={...x.current.operation};
 x.hold(async()=>{entered();await gate;return {ok:true,pairing:old};});
 const poll=x.flow.poll();await ready;const close=x.flow.close();
 x.hold(null);x.set({...old,phase:'completed',active:false,serial:'CAM-NEW'});release();await Promise.all([poll,close]);
 assert.equal(x.current.operation.phase,'completed');assert.equal(x.current.operation.serial,'CAM-NEW');assert.equal(x.dismissed,0);
 assert.ok(!x.calls.some(c=>c.name==='pair-close'));await x.flow.close();assert.equal(x.dismissed,1);
});
test('Server pairing cannot report an old success after open fails or cancel a replacement operation',async()=>{
 const x=pairingFixture();x.fail('network unavailable');await x.flow.start();
 assert.equal(x.current.operation,null);assert.equal(x.current.accepted,false);assert.match(x.current.error,/开启失败/);
 x.fail(null);await x.flow.start();x.set({id:'0000000000000009',phase:'waiting_camera',active:true,remaining_ms:120000});
 await x.flow.close();assert.match(x.current.error,/配对任务已由其他操作更新/);assert.ok(!x.calls.some(c=>c.name==='pair-close'));
});
test('unavailable pairing status does not invent success or expiry and can recover',async()=>{
 const x=pairingFixture();await x.flow.start();x.hold(async()=>{throw Error('offline');});await x.flow.poll();
 assert.equal(x.current.unavailable,true);assert.equal(x.current.operation.active,true);
 x.hold(null);x.set({id:x.current.id,phase:'waiting_camera',active:true,remaining_ms:10000});await x.flow.poll();
 assert.equal(x.current.unavailable,false);assert.equal(x.current.remainingSeconds,10);
});
test('work mode and camera duration remove obsolete policy drafts without losing other edits',()=>{
 const d=mergeDraft(null,{level:2,record:20,idle:15,'camera-duration':'0'});
 editDraft(d,'level',3);editDraft(d,'record',60);editDraft(d,'idle',30);
 editDraft(d,'camera-duration','1');
 const p={level_source:'work_mode',level:1,record_seconds:20};
 reconcilePolicyDraft(d,p);
 assert.equal(d.values.level,'1');assert.equal(d.values.record,'20');
 assert.deepEqual([...d.dirty],['idle','camera-duration']);
 assert.ok(configurationFieldLocked('arming','level',d.values,p));
 assert.ok(configurationFieldLocked('arming','record',d.values,p));
 assert.ok(!configurationFieldLocked('pir','record',d.values,p));
 editDraft(d,'camera-duration','0');editDraft(d,'record',25);reconcilePolicyDraft(d,p);
 assert.equal(d.values.record,'25');assert.ok(d.dirty.has('record'));
 assert.ok(!configurationFieldLocked('arming','record',d.values,p));
 assert.ok(!configurationFieldLocked('arming','level',d.values,{level_source:'legacy_policy'}));
});
test('camera names use UTF-8 without splitting the command and keep identity separate',()=>{
 const name='前门 "花园" \\ Camera';
 assert.equal(Buffer.from(nameArgument(name),'hex').toString('utf8'),name);
 assert.equal(nameArgument(''),'-');assert.equal(cameraName({slot:2,profile:{name:''}}),'摄像头 3');
 assert.equal(cameraName({slot:2,serial:'SIM',profile:{name}}),name);
 assert.equal(Buffer.from(nameArgument('摄'.repeat(32)),'hex').length,96);
 for(const s of ['a'.repeat(33),'🌻'.repeat(25),'name\nforget 0','\ud800','\u202eabc','\u0080'])assert.throws(()=>nameArgument(s));
});
test('configuration reports preserve unknown enums and source ages',()=>{
 const reports={first_connect:{values:{mirror_raw:3,osd_raw:2,antiflicker_wire_raw:1},current_connection:true,age_ms:5000}};
 assert.equal(reportedSetting('image','mirror',reports).value,'3');
 assert.equal(reportedSetting('image','antiflicker',reports).value,'60');
 const unknown=reportedSetting('image','osd',reports);assert.equal(unknown.value,null);assert.equal(unknown.raw,2);assert.equal(unknown.comparable,false);
 assert.equal(reportedSetting('image','mirror',reports,{mirror:{current_connection:true,sent_age_ms:1000}}).olderThanRequest,true);
 assert.equal(reportedSetting('image','mirror',reports,{mirror:{current_connection:true,sent_age_ms:null}}).olderThanRequest,false);
 reports.first_connect.current_connection=false;assert.equal(reportedSetting('image','mirror',reports).current,false);
 assert.equal(reportedSetting('video','quality',reports),null);
});
test('saved PIR sensitivity and current MCU level use different reports',()=>{
 const reports={pir_config_42:{values:{mode_raw:0,sensitivity_raw:2,wait_seconds_raw:20,record_seconds_raw:10,arming_raw:1},current_connection:true,age_ms:30},pir_level_30:{values:{level_raw:0},current_connection:true,age_ms:10}};
 assert.equal(reportedSetting('pir','mode',reports).value,'battery');
 assert.equal(reportedSetting('pir','sensitivity',reports).value,'2');
 assert.equal(reportedSetting('arming','level',reports).value,'0');
 assert.equal(reportedSetting('arming','enabled',reports),null);
});
test('work-mode arming bit and command echo cannot establish physical PIR state',()=>{
 const policy={enabled:true,managed:true,target_level:1,idle_seconds:45};
 const reports={pir_config_42:{values:{mode_raw:1,sensitivity_raw:1,arming_raw:1},current_connection:true,age_ms:3000},
    command_17:{values:{level_raw:1},current_connection:true,age_ms:20}};
 const noLevel=pirSummary(policy,{reports});assert.equal(noLevel.level,'—');assert.equal(noLevel.mismatch,false);
 reports.pir_level_30={values:{level_raw:0},current_connection:true,age_ms:1000};
 const live=pirSummary(policy,{reports});assert.match(live.mode,/最佳监控.*高/);assert.equal(live.level,'撤防');
 assert.match(live.target,/布防/);assert.equal(live.mismatch,true);assert.match(live.sleep,/45 秒/);
 const manual=pirSummary({...policy,managed:false},{reports});assert.equal(manual.mismatch,false);
 assert.match(manual.target,/未托管/);assert.match(manual.sleep,/关闭/);assert.match(sleepPolicy({...policy,idle_seconds:0}),/关闭/);
 for(const name of ['pir-mode','pir-level']){
   const pending=pirSummary(policy,{reports,operations:{[name]:{current_connection:true,sent_age_ms:500}}});
   assert.equal(pending.mismatch,false);assert.match(pending.levelTime,/早于最近下发/);
 }
 reports.pir_level_30.current_connection=false;
 const history=pirSummary(policy,{reports});assert.equal(history.mismatch,false);assert.match(history.levelTime,/历史连接/);
});
test('group retry selects only stored keys and PIR uses its protocol setting name',()=>{
 const desired={values:{mirror:3,volume:25,'pir-mode':{mode:0}}};
 assert.deepEqual(groupSettingKeys('image',[{key:'mirror'},{key:'ir'}],desired),['mirror']);
 assert.deepEqual(groupSettingKeys('pir',[{key:'mode'}],desired),['pir-mode']);
 assert.deepEqual(groupSettingKeys('audio',[{key:'volume'},{key:'playback-audio'}],desired),['volume']);
});
test('ineffective stock watermark control is locked and excluded from group retries without changing saved intent',()=>{
 const camera={identity_report:{seen:true,hardware:'VA-HS03',firmware:'1.4.0.54',current_connection:false}};
 const desired={values:{mirror:0,osd:0}},fields=[{key:'mirror'},{key:'osd'}];
 assert.match(settingEffectLimitation('osd',camera),/无法.*关闭/);
 assert.ok(configurationFieldLocked('image','osd',{}, {},camera));
 assert.ok(!configurationFieldLocked('image','mirror',{}, {},camera));
 assert.deepEqual(groupSettingKeys('image',fields,desired,camera),['mirror']);
 assert.deepEqual(desired.values,{mirror:0,osd:0});
 for(const identity of [{seen:false,hardware:'VA-HS03',firmware:'1.4.0.54'},{seen:true,hardware:'VA-HS03',firmware:'other'},{seen:true,hardware:'other',firmware:'1.4.0.54'}]){
  assert.equal(settingEffectLimitation('osd',{identity_report:identity}),'');
  assert.deepEqual(groupSettingKeys('image',fields,desired,{identity_report:identity}),['mirror','osd']);
 }
 assert.equal(settingEffectLimitation('osd',null),'');
});
test('PIR recordings and disarm completion use the backend event vocabulary',()=>{
 assert.equal(recordingTrigger('pir_first_connect'),'PIR 触发');assert.equal(recordingTrigger('manual'),'手动');
 assert.equal(recordingTrigger('unexpected'),'未知来源');assert.equal(recordingEnd('disarmed'),'策略撤防');
});
test('poll preserves edited values, updates untouched ones',()=>{
 const d=mergeDraft(null,{mirror:'0',ir:'0'}); editDraft(d,'mirror','3');
 mergeDraft(d,{mirror:'0',ir:'1'});assert.equal(d.values.mirror,'3');assert.equal(d.values.ir,'1');assert.deepEqual([...d.dirty],['mirror']);
});
test('a changed remote value reports conflict without discarding draft',()=>{
 const d=mergeDraft(null,{mirror:'0'});editDraft(d,'mirror','3');mergeDraft(d,{mirror:'2'});
 assert.equal(d.values.mirror,'3');assert.equal(d.base.mirror,'0');assert.ok(d.conflicts.has('mirror'));
});
test('save records submitted snapshot and retains a later edit',()=>{
 const d=mergeDraft(null,{mirror:'0'});editDraft(d,'mirror','1');const sent={mirror:d.values.mirror};editDraft(d,'mirror','3');commitDraft(d,sent);
 assert.equal(d.base.mirror,'1');assert.equal(d.values.mirror,'3');assert.ok(d.dirty.has('mirror'));
});
test('independent camera drafts cannot leak edits',()=>{
 const a=mergeDraft(null,{mirror:''}),b=mergeDraft(null,{mirror:''});editDraft(a,'mirror','2');commitDraft(a,{mirror:'2'});
 assert.equal(b.values.mirror,'');assert.equal(b.dirty.size,0);assert.equal(a.dirty.size,0);
});
test('unknown values remain empty and do not imply defaults',()=>{
 const d=mergeDraft(null,{mirror:undefined,volume:null});assert.equal(d.values.mirror,'');assert.equal(d.values.volume,'');assert.equal(d.dirty.size,0);
});
test('reverting edit to original removes dirty and conflict flags',()=>{
 const d=mergeDraft(null,{mirror:'0'});editDraft(d,'mirror','1');mergeDraft(d,{mirror:'2'});editDraft(d,'mirror','0');assert.equal(d.dirty.size,0);assert.equal(d.conflicts.size,0);
});
test('remote reversal clears a stale conflict and discard uses latest station values',()=>{
 const d=mergeDraft(null,{mirror:'0'});editDraft(d,'mirror','1');mergeDraft(d,{mirror:'2'});
 mergeDraft(d,{mirror:'0'});assert.equal(d.conflicts.size,0);assert.ok(d.dirty.has('mirror'));
 discardDraft(d,{mirror:'3'});assert.equal(d.values.mirror,'3');assert.equal(d.base.mirror,'3');assert.equal(d.dirty.size,0);
});
test('battery keeps zero distinct from unknown and replaces report labels with time',()=>{
 assert.equal(telemetry({heartbeat_age_ms:-1,battery_raw:0}),'尚无电量报告');
 assert.equal(telemetry({heartbeat_age_ms:0,heartbeat_current:true,battery_raw:0}),'电量 0% · 报告时间未知');
 assert.equal(telemetry({heartbeat_age_ms:14999,heartbeat_current:true,battery_raw:100}),'电量 100% · 报告时间未知');
 for(const d of [{heartbeat_age_ms:0,heartbeat_current:false},{heartbeat_age_ms:15000,heartbeat_current:true}])
  assert.equal(telemetry({...d,battery_raw:80}),'电量 80% · 报告时间未知');
});
test('absent or malformed battery telemetry never becomes an empty battery or percentage',()=>{
 for(const age of [undefined,null,'0',NaN,Infinity,-1])
  assert.equal(batteryReading({heartbeat_age_ms:age,heartbeat_current:true,battery_raw:0}),null);
 for(const value of [undefined,null,'40',NaN,Infinity,-1,101,255,40.5]) {
  const d={heartbeat_age_ms:0,heartbeat_current:true,battery_raw:value};
  assert.equal(batteryReading(d),null);assert.equal(telemetry(d),'尚无电量报告');
 }
 assert.equal(batteryReading(undefined),null);
 assert.equal(batteryReading({heartbeat_age_ms:0,heartbeat_current:'true',battery_raw:40}).fresh,false);
});
test('charging uses the reported power byte and full charge requires external power',()=>{
 const d={heartbeat_age_ms:0,heartbeat_current:true,battery_raw:80,power_raw:1};
 assert.equal(telemetry(d),'80% · 充电中');
 assert.equal(telemetry({...d,battery_raw:100}),'100% · 已充满');
 assert.equal(telemetry({...d,battery_raw:100,power_raw:0}),'电量 100% · 报告时间未知');
 assert.equal(telemetry({...d,heartbeat_current:false}),'80% · 上报时充电中 · 报告时间未知');
 assert.equal(telemetry({...d,heartbeat_age_ms:15000}),'80% · 上报时充电中 · 报告时间未知');
 for(const power of [undefined,null,'1','0',true,false,2,255,-1,NaN]) {
  assert.equal(batteryReading({...d,power_raw:power}).charging,null);
  assert.equal(telemetry({...d,power_raw:power}),'电量 80% · 报告时间未知');
 }
 assert.equal(telemetry({...d,heartbeat_age_ms:-1}),'尚无电量报告');
});
test('charge estimates replace a held percentage only for the relevant charging report',()=>{
 const d={paired:true,heartbeat_age_ms:10,heartbeat_current:true,battery_raw:85,power_raw:1,charge_percent:33};
 assert.equal(telemetry(d),'33% · 充电中');
 assert.match(batteryCell(d),/width="5\.61[0-9]*" height="8"/);
 assert.match(telemetry({...d,heartbeat_current:false}),/^33% · 上报时充电中/);
 assert.match(telemetry({...d,charge_percent:0}),/^0% · 充电中/);
 for(const value of [null,undefined,100,-1,NaN,1.5,'33'])
  assert.equal(telemetry({...d,charge_percent:value}),'85% · 充电中');
 assert.equal(telemetry({...d,battery_raw:100}),'100% · 已充满');
 const restored={...d,heartbeat_age_ms:-1,charge_percent:null,battery_samples:[
   {at_ms:1794272463123,percent:85,power_raw:1,charge_percent:37}]};
 assert.match(telemetry(restored),/^37% · 上报时充电中/);
 for(const power_raw of [0,255]){
  const current={...restored,heartbeat_age_ms:0,power_raw,charge_percent:33};
  assert.equal(batteryReading(current).percent,85);
  assert.doesNotMatch(batteryCell(current),/charging-mark/);
 }
});
test('battery report time belongs to its station snapshot and does not advance during sleep',()=>{
 const d={heartbeat_age_ms:60000,heartbeat_current:false,battery_raw:40,power_raw:0};
 const snapshot={clock_valid:true,unix_seconds:1794272523};
 assert.equal(batteryReportTime(d,snapshot),1794272463000);
 assert.equal(batteryReportTime({...d,heartbeat_age_ms:90000},{...snapshot,unix_seconds:1794272553}),1794272463000);
 const label=telemetry(d,snapshot);
 assert.match(label,/^电量 40% · \d{2}\/\d{2} \d{2}:\d{2}$/);
 assert.doesNotMatch(label,/上次报告|最新报告|充电中/);
 for(const invalid of [undefined,{}, {...snapshot,clock_valid:false},{...snapshot,unix_seconds:null},{...snapshot,unix_seconds:Infinity}])
  assert.equal(batteryReportTime(d,invalid),null);
 assert.equal(batteryReportTime({...d,heartbeat_age_ms:-1},snapshot),null);
 assert.equal(batteryReportTime({...d,heartbeat_age_ms:1e20},snapshot),null);
 assert.match(telemetry({...d,power_raw:1},snapshot),/^40% · 上报时充电中 · \d{2}\/\d{2}/);
 const stale=batteryCell({...d,power_raw:1},snapshot);
 assert.match(stale,/上报时充电中/);assert.match(stale,/charging-mark/);assert.match(stale,/datetime=/);
 assert.doesNotMatch(batteryCell(d,snapshot),/charging-mark|充电中/);
});
test('battery history survives restart without a current heartbeat and cannot override a new report',()=>{
 const snapshot={clock_valid:true,unix_seconds:1794272523};
 const sample={percent:100,power_raw:1,at_ms:1794272463123};
 const d={paired:true,heartbeat_current:false,heartbeat_age_ms:-1,battery_raw:0,power_raw:0,battery_samples:[sample]};
 assert.match(batteryCell(d,snapshot),/100% · 上报时已充满/);
 assert.equal(batteryReportTime(d,snapshot),sample.at_ms);
 assert.equal(batteryReading({...d,paired:false}),null);
 assert.equal(batteryReading({...d,heartbeat_age_ms:100,battery_raw:255}),null);
 const unplugged={...d,heartbeat_age_ms:100,heartbeat_current:true,battery_raw:91};
 assert.doesNotMatch(batteryCell(unplugged,snapshot),/charging-mark|充电中|已充满/);
 assert.equal(batteryReading(unplugged).percent,91);
 assert.equal(batteryReading({...d,battery_samples:[{...sample,at_ms:0}]}),null);
});
function mediaReader(...chunks){return new ReadableStream({start(c){for(const bytes of chunks)c.enqueue(new Uint8Array(bytes));c.close();}}).getReader();}
test('media keeps chunk order and reports exact transfer progress',async()=>{
 const progress=[],blob=await collectMedia(mediaReader([1,2],[3]),3,100,(...p)=>progress.push(p),new AbortController().signal);
 assert.deepEqual([...new Uint8Array(await blob.arrayBuffer())],[1,2,3]);assert.equal(blob.type,'video/h264');assert.deepEqual(progress,[[2,3],[3,3]]);
});
test('incomplete, oversized and empty media are rejected without saving',async()=>{
 for(const [chunks,length,limit,pattern] of [
  [[[1,2]],3,100,/不完整/],[[[1,2]],1,100,/长度不符/],[[],0,100,/不完整/],
  [[[1,2]],null,1,/上限/],[[[1]],2,1,/上限/],[[[1]],NaN,100,/长度无效/]
 ]) await assert.rejects(collectMedia(mediaReader(...chunks),length,limit,()=>{},new AbortController().signal),pattern);
});
test('snapshots may use an unknown length but still enforce the size cap',async()=>{
 const blob=await collectMedia(mediaReader([1,2,3]),null,3,()=>{},new AbortController().signal);assert.equal(blob.size,3);
});
test('cancel interrupts a pending read and releases the stream',async()=>{
 let cancelled=false;const ctl=new AbortController(),reader=new ReadableStream({cancel(){cancelled=true;}}).getReader();
 const result=collectMedia(reader,null,100,()=>{},ctl.signal);ctl.abort();
 await assert.rejects(result,{name:'AbortError'});assert.ok(cancelled);
});
test('a transport error is surfaced and an already-cancelled download never reads',async()=>{
 const broken=new ReadableStream({start(c){c.error(Error('connection lost'));}}).getReader();
 await assert.rejects(collectMedia(broken,3,100,()=>{},new AbortController().signal),/connection lost/);
 const ctl=new AbortController();ctl.abort();await assert.rejects(collectMedia(mediaReader([1]),1,100,()=>{},ctl.signal),{name:'AbortError'});
});

test('sleeping camera stays online through ALIVE, pairing and old reports cannot imply online',()=>{
 const camera={paired:true,state:'sleep_observed',control_ready:false,connections:[false,false,true],alive_age_ms:13000};
 assert.equal(cameraOnline(camera),true);
 assert.equal(cameraOnline({...camera,connections:[false,false,false]}),false);
 assert.equal(cameraOnline({...camera,paired:false}),false);
 assert.equal(cameraOnline({...camera,connections:['true',0,0]}),false);
 assert.equal(cameraOnline(camera,false),false);
 assert.equal(cameraOnline(undefined),false);
});

test('charging cover uses reported battery fill and prefixes the charging label with its percentage',()=>{
 const {batteryCell}=require('../vava-server/web/app.js');
 const d={paired:true,heartbeat_reported:true,battery_raw:70,power_raw:1,heartbeat_current:true,heartbeat_age_ms:1000};
 const snapshot={clock_valid:true,unix_seconds:10000};
 const html=batteryCell(d,snapshot);
 assert.match(html,/70% · 充电中/);assert.match(html,/width="11\.9[0-9]*" height="8"/);assert.match(html,/charging-mark/);
 assert.doesNotMatch(html,/opacity="0\.35"/);
 assert.match(batteryCell({...d,battery_raw:100},snapshot),/100% · 已充满/);
});

test('local idle timer works without taking ownership of PIR while old remote policy stays compatible',()=>{
 const p={enabled:true,managed:false,idle_seconds:15,target_level:1};
 const local=pirSummary(p,{},true);assert.match(local.sleep,/空闲 15 秒后请求休眠/);assert.match(local.target,/手动 PIR/);
 assert.match(sleepPolicy(p,false),/关闭/);assert.match(sleepPolicy({...p,idle_seconds:0},true),/关闭/);
});
test('unknown or expired power reports cannot paint a live low battery warning',()=>{
 const d={battery_raw:15,power_raw:0,heartbeat_current:true,heartbeat_age_ms:1000,battery_low:true};
 assert.match(telemetry(d),/低电量 15%/);assert.match(batteryCell(d),/battery-status low/);
 for(const extra of [{battery_low:null},{battery_low:false},{heartbeat_age_ms:15000},{heartbeat_current:false},{power_raw:1},{power_raw:255}]){
  assert.doesNotMatch(telemetry({...d,...extra}),/低电量/);assert.doesNotMatch(batteryCell({...d,...extra}),/battery-status low/);
 }
 const legacy={...d};delete legacy.battery_low;assert.match(batteryCell(legacy),/低电量/);
});
test('stale presence with a connection stays distinct from a confirmed offline event',()=>{
 const d={paired:true,connections:[true,false,false],presence_age_ms:90000,presence_stale:true};
 assert.match(presenceText(d),/报告过期.*90 秒前/);assert.match(presenceBadge(d),/已连接，状态待确认/);
 assert.match(presenceBadge({...d,connections:[false,false,false]}),/离线/);
 assert.match(presenceText({...d,presence_age_ms:180000}),/3 分钟前/);
 assert.match(presenceText({...d,presence_age_ms:-1}),/尚无状态报告/);
 assert.equal(presenceText({}), '');assert.equal(presenceText({presence_age_ms:null}), '');
 assert.match(presenceBadge({...d,presence_stale:false,connections:[false,false,true]}),/在线/);
});
