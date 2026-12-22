const test=require('node:test');
const assert=require('node:assert/strict');
globalThis.VavaAPI=require('../vava-server/web/api-client.js');
const {createAuthForm}=require('../vava-server/web/management.js');
function fixture(fetchImpl){
  const elements={};
  for(const key of ['title','description','username','password','confirmField','confirm','status','base','submit','retry'])elements[key]={value:'',hidden:false,disabled:false,textContent:'',listeners:{},addEventListener(name,fn){this.listeners[name]=fn;},removeAttribute(name){delete this[name];},focus(){this.focused=true;}};
  const calls=[];
  const form=createAuthForm({elements,fetchImpl,onLogin:async(...args)=>{calls.push(args);}});
  return {form,e:elements,calls};
}
const reply=(j,status=200)=>new Response(JSON.stringify(j),{status,headers:{'Content-Type':'application/json'}});
test('first setup requires matching passwords, creates once and then logs in',async()=>{
  const requests=[];const x=fixture(async(url,options)=>{requests.push({url,...options});return reply(options.method==='POST'?{ok:true,setup_required:false}:{ok:true,setup_required:true});});
  await x.form.refresh();assert.equal(x.form.mode,'setup');assert.equal(x.e.password.autocomplete,'new-password');assert.equal(x.e.confirm.required,true);
  const htmlPattern=new RegExp('^(?:'+x.e.username.pattern+')$','v');assert.ok(htmlPattern.test('my-owner'));assert.equal(htmlPattern.test('invalid name'),false);
  x.e.username.value='my-owner';x.e.password.value='Synthetic-Owner-Password';x.e.confirm.value='mismatch';await x.form.submit();
  assert.equal(requests.length,1);assert.equal(x.calls.length,0);assert.match(x.e.status.textContent,/不一致/);
  x.e.confirm.value=x.e.password.value;
  await Promise.all([x.form.submit(),x.form.submit()]);
  assert.equal(requests.filter(r=>r.method==='POST').length,1);assert.deepEqual(JSON.parse(requests[1].body),{username:'my-owner',password:'Synthetic-Owner-Password'});
  assert.deepEqual(x.calls,[['Synthetic-Owner-Password','']]);assert.equal(x.form.mode,'login');assert.equal(x.e.confirm.value,'');assert.equal(x.e.confirm.disabled,true);
  assert.ok(requests.every(r=>r.credentials==='omit'&&r.redirect==='error'&&r.cache==='no-store'&&!r.headers.Authorization));
});
test('an initialized server displays normal login without setup POST',async()=>{
  let count=0;const x=fixture(async()=>{count++;return reply({ok:true,setup_required:false});});
  await x.form.refresh();assert.equal(x.form.mode,'login');assert.equal(x.e.confirmField.hidden,true);
  assert.equal(x.e.password.autocomplete,'current-password');assert.equal(x.e.username.pattern,undefined);
  x.e.username.value='owner';x.e.password.value='Synthetic-Owner-Password';await x.form.submit();assert.equal(count,1);assert.equal(x.calls.length,1);
});
test('a failed status query disables account creation and offers retry',async()=>{
  const x=fixture(async()=>{throw Error('offline');});await x.form.refresh();
  assert.equal(x.form.mode,'error');assert.equal(x.e.submit.disabled,true);assert.equal(x.e.retry.hidden,false);
  await x.form.submit();assert.equal(x.calls.length,0);
});
test('changing server clears passwords and rejects an obsolete setup status',async()=>{
  let finish;const x=fixture((url)=>url.startsWith('https://second.example')?Promise.resolve(reply({ok:true,setup_required:false})):new Promise(resolve=>{finish=resolve;}));
  const first=x.form.refresh();x.e.password.value='private';x.e.confirm.value='private';x.e.base.value='https://second.example';x.e.base.listeners.input();
  assert.equal(x.e.password.value,'');assert.equal(x.e.confirm.value,'');assert.equal(x.e.submit.disabled,true);
  await x.e.base.listeners.change();finish(reply({ok:true,setup_required:true}));await first;
  assert.equal(x.form.mode,'login');assert.equal(x.e.confirmField.hidden,true);
});
test('another client completing setup changes the page to login without overwriting',async()=>{
  let initialized=false,posts=0;
  const x=fixture(async(url,options)=>{if(options.method==='POST'){posts++;initialized=true;return reply({ok:false,error:'setup_already_completed'},409);}return reply({ok:true,setup_required:!initialized});});
  await x.form.refresh();x.e.username.value='owner';x.e.password.value=x.e.confirm.value='Synthetic-Owner-Password';await x.form.submit();
  assert.equal(posts,1);assert.equal(x.form.mode,'login');assert.equal(x.calls.length,0);assert.match(x.e.status.textContent,/已有账号/);assert.equal(x.e.submit.disabled,false);
});
test('a lost setup reply rechecks status and lets the owner log in safely',async()=>{
  let initialized=false;
  const x=fixture(async(url,options)=>{if(options.method==='POST'){initialized=true;throw Error('connection lost');}return reply({ok:true,setup_required:!initialized});});
  await x.form.refresh();x.e.username.value='owner';x.e.password.value=x.e.confirm.value='Synthetic-Owner-Password';await x.form.submit();
  assert.equal(x.form.mode,'login');assert.equal(x.calls.length,0);assert.match(x.e.status.textContent,/可能已完成/);
  await x.form.submit();assert.equal(x.calls.length,1);
});

const {createPasswordForm}=require('../vava-server/web/management.js');
function passwordFixture(request,options={}){
 const e={};for(const name of ['old','password','confirm','status','submit','cancel','relogin'])e[name]={value:'',textContent:'',disabled:false,hidden:false,focus(){this.focused=true;}};
 e.old.value='Synthetic-Old-Password';e.password.value=e.confirm.value='Synthetic-New-Password';
 let closed=0;const relogins=[];
 const flow=createPasswordForm({elements:e,request,onClose:()=>closed++,onReauthenticate:async result=>relogins.push(result),...options});
 return {e,flow,relogins,get closed(){return closed;}};
}
test('password change validates confirmation and password rules before sending',async()=>{
 let requests=0;const x=passwordFixture(async()=>requests++);
 x.e.confirm.value='mismatch';await x.flow.submit();assert.equal(requests,0);assert.match(x.e.status.textContent,/不一致/);
 x.e.password.value=x.e.confirm.value='short';await x.flow.submit();assert.equal(requests,0);assert.match(x.e.status.textContent,/12–128/);
 x.e.password.value=x.e.confirm.value=x.e.old.value;await x.flow.submit();assert.equal(requests,0);assert.match(x.e.status.textContent,/不能与原密码相同/);
});
test('password change submits once, clears secrets and automatically returns to login',async()=>{
 let finish;const calls=[];const x=passwordFixture((...args)=>{calls.push(args);return new Promise(resolve=>finish=resolve);});
 const pending=x.flow.submit();assert.equal(x.flow.busy,true);assert.equal(x.flow.close(),false);assert.equal(x.e.cancel.disabled,true);
 await x.flow.submit();assert.equal(calls.length,1);assert.equal(calls[0][0],'/password');assert.deepEqual(calls[0][1],{old_password:'Synthetic-Old-Password',new_password:'Synthetic-New-Password'});
 finish({ok:true,reauthenticate:true});await pending;
 assert.equal(x.closed,1);assert.deepEqual(x.relogins,[{changed:true}]);for(const key of ['old','password','confirm'])assert.equal(x.e[key].value,'');
 await x.flow.submit();assert.equal(calls.length,1);
});
test('wrong current password stays in the modal and permits correction',async()=>{
 const x=passwordFixture(async()=>{throw Object.assign(Error('password_change_failed'),{status:401,code:'password_change_failed'});});
 await x.flow.submit();assert.equal(x.closed,0);assert.equal(x.relogins.length,0);assert.equal(x.e.old.value,'');assert.equal(x.e.password.value,'Synthetic-New-Password');assert.match(x.e.status.textContent,/原密码不正确/);assert.equal(x.e.submit.disabled,false);
 assert.equal(x.flow.close(),true);assert.equal(x.e.password.value,'');assert.equal(x.e.confirm.value,'');
});
test('a lost password response blocks a second mutation and offers reauthentication',async()=>{
 let requests=0;const x=passwordFixture(async()=>{requests++;throw Error('connection lost');});
 await x.flow.submit();assert.equal(x.e.submit.disabled,true);assert.equal(x.e.relogin.hidden,false);assert.equal(x.flow.close(),false);
 for(const name of ['old','password','confirm'])assert.equal(x.e[name].value,'');
 await x.flow.submit();assert.equal(requests,1);await x.e.relogin.onclick();assert.deepEqual(x.relogins,[{changed:false}]);assert.equal(x.closed,1);
});
test('an expired session requests a new login instead of misreporting a wrong password',async()=>{
 const x=passwordFixture(async()=>{throw Object.assign(Error('session_required'),{status:401,code:'session_required'});});
 await x.flow.submit();assert.equal(x.e.relogin.hidden,false);assert.match(x.e.status.textContent,/登录已失效/);assert.doesNotMatch(x.e.status.textContent,/原密码不正确/);
});
test('password changes cannot interrupt unsaved settings or a local recording',async()=>{
 let requests=0;const x=passwordFixture(async()=>requests++,{validate:()=>{throw Error('请先结束本机录像');}});
 await x.flow.submit();assert.equal(requests,0);assert.match(x.e.status.textContent,/结束本机录像/);assert.equal(x.closed,0);
});
