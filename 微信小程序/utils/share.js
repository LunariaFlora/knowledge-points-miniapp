const app = getApp();
const api = require("./api");

const DEFAULT_SHARE_TITLE = "每天一点健康知识，邀请你一起看看";
const DEFAULT_SHARE_PATH = "/pages/home/home";
const SHARE_CARD_IMAGE = "/media/defaults/mobile-invite-share-card-v2.jpg";

function payload(options = {}, snapshot = null) {
  const config = snapshot && snapshot.mobileConfig || {};
  const inviteCode = String(snapshot && snapshot.user && snapshot.user.invite_code || "").trim();
  const separator = String(options.path || DEFAULT_SHARE_PATH).includes("?") ? "&" : "?";
  const inviteQuery = inviteCode
    ? `${separator}inviteCode=${encodeURIComponent(inviteCode)}&inviteSource=SHARE_CARD`
    : "";
  return {
    title: options.title || config.inviteShareTitle || DEFAULT_SHARE_TITLE,
    path: `${options.path || DEFAULT_SHARE_PATH}${inviteQuery}`,
    imageUrl: app.assetUrl(SHARE_CARD_IMAGE)
  };
}

function build(options = {}) {
  const cachedSnapshot = api.getCachedSnapshot();
  const immediate = payload(options, cachedSnapshot);
  if (cachedSnapshot && cachedSnapshot.user && cachedSnapshot.user.invite_code) return immediate;

  return {
    ...immediate,
    promise: api.snapshot()
      .then((snapshot) => payload(options, snapshot))
      .catch(() => immediate)
  };
}

function enableMenu() {
  if (typeof wx.showShareMenu === "function") {
    wx.showShareMenu({ menus: ["shareAppMessage"] });
  }
}

module.exports = { build, enableMenu };
