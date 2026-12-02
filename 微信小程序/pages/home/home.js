const app = getApp();
const api = require("../../utils/api");
const share = require("../../utils/share");
require("../../utils/reading-mode").register({
  data: { showLoadFallback: false, isBannerReady: false, hasContent: false, loading: true, errorMessage: "", gifts: [], brandName: "未病先防吸氢氧", homeSubtitle: "线上看科普视频、得积分，\n线下到直营门店、领礼品", homeGiftSectionTitle: "积分礼品", homeBannerImage: "", profilePromptVisible: false, profileSubmitting: false, draftName: "", draftAvatarPath: "", currentAvatarUrl: "" },
  onLoad() { share.enableMenu(); this.startLoadFeedback(); },
  onUnload() { this.destroyed = true; clearTimeout(this.loadFeedbackTimer); },
  startLoadFeedback() {
    clearTimeout(this.loadFeedbackTimer);
    this.setData({ showLoadFallback: false });
    this.loadFeedbackTimer = setTimeout(() => {
      if (!this.destroyed) this.setData({ showLoadFallback: true });
    }, 10000);
  },
  onShow() {
    const tabBar = this.getTabBar && this.getTabBar();
    if (tabBar) tabBar.setData({ selected: 0 });
    return this.load(!!this.loaded);
  },
  async onPullDownRefresh() { try { await this.load(true); } finally { wx.stopPullDownRefresh(); } },
  async load(force = false) {
    if (force) this.startLoadFeedback();
    if (!api.getCachedSnapshot() && !this.data.gifts.length) this.setData({ loading: true, errorMessage: "" });
    try {
      const snapshot = await api.snapshot({ force });
      if (this.destroyed) return;
      this.loaded = true;
      const config = snapshot.mobileConfig || {};
      const brandName = config.brandName || "未病先防吸氢氧";
      const homeBannerImage = app.assetUrl(config.homeBackgroundUrl || '/media/defaults/mobile-home-banner-reference.jpg');
      const gifts = (snapshot.gifts || []).map((gift) => ({ ...gift, displayImage: app.assetUrl(gift.image_url || "/assets/gift-soap.svg") }));
      if (wx.setNavigationBarTitle) wx.setNavigationBarTitle({ title: brandName });
      const currentName = String(snapshot.user && snapshot.user.name || "");
      this.setData({ hasContent: true, isBannerReady: homeBannerImage === this.data.homeBannerImage && this.data.isBannerReady, gifts, brandName, homeSubtitle: config.homeSubtitle || "线上看科普视频、得积分，\n线下到直营门店、领礼品", homeGiftSectionTitle: config.homeGiftSectionTitle || "积分礼品", homeBannerImage, profilePromptVisible: false, draftName: currentName === "微信用户" ? "" : currentName, currentAvatarUrl: app.assetUrl(snapshot.user && snapshot.user.avatar_url || ""), loading: false, errorMessage: '' });
    } catch (error) {
      if (!this.destroyed) this.setData({ loading: false, errorMessage: error.message || "礼品加载失败，请稍后重试" });
    }
  },
  goVideos() { wx.navigateTo({ url: "/pages/videos/videos" }); },
  bannerLoad() { this.setData({ isBannerReady: true }); },
  bannerError() { this.setData({ homeBannerImage: '', isBannerReady: false }); },
  goExchange(event) {
    const giftId = Number(event.currentTarget.dataset.id) || 0;
    const storeId = Number(app.globalData.selectedStoreId) || 0;
    wx.navigateTo({ url: `/pages/gift-detail/gift-detail?id=${giftId}&storeId=${storeId}` });
  },
  onShareAppMessage() { return share.build(); }
});
