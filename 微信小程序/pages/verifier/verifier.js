const api = require("../../utils/api");

const { parseScanPayload } = require("../../utils/voucher");

require("../../utils/reading-mode").register({
  scanArtworkError() { this.setData({scanArtworkUrl:""}); },
  data: { scanArtworkUrl: "https://api.example.com/media/uploads/scan-art-20260907.png",
    voucherInput: "", pending: null, confirming: false, pickups: [],
    username: "",
    password: "",
    loggedIn: false,
    staff: null,
    loggingIn: false,
    scanning: false,
    lastResult: "",
    errorMessage: ""
  },

  onLoad(options = {}) { this.linkedEntry = options.linked === "1" || !!options.scene; this.entryVoucher = parseScanPayload(options.scene || ""); },
  onShow() {
    if (this.linkedEntry) return this.wechatLogin();
    const profile = getApp().globalData.staffProfile;
    if (profile) { this.setData({ loggedIn: true, staff: profile }); this.loadPickups(); }
  },

  usernameInput(event) { this.setData({ username: event.detail.value }); },
  passwordInput(event) { this.setData({ password: event.detail.value }); },

  async login() {
    if (!this.data.username.trim() || !this.data.password) {
      wx.showToast({ title: "请输入账号和密码", icon: "none" });
      return;
    }
    this.setData({ loggingIn: true, errorMessage: "" });
    try {
      const result = await api.staffLogin(this.data.username, this.data.password);
      this.setData({ loggedIn: true, staff: result.staff, password: "", loggingIn: false });
      this.loadPickups();
      wx.showToast({ title: "登录成功", icon: "success" });
    } catch (error) {
      this.setData({ loggingIn: false, errorMessage: error.message || "登录失败" });
    }
  },

  logout() {
    api.clearStaffSession();
    this.setData({ loggedIn: false, staff: null, pending: null, pickups: [], lastResult: "" });
  },

  async wechatLogin() {
    this.setData({loggingIn:true,errorMessage:''});
    try { const result = await api.staffWechatLogin(); this.setData({loggedIn:true,staff:result.staff}); await this.loadPickups(); if(this.entryVoucher) {const payload=this.entryVoucher;this.entryVoucher=null;await this.previewVoucher(payload);} }
    catch(error) { this.setData({errorMessage:error.message}); }
    finally { this.setData({loggingIn:false}); }
  },
  async loadPickups() {
    try { const result = await api.staffRequest('/api/admin/pickups'); this.setData({pickups:result.items.filter(p => ['WAIT_CONTACT','WAIT_ARRIVAL'].includes(p.status))}); }
    catch(error) { this.setData({errorMessage:error.message}); if (error.statusCode === 401) this.setData({loggedIn:false,staff:null,pickups:[],pending:null}); }
  },
  callContact(event) { wx.makePhoneCall({phoneNumber:event.currentTarget.dataset.phone}); },
  async markContacted(event) {
    try { await api.staffRequest(`/api/staff/pickups/${event.currentTarget.dataset.id}/contacted`,{method:'POST',data:{requestId:`contact-${Date.now()}`}}); await this.loadPickups(); }
    catch(error) { this.setData({errorMessage:error.message}); }
  },
  voucherInput(event) { this.setData({voucherInput:event.detail.value}); },
  async lookupVoucher() {
    try { await this.previewVoucher({voucherCode:this.data.voucherInput.trim().toUpperCase()}); }
    catch(error) { this.setData({errorMessage:error.message}); }
  },
  async previewVoucher(payload) {
    const pending = await api.staffRequest('/api/staff/pickups/preview',{method:'POST',data:payload});
    this.setData({pending,errorMessage:''});
  },
  cancelVerify() { if (!this.data.confirming) this.setData({pending:null}); },
  async confirmVerify() {
    if (!this.data.pending || this.data.confirming) return;
    const pending = this.data.pending;
    this.setData({confirming:true,errorMessage:''});
    try {
      await api.staffRequest(`/api/staff/pickups/${pending.id}/verify`,{method:'POST',data:{voucherCode:pending.voucherCode,requestId:`verify-${pending.id}-${pending.voucherCode}`}});
      api.invalidateSnapshot();
      this.setData({pending:null,lastResult:'核销成功，请交付礼品',voucherInput:''}); await this.loadPickups();
    } catch(error) { this.setData({errorMessage:error.message}); }
    finally { this.setData({confirming:false}); }
  },

  scanVerify() {
    if (this.data.scanning) return;
    this.setData({ scanning: true, errorMessage: "" });
    wx.scanCode({
      onlyFromCamera: true,
      scanType: ["qrCode", "wxCode"],
      success: async (result) => {
        const payload = parseScanPayload(result.path || "") || parseScanPayload(result.result || "");
        if (!payload || !payload.pickupId || !payload.voucherCode) {
          this.setData({ scanning: false, errorMessage: "这不是有效的领取核销码" });
          return;
        }
        try {
          await this.previewVoucher(payload);
          this.setData({ scanning: false });
        } catch (error) {
          this.setData({ scanning: false, errorMessage: error.message || "核销失败" });
        }
      },
      fail: (error) => {
        this.setData({ scanning: false });
        if (!String(error.errMsg || "").includes("cancel")) this.setData({errorMessage:"扫码未完成，请重新打开领取码再扫，或输入备用核销码查询。"});
      }
    });
  }
});
