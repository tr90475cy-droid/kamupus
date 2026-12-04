(() => {
  'use strict';

  // ── Element refs ──
  const postsEl        = document.getElementById('myPosts');
  const videosEl       = document.getElementById('myVideos');
  const followersList  = document.getElementById('followersList');
  const followingList  = document.getElementById('followingList');
  const postsCount     = document.getElementById('postsCount');
  const followersCount = document.getElementById('followersCount');
  const followingCount = document.getElementById('followingCount');
  const videosCount    = document.getElementById('videosCount');

  const tabsEl = document.getElementById('profileTabs');
  const panels = {
    posts:     document.getElementById('panelPosts'),
    videos:    document.getElementById('panelVideos'),
    followers: document.getElementById('panelFollowers'),
    following: document.getElementById('panelFollowing'),
  };
  const loadedTabs = { posts: false, videos: false, followers: false, following: false };

  // Edit modal
  const editBtn              = document.getElementById('editProfileBtn');
  const editModal            = document.getElementById('editProfileModal');
  const editClose            = document.getElementById('editProfileClose');
  const editSave             = document.getElementById('editProfileSave');
  const editName             = document.getElementById('editName');
  const editNickname         = document.getElementById('editNickname');
  const editSchoolSelect     = document.getElementById('editSchoolSelect');
  const editCustomSchoolWrap = document.getElementById('editCustomSchoolWrap');
  const editCustomSchool     = document.getElementById('editCustomSchool');
  const editWhatsapp         = document.getElementById('editWhatsapp');
  const editBio              = document.getElementById('editBio');
  const nameEl               = document.getElementById('profileName');
  const bioEl                = document.getElementById('profileBio');
  const schoolValueEl        = document.getElementById('profileSchoolValue');
  const schoolTagEl          = document.getElementById('profileSchoolTag');

  // Avatar
  const avatarFile   = document.getElementById('avatarFile');
  const avatarRemove = document.getElementById('avatarRemove');

  // Video preview modal
  const previewModal  = document.getElementById('videoPreviewModal');
  const previewPlayer = document.getElementById('videoPreviewPlayer');
  const previewMeta   = document.getElementById('videoPreviewMeta');
  const previewClose  = document.getElementById('videoPreviewClose');

  // Likers modal
  const likersModal = document.getElementById('likersModal');
  const likersList  = document.getElementById('likersList');
  const likersClose = document.getElementById('likersClose');

  // Notifications
  const notifBell  = document.getElementById('notifBell');
  const notifBadge = document.getElementById('notifBadge');
  const notifModal = document.getElementById('notifModal');
  const notifList  = document.getElementById('notifList');
  const notifClose = document.getElementById('notifClose');

  let totalMyPosts = 0;

  // ── Helpers ──
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, m => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[m]));
  }

  function fmtCount(n) {
    n = Number(n) || 0;
    if (n >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
    if (n >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
    return String(n);
  }

  function agoLabel(t) {
    if (!t) return 'now';
    return t === 'now' ? 'now' : t + ' ago';
  }

  function safeUrl(u) {
    if (!u || typeof u !== 'string') return '';
    const trimmed = u.trim();
    if (/^(https?:\/\/|\/|data:image\/(png|jpeg|jpg|webp|gif);base64,)/i.test(trimmed)) {
      return trimmed;
    }
    return '';
  }

  function safeMediaUrl(u) {
    if (!u || typeof u !== 'string') return '';
    const trimmed = u.trim();
    if (/^(https?:\/\/|\/|blob:)/i.test(trimmed)) {
      return trimmed;
    }
    return '';
  }

  function syncBodyScrollLock() {
    const anyOpen = Boolean(
      (previewModal && previewModal.classList.contains('open')) ||
      (editModal && editModal.classList.contains('open')) ||
      (likersModal && likersModal.classList.contains('open')) ||
      (notifModal && notifModal.classList.contains('open'))
    );
    document.body.style.overflow = anyOpen ? 'hidden' : '';
  }

  function maybePromptVerify(err) {
    const status = err && (err.status || (err.body && err.body.status));
    const body = err && err.body;
    if (status === 403 && body && body.verify_url) {
      const msg = (body.error || 'You need to verify your student status to do that.')
                  + '\n\nGo to verification now?';
      if (window.confirm(msg)) {
        window.location.href = safeUrl(body.verify_url) || '/verify';
      }
      return true;
    }
    return false;
  }

  async function fetchJson(url, opts = {}) {
    const r = await fetch(url, {
      credentials: 'same-origin',
      ...opts,
    });
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      const err = new Error(body.error || 'HTTP ' + r.status);
      err.status = r.status;
      err.body = body;
      throw err;
    }
    return r.json();
  }

  function activateTab(tab, force = false) {
    if (!tab || !panels[tab]) return;
    if (tabsEl) {
      tabsEl.querySelectorAll('.chip').forEach(c => {
        c.classList.toggle('active', c.dataset.tab === tab);
      });
    }
    Object.entries(panels).forEach(([k, el]) => {
      if (!el) return;
      el.classList.toggle('hidden', k !== tab);
    });
    if (tab === 'posts')          { if (force || !loadedTabs.posts)     loadPosts(); }
    else if (tab === 'videos')    { if (force || !loadedTabs.videos)    loadVideos(); }
    else if (tab === 'followers') { if (force || !loadedTabs.followers) loadFollowers(); }
    else if (tab === 'following') { if (force || !loadedTabs.following) loadFollowing(); }
  }

  // ── POSTS ──
  async function loadPosts() {
    if (!postsEl) return;
    postsEl.innerHTML = '<div class="empty">Loading…</div>';
    try {
      const posts = await fetchJson('/api/me/posts', { cache: 'no-store' });
      if (!Array.isArray(posts)) throw new Error('bad payload');
      totalMyPosts = posts.length;
      if (postsCount) postsCount.textContent = fmtCount(totalMyPosts);
      if (!posts.length) {
        postsEl.innerHTML = '<div class="empty">You haven\'t posted yet.</div>';
        loadedTabs.posts = true;
        return;
      }
      postsEl.innerHTML = posts.map(postHtml).join('');
      loadedTabs.posts = true;
    } catch (err) {
      if (maybePromptVerify(err)) {
        postsEl.innerHTML = '<div class="empty">Verify your account to see your posts.</div>';
        return;
      }
      postsEl.innerHTML = `<div class="empty">${esc(err.message || 'Could not load posts.')}</div>`;
    }
  }

  function postHtml(p) {
    const pid = Number(p.id) || 0;
    const avatarSrc = safeUrl(p.avatar);
    const imgSrc = safeUrl(p.image);
    const avatar = p.anonymous
      ? `<div class="avatar avatar-anon">🥷</div>`
      : (avatarSrc
          ? `<img class="avatar" src="${esc(avatarSrc)}" alt="">`
          : `<div class="avatar avatar-blank"></div>`);

    const verifiedBadge = p.anonymous
      ? '<span class="badge-anon">ANON</span>'
      : (p.verified ? '<span class="verified">✓</span>' : '');

    const canDelete = p.mine !== false && pid > 0;
    const deleteBtn = canDelete
      ? `<button type="button" class="act act-delete" data-action="delete-post" data-pid="${pid}" title="Delete post" style="color:#ef4444;margin-left:auto;">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M3 6h18"/>
            <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/>
            <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>
            <path d="M10 11v6"/>
            <path d="M14 11v6"/>
          </svg>
          <span>Delete</span>
        </button>`
      : '';

    return `
      <article class="post ${p.anonymous ? 'anon' : ''}" data-id="${pid}">
        <div class="post-head">
          ${avatar}
          <div class="post-meta">
            <div class="post-name-row">
              <span class="post-name">${esc(p.author)}</span>
              ${verifiedBadge}
            </div>
            <div class="post-time">${esc(agoLabel(p.time))}</div>
          </div>
        </div>
        <p class="post-body">${esc(p.content)}</p>
        ${imgSrc ? `<img class="post-img" src="${esc(imgSrc)}" alt="" loading="lazy">` : ''}
        <div class="post-actions">
          <div class="act">❤️ <span>${fmtCount(p.likes)}</span></div>
          <div class="act">💬 <span>${fmtCount(p.comments)}</span></div>
          ${deleteBtn}
        </div>
      </article>
    `;
  }

  async function deleteMyPost(postId, card, btn) {
    if (!postId || !card) return;
    if (!window.confirm('Delete this post? This cannot be undone.')) return;

    if (btn) {
      btn.disabled = true;
      btn.style.opacity = '0.5';
    }

    try {
      await fetchJson('/api/posts/' + encodeURIComponent(postId), {
        method: 'DELETE',
        credentials: 'same-origin',
      });

      totalMyPosts = Math.max(0, totalMyPosts - 1);
      if (postsCount) postsCount.textContent = fmtCount(totalMyPosts);

      card.style.transition = 'opacity 0.25s, transform 0.25s';
      card.style.opacity = '0';
      card.style.transform = 'scale(0.95)';
      setTimeout(() => {
        card.remove();
        if (postsEl && !postsEl.querySelector('.post')) {
          postsEl.innerHTML = '<div class="empty">You haven\'t posted yet.</div>';
        }
      }, 260);
    } catch (err) {
      if (maybePromptVerify(err)) return;
      alert('Could not delete post: ' + (err.body?.error || err.message || 'Please try again.'));
      if (btn) {
        btn.disabled = false;
        btn.style.opacity = '';
      }
    }
  }

  if (postsEl) {
    postsEl.addEventListener('click', async (e) => {
      const delBtn = e.target.closest('[data-action="delete-post"]');
      if (!delBtn) return;
      e.preventDefault();
      e.stopPropagation();
      const card = delBtn.closest('.post');
      const pid = Number(delBtn.dataset.pid || (card && card.dataset.id));
      await deleteMyPost(pid, card, delBtn);
    });
  }

  // ── VIDEOS GRID ──
  async function loadVideos() {
    if (!videosEl) return;
    videosEl.innerHTML = '<div class="empty" style="grid-column:1/-1;">Loading…</div>';
    try {
      const videos = await fetchJson('/api/me/videos');
      if (!Array.isArray(videos)) throw new Error('bad payload');
      if (videosCount) videosCount.textContent = fmtCount(videos.length);
      if (!videos.length) {
        videosEl.innerHTML = '<div class="empty" style="grid-column:1/-1;">You haven\'t uploaded any videos yet. Tap the + in the video feed to post your first one.</div>';
        loadedTabs.videos = true;
        return;
      }
      videosEl.innerHTML = videos.map(videoThumbHtml).join('');
      loadedTabs.videos = true;
    } catch (err) {
      if (maybePromptVerify(err)) {
        videosEl.innerHTML = '<div class="empty" style="grid-column:1/-1;">Verify your account to see your videos.</div>';
        return;
      }
      videosEl.innerHTML = `<div class="empty" style="grid-column:1/-1;">${esc(err.message || 'Could not load videos.')}</div>`;
    }
  }

  function videoThumbHtml(v) {
    const thumbSrc = safeUrl(v.thumbnail_url);
    const videoSrc = safeMediaUrl(v.video_url);
    const thumb = thumbSrc
      ? `<img src="${esc(thumbSrc)}" alt="" loading="lazy">`
      : `<div style="width:100%;height:100%;background:#1a1a1a;"></div>`;

    return `
      <div class="video-thumb" data-vid="${Number(v.id) || 0}" data-vurl="${esc(videoSrc)}" data-vcaption="${esc(v.caption || '')}">
        ${thumb}
        <svg class="play-icon" viewBox="0 0 24 24" fill="currentColor">
          <path d="M8 5v14l11-7z"/>
        </svg>
        <span class="thumb-views">
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>
          ${fmtCount(v.views)}
        </span>
        <span class="thumb-likes" data-likers="${Number(v.id) || 0}" title="See who liked">
          <svg viewBox="0 0 24 24" fill="currentColor"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78Z"/></svg>
          ${fmtCount(v.likes)}
        </span>
      </div>
    `;
  }

  if (videosEl) {
    videosEl.addEventListener('click', (e) => {
      const likersBtn = e.target.closest('[data-likers]');
      if (likersBtn) {
        e.stopPropagation();
        const vid = Number(likersBtn.dataset.likers);
        if (vid > 0) openLikers(vid);
        return;
      }
      const thumb = e.target.closest('.video-thumb');
      if (!thumb || !previewModal || !previewPlayer) return;
      const vurl = safeMediaUrl(thumb.dataset.vurl);
      if (!vurl) return;
      previewPlayer.src = vurl;
      if (previewMeta) previewMeta.textContent = thumb.dataset.vcaption || '';
      previewModal.classList.add('open');
      syncBodyScrollLock();

      requestAnimationFrame(() => {
        const p = previewPlayer.play();
        if (p && p.catch) p.catch(() => {});
      });
    });
  }

  if (previewClose) previewClose.addEventListener('click', closePreview);
  if (previewModal) previewModal.addEventListener('click', (e) => {
    if (e.target === previewModal) closePreview();
  });
  function closePreview() {
    if (!previewPlayer || !previewModal) return;
    previewPlayer.pause();
    previewPlayer.removeAttribute('src');
    previewPlayer.load();
    previewModal.classList.remove('open');
    syncBodyScrollLock();
  }

  // ── LIKERS ──
  function closeLikers() {
    if (!likersModal) return;
    likersModal.classList.remove('open');
    syncBodyScrollLock();
  }

  async function openLikers(vid) {
    if (!likersModal || !likersList) return;
    likersList.innerHTML = '<div class="empty" style="padding:32px;text-align:center;color:#9ca3af;">Loading…</div>';
    likersModal.classList.add('open');
    syncBodyScrollLock();
    try {
      const users = await fetchJson('/api/videos/' + encodeURIComponent(vid) + '/likers');
      if (!Array.isArray(users) || !users.length) {
        likersList.innerHTML = '<div class="empty" style="padding:32px;text-align:center;color:#9ca3af;">No likes yet.</div>';
        return;
      }
      likersList.innerHTML = users.map(u => {
        const avatarSrc = safeUrl(u.avatar);
        const uid = Number(u.id) || 0;
        return `
          <a class="liker-row" href="/user/${uid}">
            ${avatarSrc
              ? `<img class="liker-avatar" src="${esc(avatarSrc)}" alt="">`
              : `<div class="liker-avatar"></div>`}
            <div class="liker-info">
              <div class="liker-name">${esc(u.name)}</div>
              <div class="liker-time">${esc(agoLabel(u.time))}</div>
            </div>
          </a>
        `;
      }).join('');
    } catch (err) {
      if (maybePromptVerify(err)) {
        likersList.innerHTML = '<div class="empty" style="padding:32px;text-align:center;color:#9ca3af;">Verify your account to see who liked.</div>';
        return;
      }
      likersList.innerHTML = `<div class="empty" style="padding:32px;text-align:center;color:#9ca3af;">${esc(err.message || 'Could not load.')}</div>`;
    }
  }

  if (likersClose) likersClose.addEventListener('click', closeLikers);
  if (likersModal) likersModal.addEventListener('click', (e) => {
    if (e.target === likersModal) closeLikers();
  });

  // ── FOLLOWERS / FOLLOWING ──
  async function loadFollowers() {
    if (!followersList) return;
    followersList.innerHTML = '<div class="empty">Loading…</div>';
    try {
      const users = await fetchJson('/api/me/followers', { cache: 'no-store' });
      if (!Array.isArray(users)) throw new Error('bad payload');
      if (followersCount) followersCount.textContent = fmtCount(users.length);
      followersList.innerHTML = users.length
        ? users.map(u => userCard(u, 'followers')).join('')
        : '<div class="empty">No mutual followers yet. Follow back people who follow you to see them here.</div>';
      loadedTabs.followers = true;
    } catch (err) {
      if (maybePromptVerify(err)) {
        if (followersCount) followersCount.textContent = '0';
        followersList.innerHTML = '<div class="empty">Verify your account to see your followers.</div>';
        return;
      }
      followersList.innerHTML = `<div class="empty">${esc(err.message || 'Could not load followers.')}</div>`;
    }
  }

  async function loadFollowing() {
    if (!followingList) return;
    followingList.innerHTML = '<div class="empty">Loading…</div>';
    try {
      const users = await fetchJson('/api/me/following', { cache: 'no-store' });
      if (!Array.isArray(users)) throw new Error('bad payload');
      if (followingCount) followingCount.textContent = fmtCount(users.length);
      followingList.innerHTML = users.length
        ? users.map(u => userCard(u, 'following')).join('')
        : '<div class="empty">You aren\'t following anyone yet. Tap "Find friends".</div>';
      loadedTabs.following = true;
    } catch (err) {
      if (maybePromptVerify(err)) {
        if (followingCount) followingCount.textContent = '0';
        followingList.innerHTML = '<div class="empty">Verify your account to start following people.</div>';
        return;
      }
      followingList.innerHTML = `<div class="empty">${esc(err.message || 'Could not load following.')}</div>`;
    }
  }

  function userCard(u, mode = 'followers') {
    const avatarSrc = safeUrl(u.avatar);
    const uid = Number(u.id) || 0;
    const avatarHtml = avatarSrc
      ? `<img class="connect-avatar" src="${esc(avatarSrc)}" alt="">`
      : `<div class="connect-avatar connect-avatar-blank"></div>`;
    const meta = [u.level ? u.level + 'L' : '', u.department, u.school].filter(Boolean).join(' · ');

    const actionHtml = mode === 'following'
      ? `<span class="tag tag-pending">Requested</span>`
      : `<button type="button" class="btn btn-ghost btn-sm" data-action="message" data-uid="${uid}">Message</button>`;

    return `
      <div class="connect-card" data-uid="${uid}">
        ${avatarHtml}
        <div class="connect-body">
          <div class="connect-name">${esc(u.name)}</div>
          ${meta ? `<div class="connect-meta">${esc(meta)}</div>` : ''}
          ${u.bio ? `<div class="connect-bio">${esc(u.bio)}</div>` : ''}
        </div>
        <div class="connect-action">
          ${actionHtml}
        </div>
      </div>
    `;
  }

  document.addEventListener('click', async (e) => {
    const statBtn = e.target.closest('.profile-stat-btn[data-tab]');
    if (statBtn) {
      activateTab(statBtn.dataset.tab);
      return;
    }

    const btn = e.target.closest('[data-action="message"]');
    if (!btn) return;
    const uid = Number(btn.dataset.uid);
    if (!uid) return;
    btn.disabled = true;
    try {
      const data = await fetchJson('/api/chat/dm/' + encodeURIComponent(uid), { method: 'POST' });
      const room = data?.room || data;
      const roomId = Number(room?.id);
      if (roomId > 0) {
        window.location.href = '/chat?room=' + encodeURIComponent(roomId);
      } else {
        window.location.href = '/chat?dm=' + encodeURIComponent(uid);
      }
    } catch (err) {
      if (maybePromptVerify(err)) return;
      alert(err.body?.error || err.message || 'Could not start chat.');
    } finally {
      btn.disabled = false;
    }
  });

  // ── TABS ──
  if (tabsEl) {
    tabsEl.addEventListener('click', (e) => {
      const chip = e.target.closest('.chip');
      if (!chip) return;
      activateTab(chip.dataset.tab);
    });
  }

  // ── EDIT PROFILE ──
  function syncEditSchoolField() {
    if (!editSchoolSelect || !editCustomSchoolWrap) return;
    const isOther = editSchoolSelect.value === '__other__';
    editCustomSchoolWrap.classList.toggle('hidden', !isOther);
    if (!isOther && editCustomSchool) {
      editCustomSchool.value = '';
    }
  }

  function resolveEditSchoolValue() {
    if (!editSchoolSelect) return undefined;
    if (editSchoolSelect.value === '__other__') {
      return editCustomSchool ? editCustomSchool.value.trim() : '';
    }
    return editSchoolSelect.value.trim();
  }

  if (editSchoolSelect) {
    editSchoolSelect.addEventListener('change', syncEditSchoolField);
  }

  if (editBtn && editModal) {
    editBtn.addEventListener('click', () => {
      syncEditSchoolField();
      editModal.classList.add('open');
      syncBodyScrollLock();
      if (editName) editName.focus();
    });
  }
  function closeEdit() {
    if (!editModal) return;
    editModal.classList.remove('open');
    syncBodyScrollLock();
  }
  if (editClose) editClose.addEventListener('click', closeEdit);
  if (editModal) editModal.addEventListener('click', (e) => { if (e.target === editModal) closeEdit(); });

  if (editSave) {
    editSave.addEventListener('click', async () => {
      editSave.disabled = true;
      try {
        const chosenSchool = resolveEditSchoolValue();
        const payload = {
          full_name: editName ? editName.value.trim() : undefined,
          nickname: editNickname ? editNickname.value.trim() : undefined,
          whatsapp_number: editWhatsapp ? editWhatsapp.value.trim() : undefined,
          bio: editBio ? editBio.value.trim() : undefined,
        };
        if (chosenSchool !== undefined) {
          payload.school = chosenSchool;
        }

        const data = await fetchJson('/api/me', {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });

        let schoolData = null;
        if (chosenSchool) {
          schoolData = await fetchJson('/api/me/school', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ school: chosenSchool })
          });
        }

        if (data && data.ok !== false) {
          const nextDisplay = data.display_name || data.nickname || data.full_name;
          if (nameEl && nextDisplay) nameEl.textContent = nextDisplay;
          if (bioEl) bioEl.textContent = (data.bio !== undefined ? data.bio : (editBio ? editBio.value.trim() : '')) || 'No bio yet.';
          const nextSchool = (schoolData && schoolData.school !== undefined)
            ? schoolData.school
            : (data.school !== undefined ? data.school : chosenSchool);
          if (schoolValueEl && nextSchool !== undefined) {
            schoolValueEl.textContent = nextSchool || 'Not set';
          }
          if (schoolTagEl && nextSchool !== undefined) {
            schoolTagEl.textContent = nextSchool;
            schoolTagEl.classList.toggle('hidden', !nextSchool);
          }
          closeEdit();
        }
      } catch (err) {
        if (maybePromptVerify(err)) return;
        alert(err.body?.error || err.message || 'Could not save profile. Please try again.');
      } finally {
        editSave.disabled = false;
      }
    });
  }

  // ── AVATAR ──
  if (avatarFile) {
    avatarFile.addEventListener('change', async () => {
      const file = avatarFile.files && avatarFile.files[0];
      if (!file) return;
      if (!file.type || !file.type.startsWith('image/')) {
        alert('Please choose an image file.');
        avatarFile.value = '';
        return;
      }
      const fd = new FormData();
      fd.append('picture', file);
      try {
        const r = await fetch('/api/me/picture', { method: 'POST', body: fd });
        if (r.ok) {
          window.location.reload();
        } else {
          const err = await r.json().catch(() => ({}));
          if (err.verify_url) {
            if (window.confirm((err.error || 'Verify your account to upload a picture.') + '\n\nGo to verification now?')) {
              window.location.href = safeUrl(err.verify_url) || '/verify';
            }
            return;
          }
          alert(err.error || 'Could not upload picture.');
        }
      } catch {
        alert('Upload failed. Please try again.');
      } finally {
        avatarFile.value = '';
      }
    });
  }

  if (avatarRemove) {
    avatarRemove.addEventListener('click', async () => {
      if (!confirm('Remove your profile picture?')) return;
      try {
        const r = await fetch('/api/me/picture', { method: 'DELETE' });
        if (r.ok) {
          window.location.reload();
          return;
        }
        const err = await r.json().catch(() => ({}));
        alert(err.error || 'Could not remove profile picture.');
      } catch {
        alert('Request failed. Please try again.');
      }
    });
  }

  // ── NOTIFICATIONS ──
  async function refreshNotifBadge() {
    if (!notifBadge) return;
    try {
      const d = await fetchJson('/api/notifications/unread-count');
      const count = Number(d?.count) || 0;
      if (count > 0) {
        notifBadge.textContent = count > 99 ? '99+' : String(count);
        notifBadge.classList.add('on');
      } else {
        notifBadge.classList.remove('on');
      }
    } catch {}
  }

  function closeNotifs() {
    if (!notifModal) return;
    notifModal.classList.remove('open');
    syncBodyScrollLock();
  }

  async function openNotifs() {
    if (!notifModal || !notifList) return;
    notifList.innerHTML = '<div class="empty" style="padding:32px;text-align:center;color:#9ca3af;">Loading…</div>';
    notifModal.classList.add('open');
    syncBodyScrollLock();
    try {
      const items = await fetchJson('/api/notifications');
      if (!Array.isArray(items) || !items.length) {
        notifList.innerHTML = '<div class="empty" style="padding:32px;text-align:center;color:#9ca3af;">No notifications yet.</div>';
      } else {
        notifList.innerHTML = items.map(notifHtml).join('');
      }
      fetch('/api/notifications/read', { method: 'POST' })
        .then(() => refreshNotifBadge())
        .catch(() => {});
    } catch (err) {
      notifList.innerHTML = `<div class="empty" style="padding:32px;text-align:center;color:#9ca3af;">${esc(err.message || 'Could not load.')}</div>`;
    }
  }

  function notifHtml(n) {
    const icon = {
      video_like: '❤️',
      video_comment: '💬',
      video_repost: '🔁',
      post_like: '❤️',
      follow: '👤',
    }[n.type] || '🔔';

    const verb = {
      video_like: 'liked your video',
      video_comment: 'commented on your video',
      video_repost: 'reposted your video',
      post_like: 'liked your post',
      follow: 'started following you',
    }[n.type] || 'interacted with you';

    const avatarSrc = safeUrl(n.actor_avatar);

    return `
      <div class="notif-item ${n.read ? '' : 'unread'}">
        ${avatarSrc
          ? `<img class="notif-avatar" src="${esc(avatarSrc)}" alt="">`
          : `<div class="notif-avatar"></div>`}
        <div class="notif-body">
          <div class="notif-text">
            <strong>${esc(n.actor)}</strong> ${verb}
            ${n.preview ? ` <span style="color:#6b7280;">"${esc(String(n.preview).slice(0, 50))}"</span>` : ''}
          </div>
          <div class="notif-time">${esc(agoLabel(n.time))} · ${icon}</div>
        </div>
      </div>
    `;
  }

  if (notifBell)  notifBell.addEventListener('click', openNotifs);
  if (notifClose) notifClose.addEventListener('click', closeNotifs);
  if (notifModal) notifModal.addEventListener('click', (e) => {
    if (e.target === notifModal) closeNotifs();
  });

  // Escape key closes any open modal
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (previewModal && previewModal.classList.contains('open')) closePreview();
    if (editModal && editModal.classList.contains('open')) closeEdit();
    if (likersModal && likersModal.classList.contains('open')) closeLikers();
    if (notifModal && notifModal.classList.contains('open')) closeNotifs();
  });

  // ── INIT ──
  loadPosts();
  loadFollowers();
  loadFollowing();
  refreshNotifBadge();
  setInterval(refreshNotifBadge, 30000);
})();