const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {parseSubtitles} = require('../admin/subtitles');
const storage = new Map();
global.wx = { getStorageSync:k=>storage.get(k), setStorageSync:(k,v)=>storage.set(k,v) };
const history = require('../微信小程序/utils/watch-history');
history.save(1,4,120,false); assert.equal(history.read(2)[4],undefined);
assert.equal(history.merge({id:4,last_watched_at:null},history.read(1)).resume_position_seconds,120);
assert.equal(history.time(75.8),'01:15');
assert.equal(parseSubtitles('1\n00:00:01,000 --> 00:00:02,500\n氢氧知识')[0].end,2.5);
assert.equal(parseSubtitles('WEBVTT\n\n00:01.000 --> 00:02.000\n<i>字幕</i>')[0].text,'字幕');
assert.throws(()=>parseSubtitles('1\n00:00:03,000 --> 00:00:02,000\n错'));
let page, now=10000, calls=[], timers=[];
const snapshot={user:{id:1},mobileConfig:{},videos:[{id:4,title:'视频',duration_seconds:600,total_points:20,media_url:'/media/test.mp4',user_valid_seconds:30,user_rewarded_points:1,subtitleCues:[],rewardProgress:{intervalSeconds:30,points:1,cycleSeconds:0,earnedPoints:1,totalPoints:20}}]};
const api={getCachedSnapshot:()=>snapshot,request:async(path,options)=>{calls.push({path,options});if(path.endsWith('/sessions'))return {sessionToken:'token'}; if(path.endsWith('/heartbeat'))return {validSeconds:35,awardedPoints:0,rewardProgress:{intervalSeconds:60,points:2,cycleSeconds:5,earnedPoints:1,totalPoints:19}}; return snapshot.videos[0];},markSnapshotStale:()=>{}};
const context={Page:p=>page=p,getApp:()=>({assetUrl:x=>x}),require:p=>p.endsWith('/reading-mode')?{register:p=>page=p}:p.endsWith('/topic-order')?require('../微信小程序/utils/topic-order'):p.endsWith('/api')?api:p.endsWith('/share')?{enableMenu(){},build(){}}:history,wx:{...wx,showToast(){},createVideoContext:()=>({pause(){},seek(){},playbackRate(){}})},Date:class extends Date{static now(){return now;}},setTimeout:f=>{timers.push(f);return timers.length;},clearTimeout(){}};
vm.runInNewContext(fs.readFileSync('微信小程序/pages/player/player.js','utf8'),context);
page.data=JSON.parse(JSON.stringify(page.data));page.setData=p=>Object.assign(page.data,p);page.videoId=4;page.userId=1;page.visible=true;page.generation=0;
(async()=>{
 page.applyVideo(snapshot.videos[0]); assert.equal(page.data.resumePosition,120); assert.equal(page.data.earnedPoints,1);
 timers.forEach(f=>f());assert.equal(page.data.resumeLabel,'');assert.equal(page.data.canRestart,true);
 const records=JSON.stringify(history.read(1));await page.savePosition();assert.equal(JSON.stringify(history.read(1)),records,'opening a page must not create history');
 await page.handlePlay();page.data.speed=2;now+=5000;
 await page.handleTimeUpdate({detail:{currentTime:130}});
 const beat=calls.find(c=>c.path.endsWith('/heartbeat'));assert.equal(beat.options.data.playbackRate,2);
 assert.equal(beat.options.data.positionSeconds,130);assert.equal(page.data.earnedPoints,1);
 assert.equal(page.data['video.rewardProgress'].intervalSeconds,60);assert.equal(page.data['video.total_points'],19);
 page.data.video.subtitleCues=[{start:130,end:140,text:'字幕时间轴验证'}];now+=1000;
 await page.handleTimeUpdate({detail:{currentTime:132}});assert.equal(page.data.subtitleText,'字幕时间轴验证');
 page.toggleSubtitles();assert.equal(page.data.subtitlesEnabled,false);
 page.data.video.subtitleCues=[];page.toggleSubtitles();assert.equal(page.data.subtitlesEnabled,false,'missing subtitles must not enable a non-working control');
 now+=500;await page.handleTimeUpdate({detail:{currentTime:140}});assert.equal(page.data.subtitleText,'');
 page.handleEnded();page.onUnload();assert.equal(history.read(1)[4].completed,true,'unload must preserve ended state');
 vm.runInNewContext(fs.readFileSync('微信小程序/pages/videos/videos.js','utf8'),{...context});
 page.data={categories:[{id:'all'},{id:'category-A'},{id:'category-B'},{id:'category-C'}],activeCategory:'all',videos:[{id:1,category:'A',resume_position_seconds:20,last_watched_at:'2026-09-06T01:00:00Z'},{id:2,category:'B',resume_position_seconds:30,last_watched_at:'2026-09-06T02:00:00Z'},{id:3,category:'A',completed:true,resume_position_seconds:100,last_watched_at:'2026-09-06T03:00:00Z'}]};
 page.setData=p=>Object.assign(page.data,p);page.applyFilter();assert.equal(page.data.filteredVideos[0].id,3);
 page.changeCategory({currentTarget:{dataset:{category:'category-A'}}});assert.deepEqual(Array.from(page.data.filteredVideos,v=>v.id),[3,1]);
 assert.deepEqual(Array.from(page.data.filteredVideos.filter(v=>v.isRecent),v=>v.id),[3,1]);
 page.data.videos=[
   {id:1,category:'A',completed:true,last_watched_at:'2026-09-06T06:00:00Z'},
   {id:2,category:'A',last_watched_at:'2026-09-06T04:00:00Z'},
   {id:3,category:'B',last_watched_at:'2026-09-06T01:00:00Z'},
   {id:4,category:'B',last_watched_at:'2026-09-06T05:00:00Z'},
   {id:5,category:'C',last_watched_at:'2026-09-06T03:00:00Z'},
   {id:6,category:'A',last_watched_at:null}];
 page.data.activeCategory='all';page.applyFilter();
 assert.deepEqual(Array.from(page.data.filteredVideos,v=>v.id),[1,4,2,6,5,3]);
 assert.deepEqual(Array.from(page.data.filteredVideos.filter(v=>v.isRecent),v=>v.id),[1,4,2]);
 page.data.activeCategory='category-A';page.applyFilter();assert.deepEqual(Array.from(page.data.filteredVideos,v=>v.id),[1,2,6]);
 page.data.activeCategory='category-C';page.applyFilter();assert.equal(page.data.filteredVideos[0].isRecent,false,'a category must not promote the fourth-most-recent video');
 page.data.videos[4].last_watched_at='2026-09-06T07:00:00Z';page.data.activeCategory='all';page.applyFilter();
 assert.deepEqual(Array.from(page.data.filteredVideos,v=>v.id),[5,1,4,6,3,2]);
 assert.equal(page.data.filteredVideos.at(-1).isRecent,false,'the displaced video returns to upload order');
 let home, refreshStopped=false, homeRequests=[];
 const homeSnapshot={user:{id:1,profile_completed:true},gifts:[],mobileConfig:{homeBackgroundUrl:'/media/uploads/old.jpg'}};
 const homeApi={getCachedSnapshot:()=>homeSnapshot,snapshot:async options=>{homeRequests.push(options);return homeSnapshot;}};
 vm.runInNewContext(fs.readFileSync('微信小程序/pages/home/home.js','utf8'),{Page:p=>home=p,getApp:()=>({assetUrl:x=>x,globalData:{}}),require:p=>p.endsWith('/reading-mode')?{register:p=>home=p}:p.endsWith('/api')?homeApi:{enableMenu(){}},setTimeout:()=>1,clearTimeout(){},wx:{stopPullDownRefresh(){refreshStopped=true;}}});
 home.data={...home.data};home.setData=p=>Object.assign(home.data,p);
 await home.onShow();assert.equal(home.data.homeBannerImage,'/media/uploads/old.jpg');
 homeSnapshot.mobileConfig.homeBackgroundUrl='/media/uploads/new.jpg';await home.onShow();
 assert.equal(homeRequests.at(-1).force,true);assert.equal(home.data.homeBannerImage,'/media/uploads/new.jpg');
 await home.onPullDownRefresh();assert.equal(refreshStopped,true);
 console.log('PASS: account isolation, resume, transient hint, live reward state, subtitle timeline/toggle, real-speed heartbeat, ended state, recent/filter ordering');
 console.log('PASS: home image refresh on return and pull-down');
})().catch(e=>{console.error(e);process.exitCode=1});
