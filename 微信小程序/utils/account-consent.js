const api = require('./api');
let pendingConfirmation = null;

function key(user) { return `accountConsent:${user.id}`; }
function isActive(user) {
  return !!(user && (user.profile_completed || wx.getStorageSync(key(user))));
}

// Browsing uses the existing silent session; only an explicit account action
// asks for confirmation. Avatar and phone are separate, optional permissions.
async function askAccount(reason) {
  const snapshot = await api.snapshot();
  if (isActive(snapshot.user)) return true;
  const confirmed = await new Promise(resolve => wx.showModal({
    title: '登录账号', content: reason, confirmText: '确认登录', cancelText: '暂不登录',
    success: result => resolve(!!result.confirm), fail: () => resolve(false)
  }));
  if (!confirmed) return false;
  wx.setStorageSync(key(snapshot.user), true);
  return true;
}

function confirmAccount(reason = '登录后继续操作') {
  if (!pendingConfirmation) pendingConfirmation = askAccount(reason).catch(error => {
    wx.showToast({title:error.message || '登录暂时失败，请重试',icon:'none'});
    return false;
  }).finally(() => { pendingConfirmation = null; });
  return pendingConfirmation;
}

module.exports = { isActive, confirmAccount };
