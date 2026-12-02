module.exports = function miniVersion() {
  try { const value = wx.getAccountInfoSync().miniProgram.envVersion; return ["release", "trial", "develop"].includes(value) ? value : "release"; }
  catch (_) { return "release"; }
};
