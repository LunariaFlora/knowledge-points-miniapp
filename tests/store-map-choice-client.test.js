const assert=require('node:assert/strict');const fs=require('node:fs');const vm=require('node:vm');
let page;let navigated=false;
const store={id:2,name:'测试门店',address:'测试地址',latitude:34,longitude:113};
const api={snapshot:async()=>({stores:[store],selectedStoreId:2}),staffRequest:()=>{throw Error('Store page must not request staff management access');}};
vm.runInNewContext(fs.readFileSync('微信小程序/pages/store-detail/store-detail.js','utf8'),{getApp:()=>({globalData:{}}),require:p=>p.endsWith('/reading-mode')?{register:p=>page=p}:p.endsWith('/api')?api:{navigate:async s=>{assert.equal(s.id,2);navigated=true;}},Page:p=>page=p,console,wx:{}});
page.setData=v=>Object.assign(page.data,v);
(async()=>{await page.onLoad({id:2});assert.equal(page.data.store.id,2);assert.equal(page.chooseStoreLocation,undefined);assert.equal(page.checkLocationAccess,undefined);await page.navigate();assert.equal(navigated,true);const view=fs.readFileSync('微信小程序/pages/store-detail/store-detail.wxml','utf8');assert.ok(!view.includes('chooseStoreLocation'));console.log('PASS: store page has no management entry and customer navigation remains available');})();
