/* VAVA HTTP API v1 client. No DOM or framework dependency; browser + Node. */
(() => {
'use strict';
// LAN HTTP pages do not expose crypto.subtle. Keep the same SHA-256 result
// there, including download verification; never skip integrity checks.
async function sha256Bytes(input,{cryptoImpl=globalThis.crypto}={}) {
  const bytes=input instanceof Uint8Array?input:new Uint8Array(input);
  if(cryptoImpl?.subtle)return new Uint8Array(await cryptoImpl.subtle.digest('SHA-256',bytes));
  const k=new Uint32Array([0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
  const h=new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]),w=new Uint32Array(64),block=new Uint8Array(64),view=new DataView(block.buffer);
  const rotate=(x,n)=>(x>>>n)|(x<<(32-n)),padded=Math.ceil((bytes.length+9)/64)*64;
  for(let offset=0;offset<padded;offset+=64){
    block.fill(0);block.set(bytes.subarray(offset,Math.min(offset+64,bytes.length)));
    if(offset<=bytes.length&&bytes.length<offset+64)block[bytes.length-offset]=0x80;
    if(offset===padded-64){view.setUint32(56,Math.floor(bytes.length/0x20000000));view.setUint32(60,(bytes.length*8)>>>0);}
    for(let i=0;i<16;i++)w[i]=view.getUint32(i*4);
    for(let i=16;i<64;i++){const a=w[i-15],b=w[i-2];w[i]=(w[i-16]+(rotate(a,7)^rotate(a,18)^(a>>>3))+w[i-7]+(rotate(b,17)^rotate(b,19)^(b>>>10)))>>>0;}
    let [a,b,c,d,e,f,g,j]=h;
    for(let i=0;i<64;i++){const t=(j+(rotate(e,6)^rotate(e,11)^rotate(e,25))+((e&f)^(~e&g))+k[i]+w[i])>>>0,u=((rotate(a,2)^rotate(a,13)^rotate(a,22))+((a&b)^(a&c)^(b&c)))>>>0;j=g;g=f;f=e;e=(d+t)>>>0;d=c;c=b;b=a;a=(t+u)>>>0;}
    const values=[a,b,c,d,e,f,g,j];for(let i=0;i<8;i++)h[i]=(h[i]+values[i])>>>0;
    if(offset&&offset%1048576===0)await new Promise(resolve=>setTimeout(resolve,0));
  }
  const out=new Uint8Array(32),result=new DataView(out.buffer);for(let i=0;i<8;i++)result.setUint32(i*4,h[i]);return out;
}
function normalizeBase(value='') {
  if(typeof value!=='string')throw Error('基站地址必须是字符串。');
  value=value.trim();
  if(!value)return '';
  if(value.startsWith('/')&&!value.startsWith('//')) {
    if(/[?#\\\s]/.test(value)||value.split('/').some(x=>x==='.'||x==='..'))throw Error('基站地址不能包含查询参数、片段或相对路径。');
    return value.replace(/\/+$/,'');
  }
  const url=new URL(value);
  if(!['http:','https:'].includes(url.protocol)||url.username||url.password||url.search||url.hash)
    throw Error('请输入 HTTP 或 HTTPS 基站地址，不要在地址中包含密钥。');
  return url.href.replace(/\/+$/,'');
}
function envelope(command,args=[],guards={}) {
  if(typeof command!=='string'||!Array.isArray(args))throw Error('Invalid API command');
  const atom=s=>typeof s==='string'&&/^[\x21-\x7e]+$/.test(s);
  if(!atom(command))throw Error('Invalid API command');
  const values=args.map(x=>{
    if(typeof x!=='string'&&!(typeof x==='number'&&Number.isSafeInteger(x)))throw Error('Invalid API argument');
    const s=String(x);if(!atom(s))throw Error('Invalid API argument');return s;
  });
  const result={command,args:values};
  if(guards.cameraSerial!==undefined){if(!atom(guards.cameraSerial))throw Error('Invalid camera identity');result.camera_serial=guards.cameraSerial;}
  if(guards.expectedRevision!==undefined){if(!Number.isInteger(guards.expectedRevision)||guards.expectedRevision<0||guards.expectedRevision>0xffffffff)throw Error('Invalid revision');result.expected_revision=guards.expectedRevision;}
  return result;
}
// Adapter for the bundled UI's existing command builders. External clients can
// use command()/camera() directly without constructing a command line.
function fromCommandLine(line) {
  if(typeof line!=='string'||/[\r\n]/.test(line))throw Error('Invalid command line');
  const words=line.trim().split(/[ \t]+/),guards={};
  while(words[0]==='if-serial'||words[0]==='if-revision'){
    const type=words.shift(),value=words.shift();
    if(type==='if-serial'){if(guards.cameraSerial!==undefined)throw Error('Duplicate identity');guards.cameraSerial=value;}
    else {if(guards.expectedRevision!==undefined||!/^\d+$/.test(value))throw Error('Invalid revision');guards.expectedRevision=Number(value);}
  }
  return envelope(words.shift(),words,guards);
}
function createClient({baseUrl='',token,fetchImpl=globalThis.fetch}={}) {
  const base=normalizeBase(baseUrl);
  if(typeof token!=='string'||token.length<32||/[\r\n]/.test(token))throw Error('管理密钥至少需要 32 个字符。');
  const request=(path,body,signal)=>fetchImpl(base+path,{
    method:body===undefined?'GET':'POST',credentials:'omit',redirect:'error',cache:'no-store',
    headers:{Authorization:'Bearer '+token,...(body===undefined?{}:{'Content-Type':'application/json'})},
    ...(body===undefined?{}:{body:JSON.stringify(body)}),signal
  });
  const json=async response=>{
    const value=await response.json();
    if(!response.ok||!value.ok){const error=Error(value.error||'request_failed');error.code=value.error;error.status=response.status;throw error;}
    return value;
  };
  const raw=(command,args=[],options={})=>request('/api/v1/commands',envelope(command,args,options),options.signal);
  return Object.freeze({
    baseUrl:base,
    status:options=>request('/api/v1/status',undefined,options?.signal).then(json),
    capabilities:options=>request('/api/v1/capabilities',undefined,options?.signal).then(json),
    command:(command,args,options)=>raw(command,args,options).then(json),
    commandRaw:raw,
    camera:(camera,command,args=[],options={})=>raw(command,[camera.slot,...args],{...options,cameraSerial:camera.serial}).then(json),
    commandLineRaw:(line,options={})=>request('/api/v1/commands',fromCommandLine(line),options.signal)
  });
}
const api=Object.freeze({createClient,normalizeBase,fromCommandLine,envelope,sha256Bytes});
if(typeof module!=='undefined'&&module.exports)module.exports=api;
else globalThis.VavaAPI=api;
})();
