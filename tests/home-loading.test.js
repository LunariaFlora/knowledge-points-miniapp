const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const script=fs.readFileSync('微信小程序/pages/home/home.js','utf8');
function make(){
 let page,resolve,reject,now=0,next=1;const timers=new Map();
 const response=new Promise((a,b)=>{resolve=a;reject=b;});
 const api={getCachedSnapshot:()=>null,snapshot:()=>response};
 vm.runInNewContext(script,{getApp:()=>({assetUrl:x=>x}),require:p=>p.endsWith('/reading-mode')?{register:p=>page=p}:p.endsWith('/api')?api:{enableMenu(){}},wx:{},
   setTimeout:(fn,delay)=>{const id=next++;timers.set(id,{fn,due:now+delay});return id;},clearTimeout:id=>timers.delete(id)});
 page.data=JSON.parse(JSON.stringify(page.data));page.setData=p=>Object.assign(page.data,p);page.onLoad();
 return {page,resolve,reject,advance(ms){now+=ms;for(const [id,t] of timers){if(t.due<=now){timers.delete(id);t.fn();}}}};
}
(async()=>{
 let t=make(),pending=t.page.load();t.reject(new Error('network'));await pending;
 t.advance(9999);assert.equal(t.page.data.showLoadFallback,false,'fast failure must not flash fallback');
 t.advance(1);assert.equal(t.page.data.showLoadFallback,true,'failure appears after ten seconds');
 t=make();pending=t.page.load();t.resolve({user:{id:1},gifts:[],mobileConfig:{homeBackgroundUrl:'/banner.jpg'}});await pending;
 assert.equal(t.page.data.hasContent,true);assert.equal(t.page.data.isBannerReady,false);
 t.advance(9999);assert.equal(t.page.data.showLoadFallback,false);
 t.page.bannerLoad();t.advance(1);assert.equal(!t.page.data.isBannerReady&&t.page.data.showLoadFallback,false,'success must not be replaced by fallback');
 t.page.bannerError();t.page.startLoadFeedback();t.advance(9999);assert.equal(t.page.data.showLoadFallback,false);t.advance(1);assert.equal(t.page.data.showLoadFallback,true);
 t=make();pending=t.page.load();t.page.onUnload();t.resolve({user:{id:1},gifts:[]});await pending;t.advance(10000);
 assert.equal(t.page.data.hasContent,false);assert.equal(t.page.data.showLoadFallback,false);
 console.log('PASS: no fallback before 10s, delayed failure, successful image stays visible, retry resets deadline, unload cancels updates');
})().catch(e=>{console.error(e);process.exitCode=1;});
