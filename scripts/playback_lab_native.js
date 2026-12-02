// Purpose-built WeChat developer-tool automation. Uses an isolated API only.
const fs=require('fs');
const path=require('path');
const sdkRoot=process.env.MINIPROGRAM_AUTOMATOR_ROOT || path.resolve('logs/mini-qa/node_modules/miniprogram-automator');
const C=require(path.join(sdkRoot,'out/Connection')).default;
const M=require(path.join(sdkRoot,'out/MiniProgram')).default;
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const destination=process.argv[2] || 'storage/playback-lab/20260910/native-results.jsonl';
let mini,backedUp=false;
(async()=>{
 const health=await fetch('http://127.0.0.1:8878/api/health',{signal:AbortSignal.timeout(3000)});
 if(!health.ok)throw new Error('Isolated test API is not ready; application state unchanged');
 mini=new M(await C.create('ws://127.0.0.1:9420'));
 await mini.reLaunch('/pages/home/home');
 await mini.evaluate(()=>{
  const app=getApp();
  if(app.__playbackLabBackup)throw new Error('Previous lab state has not been restored');
  app.__playbackLabBackup={apiBase:app.globalData.apiBase,userToken:app.globalData.userToken,snapshotCache:app.globalData.snapshotCache,
   readingMode:wx.getStorageSync('readingMode'),history:wx.getStorageSync('watch-history-v1:1')};
  app.globalData.apiBase='http://127.0.0.1:8878';app.globalData.userToken='';app.globalData.snapshotCache=null;
 });backedUp=true;
 for(const mode of (process.env.LAB_MODES||'standard,care').split(','))for(const id of (process.env.LAB_IDS||'900001,900002,900003').split(',').map(Number)){
  await mini.reLaunch('/pages/home/home');
  await mini.callWxMethod('setStorageSync','readingMode',mode);
  // Clear local bookmark only; server progress may still cause resume.
  await mini.evaluate(id=>{const key='watch-history-v1:1',records=wx.getStorageSync(key)||{};delete records[id];wx.setStorageSync(key,records);},id);
  const page=await mini.navigateTo('/pages/player/player?id='+id);
  let state,firstObservedProgressAt=null;
  const deadline=Date.now()+45000;
  for(;Date.now()<deadline;){
   await wait(500);
   state=await mini.evaluate(()=>{const p=getCurrentPages().slice(-1)[0];return {position:p.position,playing:p.data.isPlaying,buffering:p.data.buffering,starting:p.data.startingPlayback,error:p.data.errorMessage,limit:p.data.limitMessage,openedAt:p.openedAt,lastFrameAt:p.lastFrameAt||null};});
   if(state.lastFrameAt&&!firstObservedProgressAt)firstObservedProgressAt=Date.now();
   if(state.error||state.limit||(state.position>5&&state.playing&&!state.starting&&!state.buffering))break;
  }
  const result={id,mode,state,firstObservedProgressSeconds:firstObservedProgressAt?(firstObservedProgressAt-state.openedAt)/1000:null,startupPassed:!!(firstObservedProgressAt&&state.playing&&!state.starting&&!state.buffering&&!state.error),observedAt:new Date().toISOString(),metric:'polling upper bound for native timeupdate, not screen first-frame timing; server progress may resume'};
  await mini.screenshot({path:path.resolve(path.dirname(destination),`native-start-${mode}-${id}.png`)});
  if(state.playing){
   await mini.evaluate(()=>getCurrentPages().slice(-1)[0].context.pause());await wait(500);
   result.pause=await mini.evaluate(()=>{const p=getCurrentPages().slice(-1)[0];return {playing:p.data.isPlaying,buffering:p.data.buffering};});
   const seekStarted=Date.now();
   await mini.evaluate(()=>{const p=getCurrentPages().slice(-1)[0];p.context.seek(2400);p.context.play();});
   for(let i=0;i<20;i++){
    await wait(500);result.seek=await mini.evaluate(()=>{const p=getCurrentPages().slice(-1)[0];return {position:p.position,playing:p.data.isPlaying,buffering:p.data.buffering,error:p.data.errorMessage};});
    if(result.seek.position>2401&&!result.seek.buffering||result.seek.error)break;
   }
   result.seekSeconds=(Date.now()-seekStarted)/1000;
  }
  await mini.screenshot({path:path.resolve(path.dirname(destination),`native-${mode}-${id}.png`)});
  fs.appendFileSync(destination,JSON.stringify(result)+'\n');console.log(JSON.stringify(result));
 }
})().catch(error=>{console.error(error.stack);process.exitCode=1;}).finally(async()=>{
 if(mini){
  try{if(backedUp){
   await mini.reLaunch('/pages/home/home');await wait(500);
   await mini.evaluate(()=>{const app=getApp(),old=app.__playbackLabBackup;if(!old)return;
    Object.assign(app.globalData,{apiBase:old.apiBase,userToken:old.userToken,snapshotCache:old.snapshotCache});
    if(old.readingMode)wx.setStorageSync('readingMode',old.readingMode);else wx.removeStorageSync('readingMode');
    if(old.history)wx.setStorageSync('watch-history-v1:1',old.history);else wx.removeStorageSync('watch-history-v1:1');
    delete app.__playbackLabBackup;
   });await mini.reLaunch('/pages/home/home');
  }}finally{mini.disconnect();}
 }
});
