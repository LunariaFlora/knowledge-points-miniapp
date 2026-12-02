const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
function page(name, api, wx = {}, app = {globalData:{}}) {
  let result;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../微信小程序/pages', name, name + '.js'), 'utf8'), {
    getApp: () => app, require: p => p.endsWith('/reading-mode') ? {register:config=>{result=config;}} : p.endsWith('/api') ? api : {}, wx, Page: config => {result = config;}
  });
  result.setData = data => Object.assign(result.data, data);
  return result;
}
(async () => {
  const stores = [{id:1,name:'郑州健康门店',address:'中牟县大有路'}, {id:2,name:'洛阳健康门店',address:'偃师区兴隆路'}];
  const list = page('stores', {snapshot: async () => ({stores,selectedStoreId:1})});
  await list.onShow();
  assert.equal(list.data.visibleStores.length, 2);
  list.searchInput({detail:{value:'  洛阳  兴隆路 '}});
  assert.equal(list.data.visibleStores.length, 1);
  assert.equal(list.data.visibleStores[0].id, 2);
  list.searchInput({detail:{value:'中牟'}});
  assert.equal(list.data.visibleStores[0].id, 1);
  list.searchInput({detail:{value:'不存在'}});
  assert.equal(list.data.visibleStores.length, 0);
  list.clearSearch();
  assert.equal(list.data.visibleStores.length, 2);
  let confirm, cleared = 0, calls = 0, failure = null;
  const settings = page('settings', {
    staffRequest: async (url, options) => {calls++; assert.equal(url,'/api/admin/logout'); assert.equal(options.method,'POST'); if(failure) throw failure;},
    clearStaffSession: () => cleared++
  }, {showModal: options => {confirm = options.success;},showToast: () => {}});
  settings.data.staffLoggedIn = true;
  settings.logoutStaff(); await confirm({confirm:false}); assert.equal(calls,0);
  settings.logoutStaff(); await confirm({confirm:true}); assert.equal(cleared,1); assert.equal(settings.data.staffLoggedIn,false);
  settings.data.staffLoggedIn = true; failure = {statusCode:500,message:'暂不可用'};
  settings.logoutStaff(); await confirm({confirm:true}); assert.equal(cleared,1); assert.equal(settings.data.staffLoggedIn,true); assert.equal(settings.data.staffEnding,false);
  failure = {statusCode:401}; settings.logoutStaff(); await confirm({confirm:true}); assert.equal(cleared,2); assert.equal(settings.data.staffLoggedIn,false);
  console.log('PASS: store search, reset, staff logout cancellation, success, failure and expired session');
})().catch(error => {console.error(error);process.exitCode = 1;});
