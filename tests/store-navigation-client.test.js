const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let opened, modal, copied;
const wx = {openLocation: options => {opened = options;options.success();},showModal: options => {modal = options;},setClipboardData: options => {copied = options.data;}};
const moduleStub = {exports:{}};
vm.runInNewContext(fs.readFileSync('微信小程序/utils/store-navigation.js','utf8'), {module:moduleStub,wx});
(async()=>{
 const {navigate,validLocation}=moduleStub.exports;
 for(const store of [{latitude:null,longitude:113},{latitude:'',longitude:113},{latitude:91,longitude:113},{latitude:0,longitude:0}]) assert.equal(validLocation(store),false);
 await navigate({latitude:34.2,longitude:113.5,name:'门店',address:'测试地址'});
 assert.equal(opened.latitude,34.2);assert.equal(opened.longitude,113.5);assert.equal(opened.name,'门店');
 opened=null; await navigate({latitude:null,longitude:null,address:'测试地址'});assert.equal(opened,null);modal.success({confirm:true});assert.equal(copied,'测试地址');
 console.log('PASS: valid map handoff, invalid coordinates, copy fallback');
})().catch(e=>{console.error(e);process.exitCode=1;});
