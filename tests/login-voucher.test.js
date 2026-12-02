const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {parseScanPayload} = require('../微信小程序/utils/voucher');
assert.deepEqual(parseScanPayload('pages/verifier/verifier?scene=p12vABCD1234'), {pickupId:12,voucherCode:'ABCD1234'});
assert.deepEqual(parseScanPayload('p%3D12%26v%3DABCD1234'), {pickupId:12,voucherCode:'ABCD1234'});
assert.equal(parseScanPayload('https://example.com/not-a-voucher'), null);
assert.equal(parseScanPayload(''), null);

let confirm=false, prompts=0, offline=false, toasts=0;const storage=new Map();
const context={module:{exports:{}},require:()=>({snapshot:async()=>{if(offline)throw new Error('offline');return {user:{id:8}};}}),wx:{
  getStorageSync:key=>storage.get(key),setStorageSync:(key,value)=>storage.set(key,value),
  showToast:()=>toasts++,
  showModal:options=>{prompts++; options.success({confirm});}
}};
vm.runInNewContext(fs.readFileSync('微信小程序/utils/account-consent.js','utf8'),context);
(async()=>{
 const consent=context.module.exports;
 assert.equal(prompts,0);
 assert.equal(await consent.confirmAccount(),false);
 assert.equal(storage.size,0);
 confirm=true; assert.equal(await consent.confirmAccount(),true);
 assert.equal(await consent.confirmAccount(),true);assert.equal(prompts,2);
 storage.clear(); await Promise.all([consent.confirmAccount(),consent.confirmAccount()]);assert.equal(prompts,3);
 offline=true;assert.equal(await consent.confirmAccount(),false);assert.equal(toasts,1);
 await checkRapidSubmit();
 assert.equal(fs.readFileSync('微信小程序/pages/home/home.wxml','utf8').includes('getPhoneNumber'),false);
 console.log('Login consent cancel/retry, no home phone prompt, voucher parsing: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

async function checkRapidSubmit() {
 let definition, allowLogin, submissions=0;
 const login=new Promise(resolve=>{allowLogin=resolve;});
 const fakeApi={request:async()=>{submissions++;},invalidateSnapshot:()=>{}};
 vm.runInNewContext(fs.readFileSync('微信小程序/pages/gift-detail/gift-detail.js','utf8'),{
  getApp:()=>({globalData:{}}),wx:{showModal:()=>{},showToast:()=>{}},
  require:name=>name.includes('reading-mode')?{register:value=>{definition=value;}}:name.includes('account-consent')?{confirmAccount:()=>login}:name.endsWith('/api')?fakeApi:{}
 });
 const page={data:{submitting:false,consent:true,contactName:'自动测试',contactMobile:'13800000000',stores:[{id:1}],storeIndex:0,gift:{id:1}},setData(values){Object.assign(this.data,values);}};
 const first=definition.submitPickup.call(page);
 await definition.submitPickup.call(page);
 allowLogin(true);await first;
 assert.equal(submissions,1,'Rapid taps while login is pending must submit only once');
 assert.equal(page.data.submitting,false);
}

for (const version of ['trial','release','develop']) {
  const env={module:{exports:{}},wx:{getAccountInfoSync:()=>({miniProgram:{envVersion:version}})}};
  vm.runInNewContext(fs.readFileSync('微信小程序/utils/mini-version.js','utf8'),env);
  assert.equal(env.module.exports(),version);
}
