document.querySelectorAll('.dashboard-grid article').forEach((card, index) => {
  const targets = ['points', 'videos', 'gifts', 'gifts', 'watch', 'invites'];
  card.tabIndex = 0;
  card.setAttribute('role', 'link');
  card.setAttribute('aria-label', `查看${card.querySelector('small').textContent}`);
  card.classList.add('dashboard-link');
  const open = async () => {
    if (index === 0) { document.getElementById('user-search').value = ''; document.getElementById('user-status-filter').value = ''; }
    if (index === 1) { document.getElementById('video-search').value = ''; document.getElementById('video-collection-filter').value = ''; }
    if (index === 2 || index === 3) document.getElementById('pickup-search').value = '';
    if (index === 5) document.getElementById('invite-search').value = '';
    if (index === 1) document.getElementById('video-status-filter').value = 'PUBLISHED';
    if (index === 5) document.getElementById('invite-status-filter').value = 'REWARDED';
    if (index === 2 || index === 3) document.getElementById('pickup-status-filter').value = index === 2 ? 'PENDING' : 'PICKED_UP';
    try {
      await switchSection(targets[index]);
      const destination = document.getElementById(index === 2 || index === 3 ? 'pickup-panel' : `${targets[index]}-section`);
      destination.scrollIntoView({behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start'});
    } catch (error) { toast(error.message, true); }
  };
  card.addEventListener('click', open);
  card.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); } });
});
