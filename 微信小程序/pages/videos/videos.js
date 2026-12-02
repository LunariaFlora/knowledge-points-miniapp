const topics = require("../../utils/topic-order");
const app = getApp();
const api = require("../../utils/api");
const { formatWatchDuration } = require("../../utils/format");
const share = require("../../utils/share");
const history = require("../../utils/watch-history");
function formatDuration(seconds) {
  const value = Math.max(0, Number(seconds) || 0);
  return `${String(Math.floor(value / 60)).padStart(2, "0")}:${String(value % 60).padStart(2, "0")}`;
}
require("../../utils/reading-mode").register({
  data: { loading: true, errorMessage: "", points: 0, watchDuration: "-", videos: [], filteredVideos: [], categories: [{id:"all",name:"全部"}], activeCategory: "all", topicExpanded: false, topicChoicesHeight: "44vh", topicSortHeight: "44vh", topicEditing: false, topicSearch: "", topicDraft: [], visibleTopics: [], headerBackgroundStyle: "" },
  onLoad() { share.enableMenu(); },
  onShow() { return this.load(); },
  onResize() { this.measureTopics(); },
  async load() {
    if (!api.getCachedSnapshot() && !this.data.videos.length) this.setData({ loading: true, errorMessage: "" });
    try {
      const snapshot = await api.snapshot({ force: !!this.loaded });
      wx.setNavigationBarTitle({ title: snapshot.mobileConfig && snapshot.mobileConfig.videosTitle || '看视频 懂健康' });
      this.loaded = true;
      const records = history.read(snapshot.user.id);
      const videos = (snapshot.videos || []).map(video => history.merge(video, records)).map((video) => ({
        ...video,
        displayCover: app.assetUrl(video.cover_url || "/assets/video-conference.svg"),
        displayDuration: formatDuration(video.duration_seconds),
        displayTags: String(video.tags || "").split(/[,，]/).map((tag) => tag.trim()).filter(Boolean),
        displayViews: Number(video.view_count) || 0,
        watched: !!video.last_watched_at,
        rewardLabel: video.total_points > 0 && video.user_rewarded_points >= video.total_points ? '积分已领完' : video.completed ? '已看过' : video.last_watched_at ? '继续观看' : `最多${video.total_points}分`,
        resumeText: `上次看到 ${history.time(video.resume_position_seconds)}`,
        progressText: Number(video.user_valid_seconds) ? `已看 ${formatDuration(video.user_valid_seconds)} · 已得 ${video.user_rewarded_points || 0} 分${video.quizState && video.quizState.rewardProgress.pendingPoints ? ` · 待领取 ${video.quizState.rewardProgress.pendingPoints} 分` : ""}` : "尚未观看"
      }));
      this.topicUserId = snapshot.user.id;
      this.defaultTopics = topics.defaults(videos, snapshot.videoCollections || []);
      let saved = [];
      try { saved = wx.getStorageSync(topics.key(this.topicUserId)); } catch (_) {}
      const categories = topics.reconcile(this.defaultTopics, saved);
      const activeCategory = categories.some(item => item.id === this.data.activeCategory) ? this.data.activeCategory : 'all';
      const watchDuration = formatWatchDuration(snapshot.totalValidWatchSeconds);
      this.setData({ videos, categories, activeCategory, visibleTopics:categories, topicEditing:false, points: Number(snapshot.user && snapshot.user.points) || 0, watchDuration, headerBackgroundStyle: app.backgroundStyle(snapshot.mobileConfig && snapshot.mobileConfig.videosBackgroundUrl), loading: false });
      this.applyFilter();
    } catch (error) {
      this.setData({ loading: false, errorMessage: error.message || "视频加载失败，请稍后重试" });
    }
  },
  applyFilter() {
    const { videos, activeCategory } = this.data;
    const recent = videos.filter(v => Number.isFinite(Date.parse(v.last_watched_at)))
      .sort((a, b) => Date.parse(b.last_watched_at) - Date.parse(a.last_watched_at) || Number(b.id) - Number(a.id)).slice(0, 3);
    const recentIds = new Set(recent.map(v => v.id));
    // One global set of three; changing categories never promotes older history.
    const others = videos.filter(v => !recentIds.has(v.id)).sort((a, b) => Number(b.id) - Number(a.id));
    const filteredVideos = [...recent, ...others].filter(v => activeCategory === 'all' || topics.topicId(v) === activeCategory);
    this.setData({ activeTopicAnchor:`topic-tab-${this.data.categories.findIndex(item => item.id === activeCategory)}`, filteredVideos: filteredVideos.map(v => ({ ...v, isRecent: recentIds.has(v.id) })) }, () => this.measureTopics());
  },
  changeCategory(event) { this.setData({ activeCategory: event.currentTarget.dataset.category, topicExpanded:false }); this.applyFilter(); },
  setTopicData(data) { this.setData(data, () => this.measureTopics()); },
  measureTopics() {
    if (!this.data.topicExpanded) return;
    wx.nextTick(() => {
      if (!this.data.topicExpanded) return;
      const info = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync();
      const limit = Math.floor(info.windowHeight * 0.44);
      wx.createSelectorQuery().in(this).select('.topic-grid').boundingClientRect()
        .select('.topic-sort-content').boundingClientRect().exec(rects => {
          const update = {};
          if (rects[0]) update.topicChoicesHeight = `${Math.min(Math.ceil(rects[0].height) || 60, limit)}px`;
          if (rects[1]) update.topicSortHeight = `${Math.min(Math.ceil(rects[1].height), limit)}px`;
          if (Object.keys(update).length) this.setData(update);
        });
    });
  },
  toggleTopics() {
    if (this.data.topicEditing) return;
    this.setTopicData({topicExpanded: !this.data.topicExpanded, topicSearch: '', visibleTopics: this.data.categories});
  },
  topicSearchInput(event) {
    const topicSearch = event.detail.value.trim();
    this.setTopicData({topicSearch, visibleTopics: this.data.categories.filter(item => item.name.includes(topicSearch))});
  },
  editTopics() { this.setTopicData({topicEditing:true, topicDraft:this.data.categories.slice(), topicSearch:''}); },
  moveTopic(event) { this.setTopicData({topicDraft:topics.move(this.data.topicDraft, Number(event.currentTarget.dataset.index), Number(event.currentTarget.dataset.step))}); },
  cancelTopics() { this.setTopicData({topicEditing:false, topicDraft:[], visibleTopics:this.data.categories}); },
  saveTopics() {
    try {
      wx.setStorageSync(topics.key(this.topicUserId), this.data.topicDraft.map(item => item.id).filter(id => id !== 'all'));
      this.setTopicData({categories:this.data.topicDraft, visibleTopics:this.data.topicDraft, topicEditing:false});
      wx.showToast({title:'顺序已保存',icon:'none'});
    } catch (_) {wx.showToast({title:'保存失败，请重试',icon:'none'});}
  },
  resetTopics() {
    try {wx.removeStorageSync(topics.key(this.topicUserId)); this.setTopicData({categories:this.defaultTopics, visibleTopics:this.defaultTopics, topicDraft:[], topicEditing:false}); wx.showToast({title:'已恢复默认顺序',icon:'none'});}
    catch (_) {wx.showToast({title:'恢复失败，请重试',icon:'none'});}
  },
  openPlayer(event) { wx.navigateTo({ url: `/pages/player/player?id=${event.currentTarget.dataset.id}` }); },
  goExchange() { wx.switchTab({ url: "/pages/exchange/exchange" }); },
  onShareAppMessage() { return share.build(); }
});
