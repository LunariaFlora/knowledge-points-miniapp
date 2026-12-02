const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
function page(snapshot, saveIdentity = async () => {}) {
  let result; const notices = [];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../微信小程序/pages/settings/settings.js'), 'utf8'), {
    getApp: () => ({globalData:{},assetUrl:value=>value}),
    wx: {getStorageSync:()=>'',showToast: message => notices.push(message)},
    require: name => name.endsWith('/reading-mode') ? {register: config=>result=config} : name.endsWith('/api') ? {snapshot} : name.endsWith('/profile') ? {saveIdentity} : {},
  });
  result.setData = data => Object.assign(result.data, data);
  result.notices = notices;
  return result;
}
const stored = {user:{name:'微信用户',avatar_url:'',mobile:'13800000000'}};
test('new user retains selected avatar and nickname across onShow and a late network response', async () => {
  let complete;
  const p = page(() => new Promise(resolve=>complete=resolve));
  const pending = p.onShow();
  p.chooseAvatar({detail:{avatarUrl:'wxfile://avatar'}});
  p.nicknameInput({detail:{value:'张阿姨'}});
  complete(stored); await pending;
  assert.equal(p.data.draftAvatarPath,'wxfile://avatar'); assert.equal(p.data.draftName,'张阿姨');
  const again = p.onShow(); complete(stored); await again;
  assert.equal(p.data.draftAvatarPath,'wxfile://avatar'); assert.equal(p.data.draftName,'张阿姨');
  p.chooseAvatar({detail:{}}); assert.equal(p.data.draftAvatarPath,'wxfile://avatar');
});
test('older settings response cannot overwrite newer profile', async () => {
  const pending = []; const p = page(()=>new Promise(resolve=>pending.push(resolve)));
  const a=p.load(), b=p.load(); pending[1]({user:{name:'新资料'}}); await b;
  pending[0]({user:{name:'旧资料'}}); await a; assert.equal(p.data.draftName,'新资料');
});
test('save failure retains draft; success shows saved avatar and ends edit state', async () => {
  let fail=true, saved;
  const p=page(async()=>({user:{name:'张阿姨',avatar_url:'/media/saved.png'}}),async data=>{saved=data;if(fail)throw Error('上传失败');});
  p.chooseAvatar({detail:{avatarUrl:'wxfile://avatar'}});p.nicknameInput({detail:{value:'张阿姨'}});
  await p.saveIdentity();assert.equal(p.data.draftAvatarPath,'wxfile://avatar');assert.equal(p.data.profileSubmitting,false);
  fail=false;await p.saveIdentity();assert.equal(saved.avatarPath,'wxfile://avatar');assert.equal(p.data.draftAvatarPath,'');assert.equal(p.data.avatarUrl,'/media/saved.png');
});
