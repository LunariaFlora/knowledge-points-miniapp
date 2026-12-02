/* List selection is cleared when filters change; state-changing checks also run on the server. */
const PickupManager = (() => {
  let items = [], selected = new Set(), busy = false;
  const el = id => document.getElementById(id);
  function visible() {
    const query = el('pickup-search').value.trim().toLowerCase(), status = el('pickup-status-filter').value;
    return items.filter(item => (!status || (status === 'PENDING' ? ['WAIT_CONTACT','WAIT_ARRIVAL'].includes(item.status) : item.status === status)) && (!query || [item.request_no,item.user_name,item.contact_name,item.contact_mobile,item.gift_name,item.store_name].join(' ').toLowerCase().includes(query)));
  }
  function selection() {
    el('pickup-selected-count').textContent = selected.size;
    el('pickup-bulk-bar').hidden = !selected.size;
    const all = el('pickup-select-all'), shown = visible();
    all.checked = shown.length > 0 && shown.every(item => selected.has(item.id));
    all.indeterminate = selected.size > 0 && !all.checked;
    all.disabled = busy || !shown.length;
    el('pickup-bulk-delete').hidden = state.staff?.role !== 'ADMIN';
    document.querySelectorAll('[data-pickup-bulk],.pickup-select,.pickup-action,.pickup-delete').forEach(button => button.disabled = busy);
  }
  function render() {
    el('pickup-list').innerHTML = visible().map(item => {
      let actions = '';
      if (item.status === 'WAIT_CONTACT') actions = `<button class="edit-button pickup-action" data-id="${item.id}" data-action="contacted">同意 / 已联系</button>`;
      if (item.status === 'WAIT_ARRIVAL') actions = `<input class="voucher-input" data-id="${item.id}" placeholder="备用码（扫码失败时）"><button class="edit-button pickup-action" data-id="${item.id}" data-action="verify">备用核销</button>`;
      if (['WAIT_CONTACT','WAIT_ARRIVAL'].includes(item.status)) actions += `<button class="edit-button pickup-action" data-id="${item.id}" data-action="reject">拒绝</button>`;
      if (state.staff?.role === 'ADMIN') actions += `<button class="danger-link pickup-delete" data-id="${item.id}">删除</button>`;
      return `<tr><td><input type="checkbox" class="pickup-select" data-id="${item.id}" ${selected.has(item.id)?'checked':''} aria-label="选择申请${escapeHtml(item.request_no)}"></td><td><strong>${escapeHtml(item.request_no)}</strong><small>${escapeHtml(formatChinaTime(item.created_at))}</small></td><td>${escapeHtml(item.user_name)}<small>${escapeHtml(item.contact_name)} ${escapeHtml(item.contact_mobile)}</small></td><td>${escapeHtml(item.gift_name)}<small>${escapeHtml(item.store_name)}</small></td><td><span class="status ${item.status==='PICKED_UP'?'PUBLISHED':item.status==='REJECTED'?'OFFLINE':'DRAFT'}">${pickupStatus[item.status]||item.status}</span></td><td>${escapeHtml(item.voucher_code)}</td><td><div class="pickup-row-actions">${actions||'—'}</div></td></tr>`;
    }).join('') || '<tr><td colspan="7" class="empty">没有符合条件的领取申请</td></tr>';
    selection();
    if (typeof refreshEnhancedSelects === 'function') refreshEnhancedSelects(el('pickup-panel'));
  }
  async function load() {
    const data = await api('/api/admin/pickups');items = data.items;
    selected = new Set([...selected].filter(id => items.some(item => item.id === id)));render();
  }
  async function batch(action, ids = [...selected]) {
    if (busy || !ids.length) return;
    if (ids.length > 100) return toast('每次最多处理100条，请缩小筛选范围',true);
    busy = true;selection();
    try {
      const label = {approve:'同意',reject:'拒绝',delete:'删除'}[action];
      const message = action === 'delete' ? '未完成申请将先退回积分和金币、释放库存。删除后不再显示在申请列表，已核销流水仍保留。' : action === 'reject' ? '待处理申请将退回积分和金币，并恢复可用库存。已完成的申请会跳过。' : '待联系申请将变为待到店；不会直接核销。其他状态会跳过。';
      if (!await askConfirmation(`确认${label}这 ${ids.length} 条申请？`,message,`确认${label}`)) return;
      const result = await api('/api/admin/pickups/batch',{method:'POST',body:JSON.stringify({ids,action,requestId:crypto.randomUUID()})});
      selected.clear();await load();
      if (state.staff?.role === 'ADMIN') await loadGifts();
      toast(`已${label} ${result.updatedIds.length} 条${result.skippedIds.length?`，跳过 ${result.skippedIds.length} 条不适用记录`:''}`);
    } catch(error) {toast(error.message,true);}
    finally {busy=false;selection();}
  }
  el('pickup-list').addEventListener('change',event=>{if(event.target.matches('.pickup-select')){const id=Number(event.target.dataset.id);event.target.checked?selected.add(id):selected.delete(id);selection();}});
  el('pickup-list').addEventListener('click',event=>{
    const button=event.target.closest('button');if(!button||busy)return;
    if(button.matches('.pickup-delete')) batch('delete',[Number(button.dataset.id)]);
    else if(button.matches('.pickup-action')) runPickupAction(button);
  });
  el('pickup-select-all').addEventListener('change',event=>{selected=new Set(event.target.checked?visible().map(item=>item.id):[]);render();});
  ['pickup-search','pickup-status-filter'].forEach(id=>el(id).addEventListener(id==='pickup-search'?'input':'change',()=>{selected.clear();render();}));
  document.querySelectorAll('[data-pickup-bulk]').forEach(button=>button.addEventListener('click',()=>{if(button.dataset.pickupBulk==='clear'){selected.clear();render();}else batch(button.dataset.pickupBulk);}));
  return {load};
})();
loadPickups = PickupManager.load;
