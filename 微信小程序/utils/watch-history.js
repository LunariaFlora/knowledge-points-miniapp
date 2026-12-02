// Bookmarks never grant points; each account has its own local records.
function read(userId) { try { return userId && wx.getStorageSync(`watch-history-v1:${userId}`) || {}; } catch (_) { return {}; } }
function save(userId, videoId, position, completed) {
  if (!userId) return;
  const records = read(userId);
  records[videoId] = { resume_position_seconds: position, completed: !!completed, last_watched_at: new Date().toISOString() };
  const recent = Object.entries(records).sort((a,b) => Date.parse(b[1].last_watched_at)-Date.parse(a[1].last_watched_at)).slice(0,100);
  try { wx.setStorageSync(`watch-history-v1:${userId}`, Object.fromEntries(recent)); } catch (_) {}
}
function merge(video, records) {
  const local = records[video.id];
  return local && Date.parse(local.last_watched_at) > (Date.parse(video.last_watched_at) || 0) ? { ...video, ...local } : { ...video };
}
function time(seconds) {
  const value = Math.floor(Math.max(0, Number(seconds) || 0));
  return `${String(Math.floor(value / 60)).padStart(2,'0')}:${String(value % 60).padStart(2,'0')}`;
}
module.exports = { read, save, merge, time };
