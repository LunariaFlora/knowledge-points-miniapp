const api = require("./api");

function readBase64(filePath) {
  return new Promise((resolve, reject) => {
    wx.getFileSystemManager().readFile({ filePath, encoding: "base64", success: (result) => resolve(result.data), fail: reject });
  });
}

function detectMime(filePath, base64) {
  const lower = String(filePath || "").toLowerCase();
  if (lower.endsWith(".png") || String(base64).startsWith("iVBORw0KGgo")) return "image/png";
  if (lower.endsWith(".webp") || String(base64).startsWith("UklGR")) return "image/webp";
  return "image/jpeg";
}

async function saveIdentity({ name, avatarPath }) {
  const nickname = String(name || "").trim();
  if (!nickname || nickname === "微信用户") throw new Error("请先填写微信昵称");
  if (nickname.length > 50) throw new Error("昵称不能超过50个字");
  if (avatarPath) {
    const base64 = await readBase64(avatarPath);
    const mimeType = detectMime(avatarPath, base64);
    await api.request("/api/profile/avatar", { method: "POST", data: { dataUrl: `data:${mimeType};base64,${base64}` } });
  }
  const result = await api.request("/api/profile", { method: "PATCH", data: { name: nickname } });
  api.invalidateSnapshot();
  return result;
}

function showPhoneAuthorizationFailure(detail = {}) {
  const errno = Number(detail.errno);
  const errMsg = String(detail.errMsg || "");
  const denied = /deny|cancel/i.test(errMsg);
  const unavailable = errno === 102 || errno === 1400001 || /no permission|not supported|scope/i.test(errMsg);
  const title = denied
    ? "已取消手机号授权"
    : unavailable
      ? "手机号授权暂不可用"
      : "手机号授权未完成";
  console.warn("[phone-authorization]", { errno, errMsg });
  wx.showToast({ title, icon: "none", duration: 2200 });
}

module.exports = { saveIdentity, showPhoneAuthorizationFailure };
