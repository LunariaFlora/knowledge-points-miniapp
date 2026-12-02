const app = getApp();
const api = require('../../utils/api');
const share = require("../../utils/share");
const history = require('../../utils/watch-history');
require("../../utils/reading-mode").register({
  data: { speedEnabled: false, limitMessage: "", loading: true, startingPlayback: false, playbackSlow: false, buffering: false, errorMessage: '', brandName: '', video: {}, videoUrl: '', coverUrl: '', resumePosition: 0, resumeLabel: '', earnedPoints: 0, speed: 1, subtitlesEnabled: true, subtitleText: '', isPlaying: false },
  onLoad(options) {
    share.enableMenu(); this.videoId = Number(options.id); this.visible = true; this.position = 0; this.generation = 0;
    this.openedAt = Date.now(); this.loadVideo();
  },
  onReady() { if (!this.context) this.context = wx.createVideoContext('knowledge-video', this); this.requestAutoplay(); },
  onShow() { this.visible = true; if (this.videoId && this.data.videoUrl) this.refreshQuiz(); },
  onHide() { this.autoplayCancelled = true; this.stopPlayback(); this.visible = false; if (this.context) this.context.pause(); },
  onUnload() { this.stopPlayback(); this.visible = false; this.destroyed = true; clearTimeout(this.resumeTimer); },
  async loadVideo() {
    this.setData({ errorMessage: '' });
    try {
      const snapshot = api.getCachedSnapshot();
      if (snapshot) {
        this.applyPlayerContext({ userId: snapshot.user.id, ...snapshot.mobileConfig });
        const cached = (snapshot.videos || []).find(v => Number(v.id) === this.videoId);
        if (cached) this.applyVideo(cached);
      }
      const video = await api.request(`/api/videos/${this.videoId}`);
      if (this.destroyed) return;
      if (video.playerContext) this.applyPlayerContext(video.playerContext);
      else if (!this.userId) {
        // Compatibility with an older backend during a rolling deployment.
        const fallback = await api.snapshot();
        if (this.destroyed) return;
        this.applyPlayerContext({ userId: fallback.user.id, ...fallback.mobileConfig });
      }
      this.applyVideo(video);
    } catch (error) {
      if (!this.destroyed && (!this.data.videoUrl || error.statusCode === 404)) { this.stopPlayback(); this.setData({ loading: false, videoUrl: '', errorMessage: error.message || '视频加载失败，请重试' }); }
    }
  },
  applyPlayerContext(context) {
    this.userId = context.userId;
    this.setData({ speedEnabled: !!context.speedEnabled, brandName: context.brandName || '' });
  },
  applyVideo(source) {
    const video = history.merge(source, history.read(this.userId));
    video.displayTags = String(video.tags || '').split(/[,，]/).map(t => t.trim()).filter(Boolean);
    video.subtitleCues = source.subtitleCues || [];
    const position = video.completed ? 0 : Math.min(Number(video.resume_position_seconds) || 0, video.duration_seconds);
    const patch = { video, videoUrl: this.started || this.sourceFallbackAttempted ? this.data.videoUrl : app.assetUrl(video.playback_url || video.media_url), coverUrl: app.assetUrl(video.cover_url), loading: false };
    if (!this.started && !this.sourceFallbackAttempted) {
      this.position = position;
      Object.assign(patch, { resumePosition: position, canRestart: position > 0, resumeLabel: !this.resumeHintExpired && position > 0 ? `接着上次 ${history.time(position)} 观看` : '' });
    }
    if (!this.started) patch.earnedPoints = Number(video.rewardProgress ? video.rewardProgress.earnedPoints : video.user_rewarded_points) || 0;
    const newSource = patch.videoUrl && patch.videoUrl !== this.data.videoUrl;
    if (newSource && this.visible && !this.autoplayCancelled) patch.startingPlayback = true;
    this.setData(patch, () => { if (newSource) this.requestAutoplay(); });
    if (patch.startingPlayback) this.armPlaybackWait();
    if (patch.resumeLabel && !this.resumeTimer) this.resumeTimer = setTimeout(() => { this.resumeHintExpired = true; if (!this.destroyed) this.setData({ resumeLabel: '' }); }, 4000);
  },
  async refreshQuiz() {
    try {const state=await api.request(`/api/videos/${this.videoId}/quiz`);if(!this.destroyed)this.setData({'video.quizState':state,earnedPoints:state.rewardProgress.earnedPoints});} catch(error) { /* Playback remains available if quiz refresh fails. */ }
  },
  openQuiz() { this.autoplayCancelled=true;if(this.context)this.context.pause();this.stopPlayback();wx.navigateTo({url:`/pages/quiz/quiz?id=${this.videoId}`}); },
  dismissResumeHint() { clearTimeout(this.resumeTimer); this.resumeHintExpired = true; this.setData({ resumeLabel: '' }); },
  requestAutoplay() {
    const source = this.data.videoUrl;
    if (!source || this.started || this.autoplayCancelled || !this.visible || this.destroyed || this.autoplayRequestedUrl === source) return;
    wx.nextTick(() => {
      if (this.started || this.autoplayCancelled || !this.visible || this.destroyed || this.data.videoUrl !== source || this.autoplayRequestedUrl === source) return;
      this.autoplayRequestedUrl = source;
      if (!this.context) this.context = wx.createVideoContext('knowledge-video', this);
      this.context.play();
    });
  },
  armPlaybackWait() {
    if (this.playbackWaitTimer || this.data.playbackSlow) return;
    this.playbackWaitTimer = setTimeout(() => {
      this.playbackWaitTimer = null;
      if (!this.destroyed && this.visible && (this.data.startingPlayback || this.data.buffering)) this.setData({ playbackSlow: true });
    }, 12000);
  },
  clearPlaybackWait() { clearTimeout(this.playbackWaitTimer); this.playbackWaitTimer = null; },
  continuePlayback() {
    if (!this.visible || this.destroyed || !this.data.videoUrl) return;
    if (!this.context) this.context = wx.createVideoContext('knowledge-video', this);
    this.context.play();
  },
  async handlePlay() {
    if (!this.visible || this.destroyed) { if (this.context) this.context.pause(); return; }
    if (!this.context) this.context = wx.createVideoContext('knowledge-video', this);
    if (this.data.isPlaying) return;
    this.dismissResumeHint(); this.started = true; this.completed = false; this.setData({ isPlaying: true, buffering: false });
    const generation = ++this.generation;
    try {
      if (this.savePromise) await this.savePromise;
      const result = await api.request('/api/watch/sessions', { method: 'POST', data: { videoId: this.videoId, positionSeconds: this.position } });
      if (generation !== this.generation || !this.visible || this.destroyed) return;
      this.setData({speedEnabled:!!result.speedEnabled});
      if (!result.speedEnabled && this.data.speed !== 1) {this.context.playbackRate(1);this.setData({speed:1});}
      this.sessionToken = result.sessionToken; this.lastBeatAt = Date.now(); this.lastSaveAt = Date.now();
      this.savePosition();
    } catch (error) { if (!this.destroyed && this.visible && generation === this.generation) {this.context.pause();this.stopPlayback();this.setData({limitMessage:error.message || '暂时无法开始学习'});} }
  },
  stopPlayback(ended = false) {
    this.generation += 1;
    this.completed = ended || !!this.completed;
    this.savePosition(this.completed);
    this.lastSessionToken = this.sessionToken || this.lastSessionToken;
    this.clearPlaybackWait();
    this.sessionToken = ''; if(!this.destroyed)this.setData({ isPlaying: false, buffering: false, startingPlayback: false, playbackSlow: false });
  },
  handlePause() { this.autoplayCancelled = true; this.dismissResumeHint(); this.stopPlayback(); },
  async handleEnded() {
    const wasVisible=this.visible;this.completed=true;this.ending=true;
    this.position = Number(this.data.video.duration_seconds);
    history.save(this.userId,this.videoId,this.position,true);api.markSnapshotStale();
    this.setData({isPlaying:false});
    try {
      if(this.beatRequest) await this.beatRequest.catch(()=>{});
      const token=this.sessionToken || this.lastSessionToken;
      if(token && wasVisible && this.data.video.quizState && this.data.video.quizState.enabled){
        const result=await api.request('/api/watch/heartbeat',{method:'POST',data:{sessionToken:token,requestId:`${token}:ended`,positionSeconds:this.position,playing:true,pageVisible:true,playbackRate:this.data.speed,ended:true}});
        if(!this.destroyed && result.quizState)this.setData({'video.quizState':result.quizState,earnedPoints:result.rewardProgress.earnedPoints});
      }
    } catch(error) { /* Preserve playback completion even if the final sync needs a later refresh. */ }
    this.ending=false;this.stopPlayback(true);
  },
  savePosition(ended = false, rebase = false) {
    if (!this.started) return Promise.resolve();
    history.save(this.userId, this.videoId, this.position, ended || !!this.completed);
    api.markSnapshotStale();
    if(this.ending && ended)return Promise.resolve();
    const token = this.sessionToken || this.lastSessionToken;
    if (!token) return Promise.resolve();
    const body = { sessionToken: token, positionSeconds: this.position, ended: ended || !!this.completed, rebase };
    // Serialize saves so delayed requests cannot replace a newer bookmark.
    this.savePromise = (this.savePromise || Promise.resolve()).catch(() => {}).then(() => api.request('/api/watch/position', { method: 'POST', data: body })).catch(() => {});
    return this.savePromise;
  },
  async handleTimeUpdate(event) {
    const now = Date.now(), position = Number(event.detail.currentTime) || 0;
    const jump = this.lastFrameAt && Math.abs(position-this.position) > (now-this.lastFrameAt)/1000*this.data.speed+2;
    this.position = position; this.lastFrameAt = now;
    const cue = (this.data.video.subtitleCues || []).filter(c => c.start <= position && position < c.end).map(c => c.text).join('\n');
    if (this.data.isPlaying && this.visible) {
      this.clearPlaybackWait();
      if (cue !== this.data.subtitleText || this.data.buffering || this.data.startingPlayback || this.data.playbackSlow) this.setData({ subtitleText: cue, buffering: false, startingPlayback: false, playbackSlow: false });
    }
    if (jump) { this.dismissResumeHint(); this.lastBeatAt = now; await this.savePosition(false, true); return; }
    if (!this.sessionToken || !this.data.isPlaying || !this.visible || this.beatPending) return;
    if (now-this.lastSaveAt >= 5000) { this.lastSaveAt = now; this.savePosition(); }
    if (now-this.lastBeatAt < 5000) return;
    this.lastBeatAt = now; this.beatPending = true;
    const token = this.sessionToken;
    try {
      this.beatRequest = api.request('/api/watch/heartbeat', { method: 'POST', data: { sessionToken: token, requestId: `${token}:${now}`, positionSeconds: position, playing: true, pageVisible: true, playbackRate: this.data.speed } });
      const result = await this.beatRequest;
      if (this.destroyed || token !== this.sessionToken) return;
      if (result.rewardProgress) this.setData({ earnedPoints: result.rewardProgress.earnedPoints, 'video.total_points': result.rewardProgress.totalPoints, 'video.rewardProgress': result.rewardProgress });
      else this.setData({ earnedPoints: this.data.earnedPoints + Number(result.awardedPoints || 0) });
      api.markSnapshotStale();
      if(result.quizState)this.setData({'video.quizState':result.quizState});
      if(result.dailyLimitReached)this.setData({limitMessage:'今天可奖励的2小时已用完，继续观看不再增加积分，请适当休息。'});
    } catch (error) {
      if (!this.destroyed && error.code === 'WATCH_ATTENTION_REQUIRED') {
        this.context.pause(); this.stopPlayback();
        if (!this.attentionPrompt) {
          this.attentionPrompt = true;
          wx.showModal({title:'还在观看吗？',content:'已连续学习10分钟，可以休息一下，也可以继续观看。',confirmText:'继续学习',cancelText:'休息一下',
            success: async result => {
              if (!result.confirm) return;
              try {await api.request('/api/watch/attention/confirm',{method:'POST',data:{challenge:error.challenge}});if(!this.destroyed && this.visible)this.context.play();}
              catch(failure){if(!this.destroyed)this.setData({limitMessage:failure.message});}
            },complete:()=>{this.attentionPrompt=false;}});
        }
        return;
      }
      if (!this.destroyed && ['DAILY_WATCH_LIMIT' ,'WATCH_SESSION_INVALID','WATCH_SPEED_DISABLED'].includes(error.code)) {this.context.pause();this.stopPlayback();this.setData({limitMessage:error.message});}
      if (!this.destroyed && error.code !== 'WATCH_HEARTBEAT_REJECTED') wx.showToast({ title: error.message || '积分同步失败', icon: 'none' });
    } finally { this.beatPending = false; }
  },
  chooseSpeed() {
    if (!this.data.speedEnabled) return;
    this.dismissResumeHint();
    wx.showActionSheet({ itemList: ['1.0 倍速','1.25 倍速','1.5 倍速','2.0 倍速'], success: result => {
      const speed = [1,1.25,1.5,2][result.tapIndex];
      if (!this.context) this.context = wx.createVideoContext('knowledge-video', this);
      this.context.playbackRate(speed); this.setData({ speed }); this.lastBeatAt = Date.now(); this.savePosition(false,true);
    } });
  },
  toggleSubtitles() { if (!(this.data.video.subtitleCues || []).length) return; this.dismissResumeHint(); this.setData({ subtitlesEnabled: !this.data.subtitlesEnabled }); },
  handleFullscreen(event) { this.dismissResumeHint(); this.setData({ fullScreen: !!event.detail.fullScreen, controlsVisible: true }); },
  handleControls(event) { this.dismissResumeHint(); this.setData({ controlsVisible: !!event.detail.show }); },
  restart() { this.dismissResumeHint(); this.position = 0; this.completed = false; this.context.seek(0); this.setData({ resumeLabel: '', canRestart: false }); this.lastBeatAt = Date.now(); this.savePosition(false,true); },
  handleWaiting() { if (this.visible && (this.data.isPlaying || this.data.startingPlayback)) { this.setData({ buffering: true }); this.armPlaybackWait(); } },
  handleVideoError(event) {
    if (this.destroyed) return;
    // Ignore an error from the detached previous source after changing URLs.
    if (event && event.currentTarget && event.currentTarget.dataset.source && event.currentTarget.dataset.source !== this.data.videoUrl) return;
    const original = app.assetUrl(this.data.video.media_url || '');
    const autoplay = this.visible && !this.autoplayCancelled;
    this.stopPlayback();
    if (!this.sourceFallbackAttempted && original && original !== this.data.videoUrl) {
      this.sourceFallbackAttempted = true; this.started = false;
      this.autoplayRequestedUrl = ''; this.lastFrameAt = 0;
      this.setData({videoUrl:original,resumePosition:this.position || 0,errorMessage:'',startingPlayback:autoplay},()=>{if(autoplay)this.requestAutoplay();});
      if(autoplay)this.armPlaybackWait();
      return;
    }
    this.setData({ errorMessage: '视频暂时无法播放，请检查网络后重试' });
  },
  retry() { this.stopPlayback(); this.started = false; this.sourceFallbackAttempted = false; this.autoplayCancelled = false; this.autoplayRequestedUrl = ''; this.lastFrameAt = 0; this.setData({ loading: true, videoUrl: '', errorMessage: '' }); this.loadVideo(); },
  onShareAppMessage() { return share.build(); }
});
