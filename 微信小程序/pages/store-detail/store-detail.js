const app=getApp();
const api=require('../../utils/api');
const navigation=require('../../utils/store-navigation');
require("../../utils/reading-mode").register({
 data:{store:null,errorMessage:'',selected:false,navigating:false,selecting:false},
 async onLoad(options){this.storeId=Number(options.id);try{const data=await api.snapshot({force:true,storeId:app.globalData.selectedStoreId || 0});const store=(data.stores || []).find(s=>s.id===this.storeId);if(!store)throw new Error('门店不存在或已停用');store.photos=(store.image_urls || []).map(url=>app.assetUrl(url));this.setData({store,selected:data.selectedStoreId===store.id});}catch(error){this.setData({errorMessage:error.message});}},

 previewPhoto(event){wx.previewImage({current:event.currentTarget.dataset.url,urls:this.data.store.photos});},
 callStore(){const phone=this.data.store.contact_phone;if(phone)wx.makePhoneCall({phoneNumber:phone});},
 copyAddress(){if(this.data.store.address)wx.setClipboardData({data:this.data.store.address});},
 async navigate(){if(this.data.navigating || !this.data.store)return;this.setData({navigating:true});try{await navigation.navigate(this.data.store);}finally{this.setData({navigating:false});}},
 async selectStore(){if(this.data.selecting)return;this.setData({selecting:true});try{const data=await api.snapshot({force:true,storeId:this.storeId});app.globalData.selectedStoreId=data.selectedStoreId;this.setData({selected:true});wx.showToast({title:'已选择该门店',icon:'success'});const pages=getCurrentPages();wx.navigateBack({delta:pages.length>2 && pages[pages.length-2].route==='pages/stores/stores'?2:1});}catch(error){this.setData({errorMessage:error.message});}finally{this.setData({selecting:false});}}
});
