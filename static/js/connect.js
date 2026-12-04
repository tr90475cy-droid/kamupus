(() => {
  'use strict';

  const tabsEl          = document.getElementById('connectTabs');
  const quickFiltersEl  = document.getElementById('connectQuickFilters');
  const searchInput     = document.getElementById('connectSearchInput');
  const reqCountBadge   = document.getElementById('reqCountBadge');

  const discoverList    = document.getElementById('discoverList');
  const incomingList    = document.getElementById('incomingList');
  const outgoingList    = document.getElementById('outgoingList');
  const connectionsList = document.getElementById('connectionsList');

  const panels = {
    discover:    document.getElementById('panelDiscover'),
    requests:    document.getElementById('panelRequests'),
    connections: document.getElementById('panelConnections'),
  };

  const state = {
    discover: [],
    incoming: [],
    outgoing: [],
    connections: [],
    quickFilter: { type: 'all', value: '', label: '' },
  };

  const SCHOOL_ALIASES = {
    ui: ['ui', 'university of ibadan'],
    futa: ['futa', 'federal university of technology, akure', 'federal university of technology akure'],
  };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, m => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[m]));
  }

  function getSearchQuery() {
    return (searchInput ? searchInput.value : '').trim().toLowerCase();
  }

  function normalizeLevel(val) {
    return String(val || '').trim().toLowerCase().replace(/l$/i, '');
  }

  function matchesQuickFilter(u) {
    const { type, value } = state.quickFilter;
    if (!type || type === 'all' || !value) return true;

    if (type === 'school') {
      const target = value.trim().toLowerCase();
      const userSchool = String(u.school || '').trim().toLowerCase();
      if (!userSchool) return false;
      const aliases = SCHOOL_ALIASES[target] || [target];
      return aliases.some(alias => userSchool === alias || userSchool.includes(alias));
    }

    if (type === 'level') {
      return normalizeLevel(u.level) === normalizeLevel(value);
    }

    return true;
  }

  function matchesUser(u, query) {
    if (!matchesQuickFilter(u)) return false;
    if (!query) return true;
    const fields = [u.name, u.department, u.school, u.level ? u.level + 'L' : ''];
    return fields.some(val => String(val || '').toLowerCase().includes(query));
  }

  function emptyFilterLabel() {
    const q = searchInput ? searchInput.value.trim() : '';
    const chipLabel = state.quickFilter.type !== 'all' && state.quickFilter.label
      ? state.quickFilter.label
      : '';
    return [chipLabel, q ? `"${q}"` : ''].filter(Boolean).join(' + ');
  }

  async function fetchJson(url, opts = {}) {
    const res = await fetch(url, {
      credentials: 'same-origin',
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || ('Request failed (' + res.status + ')'));
    }
    return data;
  }

  function updateReqBadge(count) {
    if (!reqCountBadge) return;
    if (count > 0) {
      reqCountBadge.textContent = count;
      reqCountBadge.classList.remove('hidden');
    } else {
      reqCountBadge.textContent = '0';
      reqCountBadge.classList.add('hidden');
    }
  }

  function cardHtml(u, mode) {
    const avatarHtml = u.avatar
      ? `<img class="connect-avatar" src="${esc(u.avatar)}" alt="">`
      : `<div class="connect-avatar connect-avatar-blank"></div>`;

    const meta = [u.level ? u.level + 'L' : '', u.department, u.school]
      .filter(Boolean)
      .join(' · ');

    let action = '';
    if (mode === 'discover') {
      action = `<button type="button" class="btn btn-primary btn-sm" data-action="connect" data-uid="${u.id}">Add Up</button>`;
    } else if (mode === 'incoming') {
      action = `
        <div class="connect-actions">
          <button type="button" class="btn btn-success btn-sm" data-action="accept" data-cid="${u.connection_id}">Accept</button>
          <button type="button" class="btn btn-ghost btn-sm" data-action="decline" data-cid="${u.connection_id}">Decline</button>
        </div>`;
    } else if (mode === 'outgoing') {
      action = `<span class="tag tag-pending">Requested</span>`;
    } else if (mode === 'connected') {
      action = `<button type="button" class="btn btn-ghost btn-sm" data-action="message" data-uid="${u.id}">Message</button>`;
    }

    return `
      <div class="connect-card" data-uid="${u.id}">
        ${avatarHtml}
        <div class="connect-body">
          <div class="connect-name">${esc(u.name)}</div>
          ${meta ? `<div class="connect-meta">${esc(meta)}</div>` : ''}
          ${u.bio ? `<div class="connect-bio">${esc(u.bio)}</div>` : ''}
        </div>
        <div class="connect-action">${action}</div>
      </div>
    `;
  }

  function renderDiscoverList() {
    if (!discoverList) return;
    const q = getSearchQuery();
    if (!state.discover.length) {
      discoverList.innerHTML = '<div class="empty">No suggestions yet. Check back when more students join.</div>';
      return;
    }
    const filtered = state.discover.filter(u => matchesUser(u, q));
    if (!filtered.length) {
      const label = emptyFilterLabel();
      discoverList.innerHTML = `<div class="empty">No matching students${label ? ` for ${esc(label)}` : ''}.</div>`;
      return;
    }
    discoverList.innerHTML = filtered.map(u => cardHtml(u, 'discover')).join('');
  }

  function renderRequestsLists() {
    if (!incomingList || !outgoingList) return;
    const q = getSearchQuery();
    const label = emptyFilterLabel();
    const filteredIncoming = state.incoming.filter(u => matchesUser(u, q));
    const filteredOutgoing = state.outgoing.filter(u => matchesUser(u, q));

    incomingList.innerHTML = filteredIncoming.length
      ? filteredIncoming.map(u => cardHtml(u, 'incoming')).join('')
      : (label
          ? `<div class="empty">No incoming requests for ${esc(label)}.</div>`
          : '<div class="empty">No incoming requests.</div>');

    outgoingList.innerHTML = filteredOutgoing.length
      ? filteredOutgoing.map(u => cardHtml(u, 'outgoing')).join('')
      : (label
          ? `<div class="empty">No sent requests for ${esc(label)}.</div>`
          : '<div class="empty">You haven\'t sent any requests.</div>');
  }

  function renderConnectionsList() {
    if (!connectionsList) return;
    const q = getSearchQuery();
    if (!state.connections.length) {
      connectionsList.innerHTML = '<div class="empty">You haven\'t connected with anyone yet.<br>Go to Discover to find people.</div>';
      return;
    }
    const filtered = state.connections.filter(u => matchesUser(u, q));
    if (!filtered.length) {
      const label = emptyFilterLabel();
      connectionsList.innerHTML = `<div class="empty">No connections${label ? ` for ${esc(label)}` : ''}.</div>`;
      return;
    }
    connectionsList.innerHTML = filtered.map(u => cardHtml(u, 'connected')).join('');
  }

  function renderAllLists() {
    renderDiscoverList();
    renderRequestsLists();
    renderConnectionsList();
  }

  async function loadDiscover() {
    if (!discoverList) return;
    discoverList.innerHTML = '<div class="empty">Loading…</div>';
    try {
      const items = await fetchJson('/api/connect/suggestions');
      state.discover = Array.isArray(items) ? items : [];
      renderDiscoverList();
    } catch (e) {
      console.error('[CONNECT] discover error:', e);
      discoverList.innerHTML = '<div class="empty">Could not load suggestions.</div>';
    }
  }

  async function loadRequests() {
    if (!incomingList || !outgoingList) return;
    incomingList.innerHTML = '<div class="empty">Loading…</div>';
    outgoingList.innerHTML = '<div class="empty">Loading…</div>';
    try {
      const data = await fetchJson('/api/connect/requests');
      state.incoming = Array.isArray(data.incoming) ? data.incoming : [];
      state.outgoing = Array.isArray(data.outgoing) ? data.outgoing : [];
      updateReqBadge(state.incoming.length);
      renderRequestsLists();
    } catch (e) {
      console.error('[CONNECT] requests error:', e);
      incomingList.innerHTML = '<div class="empty">Could not load requests.</div>';
      outgoingList.innerHTML = '';
    }
  }

  async function loadConnections() {
    if (!connectionsList) return;
    connectionsList.innerHTML = '<div class="empty">Loading…</div>';
    try {
      const items = await fetchJson('/api/connect/mine');
      state.connections = Array.isArray(items) ? items : [];
      renderConnectionsList();
    } catch (e) {
      console.error('[CONNECT] connections error:', e);
      connectionsList.innerHTML = '<div class="empty">Could not load connections.</div>';
    }
  }

  window.loadDiscover = loadDiscover;
  window.loadRequests = loadRequests;
  window.loadConnections = loadConnections;

  if (quickFiltersEl) {
    quickFiltersEl.addEventListener('click', (e) => {
      const chip = e.target.closest('.chip');
      if (!chip) return;

      const isAlreadyActive = chip.classList.contains('active') && chip.dataset.filterType !== 'all';
      quickFiltersEl.querySelectorAll('.chip').forEach(c => c.classList.remove('active'));

      if (isAlreadyActive) {
        const allChip = quickFiltersEl.querySelector('[data-filter-type="all"]');
        if (allChip) allChip.classList.add('active');
        state.quickFilter = { type: 'all', value: '', label: '' };
      } else {
        chip.classList.add('active');
        state.quickFilter = {
          type: chip.dataset.filterType || 'all',
          value: chip.dataset.filterValue || '',
          label: chip.textContent.trim(),
        };
      }

      renderAllLists();
    });
  }

  if (searchInput) {
    searchInput.addEventListener('input', renderAllLists);
  }

  document.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    if (btn.closest('#previewBody')) return;

    const action = btn.dataset.action;

    if (action === 'connect') {
      const uid = btn.dataset.uid;
      btn.disabled = true;
      btn.textContent = 'Sending…';
      try {
        await fetchJson('/api/connect/send/' + encodeURIComponent(uid), { method: 'POST' });
        state.discover = state.discover.filter(u => String(u.id) !== String(uid));
        renderDiscoverList();
        await loadRequests();
      } catch (err) {
        btn.textContent = 'Try again';
        btn.disabled = false;
        alert(err.message || 'Could not send request');
      }
      return;
    }

    if (action === 'accept') {
      const cid = btn.dataset.cid;
      btn.disabled = true;
      try {
        await fetchJson('/api/connect/accept/' + encodeURIComponent(cid), { method: 'POST' });
        await Promise.all([loadRequests(), loadConnections()]);
      } catch (err) {
        btn.disabled = false;
        alert(err.message || 'Could not accept request');
      }
      return;
    }

    if (action === 'decline') {
      const cid = btn.dataset.cid;
      btn.disabled = true;
      try {
        await fetchJson('/api/connect/decline/' + encodeURIComponent(cid), { method: 'POST' });
        await loadRequests();
      } catch (err) {
        btn.disabled = false;
        alert(err.message || 'Could not decline request');
      }
      return;
    }

    if (action === 'message') {
      const uid = btn.dataset.uid;
      btn.disabled = true;
      try {
        await fetchJson('/api/chat/dm/' + encodeURIComponent(uid), { method: 'POST' });
      } catch (_) {}
      window.location.href = '/chat?dm=' + encodeURIComponent(uid);
      return;
    }
  });

  if (tabsEl) {
    tabsEl.addEventListener('click', (e) => {
      const chip = e.target.closest('.chip');
      if (!chip) return;

      tabsEl.querySelectorAll('.chip').forEach(c => c.classList.remove('active'));
      chip.classList.add('active');

      const tab = chip.dataset.tab;
      Object.entries(panels).forEach(([key, el]) => {
        if (!el) return;
        el.classList.toggle('hidden', key !== tab);
      });

      if (tab === 'discover') loadDiscover();
      else if (tab === 'requests') loadRequests();
      else if (tab === 'connections') loadConnections();
    });
  }

  loadDiscover();
  fetchJson('/api/connect/requests')
    .then(data => {
      state.incoming = Array.isArray(data.incoming) ? data.incoming : [];
      state.outgoing = Array.isArray(data.outgoing) ? data.outgoing : [];
      updateReqBadge(state.incoming.length);
    })
    .catch(() => {});
})();

/* ═══════════════════════════════════════════════════════
   PROFILE PREVIEW MODAL
   ═══════════════════════════════════════════════════════ */
(function () {
  const modal  = document.getElementById('previewModal');
  const close  = document.getElementById('previewClose');
  const body   = document.getElementById('previewBody');

  if (!modal || !body) return;

  let currentUid = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, m => (
      {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]
    ));
  }

  async function fetchJson(url, opts = {}) {
    const res = await fetch(url, {
      credentials: 'same-origin',
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || ('Request failed (' + res.status + ')'));
    }
    return data;
  }

  async function openPreview(uid) {
    currentUid = uid;
    modal.classList.add('open');
    document.body.style.overflow = 'hidden';
    body.innerHTML = '<div class="empty">Loading…</div>';

    try {
      const data = await fetchJson(`/api/users/${encodeURIComponent(uid)}/preview`);
      renderPreview(data);
    } catch (e) {
      body.innerHTML = '<div class="empty">Could not load profile.</div>';
    }
  }

  function renderPreview(p) {
    const avatar = p.avatar
      ? `<img class="preview-avatar" src="${esc(p.avatar)}" alt="">`
      : `<div class="preview-avatar">${esc((p.name || '?')[0].toUpperCase())}</div>`;

    const meta = [p.level ? p.level + 'L' : '', p.department, p.faculty, p.school]
      .filter(Boolean).join(' · ');

    let actions = '';
    switch (p.connection_status) {
      case 'connected':
        actions = `
          <button type="button" class="btn btn-ghost" disabled>✓ Connected</button>
          <button type="button" class="btn btn-primary" data-action="message">Message</button>`;
        break;
      case 'outgoing':
        actions = `<button type="button" class="btn btn-ghost" disabled>Request sent</button>`;
        break;
      case 'incoming':
        actions = `
          <button type="button" class="btn btn-ghost" data-action="decline" data-cid="${p.connection_id}">Decline</button>
          <button type="button" class="btn btn-primary" data-action="accept" data-cid="${p.connection_id}">Accept</button>`;
        break;
      default:
        actions = `<button type="button" class="btn btn-primary" data-action="send" data-uid="${p.id}">Add Up</button>`;
    }

    const postsHtml = p.recent_posts && p.recent_posts.length
      ? p.recent_posts.map(r => `
          <div class="preview-post">
            <p>${esc(r.content)}</p>
            <span class="preview-post-time">${esc(r.time)} ago</span>
          </div>`).join('')
      : '<div class="empty" style="padding:10px 0;">No public posts yet.</div>';

    body.innerHTML = `
      <div class="preview-head">
        ${avatar}
        <div class="preview-info">
          <div class="preview-name">${esc(p.name)}</div>
          ${meta ? `<div class="preview-meta">${esc(meta)}</div>` : ''}
          ${p.bio ? `<p class="preview-bio">${esc(p.bio)}</p>` : ''}
        </div>
      </div>

      <div class="preview-stats">
        <div><strong>${p.post_count}</strong><span>Posts</span></div>
        <div><strong>${p.follower_count}</strong><span>Followers</span></div>
        <div><strong>${p.following_count}</strong><span>Following</span></div>
      </div>

      <div class="preview-actions">${actions}</div>

      <div class="preview-section-title">Recent posts</div>
      <div class="preview-posts">${postsHtml}</div>
    `;
  }

  function closePreview() {
    modal.classList.remove('open');
    document.body.style.overflow = '';
    currentUid = null;
  }

  body.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const action = btn.dataset.action;
    btn.disabled = true;

    try {
      if (action === 'send') {
        await fetchJson(`/api/connect/send/${encodeURIComponent(btn.dataset.uid)}`, { method: 'POST' });
        btn.textContent = 'Request sent';
        btn.classList.replace('btn-primary', 'btn-ghost');
        if (typeof window.loadDiscover === 'function') window.loadDiscover();
        if (typeof window.loadRequests === 'function') window.loadRequests();
      } else if (action === 'accept') {
        await fetchJson(`/api/connect/accept/${encodeURIComponent(btn.dataset.cid)}`, { method: 'POST' });
        btn.textContent = '✓ Connected';
        btn.classList.replace('btn-primary', 'btn-ghost');
        btn.disabled = true;
        if (typeof window.loadRequests === 'function') window.loadRequests();
        if (typeof window.loadConnections === 'function') window.loadConnections();
      } else if (action === 'decline') {
        await fetchJson(`/api/connect/decline/${encodeURIComponent(btn.dataset.cid)}`, { method: 'POST' });
        closePreview();
        if (typeof window.loadRequests === 'function') window.loadRequests();
      } else if (action === 'message') {
        try {
          await fetchJson(`/api/chat/dm/${encodeURIComponent(currentUid)}`, { method: 'POST' });
        } catch (_) {}
        window.location.href = `/chat?dm=${encodeURIComponent(currentUid)}`;
      }
    } catch (err) {
      alert(err.message || 'Action failed — please try again');
      btn.disabled = false;
    }
  });

  document.querySelectorAll('.connect-list').forEach(list => {
    list.addEventListener('click', (e) => {
      if (e.target.closest('button, a')) return;
      const card = e.target.closest('[data-uid]');
      if (!card) return;
      openPreview(card.dataset.uid);
    });
  });

  if (close) close.addEventListener('click', closePreview);
  modal.addEventListener('click', (e) => {
    if (e.target === modal) closePreview();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && modal.classList.contains('open')) closePreview();
  });

  window.openPreview = openPreview;
})();