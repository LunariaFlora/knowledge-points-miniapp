App({
  globalData: {
    apiBase: "https://api.example.com",
    userToken: "",
    staffToken: wx.getStorageSync("staffToken") || "",
    staffProfile: wx.getStorageSync("staffProfile") || null,
    snapshotCache: null,
    pendingInviteCode: "",
    pendingInviteSource: "",
    pendingInviteSourceValue: "",
    pendingLandingScene: "",
    profilePromptDismissed: false
  },

  onLaunch(options) {
    this.captureInviteCode(options);
    setTimeout(() => {
      require("./utils/api").snapshot().catch(() => {});
    }, 0);
  },

  onShow(options) {
    this.captureInviteCode(options);
    if (this.globalData.userToken && this.globalData.pendingInviteCode) {
      require("./utils/api").bindPendingInvite().catch(() => {});
    }
  },

  captureInviteCode(options = {}) {
    const query = options.query || {};
    let miniCodeScene = "";
    try { miniCodeScene = decodeURIComponent(query.scene || ""); } catch (_) { miniCodeScene = String(query.scene || ""); }
    const sceneValues = miniCodeScene.split("&").reduce((result, part) => {
      const [key, value = ""] = part.split("=");
      if (key) result[key] = value;
      return result;
    }, {});
    const inviteCode = query.inviteCode || sceneValues.i || "";
    if (!inviteCode) return;
    this.globalData.pendingInviteCode = String(inviteCode).trim();
    this.globalData.pendingInviteSource = String(query.inviteSource || (miniCodeScene ? "QR_CODE" : "SHARE_LINK"));
    this.globalData.pendingInviteSourceValue = miniCodeScene || this.globalData.pendingInviteCode;
    this.globalData.pendingLandingScene = String(options.scene || "");
  },

  assetUrl(path) {
    const value = String(path || "").trim();
    if (!value) return "";
    if (/^https:\/\//i.test(value) || /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?\//i.test(value)) return value;
    if (value.startsWith("/assets/")) return value;
    if (value.startsWith("/media/")) return `${this.globalData.apiBase}${value}`;
    // oss:// is an internal object reference, not a URL that WeChat can play.
    // Returning an empty value prevents malformed requests such as api.example.comoss://...
    return "";
  },

  backgroundStyle(path) {
    const imageUrl = this.assetUrl(path);
    if (!imageUrl) return "";
    return `background-image: linear-gradient(135deg, rgba(16,143,121,.78), rgba(16,143,121,.48)), url("${imageUrl}"); background-size: cover; background-position: center;`;
  }
});
