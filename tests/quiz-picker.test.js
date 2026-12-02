const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require(process.env.JSDOM_PATH || '../logs/admin-qa/node_modules/jsdom');
const source=fs.readFileSync('admin/app.js','utf8');
const controls=source.slice(source.indexOf('const selectControllers'),source.indexOf('function enhanceSelects'));
function setup(searchable=true){
  const dom=new JSDOM(`<label>选择视频<select id="video" ${searchable?'data-searchable="true"':''}><option value="">请选择</option><option value="1">氢氧大咖说 第202期 · 未设题目</option><option value="2">眼科知识 · 已设 3 题</option></select></label>`,{runScripts:'outside-only'});
  const w=dom.window,d=w.document;
  w.eval(controls);w.enhanceSelect(d.querySelector('select'));
  return {dom,w,d,select:d.querySelector('select'),trigger:d.querySelector('.select-trigger')};
}
test('search in chooser filters titles and keeps current selection until a result is chosen',()=>{
 const {dom,w,d,select,trigger}=setup();
 trigger.click();const input=d.querySelector('.select-search');
 assert.equal(d.activeElement,input);
 input.value='202 大咖';input.dispatchEvent(new w.Event('input'));
 assert.equal(d.querySelectorAll('.select-option').length,1);
 assert.equal(select.value,'');
 let changes=0;select.addEventListener('change',()=>changes++);
 d.querySelector('.select-option').click();
 assert.equal(select.value,'1');assert.equal(changes,1);
 assert.match(trigger.textContent,/202/);
 assert.equal(d.querySelector('.select-popover').classList.contains('open'),false);
 trigger.click();assert.equal(input.value,'');assert.equal(d.querySelectorAll('.select-option').length,3);
 input.value='不存在';input.dispatchEvent(new w.Event('input'));
 assert.equal(select.value,'1');assert.match(d.querySelector('.select-empty').textContent,/没有找到/);
 input.value='眼科';input.dispatchEvent(new w.Event('input'));
 input.dispatchEvent(new w.KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true}));
 assert.equal(d.activeElement,d.querySelector('.select-option'));
 d.activeElement.click();assert.equal(select.value,'2');
 dom.window.close();
});
test('other original select controls retain their behavior',()=>{
 const {dom,d,select,trigger}=setup(false);trigger.click();
 assert.equal(d.querySelector('.select-search'),null);
 d.querySelector('[data-value="2"]').click();assert.equal(select.value,'2');
 dom.window.close();
});
