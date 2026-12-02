const state = { token: sessionStorage.getItem('adminToken') || '', staff: null, videos: [], collections: [], users: [], gifts: [], stores: [], selectedGiftStoreId: '', giftImageUrls: [], videoAutoCoverDataUrl: '', videoManualCoverDataUrl: '', invites: [], posters: [], posterImageUrl: '', invitePolicy: { inviterPoints: 0, inviteePoints: 0 }, configDefaults: {}, giftStockMode: 'adjust', selectedVideos: new Set(), selectedUsers: new Set(), watchPage: 1, watchTotalPages: 1, watchSearchTimer: null };
const $ = (selector) => document.querySelector(selector);
const loginView = $('#login-view');
const appView = $('#app-view');

function setDataNavExpanded(expanded) {
  const group = $('#data-nav-group');
  const toggle = $('#data-nav-toggle');
  if (!group || !toggle) return;
  group.classList.toggle('expanded', expanded);
  toggle.setAttribute('aria-expanded', String(expanded));
  localStorage.setItem('adminDataNavExpanded', expanded ? '1' : '0');
}

async function api(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const response = await fetch(path, { ...options, headers });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && path !== '/api/admin/login') showLogin();
    throw new Error(data.message || '请求失败');
  }
  return data;
}

function showLogin() {
  state.token = '';
  state.staff = null;
  sessionStorage.removeItem('adminToken');
  loginView.hidden = false;
  appView.hidden = true;
}

function showApp(staff) {
  state.staff = staff;
  loginView.hidden = true;
  appView.hidden = false;
  $('#staff-name').textContent = staff.displayName || staff.display_name || '系统管理员';
  const verifier = staff.role === 'STORE_VERIFIER';
  document.querySelectorAll('.nav-item[data-section]').forEach((item) => { item.hidden = verifier && item.dataset.section !== 'gifts'; });
  $('#data-nav-group').hidden = verifier;
  if (!verifier) setDataNavExpanded(localStorage.getItem('adminDataNavExpanded') === '1');
  $('#gift-catalog-panel').hidden = verifier;
  $('#store-management-panel').hidden = verifier;
  $('#new-gift').hidden = verifier;
  $('#new-store').hidden = verifier;
  $('#gift-section-title').textContent = verifier ? '到店领取核销' : '礼品与领取';
  $('#gift-section-description').textContent = verifier ? '只显示当前门店的领取申请；扫描核销码后完成核销。' : '这里只管理到店领取资格，不提供邮寄和物流。';
}

async function enterApp(staff) {
  showApp(staff);
  if (staff.role === 'STORE_VERIFIER') await switchSection('gifts');
  else await switchSection(new URLSearchParams(location.search).get('section') === 'quiz' ? 'quiz' : 'dashboard');
}

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>'"]/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[char]));
}

const selectControllers = new WeakMap();
let openSelectController = null;

function enhanceSelect(select) {
  if (!select || selectControllers.has(select)) return;
  const control = document.createElement('div');
  control.className = 'select-control';
  select.parentNode.insertBefore(control, select);
  control.appendChild(select);
  select.classList.add('native-select-proxy');

  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = 'select-trigger';
  trigger.setAttribute('aria-haspopup', 'listbox');
  trigger.setAttribute('aria-expanded', 'false');
  control.appendChild(trigger);

  const menu = document.createElement('div');
  menu.className = 'select-popover';
  menu.setAttribute('role', 'listbox');
  const searchable = select.dataset.searchable === 'true';
  const search = searchable ? document.createElement('input') : null;
  const choices = searchable ? document.createElement('div') : menu;
  if (searchable) {
    menu.classList.add('select-popover-searchable');
    menu.setAttribute('role', 'region');
    menu.setAttribute('aria-label', '查找并选择视频');
    search.type = 'search';
    search.className = 'select-search';
    search.placeholder = '输入视频标题搜索';
    search.setAttribute('aria-label', '搜索视频标题');
    choices.setAttribute('role', 'listbox');
    menu.append(search, choices);
  }
  (select.closest('dialog') || document.body).appendChild(menu);

  const close = () => {
    menu.classList.remove('open');
    trigger.setAttribute('aria-expanded', 'false');
    if (openSelectController?.select === select) openSelectController = null;
  };
  const position = () => {
    const rect = trigger.getBoundingClientRect();
    const estimatedHeight = Math.min(searchable ? 340 : 260, Math.max(48, select.options.length * 45 + 10) + (searchable ? 60 : 0));
    const openAbove = window.innerHeight - rect.bottom < estimatedHeight && rect.top > estimatedHeight;
    menu.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - rect.width - 8))}px`;
    menu.style.top = `${openAbove ? Math.max(8, rect.top - estimatedHeight - 6) : rect.bottom + 6}px`;
    menu.style.width = `${Math.max(150, rect.width)}px`;
    menu.style.maxHeight = `${estimatedHeight}px`;
  };
  const renderChoices = () => {
    choices.innerHTML = '';
    const words = (search?.value || '').normalize('NFKC').trim().toLowerCase().split(/\s+/).filter(Boolean);
    const matching = Array.from(select.options).filter(option => !words.length ||
      (option.value && words.every(word => option.textContent.normalize('NFKC').toLowerCase().includes(word))));
    matching.forEach((option) => {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = 'select-option';
      item.textContent = option.textContent;
      item.disabled = option.disabled;
      item.dataset.value = option.value;
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', String(option.selected));
      if (option.selected) item.classList.add('selected');
      item.addEventListener('click', () => {
        if (option.disabled) return;
        select.value = option.value;
        select.dispatchEvent(new Event('input', { bubbles: true }));
        select.dispatchEvent(new Event('change', { bubbles: true }));
        render();
        close();
      });
      choices.appendChild(item);
    });
    if (!matching.length) {
      const empty = document.createElement('p');
      empty.className = 'select-empty';
      empty.textContent = '没有找到视频，换个关键词试试';
      choices.appendChild(empty);
    }
  };
  const render = () => {
    const selected = select.options[select.selectedIndex] || select.options[0];
    trigger.textContent = selected?.textContent || '请选择';
    trigger.disabled = select.disabled;
    renderChoices();
  };
  search?.addEventListener('input', renderChoices);
  if (searchable) menu.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.stopPropagation(); close(); trigger.focus(); return; }
    if (!['ArrowDown','ArrowUp','Home','End'].includes(event.key)) return;
    if (event.target === search && ['Home','End'].includes(event.key)) return;
    event.preventDefault();
    const items = Array.from(choices.querySelectorAll('button:not(:disabled)'));
    if (!items.length) return;
    let index = items.indexOf(document.activeElement);
    index = event.key === 'Home' ? 0 : event.key === 'End' ? items.length-1 :
      Math.max(0, Math.min(items.length-1, index + (event.key === 'ArrowDown' ? 1 : -1)));
    items[index].focus();
  });
  const controller = { select, trigger, menu, close, render };
  selectControllers.set(select, controller);
  select.addEventListener('change', render);
  trigger.addEventListener('click', (event) => {
    event.stopPropagation();
    if (trigger.disabled) return;
    const wasOpen = menu.classList.contains('open');
    if (openSelectController && openSelectController !== controller) openSelectController.close();
    if (search && !wasOpen) search.value = '';
    render();
    if (wasOpen) return close();
    position();
    menu.classList.add('open');
    trigger.setAttribute('aria-expanded', 'true');
    openSelectController = controller;
    search?.focus();
  });
  const observer = new MutationObserver(render);
  observer.observe(select, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled'] });
  controller.destroy = () => { observer.disconnect(); menu.remove(); if (openSelectController === controller) openSelectController = null; };
  render();
}

function enhanceSelects(root = document) {
  if (root.matches?.('select')) enhanceSelect(root);
  root.querySelectorAll?.('select').forEach(enhanceSelect);
}

function refreshEnhancedSelects(root = document) {
  root.querySelectorAll?.('select').forEach((select) => selectControllers.get(select)?.render());
}

const selectTreeObserver = new MutationObserver((mutations) => {
  mutations.forEach((mutation) => {
    mutation.addedNodes.forEach((node) => { if (node.nodeType === 1) enhanceSelects(node); });
    mutation.removedNodes.forEach((node) => {
      if (node.nodeType !== 1) return;
      const removed = node.matches?.('select') ? [node] : Array.from(node.querySelectorAll?.('select') || []);
      removed.forEach((select) => { if (!select.isConnected) selectControllers.get(select)?.destroy(); });
    });
  });
});
selectTreeObserver.observe(document.body, { childList: true, subtree: true });
document.addEventListener('click', (event) => { if (openSelectController && !openSelectController.menu.contains(event.target)) openSelectController.close(); });
document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && openSelectController) openSelectController.close(); });
document.addEventListener('reset', (event) => { setTimeout(() => refreshEnhancedSelects(event.target), 0); });
window.addEventListener('resize', () => openSelectController?.close());
window.addEventListener('scroll', (event) => { if (openSelectController && !openSelectController.menu.contains(event.target)) openSelectController.close(); }, true);

async function copyPlainText(value) {
  const text = String(value || '');
  if (!text) return;
  if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
  else {
    const input = document.createElement('textarea');
    input.value = text;
    input.style.position = 'fixed';
    input.style.opacity = '0';
    document.body.appendChild(input);
    input.select();
    document.execCommand('copy');
    input.remove();
  }
}

function statusText(status) {
  return { PUBLISHED: '已发布', DRAFT: '草稿', OFFLINE: '已下架' }[status] || status;
}

function preciseDurationLabel(seconds) {
  const totalSeconds = Math.max(0, Math.floor(Number(seconds) || 0));
  if (!totalSeconds) return '-';
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const remainingSeconds = totalSeconds % 60;
  return [
    hours ? `${hours}时` : '',
    minutes ? `${minutes}分` : '',
    remainingSeconds ? `${remainingSeconds}秒` : '',
  ].join('');
}

function formatChinaTime(value) {
  if (!value) return '—';
  const source = String(value).trim();
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/.test(source)
    ? source
    : `${source.replace(' ', 'T')}Z`;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return source;
  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }).formatToParts(date).reduce((result, part) => ({ ...result, [part.type]: part.value }), {});
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}`;
}

function renderVideos() {
  const list = $('#video-list');
  const search = ($('#video-search')?.value || '').trim().toLowerCase();
  const status = $('#video-status-filter')?.value || '';
  const collection = $('#video-collection-filter')?.value || '';
  const videos = state.videos.filter((video) => (!search || `${video.title} ${video.summary}`.toLowerCase().includes(search)) && (!status || video.status === status) && (!collection || (collection === '__none' ? !video.collection_id : String(video.collection_id) === collection)));
  list.innerHTML = videos.map((video) => `
    <tr><td><input type="checkbox" class="video-select" data-id="${video.id}" ${state.selectedVideos.has(video.id) ? 'checked' : ''} aria-label="选择${escapeHtml(video.title)}"></td>
      <td><strong>${escapeHtml(video.title)}</strong><small>${escapeHtml(video.summary)}</small></td>
      <td>${escapeHtml(video.collection_name || '未分组')}<small>${escapeHtml(video.category)}</small></td>
      <td>${Math.floor(video.duration_seconds / 60)}分${video.duration_seconds % 60}秒<small>最多 ${video.total_points} 分</small></td>
      <td><span class="watch-count"><span class="eye-icon" aria-hidden="true"></span>${Number(video.view_count) || 0}</span></td>
      <td><span class="status ${video.status}">${statusText(video.status)}</span></td>
      <td><div class="table-actions"><button class="edit-button video-edit-button" data-id="${video.id}">编辑</button><button class="edit-button video-status-button" data-id="${video.id}" data-status="${video.status === 'PUBLISHED' ? 'OFFLINE' : 'PUBLISHED'}">${video.status === 'PUBLISHED' ? '下架' : '上架'}</button><button class="danger-link video-delete-button" data-id="${video.id}">删除</button></div></td>
    </tr>`).join('');
  $('#empty-state').hidden = videos.length > 0;
  $('#metric-total').textContent = state.videos.length;
  $('#metric-published').textContent = state.videos.filter((item) => item.status === 'PUBLISHED').length;
  $('#metric-hidden').textContent = state.videos.filter((item) => item.status !== 'PUBLISHED').length;
  document.querySelectorAll('.video-edit-button').forEach((button) => button.addEventListener('click', () => openVideo(Number(button.dataset.id))));
  document.querySelectorAll('.video-status-button').forEach((button) => button.addEventListener('click', async () => { try { await api(`/api/admin/videos/${button.dataset.id}`, { method: 'PATCH', body: JSON.stringify({ status: button.dataset.status }) }); await loadVideos(); toast(button.dataset.status === 'PUBLISHED' ? '视频已上架' : '视频已下架'); } catch (error) { toast(error.message, true); } }));
  document.querySelectorAll('.video-delete-button').forEach((button) => button.addEventListener('click', async () => {
    const video = state.videos.find((item) => item.id === Number(button.dataset.id));
    const confirmed = await askConfirmation('确认删除这条视频？', `“${video?.title || '该视频'}”将从内容列表和用户端移除，已有观看时长与积分记录会保留。`, '确认删除');
    if (!confirmed) return;
    try {
      await api(`/api/admin/videos/${button.dataset.id}`, { method: 'DELETE' });
      state.selectedVideos.delete(Number(button.dataset.id));
      await loadVideos();
      toast('视频已删除');
    } catch (error) { toast(error.message, true); }
  }));
  document.querySelectorAll('.video-select').forEach((box) => box.addEventListener('change', () => { const id = Number(box.dataset.id); box.checked ? state.selectedVideos.add(id) : state.selectedVideos.delete(id); updateBulkBars(); }));
  updateBulkBars();
}

async function loadVideos() {
  const data = await api('/api/admin/videos');
  state.rewardDefaults = data.rewardDefaults;
  state.videos = data.items.map((video) => ({
    ...video,
    reward_interval_seconds: Number(video.reward_interval_seconds ?? 30),
    reward_points: Number(video.reward_points ?? 1),
  })); state.collections = data.collections || [];
  ['video-collection-filter', 'video-collection-select'].forEach((id) => { const select = $(`#${id}`); if (!select) return; const first = select.options[0]; select.innerHTML = ''; select.appendChild(first); state.collections.forEach((item) => { const option = new Option(item.name, item.id); select.appendChild(option); }); });
  renderVideos();
}

async function loadUsers() {
  const data = await api('/api/admin/users');
  state.users = data.items;
  renderUsers();
}

function renderUsers() {
  const users = state.users;
  $('#user-total').textContent = users.length;
  $('#watch-total').textContent = preciseDurationLabel(users.reduce((sum, item) => sum + item.valid_watch_seconds, 0));
  $('#points-total').textContent = users.reduce((sum, item) => sum + item.points, 0);
  const query = ($('#user-search')?.value || '').trim().toLowerCase(); const userStatus = $('#user-status-filter')?.value || '';
  const visibleUsers = users.filter((user) => (!query || `${user.name} ${user.mobile} ${user.invite_code} ${user.tags}`.toLowerCase().includes(query)) && (!userStatus || user.status === userStatus));
  $('#user-list').innerHTML = visibleUsers.map((user) => `<tr>
    <td><input type="checkbox" class="user-select" data-id="${user.id}" ${state.selectedUsers.has(user.id) ? 'checked' : ''} aria-label="选择${escapeHtml(user.name)}"></td><td><div class="member-identity">${user.avatar_url ? `<img src="${escapeHtml(user.avatar_url)}" alt="">` : '<span class="member-avatar-empty">未</span>'}<div><strong>${escapeHtml(user.name)}</strong><small>编号 ${user.id} · 邀请码 ${escapeHtml(user.invite_code)}</small></div></div></td>
    <td>${escapeHtml(user.mobile || '未授权手机号')}<small>${user.profile_completed ? '微信资料已同步' : '微信资料待用户完善'}${user.tags ? ` · ${escapeHtml(user.tags)}` : ''}</small></td>
    <td>${preciseDurationLabel(user.valid_watch_seconds)}<small>${user.watched_video_count}个视频</small></td>
    <td>${user.pickup_count} / ${user.invite_count}</td><td><strong>${user.points}积分</strong><small>${user.coins || 0}金币</small></td>
    <td><span class="status ${user.status === 'ACTIVE' ? 'PUBLISHED' : 'OFFLINE'}">${user.status === 'ACTIVE' ? '正常' : '已停用'}</span></td>
    <td><button class="edit-button member-button" data-user="${user.id}">资料</button> <button class="edit-button ledger-button" data-user="${user.id}" data-name="${escapeHtml(user.name)}">流水</button> <button class="edit-button adjust-button" data-user="${user.id}" data-name="${escapeHtml(user.name)}">调余额</button></td>
  </tr>`).join('');
  document.querySelectorAll('.member-button').forEach((button) => button.addEventListener('click', () => openMemberDialog(Number(button.dataset.user))));
  document.querySelectorAll('.ledger-button').forEach((button) => button.addEventListener('click', () => loadLedger(button.dataset.user, button.dataset.name)));
  document.querySelectorAll('.adjust-button').forEach((button) => button.addEventListener('click', () => openPointsDialog(button.dataset.user, button.dataset.name)));
  document.querySelectorAll('.user-select').forEach((box) => box.addEventListener('change', () => { const id = Number(box.dataset.id); box.checked ? state.selectedUsers.add(id) : state.selectedUsers.delete(id); updateBulkBars(); })); updateBulkBars();
}

function openMemberDialog(userId) {
  const user = state.users.find((item) => item.id === userId);
  const form = $('#member-form'); form.reset(); $('#member-error').textContent = '';
  ['id', 'name', 'mobile', 'tags', 'notes', 'status'].forEach((key) => { form.elements[key].value = user[key] || (key === 'status' ? 'ACTIVE' : ''); });
  refreshEnhancedSelects(form);
  $('#member-dialog').showModal();
}

async function loadWatchDetails(options = {}) {
  const page = Number(options.page || state.watchPage || 1);
  const params = new URLSearchParams({ mode: 'users', page: String(page), pageSize: '20' });
  const query = ($('#watch-search')?.value || '').trim();
  const sort = $('#watch-sort')?.value || 'recent';
  if (query) params.set('q', query);
  params.set('sort', sort);
  const data = await api(`/api/admin/watch-details?${params.toString()}`);
  const summary = data.summary;
  state.watchPage = data.pagination.page;
  state.watchTotalPages = Math.max(1, data.pagination.totalPages || 1);
  $('#watch-users').textContent = summary.activeUsers;
  $('#watch-videos').textContent = summary.watchedVideos;
  $('#watch-seconds').textContent = preciseDurationLabel(summary.totalValidSeconds);
  $('#watch-list').innerHTML = data.items.map((item) => `<tr>
    <td><strong>${escapeHtml(item.user_name)}</strong><small>${escapeHtml(item.mobile || '未授权手机号')} · 邀请码 ${escapeHtml(item.invite_code)}</small></td>
    <td><strong>${preciseDurationLabel(item.total_valid_seconds)}</strong></td>
    <td>${item.watched_video_count} 条</td>
    <td>+${item.earned_points} 积分</td>
    <td>${escapeHtml(formatChinaTime(item.last_watched_at))}</td>
    <td><button class="edit-button watch-detail-button" data-user="${item.user_id}" data-name="${escapeHtml(item.user_name)}">查看明细</button></td>
  </tr>`).join('');
  $('#watch-empty').hidden = data.items.length > 0;
  $('#watch-pagination').hidden = data.pagination.total === 0;
  $('#watch-page-label').textContent = `第 ${state.watchPage} / ${state.watchTotalPages} 页 · 共 ${data.pagination.total} 人`;
  $('#watch-prev').disabled = state.watchPage <= 1;
  $('#watch-next').disabled = state.watchPage >= state.watchTotalPages;
  document.querySelectorAll('.watch-detail-button').forEach((button) => button.addEventListener('click', () => loadWatchUserDetails(Number(button.dataset.user), button.dataset.name).catch((error) => toast(error.message, true))));
}

async function loadWatchUserDetails(userId, name) {
  const params = new URLSearchParams({ mode: 'details', userId: String(userId), page: '1', pageSize: '100' });
  const data = await api(`/api/admin/watch-details?${params.toString()}`);
  const userName = data.user?.name || name || `会员 ${userId}`;
  $('#watch-detail-title').textContent = `${userName}的观看明细`;
  $('#watch-detail-list').innerHTML = data.items.map((item) => `<tr>
    <td><strong>${escapeHtml(item.video_title)}</strong><small>${escapeHtml(item.category)}</small></td>
    <td>${preciseDurationLabel(item.valid_seconds)}</td>
    <td>${item.completion_percent}%</td>
    <td>+${item.earned_points}</td>
    <td>${escapeHtml(formatChinaTime(item.last_watched_at))}</td>
  </tr>`).join('');
  $('#watch-detail-empty').hidden = data.items.length > 0;
  $('#watch-detail-panel').hidden = false;
  $('#watch-detail-panel').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

async function loadLedger(userId, name) {
  const data = await api(`/api/admin/point-transactions?userId=${userId}`);
  $('#ledger-title').textContent = `${name}的积分与金币流水`;
  $('#ledger-list').innerHTML = [...data.items.map(item=>({...item,currency:'积分'})),...(data.coinItems||[]).map(item=>({...item,currency:'金币'}))].sort((a,b)=>String(b.created_at).localeCompare(String(a.created_at))).map((item) => `<tr><td>${escapeHtml(formatChinaTime(item.created_at))}</td><td>${item.currency} · ${escapeHtml(item.transaction_type)}</td><td>${escapeHtml(item.description)}</td><td class="${item.amount > 0 ? 'positive' : 'negative'}">${item.amount > 0 ? '+' : ''}${item.amount}</td><td>${item.balance_after}</td></tr>`).join('');
  $('#ledger-panel').hidden = false;
}

function openPointsDialog(userId, name) {
  const form = $('#points-form'); form.reset(); form.elements.userId.value = userId;
  $('#points-user-name').textContent = `正在调整：${name}`; $('#points-error').textContent = '';
  $('#points-dialog').showModal();
}

async function switchSection(section) {
  if (state.staff?.role === 'STORE_VERIFIER' && section !== 'gifts') section = 'gifts';
  if (section === 'watch' || section === 'invites') setDataNavExpanded(true);
  document.querySelectorAll('.page-section').forEach((element) => { element.hidden = element.id !== `${section}-section`; });
  document.querySelectorAll('.nav-item[data-section]').forEach((element) => element.classList.toggle('active', element.dataset.section === section));
  if (section === 'points') await loadUsers();
  if (section === 'watch') await loadWatchDetails();
  if (section === 'videos') await loadVideos();
  if (section === 'quiz') await QuizEditor.refresh();
  if (section === 'gifts') {
    if (state.staff?.role === 'STORE_VERIFIER') await loadPickups();
    else await Promise.all([loadGifts(), loadPickups(), loadStores()]);
  }
  if (section === 'invites') await loadInvites();
  if (section === 'dashboard') await loadDashboard();
  if (section === 'advanced') await loadAdvanced();
  if (section === 'settings' || section === 'staff') await loadSettings();
}

async function loadInvites() {
  const data = await api('/api/admin/invitations');
  state.invites = data.items; state.invitePolicy = data.policy || state.invitePolicy;
  $('#invite-total').textContent = data.summary.total; $('#invite-rewarded').textContent = data.summary.rewarded; $('#invite-bound').textContent = data.summary.bound;
  $('#invite-policy-inviter').textContent = state.invitePolicy.trigger === 'QUALIFIED' ? `每位达标 ${state.invitePolicy.inviterCoins} 金币，每 ${state.invitePolicy.batchSize} 位 ${state.invitePolicy.batchPoints} 积分` : `+${state.invitePolicy.inviterPoints}积分，+${state.invitePolicy.inviterCoins || 0}金币（新用户）`;
  $('#invite-policy-invitee').textContent = state.invitePolicy.trigger === 'QUALIFIED' ? `完善资料 ${state.invitePolicy.profilePoints} 分，累计学习 ${state.invitePolicy.qualificationPoints} 分达标` : `+${state.invitePolicy.inviteePoints} 积分`;
  const query = ($('#invite-search')?.value || '').trim().toLowerCase(); const inviteStatus = $('#invite-status-filter')?.value || '';
  const visible = data.items.filter((item) => (!query || `${item.inviter_name} ${item.invitee_name} ${item.inviter_code}`.toLowerCase().includes(query)) && (!inviteStatus || item.status === inviteStatus));
  $('#invite-list').innerHTML = visible.map((item) => `<tr><td><div class="relation-cell"><div class="relation-person"><strong>${escapeHtml(item.inviter_name)}</strong><small>邀请码 ${escapeHtml(item.inviter_code)}</small></div><span class="relation-arrow" aria-hidden="true">→</span><div class="relation-person"><strong>${escapeHtml(item.invitee_name)}</strong><small>直接下级</small></div></div></td><td>${escapeHtml(formatChinaTime(item.created_at))}</td><td><div class="benefit-pair">${state.invitePolicy.trigger === 'QUALIFIED' ? `<span>${item.newUserEligible ? `累计学习 ${item.eligiblePoints} / ${state.invitePolicy.qualificationPoints} 分` : '历史邀请记录'}</span>` : `<span>邀请人 +${state.invitePolicy.inviterPoints}</span><small>受邀人 +${state.invitePolicy.inviteePoints}</small>`}</div></td><td><span class="status ${item.status === 'REWARDED' ? 'PUBLISHED' : 'DRAFT'}">${item.status === 'REWARDED' ? (item.qualifiedReward ? '达标已奖励' : '历史已奖励') : (item.newUserEligible ? '待学习达标' : '历史绑定')}</span></td><td>${escapeHtml(formatChinaTime(item.rewarded_at))}</td></tr>`).join('');
  $('#invite-empty').hidden = visible.length > 0;
}

function updateBulkBars() { $('#video-selected-count').textContent = state.selectedVideos.size; $('#video-bulk-bar').hidden = !state.selectedVideos.size; $('#user-selected-count').textContent = state.selectedUsers.size; $('#user-bulk-bar').hidden = !state.selectedUsers.size; }

async function loadDashboard() {
  const data = await api('/api/admin/dashboard'); const c = data.counts;
  $('#dash-users').textContent = c.users; $('#dash-videos').textContent = c.publishedVideos; $('#dash-pending').textContent = c.pendingPickups; $('#dash-completed').textContent = c.completedPickups; $('#dash-watch').textContent = preciseDurationLabel(c.validWatchSeconds); $('#dash-invites').textContent = c.rewardedInvites;
  const contactItems = data.contactPickups || [];
  $('#dash-contact-pickups').innerHTML = contactItems.length ? contactItems.map((item) => `<tr><td>${escapeHtml(formatChinaTime(item.created_at))}</td><td><strong>${escapeHtml(item.store_name)}</strong><small>${escapeHtml(item.request_no)}</small></td><td><strong>${escapeHtml(item.contact_name)}</strong><small>会员：${escapeHtml(item.user_name)}</small></td><td>${escapeHtml(item.gift_name)}</td><td><a class="phone-link" href="tel:${escapeHtml(item.contact_mobile)}">${escapeHtml(item.contact_mobile)}</a><small class="consent-note">已授权本次预约联系</small></td><td><div class="contact-actions"><a class="call-action" href="tel:${escapeHtml(item.contact_mobile)}">拨打</a><button class="copy-phone-action" type="button" data-phone="${escapeHtml(item.contact_mobile)}">复制号码</button></div></td></tr>`).join('') : '<tr><td class="empty" colspan="6">当前没有等待门店联系的领取申请</td></tr>';
  $('#dash-pickups').innerHTML = data.recentPickups.map((item) => `<tr><td>${escapeHtml(item.request_no)}</td><td>${escapeHtml(item.user_name)}</td><td>${escapeHtml(item.gift_name)}<small>${escapeHtml(item.store_name)}</small></td><td><span class="status ${item.status === 'PICKED_UP' ? 'PUBLISHED' : item.status === 'WAIT_CONTACT' ? 'DRAFT' : 'OFFLINE'}">${pickupStatus[item.status] || item.status}</span></td><td>${escapeHtml(formatChinaTime(item.created_at))}</td></tr>`).join('');
  document.querySelectorAll('.copy-phone-action').forEach((button) => button.addEventListener('click', async () => {
    try { await copyPlainText(button.dataset.phone); toast('手机号已复制'); }
    catch { toast('复制失败，请手动选择手机号', true); }
  }));
}

async function loadSettings() {
  const [configs, staff] = await Promise.all([api('/api/admin/configs'), api('/api/admin/staff')]);
  const numericKeys = new Set(['watch_reward_interval_seconds', 'watch_reward_points', 'pickup_valid_days', 'invite_inviter_points', 'invite_invitee_points', 'invite_inviter_coins', 'profile_completion_points', 'invite_qualification_points', 'invite_batch_size', 'invite_batch_points']);
  $('#config-list').innerHTML = configs.items.filter((item) => !['watch_reward_interval_seconds', 'watch_reward_points', 'watch_speed_enabled'].includes(item.config_key) && !item.config_key.startsWith('mini_') && !item.config_key.startsWith('admin_description_') && !item.config_key.startsWith('internal_') && !item.config_key.startsWith('learning_') && !['invite_inviter_points','invite_invitee_points'].includes(item.config_key) && item.config_key !== 'customer_service_phone').map((item) => `<label>${escapeHtml(item.description)}<input name="${escapeHtml(item.config_key)}" type="${numericKeys.has(item.config_key) ? 'number' : 'text'}" value="${escapeHtml(item.config_value)}"></label>`).join('');
  const descriptions = Object.fromEntries(configs.items.map((item) => [item.config_key, item.config_value]));
  $('#playback-policy-form').elements.watch_speed_enabled.value = descriptions.watch_speed_enabled || '0';
  $('#activity-rules-form').elements.mini_activity_rules.value = descriptions.mini_activity_rules || '';
  renderActivityRulesPreview();
  const rewardForm = $('#watch-reward-form');
  rewardForm.elements.watch_reward_interval_seconds.value = descriptions.watch_reward_interval_seconds;
  rewardForm.elements.watch_reward_points.value = descriptions.watch_reward_points;
  updateWatchRewardPreview();
  const descriptionTargets = {
    admin_description_dashboard: '#dashboard-section header .muted', admin_description_videos: '#videos-section header .muted',
    admin_description_watch: '#watch-section header .muted', admin_description_members: '#points-section header .muted',
    admin_description_gifts: '#gifts-section header .muted', admin_description_invites: '#invites-section header .muted',
    admin_description_system: '#settings-section header .muted',
  };
  Object.entries(descriptionTargets).forEach(([key, selector]) => { if (descriptions[key] && $(selector)) $(selector).textContent = descriptions[key]; });
  state.staffAccounts = staff.items;
  state.staffStores = staff.stores;
  $('#staff-list').innerHTML = staff.items.map((item) => `<tr><td>${escapeHtml(item.username)}</td><td>${escapeHtml(item.display_name)}</td><td>${escapeHtml(item.wechat_name || '未关联微信')}<small>${escapeHtml(item.wechat_mobile || '')}</small></td><td>${item.role === 'ADMIN' ? '管理员' : '门店核销员'}</td><td>${escapeHtml(item.role === 'ADMIN' ? '全部门店' : item.store_name || '暂未分配')}</td><td>${item.status === 'ACTIVE' ? '启用' : '停用'}</td><td><button class="edit-button staff-edit" data-id="${item.id}">编辑</button></td></tr>`).join('');
  document.querySelectorAll('.staff-edit').forEach((button) => button.addEventListener('click', () => openStaffDialog(Number(button.dataset.id))));
}

async function loadAdvanced() {
  const [configs, posters] = await Promise.all([api('/api/admin/configs'), api('/api/admin/poster-templates')]);
  state.posters = posters.items || [];
  const values = Object.fromEntries(configs.items.map((item) => [item.config_key, item.config_value]));
  state.configDefaults = Object.fromEntries(configs.items.map((item) => [item.config_key, item.default_value ?? '']));
  const form = $('#mobile-appearance-form');
  if (!form.elements.mini_brand_name) {
    const card = document.createElement('div');
    card.className = 'appearance-card';
    card.innerHTML = '<h3>通用信息</h3><label>小程序品牌名<input name="mini_brand_name" maxlength="30" required></label>';
    form.insertBefore(card, form.firstElementChild);
  }
  Array.from(form.elements).forEach((element) => {
    if (element.name && Object.prototype.hasOwnProperty.call(values, element.name) && element.type !== 'file') element.value = values[element.name];
  });
  form.querySelectorAll('[data-preview]').forEach((preview) => {
    const key = preview.dataset.preview;
    const url = values[key] || '';
    preview.hidden = !url;
    if (url) preview.src = url;
    const defaultPreview = form.querySelector(`[data-default-preview="${key}"]`);
    if (defaultPreview) defaultPreview.hidden = Boolean(url);
  });
  form.querySelectorAll('div.appearance-card').forEach((card) => {
    const details = document.createElement('details'); details.className = 'appearance-card';
    const summary = document.createElement('summary'); summary.textContent = card.querySelector('h3').textContent;
    card.querySelector('h3').remove();
    const content = document.createElement('div'); content.className = 'appearance-fields';
    while (card.firstChild) content.appendChild(card.firstChild);
    details.append(summary,content); card.replaceWith(details);
  });
  renderPosterTemplates();
}

function resetPosterTemplateForm(template = null) {
  const form = $('#poster-template-form');
  form.reset();
  form.elements.id.value = template?.id || '';
  form.elements.name.value = template?.name || '';
  form.elements.imageUrl.value = template?.image_url || '';
  form.elements.width.value = template?.width || 720;
  form.elements.height.value = template?.height || 1112;
  form.elements.qrX.value = template?.qr_x ?? 0.68;
  form.elements.qrY.value = template?.qr_y ?? 0.77;
  form.elements.qrSize.value = template?.qr_size ?? 0.2;
  form.elements.codeColor.value = template?.code_color || '#176f61';
  form.elements.sortOrder.value = template?.sort_order || 0;
  form.elements.status.value = template?.status || 'ACTIVE';
  form.elements.sourceNote.value = template?.source_note || '';
  state.posterImageUrl = template?.image_url || '';
  const preview = $('#poster-template-preview');
  preview.hidden = !state.posterImageUrl;
  preview.src = state.posterImageUrl || '';
  $('#poster-template-empty').hidden = Boolean(state.posterImageUrl);
  $('#poster-template-file-status').textContent = state.posterImageUrl ? '已保留当前图片；重新选择将替换它。' : '请选择 PNG、JPG 或 WebP 图片，不超过3MB。';
  $('#poster-template-error').textContent = '';
  form.hidden = false;
}

function renderPosterTemplates() {
  const items = state.posters;
  $('#poster-template-list').innerHTML = items.map((item) => `<tr>
    <td><img class="poster-template-thumb" src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.name)}"></td>
    <td><strong>${escapeHtml(item.name)}</strong><small>${escapeHtml(item.source_note || '未填写素材说明')}</small></td>
    <td class="poster-position">左 ${Number(item.qr_x).toFixed(3)} · 上 ${Number(item.qr_y).toFixed(3)}<small>尺寸 ${Number(item.qr_size).toFixed(3)} · ${item.width}×${item.height}</small></td>
    <td><span class="status ${item.status === 'ACTIVE' ? 'PUBLISHED' : 'OFFLINE'}">${item.status === 'ACTIVE' ? '启用' : '停用'}</span></td>
    <td><div class="poster-actions"><button class="edit-button poster-edit" data-id="${item.id}">编辑</button><button class="edit-button poster-toggle" data-id="${item.id}" data-status="${item.status === 'ACTIVE' ? 'INACTIVE' : 'ACTIVE'}">${item.status === 'ACTIVE' ? '停用' : '启用'}</button><button class="edit-button danger-button poster-remove" data-id="${item.id}">移除</button></div></td>
  </tr>`).join('');
  $('#poster-template-empty-state').hidden = items.length > 0;
  document.querySelectorAll('.poster-edit').forEach((button) => button.addEventListener('click', () => {
    resetPosterTemplateForm(items.find((item) => item.id === Number(button.dataset.id)));
  }));
  document.querySelectorAll('.poster-toggle').forEach((button) => button.addEventListener('click', async () => {
    try {
      await api(`/api/admin/poster-templates/${button.dataset.id}`, { method: 'PATCH', body: JSON.stringify({ status: button.dataset.status }) });
      await loadAdvanced();
      toast(button.dataset.status === 'ACTIVE' ? '海报模板已启用' : '海报模板已停用');
    } catch (error) { toast(error.message, true); }
  }));
  document.querySelectorAll('.poster-remove').forEach((button) => button.addEventListener('click', async () => {
    const template = items.find((item) => item.id === Number(button.dataset.id));
    const confirmed = await askConfirmation('确认移除这张海报？', '只会从可用图库中移除，原始图片文件会保留。', '确认移除');
    if (!confirmed) return;
    try {
      await api(`/api/admin/poster-templates/${button.dataset.id}`, { method: 'DELETE' });
      await loadAdvanced();
      toast(`${template?.name || '海报模板'}已移除`);
    } catch (error) { toast(error.message, true); }
  }));
}

function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('图片读取失败'));
    reader.readAsDataURL(file);
  });
}

function readImageSize(dataUrl) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve({ width: image.naturalWidth, height: image.naturalHeight });
    image.onerror = () => reject(new Error('无法读取图片尺寸'));
    image.src = dataUrl;
  });
}

async function uploadAppearanceBackground(input) {
  const file = input.files && input.files[0];
  if (!file) return;
  const key = input.dataset.backgroundKey;
  const form = $('#mobile-appearance-form');
  const status = input.closest('.background-upload').querySelector('span');
  status.textContent = '上传中…';
  try {
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error('图片读取失败'));
      reader.readAsDataURL(file);
    });
    const uploaded = await api('/api/admin/uploads/images', { method: 'POST', body: JSON.stringify({ dataUrl }) });
    form.elements[key].value = uploaded.url;
    const preview = form.querySelector(`[data-preview="${key}"]`);
    preview.src = uploaded.url;
    preview.hidden = false;
    const defaultPreview = form.querySelector(`[data-default-preview="${key}"]`);
    if (defaultPreview) defaultPreview.hidden = true;
    status.textContent = '更换图片';
  } catch (error) {
    status.textContent = '重新选择';
    $('#appearance-error').textContent = error.message;
  } finally { input.value = ''; }
}


const pickupStatus = { WAIT_CONTACT: '待联系', WAIT_ARRIVAL: '待到店', PICKED_UP: '已核销', CANCELLED: '已取消', REJECTED: '已拒绝', EXPIRED: '已过期' };
async function loadGifts() {
  const data = await api('/api/admin/gifts'); state.gifts = data.items; state.stores = data.stores;
  const filter = $('#gift-store-filter');
  const previous = state.selectedGiftStoreId || filter.value || '';
  filter.innerHTML = `<option value="">全部门店</option>${state.stores.map((store) => `<option value="${store.id}">${escapeHtml(store.name)}</option>`).join('')}`;
  state.selectedGiftStoreId = state.stores.some((store) => String(store.id) === String(previous)) ? String(previous) : '';
  filter.value = state.selectedGiftStoreId;
  renderGifts();
}

function renderGifts() {
  const filtered = state.gifts.filter((gift) => !state.selectedGiftStoreId || String(gift.store_id || '') === String(state.selectedGiftStoreId));
  const visible = [...new Set(filtered.map((gift) => gift.id))].map((id) => {
    const rows = filtered.filter((gift) => gift.id === id);
    return { ...rows[0], available_quantity: rows.reduce((sum, row) => sum + Number(row.available_quantity || 0), 0), store_name: rows.length > 1 ? `${rows.length} 家门店` : rows[0].store_name };
  });
  $('#gift-list').innerHTML = visible.map((gift) => `<tr><td><div class="gift-cell"><span class="gift-thumb-wrap">${gift.image_url ? `<img class="gift-thumb" src="${escapeHtml(gift.image_url)}" alt="${escapeHtml(gift.name)}封面">` : '<span class="gift-thumb-empty">暂无图片</span>'}</span><div><strong>${escapeHtml(gift.name)}</strong><small>${escapeHtml(gift.description)}${gift.detail_image_urls?.length ? ` · ${gift.detail_image_urls.length}张详情图` : ''}</small></div></div></td><td>¥${gift.market_price}</td><td>${gift.points_cost}积分<small>+ ${gift.coins_cost || 0}金币</small></td><td>${escapeHtml(gift.store_name || '未配置')}</td><td><span class="inventory-summary"><strong>${gift.available_quantity ?? 0}</strong><small>件可领取</small></span></td><td><span class="status ${gift.status === 'ACTIVE' ? 'PUBLISHED' : 'OFFLINE'}">${gift.status === 'ACTIVE' ? '已上线' : '已下架'}</span></td><td><div class="table-actions"><button class="edit-button gift-edit" data-gift="${gift.id}" data-store="${gift.store_id || ''}">编辑与库存</button></div></td></tr>`).join('');
  document.querySelectorAll('.gift-thumb').forEach((image) => image.addEventListener('error', () => { image.closest('.gift-thumb-wrap').innerHTML = '<span class="gift-thumb-empty">暂无图片</span>'; }, { once: true }));
  document.querySelectorAll('.gift-edit').forEach((button) => button.addEventListener('click', () => openGiftDialog(Number(button.dataset.gift), Number(button.dataset.store) || 0)));
}

async function loadStores() {
  const data = await api('/api/admin/stores');
  state.stores = data.items || state.stores;
  $('#store-list').innerHTML = state.stores.map((store) => `<tr><td><strong>${escapeHtml(store.name)}</strong><small>#${store.id}</small></td><td>${escapeHtml(store.address)}</td><td>${escapeHtml(store.contact_phone || '未设置')}</td><td>${escapeHtml(store.business_hours || '未设置')}</td><td><span class="status ${store.status === 'ACTIVE' ? 'PUBLISHED' : 'OFFLINE'}">${store.status === 'ACTIVE' ? '启用' : '停用'}</span></td><td><button class="edit-button store-edit" data-store="${store.id}">编辑</button></td></tr>`).join('');
  document.querySelectorAll('.store-edit').forEach((button) => button.addEventListener('click', () => openStoreDialog(Number(button.dataset.store))));
  populateGiftStoreSelect();
}

function populateGiftStoreSelect(selectedId = null) {
  const select = $('#gift-store-select');
  if (!select) return;
  select.innerHTML = state.stores.filter((store) => store.status === 'ACTIVE' || String(store.id) === String(selectedId || '')).map((store) => `<option value="${store.id}">${escapeHtml(store.name)}</option>`).join('');
  if (selectedId && state.stores.some((store) => Number(store.id) === Number(selectedId))) select.value = String(selectedId);
}

function setGiftStockMode(mode) {
  state.giftStockMode = mode;
  document.querySelectorAll('[data-stock-mode]').forEach((button) => button.classList.toggle('active', button.dataset.stockMode === mode));
  $('#gift-stock-adjust-field').hidden = mode !== 'adjust'; $('#gift-stock-set-field').hidden = mode !== 'set';
  updateGiftStockPreview();
}

function updateGiftStockPreview() {
  const form = $('#gift-form'); const id = Number(form.elements.id.value || 0); const storeId = Number(form.elements.storeId.value || 0); const gift = state.gifts.find((item) => item.id === id && Number(item.store_id || 0) === storeId) || state.gifts.find((item) => item.id === id);
  const current = Number(gift?.available_quantity || 0); const value = state.giftStockMode === 'adjust' ? Number(form.elements.stockAdjustment.value || 0) : Number(form.elements.availableQuantity.value || 0);
  const next = state.giftStockMode === 'adjust' ? current + value : value;
  $('#gift-stock-preview').textContent = next < 0 ? '库存不能减少到0以下' : `保存后可用库存：${next} 件`;
  $('#gift-stock-preview').classList.toggle('bad', next < 0);
}

function openGiftDialog(giftId = null, storeId = null) {
  $('#delete-gift').hidden = !giftId;
  const form = $('#gift-form'); form.reset(); state.giftImageUrls = []; form.elements.id.value = ''; form.elements.imageKey.value = 'gift'; form.elements.imageUrl.value = ''; form.elements.imageUrls.value = '[]';
  $('#gift-error').textContent = ''; $('#gift-image-file').value = ''; $('#gift-image-preview').removeAttribute('src');
  $('#gift-upload-state').textContent = '尚未选择封面'; $('#gift-detail-previews').innerHTML = ''; $('#gift-dialog-title').textContent = giftId ? '编辑礼品与库存' : '新增礼品';
  form.elements.stockAdjustment.value = 0; form.elements.availableQuantity.value = 0;
  populateGiftStoreSelect(storeId || state.stores.find((store) => store.status === 'ACTIVE')?.id || '');
  if (giftId) {
    const gift = state.gifts.find((item) => item.id === giftId && (!storeId || Number(item.store_id) === Number(storeId))) || state.gifts.find((item) => item.id === giftId);
    state.giftImageUrls = gift.image_urls || (gift.image_url ? [gift.image_url] : []); Object.entries({ id: gift.id, name: gift.name, pointsCost: gift.points_cost, coinsCost: gift.coins_cost || 0, description: gift.description, marketPrice: gift.market_price, imageKey: gift.image_key, imageUrl: gift.image_url || '', status: gift.status }).forEach(([key, value]) => { form.elements[key].value = value; }); form.elements.availableQuantity.value = gift.available_quantity ?? 0; form.elements.imageUrls.value = JSON.stringify(state.giftImageUrls);
    form.elements.storeId.value = String(gift.store_id || storeId || '');
    $('#gift-stock-summary').textContent = `当前可用 ${gift.available_quantity ?? 0} 件 · 待领取 ${gift.locked_quantity ?? 0} 件 · 已核销 ${gift.redeemed_quantity ?? 0} 件`;
    if (gift.image_url) { $('#gift-image-preview').src = gift.image_url; $('#gift-upload-state').textContent = '当前线上图片'; }
    setGiftStockMode('adjust');
  } else { $('#gift-stock-summary').textContent = '新礼品请直接设置初始可用库存'; setGiftStockMode('set'); }
  $('#gift-initial-store').hidden = !!giftId;
  form.elements.storeId.disabled = !!giftId;
  $('#gift-inventory-editor').hidden = !!giftId;
  form.elements.availableQuantity.disabled = !!giftId;
  form.elements.stockAdjustment.disabled = !!giftId;
  $('#gift-multi-stock').hidden = !giftId;
  if (giftId) renderGiftStoreStocks(giftId);
  refreshEnhancedSelects(form);
  $('#gift-dialog').showModal();
}

function openStoreDialog(storeId = null) {
  $('#delete-store').hidden = !storeId;
  const form = $('#store-form'); form.reset(); form.elements.imageUrls.value='[]'; $('#store-photo-status').textContent=''; form.elements.id.value = ''; $('#store-error').textContent = ''; $('#store-dialog-title').textContent = storeId ? '编辑门店' : '新增门店';
  if (storeId) {
    const store = state.stores.find((item) => Number(item.id) === Number(storeId));
    if (store) Object.entries({ imageUrls: typeof store.image_urls === 'string' ? store.image_urls : JSON.stringify(store.image_urls || []), id: store.id, name: store.name, address: store.address, mapLocation: store.map_location || '', contactPhone: store.contact_phone || '', businessHours: store.business_hours || '', status: store.status }).forEach(([key, value]) => { form.elements[key].value = value; });
  }
  refreshEnhancedSelects(form);
  renderStorePhotos(); $('#store-dialog').showModal();
}

async function uploadGiftImage(file) {
  if (!file) return;
  if (file.size > 3 * 1024 * 1024) throw new Error('图片不能超过3MB');
  const dataUrl = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = () => reject(new Error('图片读取失败')); reader.readAsDataURL(file); });
  $('#gift-upload-state').textContent = '正在上传…';
  const uploaded = await api('/api/admin/uploads/images', { method: 'POST', body: JSON.stringify({ dataUrl }) });
  state.giftImageUrls[0] = uploaded.url; $('#gift-form').elements.imageUrl.value = uploaded.url; $('#gift-form').elements.imageUrls.value = JSON.stringify(state.giftImageUrls); $('#gift-image-preview').src = uploaded.url; $('#gift-upload-state').textContent = '封面上传完成，将随礼品保存';
}

async function uploadGiftDetails(files) { for (const file of files) { const dataUrl = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = () => reject(new Error('图片读取失败')); reader.readAsDataURL(file); }); const uploaded = await api('/api/admin/uploads/images', { method: 'POST', body: JSON.stringify({ dataUrl }) }); state.giftImageUrls.push(uploaded.url); } $('#gift-form').elements.imageUrls.value = JSON.stringify(state.giftImageUrls); $('#gift-detail-previews').innerHTML = state.giftImageUrls.slice(1).map((url, index) => `<img class="gallery-thumb" src="${escapeHtml(url)}" alt="详情图${index + 1}">`).join(''); }

async function loadPickups() {
  const data = await api('/api/admin/pickups');
  $('#pickup-list').innerHTML = data.items.map((item) => { let actions = '—'; if (item.status === 'WAIT_CONTACT') actions = `<button class="edit-button pickup-action" data-id="${item.id}" data-action="contacted">已联系</button> <button class="edit-button pickup-action" data-id="${item.id}" data-action="reject">拒绝</button>`; if (item.status === 'WAIT_ARRIVAL') actions = `<input class="voucher-input" data-id="${item.id}" placeholder="备用码（扫码失败时）"><button class="edit-button pickup-action" data-id="${item.id}" data-action="verify">备用核销</button> <button class="edit-button pickup-action" data-id="${item.id}" data-action="reject">拒绝</button>`; return `<tr><td><strong>${escapeHtml(item.request_no)}</strong><small>${escapeHtml(formatChinaTime(item.created_at))}</small></td><td>${escapeHtml(item.user_name)}<small>${escapeHtml(item.contact_name)} ${escapeHtml(item.contact_mobile)}</small></td><td>${escapeHtml(item.gift_name)}<small>${escapeHtml(item.store_name)}</small></td><td><span class="status ${item.status === 'PICKED_UP' ? 'PUBLISHED' : item.status === 'REJECTED' ? 'OFFLINE' : 'DRAFT'}">${pickupStatus[item.status] || item.status}</span></td><td>${escapeHtml(item.voucher_code)}</td><td>${actions}</td></tr>`; }).join('');
  document.querySelectorAll('.pickup-action').forEach((button) => button.addEventListener('click', () => runPickupAction(button)));
}

async function runPickupAction(button) {
  if (button.dataset.action === 'reject') {
    const confirmed = await askConfirmation('确认拒绝这条领取申请？', '拒绝后会退回用户积分并恢复可用库存，原申请记录仍会保留。', '确认拒绝');
    if (!confirmed) return;
  }
  const payload = { requestId: crypto.randomUUID(), remark: '后台处理' };
  if (button.dataset.action === 'verify') payload.voucherCode = document.querySelector(`.voucher-input[data-id="${button.dataset.id}"]`).value.trim();
  try {
    await api(`/api/staff/pickups/${button.dataset.id}/${button.dataset.action}`, { method: 'POST', body: JSON.stringify(payload) });
    toast('领取申请状态已更新');
    if (state.staff?.role === 'STORE_VERIFIER') await loadPickups();
    else await Promise.all([loadPickups(), loadGifts()]);
  } catch (error) { toast(error.message, true); }
}

function askConfirmation(title, message, confirmLabel = '确认') {
  const dialog = $('#confirm-dialog'); $('#confirm-title').textContent = title; $('#confirm-message').textContent = message; $('#confirm-submit').textContent = confirmLabel;
  return new Promise((resolve) => {
    const finish = (value) => { dialog.close(); resolve(value); };
    $('#confirm-cancel').onclick = () => finish(false); $('#confirm-submit').onclick = () => finish(true);
    dialog.oncancel = (event) => { event.preventDefault(); finish(false); }; dialog.showModal();
  });
}

function fileDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('文件读取失败'));
    reader.readAsDataURL(file);
  });
}

function videoMetadataAndCover(file) {
  return new Promise((resolve, reject) => {
    const video = document.createElement('video');
    const objectUrl = URL.createObjectURL(file);
    let durationSeconds = 0;
    let completed = false;
    const cleanup = () => { URL.revokeObjectURL(objectUrl); video.removeAttribute('src'); video.load(); };
    const fail = () => { if (completed) return; completed = true; cleanup(); reject(new Error('无法读取视频，请确认文件可以正常播放')); };
    const capture = () => {
      if (completed || !video.videoWidth || !video.videoHeight) return;
      completed = true;
      const scale = Math.min(1, 1280 / video.videoWidth);
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
      canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
      canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
      const coverDataUrl = canvas.toDataURL('image/jpeg', 0.86);
      cleanup();
      resolve({ durationSeconds, coverDataUrl });
    };
    video.preload = 'auto'; video.muted = true; video.playsInline = true;
    video.onerror = fail;
    video.onloadedmetadata = () => {
      if (!Number.isFinite(video.duration) || video.duration <= 0) { fail(); return; }
      durationSeconds = Math.max(1, Math.ceil(video.duration));
      if (video.duration > 0.2) video.currentTime = Math.min(0.1, video.duration / 2);
    };
    video.onseeked = capture;
    video.onloadeddata = () => { if (video.duration <= 0.2) capture(); };
    video.src = objectUrl;
  });
}

async function uploadVideoFile(file, onProgress) {
  const capability = await api('/api/admin/uploads/video-capabilities');
  if (capability.directUpload) {
    const ticket = await api('/api/admin/uploads/oss/init', {
      method: 'POST', body: JSON.stringify({filename: file.name, size: file.size})
    });
    await new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open('PUT', ticket.uploadUrl);
      Object.entries(ticket.headers || {}).forEach(([name, value]) => request.setRequestHeader(name, value));
      request.upload.onprogress = event => {
        if (event.lengthComputable) onProgress(Math.min(99, Math.round(event.loaded * 100 / event.total)));
      };
      request.onload = () => request.status >= 200 && request.status < 300
        ? resolve() : reject(new Error('视频上传失败，请重试'));
      request.onerror = () => reject(new Error('视频上传失败，请检查网络后重试'));
      request.onabort = () => reject(new Error('视频上传已取消'));
      request.send(file);
    });
    const result = await api('/api/admin/uploads/oss/complete', {
      method:'POST', body:JSON.stringify({uploadId:ticket.uploadId})
    });
    onProgress(100);
    return result;
  }
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open('POST', `/api/admin/uploads/videos?filename=${encodeURIComponent(file.name)}`);
    request.setRequestHeader('Authorization', `Bearer ${state.token}`);
    request.setRequestHeader('Content-Type', file.type || 'application/octet-stream');
    request.upload.onprogress = (event) => { if (event.lengthComputable) onProgress(Math.round(event.loaded * 100 / event.total)); };
    request.onload = () => {
      const data = (() => { try { return JSON.parse(request.responseText); } catch { return {}; } })();
      if (request.status >= 200 && request.status < 300) { resolve(data); return; }
      if (request.status === 401) showLogin();
      reject(new Error(data.message || '视频上传失败'));
    };
    request.onerror = () => reject(new Error('视频上传失败，请检查网络后重试'));
    request.onabort = () => reject(new Error('视频上传已取消'));
    request.send(file);
  });
}

async function uploadCoverDataUrl(dataUrl) {
  return api('/api/admin/uploads/images', { method: 'POST', body: JSON.stringify({ dataUrl }) });
}

async function openVideo(id = null) {
  const form = $('#video-form');
  form.reset();
  state.videoAutoCoverDataUrl = '';
  state.videoManualCoverDataUrl = '';
  form.elements.mediaUrl.value = '';
  form.elements.coverUrl.value = '';
  form.elements.durationSeconds.value = 0;
  form.elements.rewardIntervalSeconds.value = state.rewardDefaults?.interval || 30;
  form.elements.rewardPoints.value = state.rewardDefaults?.points || 1;
  form.elements.status.value = 'PUBLISHED';
  form.elements.category.value = '氢氧知识';
  form.elements.id.value = '';
  form.elements.subtitleCues.value = '[]';
  state.subtitleDirty = false;
  $('#subtitle-retry').hidden = true;
  $('#subtitle-status').textContent = '保存视频后自动生成字幕';
  $('#video-upload-progress').hidden = true;
  $('#video-upload-progress').value = 0;
  $('#video-cover-preview').hidden = true;
  $('#video-cover-preview').removeAttribute('src');
  $('#video-file-status').textContent = '支持 MP4、WebM，最大5GB；编辑时不重新选择则保留原视频。';
  $('#video-cover-status').textContent = '选择视频后自动截取第一帧，也可以在这里手动上传封面。';
  $('#form-error').textContent = '';
  $('#dialog-title').textContent = id ? '编辑视频' : '发布视频';
  if (id) {
    let video;
    try { video = await api(`/api/admin/videos/${Number(id)}`); }
    catch (error) { toast(error.message, true); return; }
    Object.entries({ id: video.id, title: video.title, category: video.category, collectionId: video.collection_id || '', status: video.status, summary: video.summary, mediaUrl: video.media_url, coverUrl: video.cover_url || '', durationSeconds: video.duration_seconds, rewardIntervalSeconds: video.reward_interval_seconds, rewardPoints: video.reward_points, subtitleCues: JSON.stringify(video.subtitleCues || []) }).forEach(([key, value]) => { form.elements[key].value = value; });
    const labels = { QUEUED: '等待自动识别', SUBMITTING: '正在提交识别', RUNNING: '正在生成字幕', READY: '自动字幕已生成，请检查医学术语', EMPTY: '未识别到有效语音', FAILED: '字幕未生成，可稍后重试', UNKNOWN: '识别提交结果待核实', DISABLED: '未启用自动识别' };
    $('#subtitle-status').textContent = video.subtitleCues?.length ? `已有 ${video.subtitleCues.length} 条字幕` : (labels[video.autoSubtitle?.state] || '保存后可自动生成字幕');
    if (video.autoSubtitle?.error_code) $('#subtitle-status').textContent += `（${video.autoSubtitle.error_code}）`;
    $('#subtitle-retry').hidden = !!video.subtitleCues?.length || ['QUEUED', 'SUBMITTING', 'RUNNING', 'UNKNOWN'].includes(video.autoSubtitle?.state);
    $('#video-file-status').textContent = '当前视频已保存；只有需要替换时才重新选择文件。';
    if (video.cover_url) { $('#video-cover-preview').src = video.cover_url; $('#video-cover-preview').hidden = false; }
  }
  refreshEnhancedSelects(form);
  $('#video-dialog').showModal();
}

function toast(message, bad = false) {
  const element = $('#toast');
  element.textContent = message;
  element.classList.toggle('bad', bad);
  element.hidden = false;
  setTimeout(() => { element.hidden = true; }, 2600);
}

function enableHintEditing() {
  document.querySelectorAll('.page-section p.muted').forEach((hint, index) => {
    const key = `adminHint:${hint.closest('.page-section')?.id || 'page'}:${index}`;
    const saved = localStorage.getItem(key);
    if (saved) hint.textContent = saved;
    hint.classList.add('hint-editable');
    const pencil = document.createElement('button');
    pencil.type = 'button'; pencil.className = 'hint-pencil'; pencil.setAttribute('aria-label', '编辑提示文字'); pencil.textContent = '✎';
    pencil.addEventListener('click', () => {
      const value = window.prompt('修改这段提示文字', hint.textContent);
      if (value === null || !value.trim()) return;
      hint.textContent = value.trim(); localStorage.setItem(key, value.trim()); toast('提示文字已保存');
    });
    hint.parentElement.appendChild(pencil);
  });
}

$('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  $('#login-error').textContent = '';
  const values = Object.fromEntries(new FormData(event.currentTarget));
  try {
    const data = await api('/api/admin/login', { method: 'POST', body: JSON.stringify(values) });
    state.token = data.token;
    sessionStorage.setItem('adminToken', state.token);
    await enterApp(data.staff);
  } catch (error) { $('#login-error').textContent = error.message; }
});

$('#video-form').elements.videoFile.addEventListener('change', async (event) => {
  const file = event.currentTarget.files[0];
  if (!file) return;
  if (file.size > 5 * 1024 * 1024 * 1024) { event.currentTarget.value = ''; $('#form-error').textContent = '视频文件不能超过5GB'; return; }
  $('#form-error').textContent = '';
  $('#video-file-status').textContent = `已选择 ${file.name}，正在读取时长和第一帧…`;
  try {
    const metadata = await videoMetadataAndCover(file);
    $('#video-form').elements.durationSeconds.value = metadata.durationSeconds;
    state.videoAutoCoverDataUrl = metadata.coverDataUrl;
    if (!state.videoManualCoverDataUrl) {
      $('#video-cover-preview').src = metadata.coverDataUrl;
      $('#video-cover-preview').hidden = false;
      $('#video-cover-status').textContent = '已自动截取第一帧；如需更换，可手动选择封面。';
    }
    $('#video-file-status').textContent = `已选择 ${file.name} · ${metadata.durationSeconds}秒，保存时上传到服务器。`;
  } catch (error) {
    event.currentTarget.value = '';
    state.videoAutoCoverDataUrl = '';
    $('#video-file-status').textContent = '视频读取失败，请重新选择 MP4 或 WebM 文件。';
    $('#form-error').textContent = error.message;
  }
});

$('#video-form').elements.coverFile.addEventListener('change', async (event) => {
  const file = event.currentTarget.files[0];
  if (!file) { state.videoManualCoverDataUrl = ''; return; }
  if (file.size > 3 * 1024 * 1024) { event.currentTarget.value = ''; $('#form-error').textContent = '手动封面不能超过3MB'; return; }
  try {
    state.videoManualCoverDataUrl = await fileDataUrl(file);
    $('#video-cover-preview').src = state.videoManualCoverDataUrl;
    $('#video-cover-preview').hidden = false;
    $('#video-cover-status').textContent = '已选择手动封面，保存后将覆盖自动截取的第一帧。';
  } catch (error) { $('#form-error').textContent = error.message; }
});

$('#video-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = Object.fromEntries(new FormData(form));
  const id = values.id;
  const videoFile = form.elements.videoFile.files[0];
  ['durationSeconds', 'rewardIntervalSeconds', 'rewardPoints'].forEach((key) => { values[key] = Number(values[key]); });
  delete values.id; delete values.videoFile; delete values.coverFile;
  if (!state.subtitleDirty) delete values.subtitleCues;
  if (!values.collectionId) delete values.collectionId;
  if (!videoFile && !values.mediaUrl) { $('#form-error').textContent = '请先选择需要上传的视频文件'; return; }
  const submitButton = form.querySelector('button[type="submit"]');
  const originalLabel = submitButton.textContent;
  submitButton.disabled = true;
  $('#form-error').textContent = '';
  try {
    if (videoFile) {
      const progress = $('#video-upload-progress'); progress.hidden = false; progress.value = 0;
      submitButton.textContent = '正在上传视频…';
      const uploadedVideo = await uploadVideoFile(videoFile, (percent) => { progress.value = percent; $('#video-file-status').textContent = `正在上传 ${videoFile.name}：${percent}%`; });
      values.mediaUrl = uploadedVideo.url;
      form.elements.mediaUrl.value = uploadedVideo.url;
      form.elements.videoFile.value = '';
      $('#video-file-status').textContent = `${videoFile.name} 已上传到服务器。`;
    }
    const coverDataUrl = state.videoManualCoverDataUrl || state.videoAutoCoverDataUrl;
    if (coverDataUrl) {
      submitButton.textContent = '正在保存封面…';
      const uploadedCover = await uploadCoverDataUrl(coverDataUrl);
      values.coverUrl = uploadedCover.url;
      form.elements.coverUrl.value = uploadedCover.url;
      form.elements.coverFile.value = '';
      state.videoAutoCoverDataUrl = '';
      state.videoManualCoverDataUrl = '';
    }
    submitButton.textContent = '正在保存内容…';
    await api(id ? `/api/admin/videos/${id}` : '/api/admin/videos', { method: id ? 'PATCH' : 'POST', body: JSON.stringify(values) });
    $('#video-dialog').close();
    await loadVideos();
    toast(id ? '视频已更新，用户端刷新后同步' : '视频已创建，用户端刷新后可见');
  } catch (error) { $('#form-error').textContent = error.message; }
  finally { submitButton.disabled = false; submitButton.textContent = originalLabel; }
});

$('#new-video').addEventListener('click', () => openVideo());
$('#refresh-button').addEventListener('click', () => loadVideos().catch((error) => toast(error.message, true)));
$('#close-dialog').addEventListener('click', () => $('#video-dialog').close());
$('#cancel-dialog').addEventListener('click', () => $('#video-dialog').close());
$('#logout-button').addEventListener('click', async () => { try { await api('/api/admin/logout', { method: 'POST' }); } finally { showLogin(); } });
$('#sidebar-toggle').addEventListener('click', () => { const collapsed = appView.classList.toggle('sidebar-collapsed'); localStorage.setItem('adminSidebarCollapsed', collapsed ? '1' : '0'); $('#sidebar-toggle').setAttribute('aria-label', collapsed ? '展开功能栏' : '收起功能栏'); $('#sidebar-toggle').title = collapsed ? '展开功能栏' : '收起功能栏'; });
document.querySelectorAll('.nav-item[data-section]').forEach((button) => button.addEventListener('click', () => switchSection(button.dataset.section).catch((error) => toast(error.message, true))));
$('#data-nav-toggle').addEventListener('click', () => setDataNavExpanded(!$('#data-nav-group').classList.contains('expanded')));
$('#refresh-users').addEventListener('click', () => loadUsers().catch((error) => toast(error.message, true)));
$('#refresh-watch').addEventListener('click', () => loadWatchDetails({ page: 1 }).catch((error) => toast(error.message, true)));
$('#watch-search').addEventListener('input', () => {
  clearTimeout(state.watchSearchTimer);
  state.watchSearchTimer = setTimeout(() => loadWatchDetails({ page: 1 }).catch((error) => toast(error.message, true)), 220);
});
$('#watch-sort').addEventListener('change', () => loadWatchDetails({ page: 1 }).catch((error) => toast(error.message, true)));
$('#watch-prev').addEventListener('click', () => loadWatchDetails({ page: Math.max(1, state.watchPage - 1) }).catch((error) => toast(error.message, true)));
$('#watch-next').addEventListener('click', () => loadWatchDetails({ page: Math.min(state.watchTotalPages, state.watchPage + 1) }).catch((error) => toast(error.message, true)));
$('#close-watch-detail').addEventListener('click', () => { $('#watch-detail-panel').hidden = true; });
$('#refresh-gifts').addEventListener('click', () => loadGifts().catch((error) => toast(error.message, true)));
$('#gift-store-filter').addEventListener('change', (event) => { state.selectedGiftStoreId = event.currentTarget.value; renderGifts(); });
$('#refresh-stores').addEventListener('click', () => loadStores().catch((error) => toast(error.message, true)));
$('#refresh-pickups').addEventListener('click', () => loadPickups().catch((error) => toast(error.message, true)));
$('#refresh-invites').addEventListener('click', () => loadInvites().catch((error) => toast(error.message, true)));
$('#refresh-dashboard').addEventListener('click', () => loadDashboard().catch((error) => toast(error.message, true)));
$('#config-form').addEventListener('submit', async (event) => { event.preventDefault(); const values = Object.fromEntries(new FormData(event.currentTarget)); try { const result = await api('/api/admin/configs', { method: 'PATCH', body: JSON.stringify({ values }) }); toast(result.rewardVideosUpdated ? `已保存，${result.rewardVideosUpdated} 个视频已更新奖励规则` : '业务参数已保存'); await Promise.all([loadSettings(), loadVideos()]); } catch (error) { $('#config-error').textContent = error.message; } });
$('#mobile-appearance-form').addEventListener('submit', async (event) => {
  event.preventDefault(); $('#appearance-error').textContent = '';
  const values = Object.fromEntries(new FormData(event.currentTarget));
  Object.keys(values).forEach((key) => { if (!key.startsWith('mini_') && key !== 'customer_service_phone') delete values[key]; });
  try {
    await api('/api/admin/configs', { method: 'PATCH', body: JSON.stringify({ values }) });
    toast('高级设置已保存，用户刷新后生效');
    await loadAdvanced();
  } catch (error) { $('#appearance-error').textContent = error.message; }
});
$('#new-poster-template').addEventListener('click', () => resetPosterTemplateForm());
$('#cancel-poster-template').addEventListener('click', () => { $('#poster-template-form').hidden = true; });
$('#poster-template-file').addEventListener('change', async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  if (file.size > 3 * 1024 * 1024) { $('#poster-template-error').textContent = '图片不能超过3MB'; event.target.value = ''; return; }
  try {
    $('#poster-template-file-status').textContent = '正在上传…';
    const dataUrl = await readFileAsDataUrl(file);
    const size = await readImageSize(dataUrl);
    const uploaded = await api('/api/admin/uploads/images', { method: 'POST', body: JSON.stringify({ dataUrl, kind: 'poster' }) });
    state.posterImageUrl = uploaded.url;
    const form = $('#poster-template-form');
    form.elements.imageUrl.value = uploaded.url;
    form.elements.width.value = size.width;
    form.elements.height.value = size.height;
    const preview = $('#poster-template-preview');
    preview.src = uploaded.url;
    preview.hidden = false;
    $('#poster-template-empty').hidden = true;
    $('#poster-template-file-status').textContent = `上传完成：${size.width}×${size.height}`;
  } catch (error) {
    $('#poster-template-error').textContent = error.message;
    $('#poster-template-file-status').textContent = '上传失败，请重新选择';
  } finally { event.target.value = ''; }
});
$('#poster-template-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const id = form.elements.id.value;
  const values = Object.fromEntries(new FormData(form));
  values.width = Number(values.width); values.height = Number(values.height);
  values.qrX = Number(values.qrX); values.qrY = Number(values.qrY); values.qrSize = Number(values.qrSize); values.sortOrder = Number(values.sortOrder);
  if (!values.imageUrl) { $('#poster-template-error').textContent = '请先选择海报图片'; return; }
  $('#poster-template-error').textContent = '';
  try {
    await api(id ? `/api/admin/poster-templates/${id}` : '/api/admin/poster-templates', { method: id ? 'PATCH' : 'POST', body: JSON.stringify(values) });
    form.hidden = true;
    await loadAdvanced();
    toast(id ? '海报模板已更新' : '海报模板已加入图库');
  } catch (error) { $('#poster-template-error').textContent = error.message; }
});
document.querySelectorAll('[data-background-key]').forEach((input) => input.addEventListener('change', () => uploadAppearanceBackground(input)));
document.querySelectorAll('[data-restore-background]').forEach((button) => button.addEventListener('click', (event) => {
  event.preventDefault();
  event.stopPropagation();
  const key = button.dataset.restoreBackground;
  const form = $('#mobile-appearance-form');
  form.elements[key].value = state.configDefaults[key] ?? '';
  const preview = form.querySelector(`[data-preview="${key}"]`);
  preview.hidden = true;
  preview.removeAttribute('src');
  const defaultPreview = form.querySelector(`[data-default-preview="${key}"]`);
  if (defaultPreview) defaultPreview.hidden = false;
  button.closest('.background-upload').querySelector('span').textContent = '选择替换图片';
}));
$('#restore-appearance-text').addEventListener('click', () => {
  const form = $('#mobile-appearance-form');
  Array.from(form.elements).forEach((element) => {
    if (element.name?.startsWith('mini_') && !element.name.endsWith('_background_url') && Object.prototype.hasOwnProperty.call(state.configDefaults, element.name)) element.value = state.configDefaults[element.name];
  });
  toast('默认文字已填入，点击保存后生效');
});
$('#staff-create-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('[type="submit"]');
  if (button.disabled) return;
  const values = Object.fromEntries(new FormData(form)), id = values.id;
  delete values.id;
  values.storeId = values.storeId ? Number(values.storeId) : null;
  if (!values.memberId) delete values.memberId; else values.memberId = Number(values.memberId);
  if (id) { values.newPassword = values.initialPassword; delete values.initialPassword; }
  const confirmed = await askConfirmation('确认保存工作人员权限？', values.role === 'ADMIN' ? '该账号可管理全部后台与门店。' : values.storeId ? '该账号仅可核销所选门店的领取凭证。' : '暂未分配门店，该账号不能核销。', '确认保存');
  if (!confirmed) return;
  button.disabled = true; $('#staff-create-error').textContent = '';
  try {
    await api(id ? `/api/admin/staff/${id}` : '/api/admin/staff', { method: id ? 'PATCH' : 'POST', body: JSON.stringify(values) });
    $('#staff-dialog').close(); toast('工作人员账号已保存'); await loadSettings();
  } catch (error) { $('#staff-create-error').textContent = error.message; }
  finally { button.disabled = false; }
});
$('#staff-role-select').addEventListener('change', () => {
  const form = $('#staff-create-form');
  form.elements.storeId.disabled = form.elements.role.value === 'ADMIN';
  refreshEnhancedSelects(form);
});
$('#new-staff').addEventListener('click', () => openStaffDialog());
$('#close-staff').addEventListener('click', () => $('#staff-dialog').close());
function openStaffDialog(id = null) {
  staffMemberSearchRevision += 1;
  const form = $('#staff-create-form'); form.reset(); form.elements.id.value = id || ''; form.elements.memberId.value = '';
  $('#staff-member-search').value = ''; $('#staff-member-results').innerHTML = ''; $('#staff-member-selected').textContent = '';
  $('#staff-create-error').textContent = ''; $('#staff-dialog-title').textContent = id ? '编辑工作人员' : '新增工作人员';
  form.elements.storeId.innerHTML = '<option value="">暂不分配门店</option>' + (state.staffStores || []).map((store) => `<option value="${store.id}">${escapeHtml(store.name)}</option>`).join('');
  const item = state.staffAccounts?.find((account) => account.id === id);
  if (item) {
    Object.entries({username:item.username,displayName:item.display_name,wechatMobile:item.wechat_mobile || '',role:item.role,status:item.status,storeId:item.store_id || ''}).forEach(([key,value]) => { form.elements[key].value = value; });
    $('#staff-member-selected').textContent = item.wechat_name ? `已关联：${item.wechat_name}` : '未关联微信，可查找用户后关联';
  }
  form.elements.initialPassword.required = !id;
  form.elements.storeId.disabled = form.elements.role.value === 'ADMIN';
  refreshEnhancedSelects(form); $('#staff-dialog').showModal();
}
let staffMemberSearchRevision = 0;
$('#staff-member-search').addEventListener('input', async (event) => {
  const query = event.target.value.trim(), revision = ++staffMemberSearchRevision;
  $('#staff-member-results').innerHTML = '';
  if (!query) return;
  try {
    const result = await api('/api/admin/users');
    if (revision !== staffMemberSearchRevision) return;
    const users = result.items.filter((u) => u.status === 'ACTIVE' && (u.mobile.includes(query) || u.name.includes(query) || String(u.id) === query)).slice(0,10);
    $('#staff-member-results').innerHTML = users.map((u) => `<button type="button" class="ghost" data-user="${u.id}">${escapeHtml(u.name)} · ${escapeHtml(u.mobile || '未登记手机')} · #${u.id}</button>`).join('') || '<p class="muted">未找到用户。可先创建账号，用户登录小程序后再关联。</p>';
    document.querySelectorAll('[data-user]').forEach((button) => button.addEventListener('click', () => {
      const user = users.find((u) => u.id === Number(button.dataset.user));
      const form = $('#staff-create-form');
      form.elements.memberId.value = user.id; form.elements.displayName.value = user.name; form.elements.wechatMobile.value = user.mobile || '';
      if (!form.elements.username.value) form.elements.username.value = user.mobile || '';
      $('#staff-member-selected').textContent = `已选择：${user.name} · #${user.id}`;
      $('#staff-member-results').innerHTML = '';
    }));
  } catch (error) { $('#staff-create-error').textContent = error.message; }
});
$('#new-gift').addEventListener('click', () => openGiftDialog());
$('#new-store').addEventListener('click', () => openStoreDialog());
['video-search', 'video-status-filter', 'video-collection-filter'].forEach((id) => $(`#${id}`).addEventListener('input', renderVideos));
['user-search', 'user-status-filter'].forEach((id) => $(`#${id}`).addEventListener('input', () => renderUsers()));
['invite-search', 'invite-status-filter'].forEach((id) => $(`#${id}`).addEventListener('input', () => loadInvites().catch((error) => toast(error.message, true))));
$('#video-select-all').addEventListener('change', (event) => { document.querySelectorAll('.video-select').forEach((box) => { box.checked = event.target.checked; const id = Number(box.dataset.id); event.target.checked ? state.selectedVideos.add(id) : state.selectedVideos.delete(id); }); updateBulkBars(); });
$('#user-select-all').addEventListener('change', (event) => { document.querySelectorAll('.user-select').forEach((box) => { box.checked = event.target.checked; const id = Number(box.dataset.id); event.target.checked ? state.selectedUsers.add(id) : state.selectedUsers.delete(id); }); updateBulkBars(); });
$('#new-collection').addEventListener('click', async () => { const name = window.prompt('请输入合集名称'); if (!name?.trim()) return; try { await api('/api/admin/video-collections', { method: 'POST', body: JSON.stringify({ name: name.trim() }) }); await loadVideos(); toast('合集已创建'); } catch (error) { toast(error.message, true); } });
document.querySelectorAll('[data-video-bulk]').forEach((button) => button.addEventListener('click', async () => {
  const action = button.dataset.videoBulk;
  if (action === 'clear') { state.selectedVideos.clear(); renderVideos(); return; }
  const selectedIds = [...state.selectedVideos];
  if (action === 'DELETE') {
    const confirmed = await askConfirmation('确认批量删除视频？', `将删除已选择的 ${selectedIds.length} 条视频；已有观看时长与积分记录会保留。`, '确认删除');
    if (!confirmed) return;
  }
  try {
    await Promise.all(selectedIds.map((id) => action === 'DELETE'
      ? api(`/api/admin/videos/${id}`, { method: 'DELETE' })
      : api(`/api/admin/videos/${id}`, { method: 'PATCH', body: JSON.stringify({ status: action }) })));
    state.selectedVideos.clear();
    await loadVideos();
    toast(action === 'DELETE' ? '所选视频已删除' : '视频状态已批量更新');
  } catch (error) { toast(error.message, true); }
}));
document.querySelectorAll('[data-user-bulk]').forEach((button) => button.addEventListener('click', async () => { if (button.dataset.userBulk === 'clear') { state.selectedUsers.clear(); renderUsers(); return; } try { await Promise.all([...state.selectedUsers].map((id) => { const user = state.users.find((item) => item.id === id); return api(`/api/admin/users/${id}`, { method: 'PATCH', body: JSON.stringify({ name: user.name, mobile: user.mobile || '', tags: user.tags || '', notes: user.notes || '', status: button.dataset.userBulk }) }); })); state.selectedUsers.clear(); await loadUsers(); toast('会员状态已批量更新'); } catch (error) { toast(error.message, true); } }));
async function deleteCatalog(kind) {
  const form = $(`#${kind}-form`), id = form.elements.id.value;
  if (!id) return;
  const label = kind === 'gift' ? '礼品' : '门店';
  const message = kind === 'gift' ? '删除后所有门店都不再提供此礼品，已有领取和核销记录保留。有未完成领取申请时不能删除。' : '删除后用户不能再选择此门店，已有领取和核销记录保留。有未完成领取申请时不能删除。';
  if (!await askConfirmation(`确认删除${label}“${form.elements.name.value}”？`, message, `删除${label}`)) return;
  const button = $(`#delete-${kind}`); button.disabled = true;
  try {
    await api(`/api/admin/${kind === 'gift' ? 'gifts' : 'stores'}/${id}`, { method: 'DELETE' });
    $(`#${kind}-dialog`).close();
    await loadStores(); await loadGifts();
    toast(`${label}已删除`);
  } catch (error) { $(`#${kind}-error`).textContent = error.message; }
  finally { button.disabled = false; }
}
$('#delete-gift').addEventListener('click', () => deleteCatalog('gift'));
$('#delete-store').addEventListener('click', () => deleteCatalog('store'));
document.querySelectorAll('[data-close-gift]').forEach((button) => button.addEventListener('click', () => $('#gift-dialog').close()));
document.querySelectorAll('[data-close-store]').forEach((button) => button.addEventListener('click', () => $('#store-dialog').close()));
document.querySelectorAll('[data-stock-mode]').forEach((button) => button.addEventListener('click', () => setGiftStockMode(button.dataset.stockMode)));
['stockAdjustment', 'availableQuantity'].forEach((name) => $('#gift-form').elements[name].addEventListener('input', updateGiftStockPreview));
$('#gift-form').elements.storeId.addEventListener('change', updateGiftStockPreview);
$('#gift-image-file').addEventListener('change', async (event) => { try { await uploadGiftImage(event.target.files[0]); } catch (error) { $('#gift-error').textContent = error.message; $('#gift-upload-state').textContent = '上传失败'; } });
$('#gift-detail-files').addEventListener('change', async (event) => { try { await uploadGiftDetails([...event.target.files]); } catch (error) { $('#gift-error').textContent = error.message; } });
$('#gift-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('[type="submit"]');
  if (button.disabled) return;
  const values = Object.fromEntries(new FormData(form)), id = values.id;
  delete values.id; delete values.stockAdjustment;
  ['pointsCost','coinsCost','marketPrice'].forEach((key) => { values[key] = Number(values[key] || 0); });
  values.imageUrls = state.giftImageUrls;
  if (id) { delete values.storeId; delete values.availableQuantity; }
  else { values.storeId = Number(values.storeId); values.availableQuantity = Number(values.availableQuantity || 0); }
  button.disabled = true;
  try {
    const result = await api(id ? `/api/admin/gifts/${id}` : '/api/admin/gifts', { method: id ? 'PATCH' : 'POST', body: JSON.stringify(values) });
    await loadGifts();
    if (id) $('#gift-dialog').close();
    else { $('#gift-dialog').close(); openGiftDialog(result.id); }
    toast(id ? '礼品资料已更新' : '礼品已创建，可继续配置其他门店库存');
  } catch (error) { $('#gift-error').textContent = error.message; }
  finally { button.disabled = false; }
});
$('#store-form').addEventListener('submit', async (event) => { event.preventDefault(); const form = event.currentTarget; const values = Object.fromEntries(new FormData(form)); const id = values.id; delete values.id; $('#store-error').textContent = ''; try { await api(id ? `/api/admin/stores/${id}` : '/api/admin/stores', { method: id ? 'PATCH' : 'POST', body: JSON.stringify(values) }); $('#store-dialog').close(); await Promise.all([loadStores(), loadGifts()]); toast(id ? '门店信息已更新' : '门店已添加'); } catch (error) { $('#store-error').textContent = error.message; } });
document.querySelectorAll('[data-close-member]').forEach((button) => button.addEventListener('click', () => $('#member-dialog').close()));
$('#member-form').addEventListener('submit', async (event) => { event.preventDefault(); const values = Object.fromEntries(new FormData(event.currentTarget)); const id = values.id; delete values.id; try { await api(`/api/admin/users/${id}`, { method: 'PATCH', body: JSON.stringify(values) }); $('#member-dialog').close(); await loadUsers(); toast('会员资料已保存'); } catch (error) { $('#member-error').textContent = error.message; } });
document.querySelectorAll('[data-close-points]').forEach((button) => button.addEventListener('click', () => $('#points-dialog').close()));
$('#points-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const values = Object.fromEntries(new FormData(event.currentTarget));
  values.userId = Number(values.userId); values.amount = Number(values.amount); values.requestId = crypto.randomUUID();
  try { await api(`/api/admin/${values.currency === 'coins' ? 'coins' : 'points'}/adjust`, { method: 'POST', body: JSON.stringify(values) }); $('#points-dialog').close(); await loadUsers(); await loadLedger(values.userId, $('#points-user-name').textContent.replace('正在调整：', '')); toast('余额已调整并写入流水'); }
  catch (error) { $('#points-error').textContent = error.message; }
});

(async function bootstrap() {
  enhanceSelects();
  enableHintEditing();
  if (localStorage.getItem('adminSidebarCollapsed') === '1') { appView.classList.add('sidebar-collapsed'); $('#sidebar-toggle').setAttribute('aria-label', '展开功能栏'); $('#sidebar-toggle').title = '展开功能栏'; }
  if (!state.token) return showLogin();
  try {
    const data = await api('/api/admin/me');
    await enterApp(data.staff);
  } catch { showLogin(); }
}());

$('#subtitle-file').addEventListener('change', async event => {
  const file = event.target.files[0]; if (!file) return;
  try {
    if (file.size > 2 * 1024 * 1024) throw new Error('字幕文件不能超过 2MB');
    const cues = parseSubtitles(await file.text());
    $('#video-form').elements.subtitleCues.value = JSON.stringify(cues);
    state.subtitleDirty = true;
    $('#subtitle-status').textContent = `已读取 ${cues.length} 条字幕，保存视频后生效`;
  } catch (error) { $('#form-error').textContent = error.message; event.target.value = ''; }
});
$('#clear-subtitles').addEventListener('click', () => {
  state.subtitleDirty = true;
  $('#video-form').elements.subtitleCues.value = '[]'; $('#subtitle-file').value = '';
  $('#subtitle-status').textContent = '字幕将在保存视频后移除';
});

$('#subtitle-retry').addEventListener('click', async () => {
  const id = $('#video-form').elements.id.value;
  if (!id) return;
  const button = $('#subtitle-retry'); button.disabled = true;
  try {
    await api(`/api/admin/videos/${id}/auto-subtitles`, { method: 'POST', body: '{}' });
    $('#subtitle-status').textContent = '已加入字幕生成队列'; button.hidden = true;
  } catch (error) { $('#subtitle-status').textContent = error.message; }
  finally { button.disabled = false; }
});

function updateWatchRewardPreview() {
  const form = $('#watch-reward-form');
  const seconds = Number(form.elements.watch_reward_interval_seconds.value);
  const points = Number(form.elements.watch_reward_points.value);
  $('#watch-reward-preview').textContent = seconds >= 30 && points >= 1 ? `每累计 ${seconds} 秒有效观看，获得 ${points} 分；各视频奖励上限按时长自动计算。` : '';
}
$('#watch-reward-form').addEventListener('input', updateWatchRewardPreview);
$('#watch-reward-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const button = form.querySelector('[type="submit"]');
  if (button.disabled) return;
  const values = Object.fromEntries(new FormData(form));
  button.disabled = true;
  button.textContent = '正在应用…';
  $('#watch-reward-error').textContent = '';
  try {
    const result = await api('/api/admin/configs', { method: 'PATCH', body: JSON.stringify({ values }) });
    toast(`观看奖励已保存，已同步全部视频（本次更新 ${result.rewardVideosUpdated} 个）`);
    await Promise.all([loadSettings(), loadVideos()]);
  } catch (error) { $('#watch-reward-error').textContent = error.message; }
  finally { button.disabled = false; button.textContent = '保存并应用到所有视频'; }
});

function renderGiftStoreStocks(giftId) {
  $('#gift-store-stocks').innerHTML = state.stores.map((store) => {
    const stock = state.gifts.find((gift) => gift.id === giftId && Number(gift.store_id) === store.id);
    return `<div class="store-stock-row" data-store="${store.id}"><div><strong>${escapeHtml(store.name)}${store.status === 'ACTIVE' ? '' : '（停用）'}</strong><small>${stock ? `可用 ${stock.available_quantity} · 待领取 ${stock.locked_quantity} · 已核销 ${stock.redeemed_quantity}` : '尚未配置库存'}</small></div><div class="store-stock-controls"><label>可用库存（件）<input type="number" min="0" max="1000000000" step="1" value="${stock?.available_quantity ?? 0}" aria-label="${escapeHtml(store.name)}可用库存"></label><button type="button" class="ghost save-store-stock" data-before="${stock?.available_quantity ?? 0}">${stock ? '保存该店' : '添加库存'}</button></div><p class="error" role="alert"></p></div>`;
  }).join('') || '<p class="muted">请先在门店管理中添加门店。</p>';
  document.querySelectorAll('.save-store-stock').forEach((button) => button.addEventListener('click', async () => {
    const row = button.closest('.store-stock-row'), input = row.querySelector('input');
    if (!input.reportValidity() || !input.value || button.disabled) return;
    button.disabled = true;
    row.querySelector('.error').textContent = '';
    try {
      await api(`/api/admin/inventory/${row.dataset.store}/${giftId}`, { method: 'PATCH', body: JSON.stringify({ availableQuantity: Number(input.value), expectedAvailable: Number(button.dataset.before) }) });
      button.dataset.before = input.value;
      button.textContent = '已保存';
      toast('该门店库存已保存');
      // Refresh catalog data without discarding other stores' unsaved inputs.
      await loadGifts();
      const stock = state.gifts.find((gift) => gift.id === giftId && Number(gift.store_id) === Number(row.dataset.store));
      if (stock) row.querySelector('small').textContent = `可用 ${stock.available_quantity} · 待领取 ${stock.locked_quantity} · 已核销 ${stock.redeemed_quantity}`;
    } catch (error) { row.querySelector('.error').textContent = error.message; }
    finally { button.disabled = false; }
  }));
}
$('#refresh-gift-stock').addEventListener('click', async () => {
  try { await loadGifts(); renderGiftStoreStocks(Number($('#gift-form').elements.id.value)); }
  catch (error) { $('#gift-error').textContent = error.message; }
});

$('#mobile-appearance-form').addEventListener('invalid', (event) => { const details = event.target.closest('details'); if (details) details.open = true; }, true);

$('#own-account-button').addEventListener('click', () => {
  const form = $('#own-account-form'); form.reset(); form.elements.username.value = state.staff.username || '';
  $('#own-account-error').textContent = ''; $('#own-account-dialog').showModal();
});
$('#close-own-account').addEventListener('click', () => $('#own-account-dialog').close());
$('#own-account-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const form = event.currentTarget, button = form.querySelector('[type="submit"]');
  if (button.disabled) return;
  const values = Object.fromEntries(new FormData(form));
  if (values.newPassword !== values.confirmPassword) { $('#own-account-error').textContent = '两次新密码不一致'; return; }
  delete values.confirmPassword; button.disabled = true; $('#own-account-error').textContent = '';
  try { await api('/api/staff/account',{method:'PATCH',body:JSON.stringify(values)}); form.reset(); $('#own-account-dialog').close(); showLogin(); toast('账号已更新，请使用新信息登录'); }
  catch(error) { $('#own-account-error').textContent = error.message; }
  finally { button.disabled = false; }
});

$('#edit-invite-policy').addEventListener('click', async () => {
  try {
    await switchSection('settings');
    const input = $('#config-form').elements.invite_batch_points || $('#config-form').elements.invite_inviter_coins;
    if (!input) return;
    input.scrollIntoView({ block: 'center', behavior: 'auto' });
    input.focus({ preventScroll: true });
  } catch (error) { toast(error.message, true); }
});

function renderStorePhotos() {
 const urls=JSON.parse($('#store-form').elements.imageUrls.value || '[]');
 $('#store-photo-previews').innerHTML=urls.map((url,i)=>`<div><img src="${escapeHtml(url)}" alt="门店照片${i+1}"><button type="button" data-photo-index="${i}">删除照片</button></div>`).join('');
 $('#store-photo-previews').querySelectorAll('button').forEach(button=>button.onclick=()=>{urls.splice(Number(button.dataset.photoIndex),1);$('#store-form').elements.imageUrls.value=JSON.stringify(urls);renderStorePhotos();});
}
$('#store-photo-files').addEventListener('change',async event=>{
 const input=event.target,form=$('#store-form'),submit=form.querySelector('[type="submit"]');
 const files=Array.from(input.files),urls=JSON.parse(form.elements.imageUrls.value || '[]');
 if(urls.length+files.length>12){$('#store-photo-status').textContent='最多上传12张照片';input.value='';return;}
 input.disabled=true;submit.disabled=true;
 try {
  for(const [index,file] of files.entries()) {
   $('#store-photo-status').textContent=`正在上传 ${index+1}/${files.length}`;
   const dataUrl=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result);r.onerror=()=>reject(new Error('照片读取失败'));r.readAsDataURL(file);});
   const uploaded=await api('/api/admin/uploads/images',{method:'POST',body:JSON.stringify({kind:'background',dataUrl})});
   urls.push(uploaded.url);form.elements.imageUrls.value=JSON.stringify(urls);renderStorePhotos();
  }
  $('#store-photo-status').textContent='上传完成，保存门店后生效';
 }catch(error){$('#store-photo-status').textContent=error.message;}
 finally{input.disabled=false;submit.disabled=false;input.value='';}
});
for(const id of ['playback-policy-form','activity-rules-form']) {
 $('#'+id).addEventListener('submit',async event=>{
  event.preventDefault();const form=event.currentTarget,button=form.querySelector('button');button.disabled=true;form.querySelector('.error').textContent='';
  try{await api('/api/admin/configs',{method:'PATCH',body:JSON.stringify({values:Object.fromEntries(new FormData(form))})});toast('设置已保存');}
  catch(error){form.querySelector('.error').textContent=error.message;}
  finally{button.disabled=false;}
 });
}

function renderActivityRulesPreview(){ $("#activity-rules-preview").innerHTML=ActivityMarkdown.render($("#activity-rules-form").elements.mini_activity_rules.value); }
$("#activity-rules-form").elements.mini_activity_rules.addEventListener("input",renderActivityRulesPreview);

let collectionOrderDraft = [];
let editingCollectionId = null;
let collectionManagerBusy = false;
function renderCollectionOrder() {
  $('#collection-order-list').innerHTML = collectionOrderDraft.map((item, index) => `<div class="collection-order-row">${editingCollectionId === item.id ? `<input class="collection-name-input" data-name-id="${item.id}" maxlength="80" value="${escapeHtml(item.name)}" aria-label="修改合集名称">` : `<strong>${escapeHtml(item.name)}</strong>`}<div class="table-actions"><button class="ghost" data-collection-id="${item.id}" data-collection-action="${editingCollectionId === item.id ? 'save' : 'edit'}">${editingCollectionId === item.id ? '保存名称' : '修改'}</button><button class="danger-link" data-collection-id="${item.id}" data-collection-action="delete">删除</button><button class="ghost" data-order-index="${index}" data-order-step="-1" ${index === 0 ? 'disabled' : ''}>上移</button><button class="ghost" data-order-index="${index}" data-order-step="1" ${index === collectionOrderDraft.length - 1 ? 'disabled' : ''}>下移</button></div></div>`).join('') || '<p>暂无合集</p>';
}
$('#sort-collections').addEventListener('click', async () => {
  try { editingCollectionId = null; $('#collection-manager-error').textContent = ''; const data = await api('/api/admin/video-collections'); collectionOrderDraft = data.items.filter(item => item.status === 'ACTIVE'); renderCollectionOrder(); $('#collection-order-dialog').showModal(); }
  catch (error) { toast(error.message, true); }
});
$('#collection-order-list').addEventListener('click', event => {
  const button = event.target.closest('[data-order-index]'); if (!button) return;
  const from = Number(button.dataset.orderIndex), to = from + Number(button.dataset.orderStep);
  if (to < 0 || to >= collectionOrderDraft.length) return;
  [collectionOrderDraft[from], collectionOrderDraft[to]] = [collectionOrderDraft[to], collectionOrderDraft[from]]; renderCollectionOrder();
});
for (const id of ['close-collection-order', 'cancel-collection-order']) $('#' + id).addEventListener('click', () => $('#collection-order-dialog').close());
$('#save-collection-order').addEventListener('click', async () => {
  const button = $('#save-collection-order'); button.disabled = true;
  try { await api('/api/admin/video-collections/order', {method: 'PATCH', body: JSON.stringify({ids: collectionOrderDraft.map(item => item.id)})}); $('#collection-order-dialog').close(); await loadVideos(); toast('合集顺序已保存'); }
  catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});

async function refreshCollectionManager() {
  const data = await api('/api/admin/video-collections');
  const remaining = new Map(data.items.filter(item => item.status === 'ACTIVE').map(item => [item.id, item]));
  collectionOrderDraft = collectionOrderDraft.flatMap(item => {const fresh = remaining.get(item.id); remaining.delete(item.id); return fresh ? [fresh] : [];}).concat([...remaining.values()]);
  renderCollectionOrder(); await loadVideos();
}
$('#collection-add-form').addEventListener('submit', async event => {
  event.preventDefault(); if (collectionManagerBusy) return;
  const input = $('#collection-add-name'), name = input.value.trim(); if (!name) return;
  collectionManagerBusy = true; const button = event.submitter; if(button) button.disabled = true;
  try {await api('/api/admin/video-collections', {method:'POST', body:JSON.stringify({name})}); input.value=''; await refreshCollectionManager(); $('#collection-manager-error').textContent=''; toast('合集已添加');}
  catch(error) {$('#collection-manager-error').textContent=error.message;}
  finally {collectionManagerBusy=false;if(button) button.disabled=false;}
});
$('#collection-order-list').addEventListener('click', async event => {
  const button = event.target.closest('[data-collection-action]'); if (!button || collectionManagerBusy) return;
  const id = Number(button.dataset.collectionId), action = button.dataset.collectionAction;
  if (action === 'edit') {editingCollectionId=id;renderCollectionOrder();$('#collection-order-list').querySelector(`[data-name-id="${id}"]`).focus();return;}
  const item = collectionOrderDraft.find(row => row.id === id); if(!item) return;
  if (action === 'delete' && !await askConfirmation('删除这个合集？', `“${item.name}”中的视频将移至未分组，视频、观看记录和积分都会保留。`, '删除合集')) return;
  collectionManagerBusy=true;button.disabled=true;
  try {
    const name = action === 'save' ? $('#collection-order-list').querySelector(`[data-name-id="${id}"]`).value.trim() : '';
    await api(`/api/admin/video-collections/${id}`, {method:action === 'delete' ? 'DELETE':'PATCH', body:JSON.stringify({name})});
    editingCollectionId=null;await refreshCollectionManager();$('#collection-manager-error').textContent='';toast(action === 'delete' ? '合集已删除，视频已保留':'名称已修改');
  } catch(error) {$('#collection-manager-error').textContent=error.message;}
  finally {collectionManagerBusy=false;button.disabled=false;}
});
