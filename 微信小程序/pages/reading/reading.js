require("../../utils/reading-mode").register({
  changeReadingMode(event) {
    const mode = event.currentTarget.dataset.mode;
    if (mode === this.data.readingMode) return;
    try {
      if (require("../../utils/reading-mode").set(mode)) {
        wx.showToast({title: mode === 'care' ? '已开启关怀模式' : '已切换标准版', icon: 'none'});
      }
    } catch (_) {
      wx.showToast({title: '未能保存，请重试', icon: 'none'});
    }
  },
});
