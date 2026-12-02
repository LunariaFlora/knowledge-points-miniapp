const app = getApp();
const api = require('../../utils/api');
require("../../utils/reading-mode").register({
  data: { stores: [], visibleStores: [], keyword: '', selectedStoreId: 0, errorMessage: '', loading: true, selecting: false },
  async onShow() {
    this.setData({ loading: true });
    try {
      const data = await api.snapshot({ force: true, storeId: app.globalData.selectedStoreId || 0 });
      this.setData({ stores: data.stores || [], selectedStoreId: data.selectedStoreId, errorMessage: '' });
      this.filterStores();
    } catch (error) { this.setData({ errorMessage: error.message }); }
    finally { this.setData({ loading: false }); }
  },
  searchInput(event) { this.setData({ keyword: event.detail.value }); this.filterStores(); },
  clearSearch() { this.setData({ keyword: '' }); this.filterStores(); },
  filterStores() {
    const words = this.data.keyword.trim().toLowerCase().split(/\s+/).filter(Boolean);
    this.setData({ visibleStores: this.data.stores.filter(store => {
      const text = [store.name, store.address].filter(Boolean).join(' ').toLowerCase();
      return words.every(word => text.includes(word));
    }) });
  },
  openDetail(event) { wx.navigateTo({ url: '/pages/store-detail/store-detail?id=' + event.currentTarget.dataset.id }); },
  async selectStore(event) {
    if (this.data.selecting) return;
    this.setData({ selecting: true });
    try {
      const data = await api.snapshot({ force: true, storeId: Number(event.currentTarget.dataset.id) });
      app.globalData.selectedStoreId = data.selectedStoreId;
      wx.navigateBack();
    } catch (error) { this.setData({ errorMessage: error.message }); }
    finally { this.setData({ selecting: false }); }
  }
});
