const app = getApp();
const api = require("../../utils/api");
const { formatWatchDuration } = require("../../utils/format");
const share = require("../../utils/share");
require("../../utils/reading-mode").register({
  data: { canVerify: false, userName: "微信用户", avatarUrl: "", points: 0, watchDuration: "-", watchDurationCompact: false, successfulInvites: 0, profileCompleted: false, customerServicePhone: "", invitationBinding: null, errorMessage: "", heroBackgroundStyle: "" },
  onLoad() { share.enableMenu(); },
  onShow() {
    const tabBar = this.getTabBar && this.getTabBar();
    if (tabBar) tabBar.setData({ selected: 2 });
    this.refreshStaffAccess();
    return this.load();
  },
  async refreshStaffAccess() {
    try { const result = await api.request('/api/staff/profile'); this.setData({canVerify:Boolean(result.canVerify)}); }
    catch (_) { this.setData({canVerify:false}); }
  },
  openScanVerify() { wx.navigateTo({url:'/pages/verifier/verifier?linked=1'}); },
  async load() {
    try {
      const snapshot = await api.snapshot();
      const userName = String(snapshot.user && snapshot.user.name || "微信用户").replace("（主用户）", "");
      const watchDuration = formatWatchDuration(snapshot.totalValidWatchSeconds);
      this.setData({ coins: Number(snapshot.user.coins) || 0, accountActive: require("../../utils/account-consent").isActive(snapshot.user), userName, avatarUrl: app.assetUrl(snapshot.user && snapshot.user.avatar_url || ""), points: Number(snapshot.user && snapshot.user.points) || 0, watchDuration, watchDurationCompact: watchDuration.length > 4, successfulInvites: (snapshot.invitations || []).filter((item) => item.status === "REWARDED").length, profileCompleted: Boolean(snapshot.user && snapshot.user.profile_completed), customerServicePhone: snapshot.settings && snapshot.settings.customerServicePhone || snapshot.customerServicePhone || "", invitationBinding: snapshot.invitationBinding || null, heroBackgroundStyle: app.backgroundStyle(snapshot.mobileConfig && snapshot.mobileConfig.profileBackgroundUrl), errorMessage: "" });
    } catch (error) { this.setData({ errorMessage: error.message || "个人信息加载失败" }); }
  },
  openCoins() {wx.navigateTo({url:"/pages/points/points?currency=coins"});},
  openPage(event) { wx.navigateTo({ url: `/pages/${event.currentTarget.dataset.page}/${event.currentTarget.dataset.page}` }); },
  async manualLogin() {
    if (await require("../../utils/account-consent").confirmAccount("登录账号，继续使用您的学习记录和领取服务。")) await this.load();
  },
  openSettings() { wx.navigateTo({ url: "/pages/settings/settings" }); },
  callService() { if (!this.data.customerServicePhone) return wx.showToast({ title: "客服电话尚未设置", icon: "none" }); wx.makePhoneCall({ phoneNumber: this.data.customerServicePhone }); },
  onShareAppMessage() { return share.build(); }
});
