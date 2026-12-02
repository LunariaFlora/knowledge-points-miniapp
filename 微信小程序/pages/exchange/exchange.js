const app = getApp();
const api = require("../../utils/api");
const { formatWatchDuration } = require("../../utils/format");
const share = require("../../utils/share");
require("../../utils/reading-mode").register({
  data: { loading: true, errorMessage: "", points: 0, watchDuration: "-", watchDurationCompact: false, gifts: [], allStores: [], storeIndex: 0, selectedStoreId: 0, headerBackgroundStyle: "" },
  onLoad() { share.enableMenu(); },
  onShow() {
    if (wx.setNavigationBarTitle) wx.setNavigationBarTitle({ title: "积分兑换" });
    const tabBar = this.getTabBar && this.getTabBar();
    if (tabBar) tabBar.setData({ selected: 1, hidden: false });
    return this.load();
  },
  async load(options = {}) {
    if (!api.getCachedSnapshot()) this.setData({ loading: true, errorMessage: "" });
    try {
      const requestedStoreId = Number(options.storeId || app.globalData.selectedStoreId || 0);
      const snapshot = await api.snapshot({ ...options, storeId: requestedStoreId });
      const points = Number(snapshot.user && snapshot.user.points) || 0;
      const coins = Number(snapshot.user && snapshot.user.coins) || 0;
      const gifts = (snapshot.gifts || []).map((gift) => {
        const hasStock = Number(gift.available_quantity) > 0;
        const canRedeem = points >= Number(gift.points_cost) && coins >= Number(gift.coins_cost || 0) && hasStock;
        const imageRefs = Array.isArray(gift.image_urls) && gift.image_urls.length ? gift.image_urls : [gift.image_url || "/assets/gift-soap.svg"];
        const displayImages = imageRefs.map((item) => app.assetUrl(item));
        return { ...gift, canRedeem, hasStock, redeemLabel: canRedeem ? "去领取" : hasStock ? (points < Number(gift.points_cost) ? "积分不足" : "金币不足") : "暂无库存", displayImages, displayImage: displayImages[0] };
      });
      const watchDuration = formatWatchDuration(snapshot.totalValidWatchSeconds);
      const stores = snapshot.stores || (snapshot.store ? [snapshot.store] : []);
      const selectedStoreId = Number(snapshot.selectedStoreId || (stores[0] && stores[0].id) || 0);
      const storeIndex = Math.max(0, stores.findIndex((store) => Number(store.id) === selectedStoreId));
      app.globalData.selectedStoreId = selectedStoreId;
      this.setData({ coins, points, watchDuration, watchDurationCompact: watchDuration.length > 4, gifts, allStores: stores, selectedStoreId, storeIndex, headerBackgroundStyle: app.backgroundStyle(snapshot.mobileConfig && snapshot.mobileConfig.exchangeBackgroundUrl), loading: false, errorMessage: "" });
    } catch (error) { this.setData({ loading: false, errorMessage: error.message || "礼品加载失败，请稍后重试" }); }
  },
  openCoins() {wx.navigateTo({url:"/pages/points/points?currency=coins"});},
  openStores() { wx.navigateTo({url:'/pages/stores/stores'}); },
  openGift(event) {
    const giftId = Number(event.currentTarget.dataset.id) || 0;
    wx.navigateTo({ url: `/pages/gift-detail/gift-detail?id=${giftId}&storeId=${this.data.selectedStoreId}` });
  },
  async mainStoreChange(event) {
    const index = Number(event.detail.value);
    const store = this.data.allStores[index];
    if (!store || Number(store.id) === this.data.selectedStoreId) return;
    await this.load({ force: true, storeId: store.id });
  },
  onShareAppMessage() { return share.build(); }
});
