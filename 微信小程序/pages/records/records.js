const storeNavigation = require('../../utils/store-navigation');
const api = require("../../utils/api");
const share = require("../../utils/share");

const statusLabels = {
  WAIT_CONTACT: "待门店联系",
  WAIT_ARRIVAL: "待到店",
  PICKED_UP: "已领取",
  CANCELLED: "已取消",
  REJECTED: "已拒绝",
  EXPIRED: "已过期"
};

function cleanTestLabel(value) {
  return String(value || "")
    .replace(/[（(](?:请勿核销|非实际领取点)[）)]/g, "")
    .trim();
}

function writeBase64File(base64, mimeType = "image/png") {
  return new Promise((resolve, reject) => {
    const extension = mimeType.includes("jpeg") || mimeType.includes("jpg") ? "jpg" : mimeType.includes("webp") ? "webp" : "png";
    const filePath = `${wx.env.USER_DATA_PATH}/pickup-code-${Date.now()}.${extension}`;
    wx.getFileSystemManager().writeFile({ filePath, data: base64, encoding: "base64", success: () => resolve(filePath), fail: reject });
  });
}

require("../../utils/reading-mode").register({
  data: {
    loading: true,
    activeFilter: "all",
    filters: [{ value: "all", label: "全部" }, { value: "pending", label: "待到店" }, { value: "complete", label: "已完成" }, { value: "cancelled", label: "已取消" }],
    items: [],
    filteredItems: [],
    voucherVisible: false,
    activeVoucher: null,
    codeGenerating: false,
    activeCodePath: "",
    codeError: ""
  },

  onLoad() { share.enableMenu(); },

  onShow() {
    if (wx.setNavigationBarTitle) wx.setNavigationBarTitle({ title: "领取礼品" });
    return this.load();
  },

  async load(options = {}) {
    try {
      const snapshot = await api.snapshot(options);
      const items = (snapshot.pickups || []).map((item) => {
        const hasMapLocation = !!item.store_id;
        return {
          ...item,
          displayGiftName: cleanTestLabel(item.gift_name),
          displayStoreName: cleanTestLabel(item.store_name),
          displayStoreAddress: hasMapLocation ? String(item.store_address || "").trim() : "",
          statusLabel: statusLabels[item.status] || item.status,
          canCancel: ["WAIT_CONTACT", "WAIT_ARRIVAL"].includes(item.status),
          canShowVoucher: ["WAIT_CONTACT", "WAIT_ARRIVAL"].includes(item.status),
          hasMapLocation,
          statusClass: item.status === "PICKED_UP" ? "complete" : ["CANCELLED", "REJECTED", "EXPIRED"].includes(item.status) ? "closed" : "pending"
        };
      });
      this.setData({ items, loading: false });
      this.applyFilter();
    } catch (error) {
      this.setData({ loading: false });
      wx.showToast({ title: error.message || "领取礼品加载失败", icon: "none" });
    }
  },

  changeFilter(event) { this.setData({ activeFilter: event.currentTarget.dataset.value }); this.applyFilter(); },

  applyFilter() {
    const { items, activeFilter } = this.data;
    const statusGroups = { pending: ["WAIT_CONTACT", "WAIT_ARRIVAL"], complete: ["PICKED_UP"], cancelled: ["CANCELLED"] };
    this.setData({ filteredItems: activeFilter === "all" ? items : items.filter((item) => (statusGroups[activeFilter] || []).includes(item.status)) });
  },

  copyVoucher(event) {
    const code = String(event.currentTarget.dataset.code || "");
    if (!code) return;
    wx.setClipboardData({ data: code, success: () => wx.showToast({ title: "备用核销码已复制", icon: "success" }) });
  },

  async navigateToStore(event) {
    if (this.navigatingStore) return;
    const item = this.data.items.find(record => Number(record.id) === Number(event.currentTarget.dataset.id));
    if (!item) return;
    this.navigatingStore = true;
    try { await storeNavigation.navigate({id: item.store_id, latitude: item.store_latitude, longitude: item.store_longitude, name: item.store_name, address: item.store_address}); }
    finally { this.navigatingStore = false; }
  },

  async showVoucher(event) {
    const id = Number(event.currentTarget.dataset.id);
    const item = this.data.items.find((record) => Number(record.id) === id);
    if (!item) return;
    this.setData({ voucherVisible: true, activeVoucher: item, activeCodePath: "", codeGenerating: true, codeError: "" });
    try {
      const result = await api.request(`/api/pickups/${id}/mini-code?envVersion=${require("../../utils/mini-version")()}`);
      const imageData = String(result.imageData || "");
      const parts = imageData.split(",");
      const base64 = parts[1];
      if (!base64) throw new Error("核销码数据为空");
      const mimeType = (parts[0].match(/^data:([^;]+);/) || [])[1] || "image/png";
      const path = await writeBase64File(base64, mimeType);
      this.setData({ activeCodePath: path, codeGenerating: false });
    } catch (error) {
      this.setData({ codeGenerating: false, codeError: error.message || "核销码暂时生成失败" });
    }
  },

  hideVoucher() { this.setData({ voucherVisible: false, activeVoucher: null, activeCodePath: "", codeError: "" }); },

  cancelPickup(event) {
    const id = Number(event.currentTarget.dataset.id);
    wx.showModal({ title: "取消领取申请", content: "取消后库存会释放，已扣积分和金币将退回原账户。", confirmText: "确认取消", success: async (result) => {
      if (!result.confirm) return;
      try {
        await api.request(`/api/pickups/${id}/cancel`, { method: "POST", data: { requestId: `wx-cancel-${id}-${Date.now()}`, reason: "用户在小程序取消" } });
        api.invalidateSnapshot();
        await this.load({ force: true });
        wx.showToast({ title: "已取消并退回积分和金币", icon: "none" });
      } catch (error) { wx.showToast({ title: error.message || "取消失败", icon: "none" }); }
    }});
  },

  onUnload() { this.setData({ voucherVisible: false, activeVoucher: null }); },

  onShareAppMessage() { return share.build(); }
});
