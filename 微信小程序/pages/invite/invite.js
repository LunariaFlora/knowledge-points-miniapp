const api = require("../../utils/api");
const app = getApp();
const share = require("../../utils/share");

function normalizePosterTemplate(item) {
  return {
    ...item,
    imageUrl: item.imageUrl || app.assetUrl(item.image_url)
  };
}

function writeBase64File(base64, mimeType = "image/jpeg") {
  return new Promise((resolve, reject) => {
    const extension = mimeType.includes("jpeg") || mimeType.includes("jpg") ? "jpg" : mimeType.includes("webp") ? "webp" : "png";
    const filePath = `${wx.env.USER_DATA_PATH}/invite-poster-${Date.now()}.${extension}`;
    wx.getFileSystemManager().writeFile({
      filePath,
      data: base64,
      encoding: "base64",
      success: () => resolve(filePath),
      fail: reject
    });
  });
}

require("../../utils/reading-mode").register({
  data: {
    inviteCode: "", invitationBinding: null, bindInviteVisible: false, inviteInput: "", binding: false,
    inviteTotal: 0,
    inviteSuccess: 0,
    items: [],
    posterVisible: false,
    posterGenerating: false,
    posterImage: "",
    generatedPosterPath: "",
    posterTemplate: null,
    brandName: "未病先防吸氢氧",
    shareTitle: "每天一点健康知识，邀请你一起看看"
  },

  onLoad() {
    share.enableMenu();
  },

  onShow() {
    return this.load();
  },

  async load() {
    try {
      const snapshot = await api.snapshot();
      const items = snapshot.invitations || [];
      const config = snapshot.mobileConfig || {};
      this.setData({
        policy: snapshot.invitationPolicy || {},
        inviterCoins: Number(snapshot.invitationPolicy && snapshot.invitationPolicy.inviterCoins) || 0,
        brandName: config.brandName || "未病先防吸氢氧",
        shareTitle: config.inviteShareTitle || "每天一点健康知识，邀请你一起看看",
        invitationBinding: snapshot.invitationBinding || null,
        inviteCode: snapshot.user && snapshot.user.invite_code || "",
        inviteTotal: items.length,
        inviteSuccess: items.filter((item) => item.status === "REWARDED").length,
        items
      });
    } catch (error) {
      wx.showToast({ title: error.message || "邀请信息加载失败", icon: "none" });
    }
  },

  openBindInvite() { this.setData({ bindInviteVisible: true, inviteInput: "" }); },
  closeBindInvite() { this.setData({ bindInviteVisible: false }); },
  inviteInputChange(event) { this.setData({ inviteInput: String(event.detail.value || "").toUpperCase() }); },
  async submitBindInvite() { if (!/^[A-Z0-9]{8}$/.test(this.data.inviteInput)) return wx.showToast({ title: "请输入8位邀请码", icon: "none" }); this.setData({ binding: true }); try { await api.request("/api/invitations/bind", { method: "POST", data: { inviteCode: this.data.inviteInput } }); api.invalidateSnapshot(); this.setData({ binding: false, bindInviteVisible: false }); await this.load(); wx.showToast({ title: "绑定成功", icon: "none" }); } catch (error) { this.setData({ binding: false }); wx.showToast({ title: error.message || "绑定失败", icon: "none" }); } },

  async showPoster() {
    if (!await require("../../utils/account-consent").confirmAccount("登录后生成属于您的邀请海报。")) return;
    const tabBar = this.getTabBar && this.getTabBar();
    if (tabBar) tabBar.setData({ hidden: true });
    const templates = await this.loadPosterTemplates();
    if (!templates.length) {
      if (tabBar) tabBar.setData({ hidden: false });
      wx.showToast({ title: "邀请海报暂未配置，请稍后再试", icon: "none" });
      return;
    }
    const template = templates[Math.floor(Math.random() * templates.length)];
    this.setData({
      posterVisible: true,
      posterGenerating: true,
      posterTemplate: template,
      posterImage: template.imageUrl,
      generatedPosterPath: ""
    }, () => this.generatePoster());
  },

  async loadPosterTemplates() {
    try {
      const result = await api.request("/api/posters/templates");
      const templates = (result.items || []).map(normalizePosterTemplate).filter((item) => item.imageUrl);
      if (templates.length) return templates;
    } catch (_) {
      // Do not silently fall back to the rejected reference posters.
    }
    return [];
  },

  async generatePoster() {
    try {
      const templateId = Number(this.data.posterTemplate && this.data.posterTemplate.id) || 0;
      const result = await api.request(`/api/invitations/poster?templateId=${encodeURIComponent(templateId)}&envVersion=${require("../../utils/mini-version")()}`);
      const imageData = String(result.imageData || "");
      const parts = imageData.split(",");
      const base64 = parts[1];
      if (!base64) throw new Error("邀请海报数据为空");
      const mimeType = (parts[0].match(/^data:([^;]+);/) || [])[1] || result.mimeType || "image/jpeg";
      const generatedPosterPath = await writeBase64File(base64, mimeType);
      this.setData({ generatedPosterPath, posterGenerating: false });
    } catch (error) {
      this.setData({ posterGenerating: false });
      wx.showToast({ title: error.message || "海报暂时生成失败", icon: "none" });
    }
  },

  sharePosterImage() {
    const filePath = this.data.generatedPosterPath;
    if (!filePath) return;
    if (typeof wx.showShareImageMenu !== "function") {
      this.savePosterToAlbum("图片已保存，可从相册发送");
      return;
    }
    wx.showShareImageMenu({
      path: filePath,
      fail: (error) => {
        if (String(error && error.errMsg || "").toLowerCase().includes("cancel")) return;
        this.savePosterToAlbum("图片已保存，可从相册发送");
      }
    });
  },

  savePoster() {
    this.savePosterToAlbum("图片已保存");
  },

  savePosterToAlbum(successTitle) {
    if (!this.data.generatedPosterPath) return;
    wx.saveImageToPhotosAlbum({
      filePath: this.data.generatedPosterPath,
      success: () => wx.showToast({ title: successTitle || "图片已保存", icon: "none" }),
      fail: (error) => this.handleAlbumPermission(error)
    });
  },

  handleAlbumPermission(error) {
    const message = String(error && error.errMsg || "").toLowerCase();
    if (!message.includes("auth") && !message.includes("permission") && !message.includes("deny")) {
      wx.showToast({ title: "图片保存失败，请稍后重试", icon: "none" });
      return;
    }
    wx.showModal({
      title: "需要相册权限",
      content: "请在设置中允许保存图片到相册。",
      confirmText: "去设置",
      success: (result) => {
        if (result.confirm) wx.openSetting({});
      }
    });
  },

  hidePoster() {
    this.setData({ posterVisible: false, posterGenerating: false });
    const tabBar = this.getTabBar && this.getTabBar();
    if (tabBar) tabBar.setData({ hidden: false });
  },

  onUnload() {
    const tabBar = this.getTabBar && this.getTabBar();
    if (tabBar) tabBar.setData({ hidden: false });
  },

  onShareAppMessage() {
    return share.build({ title: this.data.shareTitle });
  }
});
