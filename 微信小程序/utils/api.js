const app = getApp();
const CACHE_TTL_MS = 10000;
let loginPromise = null;
let snapshotPromise = null;
let snapshotPromiseStoreId = 0;
let cacheGeneration = 0;

function createRequestError(response) {
  const error = new Error(response.data && response.data.message || "请求失败");
  error.code = response.data && response.data.code || "REQUEST_FAILED";
  error.statusCode = response.statusCode;
  error.challenge = response.data && response.data.challenge || '';
  return error;
}

function rawRequest(path, options = {}) {
  return new Promise((resolve, reject) => {
    wx.request({
      url: `${app.globalData.apiBase}${path}`,
      method: options.method || "GET",
      data: options.data || {},
      header: { "content-type": "application/json", ...(options.header || {}) },
      success(response) {
        if (response.statusCode >= 200 && response.statusCode < 300) resolve(response.data);
        else reject(createRequestError(response));
      },
      fail(error) {
        reject(new Error(error.errMsg || "网络连接失败，请稍后重试"));
      }
    });
  });
}

async function login() {
  let result;
  if (app.globalData.apiBase.includes("127.0.0.1")) {
    result = await rawRequest("/api/auth/dev-login", { method: "POST", data: { userId: 1 } });
  } else {
    const loginResult = await new Promise((resolve, reject) => wx.login({ success: resolve, fail: failure => reject(new Error(failure.errMsg || "微信登录暂时失败，请重试")) }));
    result = await rawRequest("/api/auth/wechat-login", {
      method: "POST",
      data: {
        code: loginResult.code,
        inviteCode: app.globalData.pendingInviteCode || "",
        inviteSource: app.globalData.pendingInviteSource || "SHARE_LINK",
        sourceValue: app.globalData.pendingInviteSourceValue || app.globalData.pendingInviteCode || "",
        landingScene: app.globalData.pendingLandingScene || ""
      }
    });
    app.globalData.pendingInviteCode = "";
    app.globalData.pendingInviteSource = "";
    app.globalData.pendingInviteSourceValue = "";
    app.globalData.pendingLandingScene = "";
  }
  app.globalData.userToken = result.token;
  return result.token;
}

async function staffLogin(username, password) {
  const result = await rawRequest("/api/admin/login", {
    method: "POST",
    data: { username: String(username || "").trim(), password: String(password || "") }
  });
  app.globalData.staffToken = result.token;
  app.globalData.staffProfile = result.staff || null;
  wx.setStorageSync("staffToken", result.token);
  wx.setStorageSync("staffProfile", result.staff || null);
  return result;
}

async function staffWechatLogin() {
  const result = await request('/api/staff/wechat-login', {method:'POST',data:{}});
  app.globalData.staffToken = result.token; app.globalData.staffProfile = result.staff;
  wx.setStorageSync('staffToken',result.token); wx.setStorageSync('staffProfile',result.staff);
  return result;
}

function clearStaffSession() {
  app.globalData.staffToken = "";
  app.globalData.staffProfile = null;
  wx.removeStorageSync("staffToken");
  wx.removeStorageSync("staffProfile");
}

function clearUserSession() {
  app.globalData.userToken = "";
  app.globalData.snapshotCache = null;
  app.globalData.profilePromptDismissed = false;
  loginPromise = null;
  snapshotPromise = null;
  snapshotPromiseStoreId = 0;
  cacheGeneration += 1;
}

async function staffRequest(path, options = {}) {
  const token = app.globalData.staffToken || wx.getStorageSync("staffToken");
  if (!token) {
    const error = new Error("请先登录工作人员账号");
    error.code = "STAFF_UNAUTHORIZED";
    error.statusCode = 401;
    throw error;
  }
  try {
    return await rawRequest(path, { ...options, header: { Authorization: `Bearer ${token}`, ...(options.header || {}) } });
  } catch (error) {
    if (error.statusCode === 401) clearStaffSession();
    throw error;
  }
}

function ensureLogin() {
  if (app.globalData.userToken) return Promise.resolve(app.globalData.userToken);
  if (!loginPromise) loginPromise = login().finally(() => { loginPromise = null; });
  return loginPromise;
}

async function request(path, options = {}) {
  const token = await ensureLogin();
  try {
    return await rawRequest(path, { ...options, header: { Authorization: `Bearer ${token}`, ...(options.header || {}) } });
  } catch (error) {
    if (error.statusCode !== 401 || options.retryAfterLogin === false) throw error;
    app.globalData.userToken = "";
    const renewedToken = await ensureLogin();
    return rawRequest(path, { ...options, retryAfterLogin: false, header: { Authorization: `Bearer ${renewedToken}`, ...(options.header || {}) } });
  }
}

function invalidateSnapshot() {
  cacheGeneration += 1;
  app.globalData.snapshotCache = null;
}

async function bindPendingInvite() {
  const inviteCode = app.globalData.pendingInviteCode;
  if (!inviteCode || !app.globalData.userToken) return null;
  try {
    const result = await request("/api/invitations/bind", {
      method: "POST",
      data: { inviteCode }
    });
    app.globalData.pendingInviteCode = "";
    app.globalData.pendingInviteSource = "";
    app.globalData.pendingInviteSourceValue = "";
    app.globalData.pendingLandingScene = "";
    invalidateSnapshot();
    return result;
  } catch (error) {
    if (["INVALID_INVITE_CODE", "INVITER_NOT_FOUND", "SELF_INVITATION", "INVITATION_ALREADY_BOUND"].includes(error.code)) {
      app.globalData.pendingInviteCode = "";
      app.globalData.pendingInviteSource = "";
      app.globalData.pendingInviteSourceValue = "";
      app.globalData.pendingLandingScene = "";
    }
    throw error;
  }
}

function markSnapshotStale() {
  cacheGeneration += 1;
  if (app.globalData.snapshotCache) app.globalData.snapshotCache.expiresAt = 0;
}

function getCachedSnapshot() {
  return app.globalData.snapshotCache && app.globalData.snapshotCache.data || null;
}

function requestSnapshot(storeId = 0) {
  const requestGeneration = cacheGeneration;
  const normalizedStoreId = Number(storeId) || 0;
  const path = normalizedStoreId ? `/api/snapshot?storeId=${encodeURIComponent(normalizedStoreId)}` : "/api/snapshot";
  let trackedPromise;
  trackedPromise = request(path)
    .then((data) => {
      if (requestGeneration === cacheGeneration) {
        app.globalData.snapshotCache = { data, selectedStoreId: normalizedStoreId, expiresAt: Date.now() + CACHE_TTL_MS };
      }
      return data;
    })
    .finally(() => {
      if (snapshotPromise === trackedPromise) { snapshotPromise = null; snapshotPromiseStoreId = 0; }
    });
  snapshotPromise = trackedPromise;
  snapshotPromiseStoreId = normalizedStoreId;
  return trackedPromise;
}

function snapshot(options = {}) {
  const now = Date.now();
  const requestedStoreId = Number(options.storeId) || 0;
  const cache = app.globalData.snapshotCache;
  if (!options.force && cache && Number(cache.selectedStoreId || 0) === requestedStoreId) {
    if (cache.expiresAt <= now && !snapshotPromise) requestSnapshot(requestedStoreId).catch(() => {});
    return Promise.resolve(cache.data);
  }
  if (!options.force && snapshotPromise && snapshotPromiseStoreId === requestedStoreId) return snapshotPromise;
  if (options.force) invalidateSnapshot();
  return requestSnapshot(requestedStoreId);
}

module.exports = { request, snapshot, getCachedSnapshot, invalidateSnapshot, markSnapshotStale, bindPendingInvite, staffLogin, staffWechatLogin, staffRequest, clearStaffSession, clearUserSession };
