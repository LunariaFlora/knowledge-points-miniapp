function validLocation(store) {
  if (store.latitude == null || store.longitude == null || store.latitude === '' || store.longitude === '') return false;
  const lat = Number(store.latitude), lng = Number(store.longitude);
  return Number.isFinite(lat) && Number.isFinite(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180 && (lat !== 0 || lng !== 0);
}
async function navigate(store) {
  try {
    if (!validLocation(store)) {
      wx.showModal({ title: '门店位置待完善', content: '该门店还未设置地图定位点，可先复制地址查询或联系门店。', confirmText: '复制地址', success: result => {
        if (result.confirm && store.address) wx.setClipboardData({data: store.address});
      } });
      return;
    }
    const location = store;
    await new Promise((resolve, reject) => wx.openLocation({
      latitude: Number(location.latitude), longitude: Number(location.longitude),
      name: location.name || store.name, address: location.address || store.address || '', scale: 17,
      success: resolve, fail: reject
    }));
  } catch (error) {
    if (String(error.errMsg || '').includes('cancel')) return;
    console.warn('[store-navigation] openLocation failed', { storeId: store.id, errMsg: String(error.errMsg || error.message || '') });
    wx.showModal({ title: '暂时无法打开导航', content: '可以复制门店地址，在地图中搜索。', confirmText: '复制地址', success: result => {
      if (result.confirm && store.address) wx.setClipboardData({data: store.address});
    } });
  }
}
module.exports = {navigate, validLocation};
