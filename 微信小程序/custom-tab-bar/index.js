const reading = require("../utils/reading-mode");
Component({
  lifetimes: { attached() { reading.apply(this); } },
  data: {
    hidden: false,
    selected: 0,
    tabs: [
      { path: "/pages/home/home", label: "首页", iconImage: "/assets/tab-home-icon.png" },
      { path: "/pages/exchange/exchange", label: "兑换", iconImage: "/assets/tab-gift-icon.png" },
      { path: "/pages/profile/profile", label: "我的", iconImage: "/assets/tab-user-icon.png" }
    ]
  },
  methods: {
    switchTab(event) {
      const { index, path } = event.currentTarget.dataset;
      const nextIndex = Number(index);
      if (nextIndex === this.data.selected) return;
      wx.switchTab({
        url: path,
        success: () => this.setData({ selected: nextIndex })
      });
    }
  }
});
