const markdown=require('../../utils/markdown');
const api=require('../../utils/api');
const share=require("../../utils/share");
require("../../utils/reading-mode").register({data:{rules:'',rulesHtml:'',errorMessage:''},onLoad(){share.enableMenu();},async onShow(){try{const data=await api.snapshot({force:true});this.setData({rules:data.mobileConfig.activityRules || '',rulesHtml:markdown.render(data.mobileConfig.activityRules || ''),errorMessage:''});}catch(error){this.setData({errorMessage:error.message});}},onShareAppMessage(){return share.build();}});
