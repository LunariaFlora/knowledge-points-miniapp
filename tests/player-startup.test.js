const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync('微信小程序/pages/player/player.js', 'utf8');
const video = {id:4, media_url:'/original.mp4', playback_url:'/mobile.mp4', duration_seconds:600,
  resume_position_seconds:23, playerContext:{userId:7,speedEnabled:false,brandName:'品牌'}};
function setup(cached=null) {
  let page, resolve, reject, snapshots=0, pauses=0, plays=0;
  const requests=[], timers=new Map();let timerId=0;
  const response = new Promise((a,b)=>{resolve=a;reject=b;});
  const api = {getCachedSnapshot:()=>cached, markSnapshotStale(){}, request:(path,options)=>{
    requests.push({path,options});
    return path.startsWith('/api/videos/') ? response : Promise.resolve({sessionToken:'watch-token',speedEnabled:false});
  }, snapshot:async()=>{
    snapshots++; return {user:{id:7},mobileConfig:{brandName:'旧后端'},videos:[]};
  }};
  vm.runInNewContext(code,{getApp:()=>({assetUrl:x=>x}),wx:{nextTick:callback=>callback(),createVideoContext:()=>({play(){plays++;},pause(){pauses++;},playbackRate(){}})},
    require:p=>p.endsWith('/reading-mode')?{register:x=>page=x}:p.endsWith('/api')?api:
      p.endsWith('/share')?{}:{save(){},read:id=>{assert.equal(id,7);return {};},merge:v=>({...v}),time:String},
    setTimeout:(callback,ms)=>{timers.set(++timerId,{callback,ms});return timerId;},clearTimeout:id=>timers.delete(id)});
  page.data=JSON.parse(JSON.stringify(page.data));page.setData=(p,callback)=>{Object.assign(page.data,p);if(callback)callback();};page.videoId=4;page.generation=0;
  return {page,resolve,reject,requests,fire:ms=>{for(const [id,timer] of [...timers])if(timer.ms===ms){timers.delete(id);timer.callback();}},plays:()=>plays,pauses:()=>pauses,snapshots:()=>snapshots};
}
(async()=>{
  let t=setup(), pending=t.page.loadVideo();
  assert.equal(t.snapshots(),0,'cold open must request the single video first');
  t.resolve(video);await pending;
  assert.equal(t.snapshots(),0,'full snapshot must not be required to play');
  assert.equal(t.page.data.videoUrl,'/mobile.mp4');assert.equal(t.page.data.resumePosition,23);
  assert.equal(t.page.userId,7);assert.equal(t.page.data.brandName,'品牌');
  const cached={user:{id:7},mobileConfig:{},videos:[{...video,playback_url:'/cached.mp4'}]};
  t=setup(cached);pending=t.page.loadVideo();
  assert.equal(t.page.data.loading,false,'warm open renders before network completes');
  assert.equal(t.page.data.videoUrl,'/cached.mp4');
  t.page.started=true;t.page.position=50;t.resolve({...video,resume_position_seconds:99});await pending;
  assert.equal(t.page.position,50,'late response must not seek an active video');
  assert.equal(t.page.data.videoUrl,'/cached.mp4','late response must not restart media');
  t=setup();pending=t.page.loadVideo();t.page.destroyed=true;t.resolve(video);await pending;
  assert.equal(t.page.data.videoUrl,'','unloaded page must not update');
  t=setup();pending=t.page.loadVideo();t.resolve({...video,playerContext:undefined});await pending;
  assert.equal(t.snapshots(),1,'old backend remains usable');assert.equal(t.page.data.videoUrl,'/mobile.mp4');
  t=setup(cached);pending=t.page.loadVideo();t.reject(new Error('offline'));await pending;
  assert.equal(t.page.data.videoUrl,'/cached.mp4','transient metadata error preserves cached playback');
  t=setup(cached);pending=t.page.loadVideo();t.reject(Object.assign(new Error('已下架'),{statusCode:404}));await pending;
  assert.equal(t.page.data.videoUrl,'','withdrawn video cannot stay visible through cache');
  t=setup();t.page.visible=true;t.page.handleWaiting();
  assert.equal(t.page.data.buffering,false,'metadata preload before play is not buffering playback');
  t.page.data.isPlaying=true;t.page.handleWaiting();assert.equal(t.page.data.buffering,true);
  t.page.stopPlayback();assert.equal(t.page.data.buffering,false,'pause/end must clear buffering');
  t.page.handleWaiting();assert.equal(t.page.data.buffering,false,'late waiting after pause is ignored');
  t.page.visible=false;t.page.data.isPlaying=true;t.page.handleWaiting();assert.equal(t.page.data.buffering,false,'hidden page cannot show buffering');
  assert.match(fs.readFileSync('微信小程序/pages/player/player.wxml','utf8'),/autoplay="\{\{true\}\}"/);
  t=setup();t.page.visible=true;pending=t.page.loadVideo();t.resolve(video);await pending;
  assert.equal(t.page.data.startingPlayback,true,'opening a source must show preparation until frames arrive');
  assert.equal(t.plays(),1,'the rendered player receives one explicit autoplay request');
  t.page.onReady();t.page.requestAutoplay();assert.equal(t.plays(),1,'ready and metadata refresh must not repeat autoplay');
  t.fire(12000);assert.equal(t.page.data.playbackSlow,true,'slow startup offers recovery without restarting the video');
  await Promise.all([t.page.handlePlay(),t.page.handlePlay()]);
  assert.equal(t.requests.filter(r=>r.path==='/api/watch/sessions').length,1,'duplicate native play events must not create duplicate sessions');
  assert.equal(t.page.sessionToken,'watch-token');
  await t.page.handleTimeUpdate({detail:{currentTime:24}});
  assert.equal(t.page.data.startingPlayback,false);assert.equal(t.page.data.playbackSlow,false);
  t.page.handleWaiting();assert.equal(t.page.data.buffering,true);
  t.page.handlePause();t.fire(12000);
  t.page.requestAutoplay();assert.equal(t.plays(),1,'manual pause must not restart through autoplay');
  assert.equal(t.page.sessionToken,'');assert.equal(t.page.data.buffering,false);assert.equal(t.page.data.playbackSlow,false);
  await t.page.handlePlay();
  assert.equal(t.requests.filter(r=>r.path==='/api/watch/sessions').length,2,'explicit resume starts a fresh watch session');
  t.page.onHide();await t.page.handlePlay();
  assert.equal(t.requests.filter(r=>r.path==='/api/watch/sessions').length,2,'hidden autoplay must not begin a watch session');
  assert.ok(t.pauses()>0);assert.equal(t.page.data.isPlaying,false);
  t=setup();t.page.visible=true;pending=t.page.loadVideo();t.resolve(video);await pending;
  const playing=t.page.handlePlay();t.page.handlePause();await playing;
  assert.equal(t.page.sessionToken,'','late session response cannot revive paused playback');
  t.page.handleVideoError();assert.equal(t.page.data.videoUrl,'/original.mp4','first media error falls back to preserved source');t.page.handleVideoError();t.fire(12000);
  assert.ok(t.page.data.errorMessage);assert.equal(t.page.data.startingPlayback,false);assert.equal(t.page.data.playbackSlow,false);
  t=setup();t.page.visible=true;t.page.handlePause();pending=t.page.loadVideo();t.resolve(video);await pending;
  assert.equal(t.plays(),0,'manual pause during initial load must also cancel delayed autoplay');
  assert.equal(t.page.data.startingPlayback,false,'a cancelled start must not leave an endless preparation spinner');
  t=setup();t.page.visible=true;pending=t.page.loadVideo();t.resolve(video);await pending;await t.page.handlePlay();
  t.page.position=70;t.page.handleVideoError();assert.equal(t.page.data.videoUrl,'/original.mp4');assert.equal(t.page.data.resumePosition,70);
  t.page.applyVideo(video);assert.equal(t.page.position,70,'late metadata cannot rewind fallback playback');assert.equal(t.page.data.videoUrl,'/original.mp4');
  t.page.handleVideoError();t.fire(12000);
  assert.equal(t.page.data.isPlaying,false);assert.equal(t.page.sessionToken,'');
  assert.equal(t.page.data.startingPlayback,false);assert.equal(t.page.data.playbackSlow,false);
  console.log('PASS: cold single-request startup, warm immediate render, correct account/bookmark, no late seek/source swap, unload, old backend, offline, withdrawn video');
})().catch(e=>{console.error(e);process.exitCode=1;});
