const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const {JSDOM}=require(process.env.JSDOM_PATH || '../logs/admin-qa/node_modules/jsdom');
test('gift ordering supports cancel, save, failure and reopen without stale draft',async()=>{
  const dom=new JSDOM(fs.readFileSync('admin/index.html','utf8'),{url:'http://localhost',runScripts:'outside-only'});
  const w=dom.window,d=w.document, dialog=d.querySelector('#gift-order-dialog');
  dialog.showModal=()=>dialog.setAttribute('open','');dialog.close=()=>dialog.removeAttribute('open');
  w.escapeHtml=s=>s.replaceAll('<','&lt;');w.toast=()=>{};let refresh=0;w.loadGifts=async()=>refresh++;
  const original=[{id:1,name:'第一件',status:'ACTIVE'},{id:2,name:'第二件',status:'INACTIVE'}];
  let requests=[],fail=false;
  w.api=async(path,options)=>{assert.equal(path,'/api/admin/gifts/order');if(options){requests.push(JSON.parse(options.body));if(fail)throw Error('列表已变化');}return{items:original.slice()};};
  w.eval(fs.readFileSync('admin/gift-order.js','utf8'));const tick=()=>new Promise(resolve=>setImmediate(resolve));
  const open=async()=>{d.querySelector('#open-gift-order').click();await tick();};
  await open();d.querySelector('[data-move="0"][data-step="1"]').click();dialog.querySelector('[data-close-gift-order]').click();assert.equal(requests.length,0);
  await open();assert.match(d.querySelector('.gift-order-row').textContent,/第一件/);
  d.querySelector('[data-move="0"][data-step="1"]').click();d.querySelector('#save-gift-order').click();await tick();
  assert.deepEqual(requests[0],{ids:[2,1],previousIds:[1,2]});assert.equal(refresh,1);assert.equal(dialog.open,false);
  await open();fail=true;d.querySelector('#save-gift-order').click();await tick();assert.equal(dialog.open,true);assert.match(d.querySelector('#gift-order-error').textContent,/列表已变化/);assert.equal(d.querySelector('#save-gift-order').disabled,false);
  dom.window.close();
});
