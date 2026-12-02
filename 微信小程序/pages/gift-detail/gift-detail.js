const app = getApp();
const api = require("../../utils/api");
const share = require("../../utils/share");

require("../../utils/reading-mode").register({
  data: {
    loading: true,
    errorMessage: "",
    giftId: 0,
    gift: null,
    points: 0,
    stores: [],
    storeIndex: 0,
    currentImageIndex: 0,
    showPickup: false,
    contactName: "",
    contactMobile: "",
    consent: false,
    submitting: false,
    storeLoading: false
  },

  onLoad(options = {}) {
    share.enableMenu();
    const giftId = Number(options.id) || 0;
    const storeId = Number(options.storeId) || Number(app.globalData.selectedStoreId) || 0;
    this.setData({ giftId });
    this.load({ storeId });
  },

  previewImage(event) { wx.previewImage({ current: event.currentTarget.dataset.url, urls: this.data.gift.displayImages }); },
  openStores() { this.returningFromStores = true; wx.navigateTo({url:'/pages/stores/stores'}); },
  onShow() { if (this.returningFromStores) { this.returningFromStores = false; this.load({force:true,storeId:app.globalData.selectedStoreId}); } },
  async load(options = {}) {
    if (!this.data.gift) this.setData({ loading: true, errorMessage: "" });
    try {
      const snapshot = await api.snapshot(options);
      const gift = (snapshot.gifts || []).find((item) => Number(item.id) === Number(this.data.giftId));
      if (!gift) throw new Error("礼品已下架或不存在");
      const points = Number(snapshot.user && snapshot.user.points) || 0;
      const coins = Number(snapshot.user && snapshot.user.coins) || 0;
      const imageRefs = Array.isArray(gift.image_urls) && gift.image_urls.length ? gift.image_urls : [gift.image_url || "/assets/gift-soap.svg"];
      const displayImages = imageRefs.map((item) => app.assetUrl(item)).filter(Boolean);
      const detailImages = (gift.detail_image_urls || []).map((item) => app.assetUrl(item)).filter(Boolean);
      const hasStock = Number(gift.available_quantity) > 0;
      const canRedeem = points >= Number(gift.points_cost) && coins >= Number(gift.coins_cost || 0) && hasStock;
      const stores = snapshot.stores || [];
      const selectedStoreId = Number(snapshot.selectedStoreId || (stores[0] && stores[0].id) || 0);
      const storeIndex = Math.max(0, stores.findIndex((store) => Number(store.id) === selectedStoreId));
      const user = snapshot.user || {};
      const userName = String(user.name || "").replace("（主用户）", "");
      app.globalData.selectedStoreId = selectedStoreId;
      if (wx.setNavigationBarTitle) wx.setNavigationBarTitle({ title: gift.name || "礼品详情" });
      this.setData({
        loading: false,
        errorMessage: "",
        points, coins,
        stores,
        storeIndex,
        currentImageIndex: 0,
        gift: {
          ...gift,
          displayImages,
          detailImages,
          displayImage: displayImages[0],
          hasStock,
          canRedeem,
          actionLabel: canRedeem ? "申请到店领取" : hasStock ? (points < Number(gift.points_cost) ? "积分不足" : "金币不足") : "本门店暂无库存"
        },
        contactName: this.data.contactName || (userName === "微信用户" ? "" : userName),
        contactMobile: this.data.contactMobile || String(user.mobile || "")
      });
    } catch (error) {
      this.setData({ loading: false, errorMessage: error.message || "礼品加载失败" });
    }
  },

  imageChange(event) { this.setData({ currentImageIndex: Number(event.detail.current) || 0 }); },

  async storeChange(event) {
    const index = Number(event.detail.value);
    const store = this.data.stores[index];
    if (!store || Number(store.id) === Number(app.globalData.selectedStoreId)) return;
    this.setData({ storeLoading: true });
    try { await this.load({ force: true, storeId: store.id }); }
    catch (_) { wx.showToast({ title: "门店信息加载失败", icon: "none" }); }
    finally { this.setData({ storeLoading: false }); }
  },

  openPickup() {
    const gift = this.data.gift;
    if (!gift || !gift.hasStock) return wx.showToast({ title: "本门店暂无库存", icon: "none" });
    if (this.data.points < Number(gift.points_cost)) return wx.showToast({ title: "积分不足", icon: "none" });
    if (this.data.coins < Number(gift.coins_cost || 0)) return wx.showToast({title:"金币不足，可邀请新用户获得",icon:"none"});
    this.setData({ showPickup: true, consent: false });
  },

  closePickup() { if (!this.data.submitting) this.setData({ showPickup: false }); },
  nameInput(event) { this.setData({ contactName: event.detail.value }); },
  mobileInput(event) { this.setData({ contactMobile: event.detail.value }); },
  consentChange(event) { this.setData({ consent: event.detail.value.includes("agree") }); },

  async submitPickup() {
    if (this.data.submitting) return;
    if (!this.data.consent) return wx.showToast({ title: "请先同意门店联系", icon: "none" });
    if (!this.data.contactName.trim() || this.data.contactMobile.trim().length < 6) return wx.showToast({ title: "请填写联系人和手机号", icon: "none" });
    const store = this.data.stores[this.data.storeIndex];
    if (!store) return wx.showToast({ title: "暂无可领取门店", icon: "none" });
    this.setData({ submitting: true });
    try {
      if (!await require("../../utils/account-consent").confirmAccount("登录后提交到店领取申请，之前的观看记录会保留。")) return;
      await api.request("/api/pickups", { method: "POST", data: { giftId: this.data.gift.id, storeId: store.id, contactName: this.data.contactName.trim(), contactMobile: this.data.contactMobile.trim(), privacyConsent: true, requestId: `wx-pickup-${Date.now()}-${Math.random().toString(16).slice(2)}` } });
      api.invalidateSnapshot();
      this.setData({ showPickup: false, submitting: false });
      wx.showModal({ title: "申请成功", content: "领取凭证已生成，可在“我的－领取礼品”中查看。", showCancel: false, success: () => wx.redirectTo({ url: "/pages/records/records" }) });
    } catch (error) {
      wx.showToast({ title: error.message || "领取申请失败", icon: "none" });
    } finally {
      this.setData({ submitting: false });
    }
  },

  onShareAppMessage() { return share.build(); }
});
