const api = require("../../utils/api");
const share = require("../../utils/share");
const labels = { PROFILE_COMPLETION_REWARD: "完善资料奖励", VIDEO_REWARD: "观看视频奖励", INVITE_REWARD: "邀请好友奖励", PICKUP_DEBIT: "申请到店礼品", PICKUP_REFUND: "取消领取退回积分", MANUAL_ADJUST: "积分调整" };
require("../../utils/reading-mode").register({
  data: { loading: true, activeFilter: "all", filters: [{ value: "all", label: "全部" }, { value: "income", label: "获得" }, { value: "expense", label: "使用" }], items: [], filteredItems: [] },
  onLoad(options={}) { this.setData({currency:options.currency === "coins" ? "coins" : "points"}); share.enableMenu(); },
  onShow() { return this.load(); },
  async load() {
    try {
      const snapshot = await api.snapshot();
      const isCoins=this.data.currency === "coins";
      this.setData({balance:isCoins ? snapshot.user.coins : snapshot.user.points,currencyLabel:isCoins ? "金币" : "积分"});
      if(wx.setNavigationBarTitle)wx.setNavigationBarTitle({title:isCoins ? "金币明细" : "积分明细"});
      const items = ((isCoins ? snapshot.coinTransactions : snapshot.transactions) || []).map((item) => ({ ...item, displayTitle: (isCoins ? item.description : labels[item.transaction_type]) || item.description || "积分变动", displayAmount: `${Number(item.amount) > 0 ? "+" : ""}${item.amount}` }));
      this.setData({ items, loading: false }); this.applyFilter();
    } catch (error) { this.setData({ loading: false }); wx.showToast({ title: error.message || "积分明细加载失败", icon: "none" }); }
  },
  changeCurrency(event) {this.setData({currency:event.currentTarget.dataset.currency,activeFilter:"all"});this.load();},
  changeFilter(event) { this.setData({ activeFilter: event.currentTarget.dataset.value }); this.applyFilter(); },
  applyFilter() { const { items, activeFilter } = this.data; this.setData({ filteredItems: activeFilter === "all" ? items : items.filter((item) => activeFilter === "income" ? Number(item.amount) > 0 : Number(item.amount) < 0) }); },
  onShareAppMessage() { return share.build(); }
});
