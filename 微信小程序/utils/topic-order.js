const ALL = {id: 'all', name: '全部'};
function topicId(video) {return video.collection_id ? `collection-${video.collection_id}` : `category-${video.category || '其他'}`;}
function defaults(videos, collections) {
  const active = new Set(videos.map(topicId));
  const items = collections.filter(item => active.has(`collection-${item.id}`)).map(item => ({id: `collection-${item.id}`, name: item.name}));
  const known = new Set(items.map(item => item.id));
  videos.forEach(video => {const id = topicId(video); if (!known.has(id)) {items.push({id, name: video.collection_name || video.category || '其他'}); known.add(id);}});
  return [ALL, ...items];
}
function reconcile(items, saved) {
  const map = new Map(items.filter(item => item.id !== 'all').map(item => [item.id, item]));
  const result = [ALL];
  if (Array.isArray(saved)) saved.forEach(id => {if (map.has(id)) {result.push(map.get(id)); map.delete(id);}});
  return result.concat([...map.values()]);
}
function move(items, from, step) {
  const to = from + step, result = items.slice();
  if (from <= 0 || to <= 0 || from >= items.length || to >= items.length || ![-1, 1].includes(step)) return result;
  [result[from], result[to]] = [result[to], result[from]]; return result;
}
function key(userId) {return `videoTopicOrder:${userId}`;}
module.exports = {defaults, reconcile, move, topicId, key};
