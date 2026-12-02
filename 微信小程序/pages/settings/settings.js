const app = getApp();
const api = require("../../utils/api");
const profile = require("../../utils/profile");
const share = require("../../utils/share");

function maskMobile(value) {
  const mobile = String(value || "");
  if (mobile.length < 7) return mobile || "未授权";
  return `${mobile.slice(0, 3)}****${mobile.slice(-4)}`;
}

require("../../utils/reading-mode").register({
  openReadingMode() { wx.navigateTo({url: "/pages/reading/reading"}); },
  scanArtworkError() { this.setData({scanArtworkUrl:""}); },
  openStaff() { wx.navigateTo({url:"/pages/verifier/verifier"}); },
  data: { scanArtworkUrl: "https://api.example.com/media/uploads/scan-art-20260907.png",
    loading: true,
    staffLoggedIn: false,
    staffEnding: false,
    userName: "",
    avatarUrl: "",
    draftName: "",
    draftAvatarPath: "",
    mobileLabel: "未授权",
    profileSubmitting: false,
    phoneSubmitting: false,
    sessionEnding: false,
    sessionEnded: false
  },

  onLoad() { share.enableMenu(); },

  onShow() {
    this.setData({ staffLoggedIn: !!(app.globalData.staffToken || wx.getStorageSync("staffToken")) });
    if (!this.data.sessionEnded) return this.load();
    return undefined;
  },

  async load() {
    const loadId = this._loadId = (this._loadId || 0) + 1;
    try {
      const snapshot = await api.snapshot({ force: true });
      if (loadId !== this._loadId) return;
      const user = snapshot.user || {};
      const userName = String(user.name || "").replace("（主用户）", "");
      this.setData({
        loading: false,
        userName,
        draftName: this._nameEdited ? this.data.draftName : (userName === "微信用户" ? "" : userName),
        avatarUrl: app.assetUrl(user.avatar_url || ""),
        draftAvatarPath: this._avatarEdited ? this.data.draftAvatarPath : "",
        mobileLabel: maskMobile(user.mobile)
      });
    } catch (error) {
      if (loadId !== this._loadId) return;
      this.setData({ loading: false });
      wx.showToast({ title: error.message || "设置加载失败", icon: "none" });
    }
  },

  chooseAvatar(event) {
    if (this.data.profileSubmitting) return;
    const path = event.detail && event.detail.avatarUrl;
    if (!path) return;
    this._avatarEdited = true;
    this.setData({ draftAvatarPath: path });
  },
  nicknameInput(event) {
    if (this.data.profileSubmitting) return;
    this._nameEdited = true;
    this.setData({ draftName: event.detail.value || "" });
  },

  async saveIdentity() {
    if (this.data.profileSubmitting) return;
    if (!this.data.draftAvatarPath && !this.data.avatarUrl) return wx.showToast({ title: "请先选择头像", icon: "none" });
    this.setData({ profileSubmitting: true });
    try {
      await profile.saveIdentity({ name: this.data.draftName, avatarPath: this.data.draftAvatarPath });
      this._nameEdited = this._avatarEdited = false;
      await this.load();
      wx.showToast({ title: "头像昵称已更新", icon: "success" });
    } catch (error) { wx.showToast({ title: error.message || "保存失败", icon: "none" }); }
    finally { this.setData({ profileSubmitting: false }); }
  },

  async authorizePhone(event) {
    const code = event.detail && event.detail.code;
    if (!code) {
      profile.showPhoneAuthorizationFailure(event.detail);
      return;
    }
    this.setData({ phoneSubmitting: true });
    try {
      await api.request("/api/profile/phone", { method: "POST", data: { code } });
      api.invalidateSnapshot();
      await this.load();
      wx.showToast({ title: "手机号已更新", icon: "success" });
    } catch (error) { wx.showToast({ title: error.message || "手机号授权失败", icon: "none" }); }
    finally { this.setData({ phoneSubmitting: false }); }
  },

  openAuthorizationSettings() {
    wx.openSetting({
      fail: () => wx.showModal({ title: "暂时无法打开权限页", content: "请从微信右上角菜单进入设置，管理相册或定位权限。", showCancel: false, confirmText: "我知道了" })
    });
  },

  logoutStaff() {
    wx.showModal({ title: '退出工作人员账号？', confirmText: '退出', success: async (result) => {
      if (!result.confirm || this.data.staffEnding) return;
      this.setData({ staffEnding: true });
      try { await api.staffRequest('/api/admin/logout', { method: 'POST' }); }
      catch (error) {
        if (error.statusCode !== 401) { wx.showToast({ title: error.message || '退出失败，请重试', icon: 'none' }); this.setData({ staffEnding: false }); return; }
      }
      api.clearStaffSession();
      this.setData({ staffLoggedIn: false, staffEnding: false });
      wx.showToast({ title: '已退出工作人员账号', icon: 'none' });
    } });
  },

  finishSession() {
    api.clearUserSession();
    if (wx.exitMiniProgram) {
      wx.exitMiniProgram({ fail: () => this.setData({ sessionEnding: false, sessionEnded: true }) });
    } else {
      this.setData({ sessionEnding: false, sessionEnded: true });
    }
  },

  logout() {
    wx.showModal({
      title: "退出当前账号？",
      content: "下次进入时会重新使用当前微信登录。",
      confirmText: "退出",
      success: async (result) => {
        if (!result.confirm) return;
        this.setData({ sessionEnding: true });
        try { await api.request("/api/account/logout", { method: "POST" }); } catch (_) {}
        this.finishSession();
      }
    });
  },

  deactivate() {
    wx.showModal({
      title: "注销账号？",
      content: "账号资料会被清除。若有未完成的领取申请，需要先取消。",
      confirmText: "确认注销",
      confirmColor: "#b54f48",
      success: async (result) => {
        if (!result.confirm) return;
        this.setData({ sessionEnding: true });
        try {
          await api.request("/api/account/deactivate", { method: "POST", data: { confirm: true } });
          this.finishSession();
        } catch (error) {
          this.setData({ sessionEnding: false });
          wx.showToast({ title: error.message || "注销失败", icon: "none" });
        }
      }
    });
  },

  onShareAppMessage() { return share.build(); }
});
