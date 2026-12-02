(() => {
  const dialog = document.querySelector('#gift-order-dialog');
  const list = document.querySelector('#gift-order-list');
  const error = document.querySelector('#gift-order-error');
  const save = document.querySelector('#save-gift-order');
  const open = document.querySelector('#open-gift-order');
  let items = [], previous = [], busy = false;
  function render() {
    list.innerHTML = items.map((item, index) => `<div class="gift-order-row"><span>${escapeHtml(item.name)}${item.status === 'ACTIVE' ? '' : '<small>已下架</small>'}</span><div><button class="ghost" data-move="${index}" data-step="-1" ${index === 0 ? 'disabled' : ''}>上移</button><button class="ghost" data-move="${index}" data-step="1" ${index === items.length - 1 ? 'disabled' : ''}>下移</button></div></div>`).join('') || '<p class="muted">暂无礼品</p>';
    save.disabled = busy || items.length < 2;
  }
  open.addEventListener('click', async () => {
    open.disabled = true;
    try {
      const result = await api('/api/admin/gifts/order');
      items = result.items;
      previous = items.map(item => item.id);
      error.textContent = '';
      render();
      list.scrollTop = 0;
      dialog.showModal();
    } catch (failure) { toast(failure.message, true); }
    finally { open.disabled = false; }
  });
  list.addEventListener('click', event => {
    const button = event.target.closest('[data-move]');
    if (!button || busy || button.disabled) return;
    const index = Number(button.dataset.move), target = index + Number(button.dataset.step);
    if (target < 0 || target >= items.length) return;
    [items[index], items[target]] = [items[target], items[index]];
    render();
    list.querySelector(`[data-move="${target}"][data-step="${button.dataset.step}"]`).focus();
  });
  dialog.querySelectorAll('[data-close-gift-order]').forEach(button => button.addEventListener('click', () => { if (!busy) dialog.close(); }));
  dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
  save.addEventListener('click', async () => {
    if (busy) return;
    busy = true; save.disabled = true; error.textContent = '';
    try {
      await api('/api/admin/gifts/order', {method:'PATCH', body:JSON.stringify({ids:items.map(item => item.id), previousIds:previous})});
      dialog.close();
      toast('礼品顺序已保存');
      await loadGifts();
    } catch (failure) { error.textContent = failure.message; if (!dialog.open) toast(failure.message, true); }
    finally { busy = false; save.disabled = items.length < 2; }
  });
})();
