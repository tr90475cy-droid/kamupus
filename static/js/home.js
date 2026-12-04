(() => {
'use strict';
const L = '\x3c';
const G = '\x3e';

const appEl = document.querySelector('.app');
const canInteract = appEl ? appEl.dataset.canInteract === 'true' : true;
const verifyUrl = appEl ? appEl.dataset.verifyUrl : '/verify';

const feedEl = document.getElementById('feed');
const chipsEl = document.getElementById('chips');
const fabEl = document.getElementById('fab');
const modalBackEl = document.getElementById('modalBack');
const modalCloseEl = document.getElementById('modalClose');
const postBtnEl = document.getElementById('postBtn');
const composerEl = document.getElementById('composer');
const anonToggleEl = document.getElementById('anonToggle');
const anonLabelEl = document.getElementById('anonLabel');
const anonShortcut = document.getElementById('anonShortcut');
const actionsEl = document.querySelector('.actions');
const navEl = document.querySelector('.nav');
const composerFile = document.getElementById('composerFile');
const toolPhoto = document.getElementById('toolPhoto');
const composerPreview = document.getElementById('composerPreview');
const previewImg = document.getElementById('previewImg');
const previewRemove = document.getElementById('previewRemove');
const commentsModal = document.getElementById('commentsModal');
const commentsClose = document.getElementById('commentsClose');
const commentsList = document.getElementById('commentsList');
const commentInput = document.getElementById('commentInput');
const commentAnon = document.getElementById('commentAnon');
const commentSend = document.getElementById('commentSend');
const searchBtn = document.getElementById('searchBtn');
const searchOverlay = document.getElementById('searchOverlay');
const searchInput = document.getElementById('searchInput');
const searchClose = document.getElementById('searchClose');
const searchResults = document.getElementById('searchResults');
const notifBtn = document.getElementById('notifBtn');
const notifModal = document.getElementById('notifModal');
const notifClose = document.getElementById('notifClose');
const notifList = document.getElementById('notifList');
const notifBadge = document.getElementById('notifBadge');

let currentFilter = 'all';
let isAnon = false;
let isPosting = false;
let currentPostId = null;
let feedLoadSeq = 0;
let postViewObserver = null;

function escHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function(m) {
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m];
  });
}
function escAttr(s) { return escHtml(s); }

function requireVerified() {
  if (canInteract) return true;
  if (confirm('Verify your student status to interact. Go to verification page?')) {
    window.location.href = verifyUrl;
  }
  return false;
}

// ═══════════════════════════════════════════════════════
// VIEWPORT & INTERACTION VIEW TRACKING
// ═══════════════════════════════════════════════════════
function ensurePostViewObserver() {
  if (postViewObserver || typeof IntersectionObserver === 'undefined') return;

  postViewObserver = new IntersectionObserver(function(entries) {
    entries.forEach(function(entry) {
      if (!entry.isIntersecting) return;
      const card = entry.target;
      const postId = card.dataset.id;
      if (!postId || card.dataset.viewed === '1') {
        postViewObserver.unobserve(card);
        return;
      }

      if (card._viewTimer) clearTimeout(card._viewTimer);
      card._viewTimer = setTimeout(function() {
        if (card.dataset.viewed === '1') return;
        const rect = card.getBoundingClientRect();
        const visibleHeight = Math.min(rect.bottom, window.innerHeight) - Math.max(rect.top, 0);
        if (!document.hidden && visibleHeight >= rect.height * 0.4) {
          recordPostView(card, postId);
          postViewObserver.unobserve(card);
        }
      }, 600);
    });
  }, {
    threshold: 0.5,
  });
}

function observeFeedPostViews() {
  if (!feedEl || typeof IntersectionObserver === 'undefined') return;
  ensurePostViewObserver();
  postViewObserver.disconnect();

  feedEl.querySelectorAll('.post').forEach(function(card) {
    delete card._viewTimer;
    if (card.dataset.viewed !== '1') {
      postViewObserver.observe(card);
    }
  });
}

async function recordPostView(card, postId) {
  if (!card || !postId || card.dataset.viewed === '1') return;
  card.dataset.viewed = '1';
  if (card._viewTimer) {
    clearTimeout(card._viewTimer);
    card._viewTimer = null;
  }
  if (postViewObserver) {
    postViewObserver.unobserve(card);
  }

  const viewsEl = card.querySelector('.act-views');
  const prevText = viewsEl ? viewsEl.textContent : '';
  const currentViews = viewsEl ? (parseInt(viewsEl.textContent, 10) || 0) : 0;
  if (viewsEl) {
    viewsEl.textContent = (currentViews + 1) + ' views';
  }

  try {
    const res = await fetch('/api/posts/' + encodeURIComponent(postId) + '/view', {
      method: 'POST',
      credentials: 'same-origin',
    });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    if (viewsEl && typeof data.views === 'number') {
      viewsEl.textContent = data.views + ' views';
    }
  } catch (err) {
    card.dataset.viewed = '';
    if (viewsEl) viewsEl.textContent = prevText;
  }
}

// ═══════════════════════════════════════════════════════
// FEED
// ═══════════════════════════════════════════════════════
async function loadFeed(filter, opts = {}) {
  if (!feedEl) return;
  const silent = Boolean(opts.silent);
  const nextFilter = filter || currentFilter || 'all';
  currentFilter = nextFilter;
  const seq = ++feedLoadSeq;

  if (!silent) {
    feedEl.innerHTML = L + 'div class="empty"' + G + 'Loading feed…' + L + '/div' + G;
  }

  try {
    const res = await fetch('/api/feed?filter=' + encodeURIComponent(nextFilter), {
      credentials: 'same-origin',
      cache: 'no-store',
    });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    if (seq !== feedLoadSeq) return;
    renderFeed(data);
    jumpToSharedPost();
  } catch (err) {
    console.error('Feed load failed:', err);
    if (seq === feedLoadSeq && feedEl && !silent) {
      feedEl.innerHTML = L + 'div class="empty"' + G + 'Could not load feed.' + L + '/div' + G;
    }
  }
}

function renderFeed(posts) {
  if (!feedEl) return;
  if (!posts || !posts.length) {
    feedEl.innerHTML = L + 'div class="empty"' + G + 'No posts here yet. Be the first!' + L + '/div' + G;
    return;
  }
  feedEl.innerHTML = posts.map(postHtml).join('');
  observeFeedPostViews();
}

function postHtml(p) {
  let avatar;
  if (p.anonymous) {
    avatar = L + 'div class="avatar avatar-anon"' + G + '🥷' + L + '/div' + G;
  } else if (p.avatar) {
    avatar = L + 'img class="avatar" src="' + escAttr(p.avatar) + '" alt=""' + G;
  } else {
    avatar = L + 'div class="avatar avatar-blank"' + G + L + '/div' + G;
  }

  const avatarLink = (!p.anonymous && p.user_id)
    ? L + 'a href="/user/' + p.user_id + '" class="avatar-link"' + G + avatar + L + '/a' + G
    : avatar;

  const schoolLabel = (!p.anonymous && p.school) ? ' · ' + escHtml(p.school) : '';

  let badge = '';
  if (p.anonymous) {
    badge = L + 'span class="badge-anon"' + G + 'ANON' + L + '/span' + G;
  } else if (p.verified) {
    badge = L + 'span class="verified"' + G + '✓' + L + '/span' + G;
  }

  let followBtn = '';
  if (!p.anonymous && p.user_id && !p.mine) {
    followBtn = L + 'button type="button" class="follow-inline" data-action="follow" data-uid="' + p.user_id + '" data-following="false"' + G + 'Follow' + L + '/button' + G;
  }

  const authorHtml = p.anonymous
    ? L + 'span class="post-name"' + G + escHtml(p.author) + L + '/span' + G
    : L + 'a href="/user/' + p.user_id + '" class="post-name post-name-link"' + G + escHtml(p.author) + L + '/a' + G;

  const image = p.image
    ? L + 'img class="post-img" src="' + escAttr(p.image) + '" alt="" loading="lazy"' + G
    : '';

  const heartFill = p.liked ? 'currentColor' : 'none';
  const likedClass = p.liked ? 'liked' : '';
  const repostedClass = p.reposted ? 'reposted' : '';

  const isMine = Boolean(p.mine);
  const deleteBtn = isMine
    ? L + 'button type="button" class="act act-delete" data-action="delete" title="Delete post" style="color:#ef4444;"' + G
      + L + 'svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' + G
      + L + 'path d="M3 6h18"/' + G
      + L + 'path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/' + G
      + L + 'path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/' + G
      + L + 'path d="M10 11v6"/' + G
      + L + 'path d="M14 11v6"/' + G
      + L + '/svg' + G
      + L + 'span' + G + 'Delete' + L + '/span' + G
      + L + '/button' + G
    : '';

  return L + 'article class="post ' + (p.anonymous ? 'anon' : '') + '" data-id="' + p.id + '"' + G
    + L + 'div class="post-head"' + G
    + avatarLink
    + L + 'div class="post-meta"' + G
    + L + 'div class="post-name-row"' + G
    + authorHtml
    + badge
    + followBtn
    + L + '/div' + G
    + L + 'div class="post-time"' + G + escHtml(p.time) + ' ago' + schoolLabel + L + '/div' + G
    + L + '/div' + G
    + L + '/div' + G
    + L + 'p class="post-body"' + G + escHtml(p.content) + L + '/p' + G
    + image
    + L + 'div class="post-actions"' + G
    + L + 'button type="button" class="act like ' + likedClass + '" data-action="like"' + G
    + L + 'svg viewBox="0 0 24 24" fill="' + heartFill + '" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' + G
    + L + 'path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78Z"/' + G
    + L + '/svg' + G
    + L + 'span class="like-count"' + G + p.likes + L + '/span' + G
    + L + '/button' + G
    + L + 'button type="button" class="act" data-action="comment"' + G
    + L + 'svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' + G
    + L + 'path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/' + G
    + L + '/svg' + G
    + L + 'span class="comment-count"' + G + p.comments + L + '/span' + G
    + L + '/button' + G
    + L + 'button type="button" class="act ' + repostedClass + '" data-action="repost"' + G
    + L + 'svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' + G
    + L + 'polyline points="17 1 21 5 17 9"/' + G
    + L + 'path d="M3 11V9a4 4 0 0 1 4-4h14"/' + G
    + L + 'polyline points="7 23 3 19 7 15"/' + G
    + L + 'path d="M21 13v2a4 4 0 0 1-4 4H3"/' + G
    + L + '/svg' + G
    + L + 'span class="repost-count"' + G + (p.reposts || 0) + L + '/span' + G
    + L + '/button' + G
    + L + 'button type="button" class="act" data-action="share"' + G
    + L + 'svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' + G
    + L + 'path d="m22 2-7 20-4-9-9-4Z"/' + G
    + L + 'path d="M22 2 11 13"/' + G
    + L + '/svg' + G
    + L + 'span' + G + 'Share' + L + '/span' + G
    + L + '/button' + G
    + L + 'span class="act-views"' + G + (p.views || 0) + ' views' + L + '/span' + G
    + L + 'div class="act-spacer"' + G + L + '/div' + G
    + deleteBtn
    + L + '/div' + G
    + L + '/article' + G;
}

// ─── Feed click handler ───
if (feedEl) {
  feedEl.addEventListener('click', async function(e) {
    const clickedImg = e.target.closest('.post-img');
    if (clickedImg) {
      const imgCard = clickedImg.closest('.post');
      if (imgCard) recordPostView(imgCard, imgCard.dataset.id);
      const lightbox = document.getElementById('imageLightbox');
      const lightboxImg = document.getElementById('lightboxImg');
      if (lightbox && lightboxImg) {
        lightboxImg.src = clickedImg.src;
        lightbox.style.display = 'flex';
        document.body.style.overflow = 'hidden';
      }
      return;
    }

    const postBody = e.target.closest('.post-body');
    if (postBody) {
      const sel = window.getSelection();
      if (sel && sel.toString().length > 0) return;
      postBody.classList.toggle('expanded');
      const bodyCard = postBody.closest('.post');
      if (bodyCard) recordPostView(bodyCard, bodyCard.dataset.id);
      return;
    }

    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();

    const card = btn.closest('.post');
    if (!card) return;
    const id = card.dataset.id;
    const action = btn.dataset.action;

    if (action === 'like') {
      if (!requireVerified()) return;
      await toggleLike(btn, id);
    } else if (action === 'repost') {
      if (!requireVerified()) return;
      await toggleRepost(btn, id);
    } else if (action === 'comment') {
      if (!requireVerified()) return;
      recordPostView(card, id);
      await openComments(id);
    } else if (action === 'follow') {
      if (!requireVerified()) return;
      await toggleFollow(btn);
    } else if (action === 'share') {
      recordPostView(card, id);
      await sharePost(id);
    } else if (action === 'delete') {
      if (!requireVerified()) return;
      await deletePost(id, card);
    }
  });
}

// ═══════════════════════════════════════════════════════
// DELETE POST
// ═══════════════════════════════════════════════════════
async function deletePost(postId, card) {
  if (!postId || !card) return;
  if (!confirm('Delete this post? This cannot be undone.')) return;

  const btn = card.querySelector('[data-action="delete"]');
  if (btn) {
    btn.disabled = true;
    btn.style.opacity = '0.5';
  }

  try {
    const res = await fetch('/api/posts/' + encodeURIComponent(postId), {
      method: 'DELETE',
      credentials: 'same-origin'
    });

    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.error || 'Server error ' + res.status);
    }

    card.style.transition = 'opacity 0.25s, transform 0.25s';
    card.style.opacity = '0';
    card.style.transform = 'scale(0.95)';
    setTimeout(function() {
      card.remove();
      if (feedEl && !feedEl.querySelector('.post')) {
        feedEl.innerHTML = L + 'div class="empty"' + G + 'No posts here yet. Be the first!' + L + '/div' + G;
      }
    }, 260);
  } catch (err) {
    alert('Could not delete post: ' + err.message);
    if (btn) {
      btn.disabled = false;
      btn.style.opacity = '';
    }
  }
}

// ═══════════════════════════════════════════════════════
// SHARE POST
// ═══════════════════════════════════════════════════════
function getPostTypeLabel(postOrCard) {
  const isAnonPost = typeof postOrCard === 'object' && postOrCard !== null && 'anonymous' in postOrCard
    ? Boolean(postOrCard.anonymous)
    : Boolean(postOrCard && postOrCard.classList && postOrCard.classList.contains('anon'));
  return isAnonPost ? 'Anonymous Post' : 'Campus Post';
}

async function sharePost(postId) {
  const card = feedEl ? feedEl.querySelector('.post[data-id="' + postId + '"]') : null;
  const typeLabel = getPostTypeLabel(card);
  const snippetEl = card ? card.querySelector('.post-body') : null;
  const snippet = snippetEl ? snippetEl.textContent.trim().slice(0, 120) : '';
  const url = window.location.origin + '/home?post=' + encodeURIComponent(postId);
  const shareText = typeLabel + ' on KAMUPUS' + (snippet ? ': "' + snippet + '"' : '');

  if (navigator.share) {
    try {
      await navigator.share({ title: typeLabel + ' · KAMUPUS', text: shareText, url: url });
    } catch (e) { /* user cancelled */ }
  } else if (navigator.clipboard) {
    try {
      await navigator.clipboard.writeText(shareText + ' — ' + url);
      alert('Link copied to clipboard');
    } catch (e) {
      alert(url);
    }
  } else {
    alert(url);
  }
}

function jumpToSharedPost() {
  if (!feedEl) return;
  const params = new URLSearchParams(window.location.search);
  const targetId = params.get('post');
  if (!targetId) return;

  const card = feedEl.querySelector('.post[data-id="' + CSS.escape(String(targetId)) + '"]');
  if (!card) return;

  card.scrollIntoView({ behavior: 'smooth', block: 'center' });
  recordPostView(card, card.dataset.id);
  card.style.outline = '2px solid #fe2c55';
  card.style.borderRadius = '14px';
  setTimeout(function() {
    card.style.outline = '';
  }, 2500);
}

// ═══════════════════════════════════════════════════════
// LIKE & REPOST
// ═══════════════════════════════════════════════════════
async function toggleLike(btn, postId) {
  const wasLiked = btn.classList.contains('liked');
  const countEl = btn.querySelector('.like-count');
  const current = parseInt(countEl.textContent, 10) || 0;
  btn.classList.toggle('liked', !wasLiked);
  btn.querySelector('svg').setAttribute('fill', !wasLiked ? 'currentColor' : 'none');
  countEl.textContent = wasLiked ? Math.max(0, current - 1) : current + 1;
  try {
    const res = await fetch('/api/posts/' + postId + '/like', { method: 'POST', credentials: 'same-origin' });
    if (!res.ok) throw new Error();
    const data = await res.json();
    btn.classList.toggle('liked', data.liked);
    btn.querySelector('svg').setAttribute('fill', data.liked ? 'currentColor' : 'none');
    countEl.textContent = data.likes;
  } catch (e) {
    btn.classList.toggle('liked', wasLiked);
    btn.querySelector('svg').setAttribute('fill', wasLiked ? 'currentColor' : 'none');
    countEl.textContent = current;
  }
}

async function toggleRepost(btn, postId) {
  const wasReposted = btn.classList.contains('reposted');
  const countEl = btn.querySelector('.repost-count');
  const current = parseInt(countEl.textContent, 10) || 0;
  btn.classList.toggle('reposted', !wasReposted);
  countEl.textContent = wasReposted ? Math.max(0, current - 1) : current + 1;
  try {
    const res = await fetch('/api/posts/' + postId + '/repost', { method: 'POST', credentials: 'same-origin' });
    if (!res.ok) throw new Error();
    const data = await res.json();
    btn.classList.toggle('reposted', data.reposted);
    countEl.textContent = data.reposts;
  } catch (e) {
    btn.classList.toggle('reposted', wasReposted);
    countEl.textContent = current;
  }
}

// ═══════════════════════════════════════════════════════
// FOLLOW
// ═══════════════════════════════════════════════════════
async function toggleFollow(btn) {
  const uid = btn.dataset.uid;
  const following = btn.dataset.following === 'true';
  const method = following ? 'DELETE' : 'POST';
  btn.disabled = true;
  try {
    const r = await fetch('/api/users/' + uid + '/follow', { method: method, credentials: 'same-origin' });
    if (!r.ok) throw new Error();
    const data = await r.json();
    btn.dataset.following = data.following ? 'true' : 'false';
    btn.textContent = data.following ? 'Following' : 'Follow';
  } catch (e) {
    console.error('Follow failed:', e);
  } finally {
    btn.disabled = false;
  }
}

// ═══════════════════════════════════════════════════════
// COMMENTS
// ═══════════════════════════════════════════════════════
async function openComments(postId) {
  if (!commentsModal || !commentsList) return;
  currentPostId = postId;
  commentsModal.classList.add('open');
  document.body.style.overflow = 'hidden';
  commentsList.innerHTML = L + 'div class="empty"' + G + 'Loading…' + L + '/div' + G;
  if (commentInput) commentInput.value = '';
  if (commentAnon) commentAnon.classList.remove('on');
  await loadComments(postId);
  setTimeout(function() { if (commentInput) commentInput.focus(); }, 250);
}

async function loadComments(postId) {
  if (!commentsList) return;
  try {
    const res = await fetch('/api/posts/' + postId + '/comments', { credentials: 'same-origin' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const tree = await res.json();
    if (!Array.isArray(tree) || !tree.length) {
      commentsList.innerHTML = '<div class="empty">No comments yet. Be the first!</div>';
      return;
    }
    commentsList.innerHTML = tree.map((c) => renderComment(c, false)).join('');
    bindCommentEvents();
    commentsList.scrollTop = 0;
  } catch (e) {
    if (commentsList) commentsList.innerHTML = '<div class="empty">Could not load comments.</div>';
  }
}

function renderComment(c, isReply) {
  const replies = c.replies || [];
  const hasReplies = replies.length > 0;

  let av;
  if (c.anonymous) av = '<div class="avatar avatar-anon comment-avatar">🥷</div>';
  else if (c.avatar) av = '<img class="avatar comment-avatar" src="' + escAttr(c.avatar) + '" alt="">';
  else av = '<div class="avatar avatar-blank comment-avatar"></div>';

  const repliesHtml = hasReplies
    ? '<div class="comment-replies" id="replies-' + c.id + '">'
        + replies.map((r) => renderComment(r, true)).join('')
      + '</div>'
    : '';

  const replyToggle = hasReplies
    ? '<button class="comment-replies-toggle" data-toggle-replies="' + c.id + '">'
        + '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>'
        + 'View ' + replies.length + ' ' + (replies.length === 1 ? 'reply' : 'replies')
      + '</button>'
    : '';

  const replyBtn = isReply ? ''
    : '<button class="comment-reply-btn" data-reply-to="' + c.id + '">Reply</button>';

  const replyForm = isReply ? ''
    : '<div class="comment-reply-form" id="reply-form-' + c.id + '">'
        + '<textarea placeholder="Reply to @' + escAttr(c.author) + '…" rows="1" data-reply-input="' + c.id + '"></textarea>'
        + '<button class="reply-send" data-reply-send="' + c.id + '" aria-label="Send reply">'
          + '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>'
        + '</button>'
      + '</div>';

  return '<div class="comment-item ' + (c.anonymous ? 'anon' : '') + '" data-comment-id="' + c.id + '">'
    + av
    + '<div class="comment-body">'
      + '<div class="comment-head">'
        + '<span class="comment-author">' + escHtml(c.author) + '</span>'
        + '<span class="comment-time">' + escHtml(c.time) + '</span>'
      + '</div>'
      + '<p>' + escHtml(c.content) + '</p>'
      + replyBtn
      + replyForm
      + replyToggle
      + repliesHtml
    + '</div>'
  + '</div>';
}

function bindCommentEvents() {
  commentsList.querySelectorAll('[data-toggle-replies]').forEach((b) => {
    b.addEventListener('click', () => {
      const id = b.dataset.toggleReplies;
      const box = document.getElementById('replies-' + id);
      if (!box) return;
      const isOpen = box.classList.toggle('open');
      const n = box.querySelectorAll('.comment-item').length;
      b.innerHTML = isOpen
        ? '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="18 15 12 9 6 15"/></svg>Hide replies'
        : '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>View ' + n + ' ' + (n === 1 ? 'reply' : 'replies');
    });
  });

  commentsList.querySelectorAll('[data-reply-to]').forEach((b) => {
    b.addEventListener('click', () => {
      const id = b.dataset.replyTo;
      const form = document.getElementById('reply-form-' + id);
      if (!form) return;
      commentsList.querySelectorAll('.comment-reply-form.open').forEach((f) => {
        if (f !== form) f.classList.remove('open');
      });
      form.classList.toggle('open');
      if (form.classList.contains('open')) {
        const ta = form.querySelector('textarea');
        if (ta) setTimeout(() => ta.focus(), 50);
      }
    });
  });

  commentsList.querySelectorAll('[data-reply-send]').forEach((b) => {
    b.addEventListener('click', async () => {
      const id = b.dataset.replySend;
      const form = document.getElementById('reply-form-' + id);
      const ta = form ? form.querySelector('textarea') : null;
      const content = ta ? ta.value.trim() : '';
      if (!content || !currentPostId) return;

      b.disabled = true;
      try {
        const r = await fetch('/api/posts/' + currentPostId + '/comments', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({
            content,
            parent_id: Number(id),
            anonymous: commentAnon && commentAnon.classList.contains('on'),
          }),
        });
        if (!r.ok) throw new Error();

        await loadComments(currentPostId);

        const box = document.getElementById('replies-' + id);
        if (box) {
          box.classList.add('open');
          const toggle = commentsList.querySelector('[data-toggle-replies="' + id + '"]');
          if (toggle) toggle.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="18 15 12 9 6 15"/></svg>Hide replies';
        }

        const card = document.querySelector('.post[data-id="' + currentPostId + '"]');
        if (card) {
          const el = card.querySelector('.comment-count');
          if (el) {
            const n = parseInt(el.textContent.replace(/[KM]/g, ''), 10) || 0;
            el.textContent = String(n + 1);
          }
        }
      } catch (_) {
        alert('Could not post reply');
      } finally {
        b.disabled = false;
      }
    });
  });
}

function closeComments() {
  if (!commentsModal) return;
  commentsModal.classList.remove('open');
  document.body.style.overflow = '';
  currentPostId = null;
}

async function sendComment() {
  if (!commentInput || !commentSend || !currentPostId) return;
  const content = commentInput.value.trim();
  if (!content) return;
  commentSend.disabled = true;
  try {
    const res = await fetch('/api/posts/' + currentPostId + '/comments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        content: content,
        anonymous: commentAnon ? commentAnon.classList.contains('on') : false
      })
    });
    if (!res.ok) throw new Error();
    commentInput.value = '';
    if (commentAnon) commentAnon.classList.remove('on');
    await loadComments(currentPostId);
    if (feedEl) {
      const card = feedEl.querySelector('.post[data-id="' + currentPostId + '"]');
      if (card) {
        const cc = card.querySelector('.comment-count');
        if (cc) cc.textContent = parseInt(cc.textContent, 10) + 1;
      }
    }
  } catch (e) {
    alert('Could not post comment. Please try again.');
  } finally {
    commentSend.disabled = false;
  }
}

if (commentsClose) commentsClose.addEventListener('click', closeComments);
if (commentsModal) commentsModal.addEventListener('click', function(e) {
  if (e.target === commentsModal) closeComments();
});
if (commentAnon) commentAnon.addEventListener('click', function() {
  commentAnon.classList.toggle('on');
});
if (commentSend) commentSend.addEventListener('click', sendComment);
if (commentInput) commentInput.addEventListener('keydown', function(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendComment(); }
});

// ═══════════════════════════════════════════════════════
// NOTIFICATIONS
// ═══════════════════════════════════════════════════════
async function openNotifications() {
  if (!notifModal || !notifList) return;
  notifModal.classList.add('open');
  document.body.style.overflow = 'hidden';
  notifList.innerHTML = L + 'div class="empty"' + G + 'Loading…' + L + '/div' + G;
  try {
    const res = await fetch('/api/notifications', { credentials: 'same-origin' });
    if (!res.ok) throw new Error();
    const items = await res.json();
    if (!items.length) {
      notifList.innerHTML = '<div class="empty">No notifications yet.</div>';
    } else {
      notifList.innerHTML = items.map(function(n) {
        const av = n.actor_avatar
          ? '<img class="avatar comment-avatar" src="' + escAttr(n.actor_avatar) + '" alt="">'
          : '<div class="avatar avatar-blank comment-avatar"></div>';
        const labels = {
          follow: 'started following you',
          video_like: 'liked your video',
          video_comment: 'commented on your video',
          video_repost: 'reposted your video'
        };
        const verb = labels[n.type] || n.type;
        return '<div class="comment-item">'
          + av
          + '<div class="comment-body">'
            + '<div class="comment-head">'
              + '<span class="comment-author">' + escHtml(n.actor) + '</span>'
              + '<span class="comment-time">' + escHtml(n.time) + '</span>'
            + '</div>'
            + '<p>' + escHtml(verb) + (n.preview ? ': "' + escHtml(n.preview) + '"' : '') + '</p>'
          + '</div>'
        + '</div>';
      }).join('');
    }
    await fetch('/api/notifications/read', { method: 'POST', credentials: 'same-origin' });
    if (notifBadge) notifBadge.classList.add('hidden');
  } catch (e) {
    notifList.innerHTML = '<div class="empty">Could not load notifications.</div>';
  }
}

function closeNotifications() {
  if (!notifModal) return;
  notifModal.classList.remove('open');
  document.body.style.overflow = '';
}

if (notifBtn) notifBtn.addEventListener('click', openNotifications);
if (notifClose) notifClose.addEventListener('click', closeNotifications);
if (notifModal) notifModal.addEventListener('click', function(e) {
  if (e.target === notifModal) closeNotifications();
});

// ═══════════════════════════════════════════════════════
// CHIPS (feed filter)
// ═══════════════════════════════════════════════════════
if (chipsEl) {
  chipsEl.addEventListener('click', function(e) {
    const chip = e.target.closest('.chip');
    if (!chip || chip.classList.contains('active')) return;
    chipsEl.querySelectorAll('.chip').forEach(function(c) { c.classList.remove('active'); });
    chip.classList.add('active');
    loadFeed(chip.dataset.filter);
  });
}

// ═══════════════════════════════════════════════════════
// COMPOSER
// ═══════════════════════════════════════════════════════
function openComposer(opts) {
  if (!requireVerified()) return;
  if (!modalBackEl) return;
  const anonymous = opts && opts.anonymous;
  modalBackEl.classList.add('open');
  document.body.style.overflow = 'hidden';
  setAnonymous(!!anonymous);
  setTimeout(function() { if (composerEl) composerEl.focus(); }, 250);
}

function closeComposer() {
  if (!modalBackEl) return;
  modalBackEl.classList.remove('open');
  document.body.style.overflow = '';
  if (composerEl) composerEl.value = '';
  if (composerFile) composerFile.value = '';
  if (composerPreview) composerPreview.classList.add('hidden');
  if (previewImg) previewImg.src = '';
  if (postBtnEl) postBtnEl.disabled = true;
  isPosting = false;
  setAnonymous(false);
}

function setAnonymous(v) {
  isAnon = v;
  if (anonToggleEl) anonToggleEl.classList.toggle('on', v);
  if (anonLabelEl) anonLabelEl.textContent = v ? 'Posting anonymously' : 'Post anonymously';
  if (composerEl) composerEl.placeholder = v ? 'Share a gist anonymously…' : "What's happening on campus?";
}

if (fabEl) fabEl.addEventListener('click', function() { openComposer(); });
if (anonShortcut) anonShortcut.addEventListener('click', function() { openComposer({ anonymous: true }); });
if (modalCloseEl) modalCloseEl.addEventListener('click', closeComposer);
if (modalBackEl) modalBackEl.addEventListener('click', function(e) {
  if (e.target === modalBackEl) closeComposer();
});
if (anonToggleEl) anonToggleEl.addEventListener('click', function() { setAnonymous(!isAnon); });

if (toolPhoto) toolPhoto.addEventListener('click', function() {
  if (composerFile) composerFile.click();
});
if (composerFile) composerFile.addEventListener('change', function() {
  const file = composerFile.files[0];
  if (!file || !previewImg || !composerPreview) return;
  const reader = new FileReader();
  reader.onload = function(ev) {
    previewImg.src = ev.target.result;
    composerPreview.classList.remove('hidden');
  };
  reader.readAsDataURL(file);
  updatePostBtn();
});
if (previewRemove) previewRemove.addEventListener('click', function() {
  if (composerFile) composerFile.value = '';
  if (composerPreview) composerPreview.classList.add('hidden');
  if (previewImg) previewImg.src = '';
  updatePostBtn();
});

function updatePostBtn() {
  if (!postBtnEl) return;
  const hasText = composerEl && composerEl.value.trim().length > 0;
  const hasImg = composerFile && composerFile.files.length > 0;
  postBtnEl.disabled = (!hasText && !hasImg) || isPosting;
}

if (composerEl) composerEl.addEventListener('input', updatePostBtn);
if (composerEl) composerEl.addEventListener('keydown', function(e) {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); submitPost(); }
});
if (postBtnEl) postBtnEl.addEventListener('click', submitPost);

async function submitPost() {
  if (!composerEl || !postBtnEl) return;
  const content = composerEl.value.trim();
  const hasImg = composerFile && composerFile.files.length > 0;
  if ((!content && !hasImg) || isPosting) return;
  isPosting = true;
  postBtnEl.disabled = true;
  postBtnEl.textContent = 'Posting…';

  const fd = new FormData();
  fd.append('content', content);
  fd.append('anonymous', isAnon ? 'true' : 'false');
  fd.append('tag', isAnon ? 'anon' : 'gist');
  if (hasImg) fd.append('image', composerFile.files[0]);

  try {
    const res = await fetch('/api/posts', { method: 'POST', body: fd, credentials: 'same-origin' });

    if (!res.ok) {
      let errorMsg = 'Unknown error';
      try {
        const errorData = await res.json();
        errorMsg = errorData.error || 'Server rejected the post';
      } catch (err) {
        errorMsg = 'Server error (' + res.status + ')';
      }
      throw new Error(errorMsg);
    }

    if (currentFilter !== 'all') {
      const expectedTag = isAnon ? 'anon' : 'gist';
      if (currentFilter !== expectedTag && chipsEl) {
        currentFilter = 'all';
        chipsEl.querySelectorAll('.chip').forEach(function(c) {
          c.classList.toggle('active', c.dataset.filter === 'all');
        });
      }
    }

    closeComposer();
    await loadFeed(currentFilter);
  } catch (e) {
    alert('Upload failed: ' + e.message);
    postBtnEl.disabled = false;
  } finally {
    isPosting = false;
    postBtnEl.textContent = 'Post';
  }
}

// ═══════════════════════════════════════════════════════
// SEARCH
// ═══════════════════════════════════════════════════════
function openSearch() {
  if (!searchOverlay) return;
  searchOverlay.classList.add('open');
  document.body.style.overflow = 'hidden';
  setTimeout(function() { if (searchInput) searchInput.focus(); }, 100);
}

function closeSearch() {
  if (!searchOverlay) return;
  searchOverlay.classList.remove('open');
  document.body.style.overflow = '';
  if (searchInput) searchInput.value = '';
  if (searchResults) searchResults.innerHTML = L + 'div class="search-tip"' + G + 'Try typing a name, a topic, a course code…' + L + '/div' + G;
}

if (searchBtn) searchBtn.addEventListener('click', openSearch);
if (searchClose) searchClose.addEventListener('click', closeSearch);

let searchTimer = null;
if (searchInput) searchInput.addEventListener('input', function() {
  clearTimeout(searchTimer);
  const q = searchInput.value.trim();
  if (q.length < 1) {
    if (searchResults) searchResults.innerHTML = L + 'div class="search-tip"' + G + 'Try typing a name, a topic, a course code…' + L + '/div' + G;
    return;
  }
  searchTimer = setTimeout(function() { runSearch(q); }, 220);
});

async function runSearch(q) {
  if (!searchResults) return;
  searchResults.innerHTML = L + 'div class="search-loading"' + G + 'Searching…' + L + '/div' + G;
  try {
    const res = await fetch('/api/search?q=' + encodeURIComponent(q), { credentials: 'same-origin' });
    if (!res.ok) throw new Error();
    const data = await res.json();
    renderSearchResults(data, q);
  } catch (e) {
    searchResults.innerHTML = L + 'div class="search-empty"' + G + 'Could not search right now.' + L + '/div' + G;
  }
}

function sectionHtml(title, rows) {
  return L + 'div class="search-section"' + G
    + L + 'div class="search-section-title"' + G + title + L + '/div' + G
    + L + 'div class="search-section-body"' + G + rows + L + '/div' + G
    + L + '/div' + G;
}

function personRow(u) {
  const avatar = u.avatar
    ? L + 'img class="search-avatar" src="' + escAttr(u.avatar) + '" alt=""' + G
    : L + 'div class="search-avatar search-avatar-blank"' + G + L + '/div' + G;
  const meta = [u.level ? u.level + 'L' : '', u.department, u.school].filter(Boolean).join(' · ');
  return L + 'button class="search-row" data-type="person" data-uid="' + u.id + '"' + G
    + avatar
    + L + 'div class="search-row-body"' + G
    + L + 'div class="search-row-title"' + G + escHtml(u.name) + L + '/div' + G
    + (meta ? L + 'div class="search-row-meta"' + G + escHtml(meta) + L + '/div' + G : '')
    + L + '/div' + G
    + L + '/button' + G;
}

function groupRow(g) {
  return L + 'button class="search-row" data-type="group" data-rid="' + g.id + '"' + G
    + L + 'div class="search-avatar search-avatar-group"' + G + '👥' + L + '/div' + G
    + L + 'div class="search-row-body"' + G
    + L + 'div class="search-row-title"' + G + escHtml(g.name) + L + '/div' + G
    + L + 'div class="search-row-meta"' + G + g.member_count + ' member' + (g.member_count !== 1 ? 's' : '') + L + '/div' + G
    + L + '/div' + G
    + L + '/button' + G;
}

function postRow(p) {
  return L + 'button class="search-row" data-type="post" data-pid="' + p.id + '"' + G
    + L + 'div class="search-avatar search-avatar-emoji"' + G + (p.anonymous ? '🥷' : '📝') + L + '/div' + G
    + L + 'div class="search-row-body"' + G
    + L + 'div class="search-row-title"' + G + escHtml(p.snippet) + L + '/div' + G
    + L + 'div class="search-row-meta"' + G + escHtml(p.author) + ' · ' + escHtml(p.time) + L + '/div' + G
    + L + '/div' + G
    + L + '/button' + G;
}

function eventRow(e) {
  return L + 'button class="search-row" data-type="event"' + G
    + L + 'div class="search-avatar search-avatar-emoji"' + G + '🎉' + L + '/div' + G
    + L + 'div class="search-row-body"' + G
    + L + 'div class="search-row-title"' + G + escHtml(e.title) + L + '/div' + G
    + L + 'div class="search-row-meta"' + G + escHtml(e.starts_label) + (e.venue ? ' · ' + escHtml(e.venue) : '') + L + '/div' + G
    + L + '/div' + G
    + L + '/button' + G;
}

function listingRow(l) {
  return L + 'button class="search-row" data-type="listing"' + G
    + L + 'div class="search-avatar search-avatar-emoji"' + G + '🛒' + L + '/div' + G
    + L + 'div class="search-row-body"' + G
    + L + 'div class="search-row-title"' + G + escHtml(l.title) + L + '/div' + G
    + L + 'div class="search-row-meta"' + G + '₦' + Number(l.price).toLocaleString() + L + '/div' + G
    + L + '/div' + G
    + L + '/button' + G;
}

function renderSearchResults(data, q) {
  if (!searchResults) return;
  const sections = [];
  if (data.people && data.people.length) sections.push(sectionHtml('People', data.people.map(personRow).join('')));
  if (data.groups && data.groups.length) sections.push(sectionHtml('Groups', data.groups.map(groupRow).join('')));
  if (data.posts && data.posts.length) sections.push(sectionHtml('Posts', data.posts.map(postRow).join('')));
  if (data.events && data.events.length) sections.push(sectionHtml('Events', data.events.map(eventRow).join('')));
  if (data.listings && data.listings.length) sections.push(sectionHtml('Marketplace', data.listings.map(listingRow).join('')));
  if (!sections.length) {
    searchResults.innerHTML = L + 'div class="search-empty"' + G + 'No results for "' + escHtml(q) + '"' + L + '/div' + G;
    return;
  }
  searchResults.innerHTML = sections.join('');
}

if (searchResults) {
  searchResults.addEventListener('click', async function(e) {
    const row = e.target.closest('.search-row');
    if (!row) return;
    const type = row.dataset.type;
    if (type === 'person') {
      const uid = parseInt(row.dataset.uid, 10);
      closeSearch();
      window.location.href = '/user/' + uid;
    } else if (type === 'group') {
      closeSearch();
      window.location.href = '/chat?room=' + row.dataset.rid;
    } else if (type === 'post') {
      const pid = row.dataset.pid;
      closeSearch();
      await loadFeed('all');
      if (feedEl) {
        const card = feedEl.querySelector('.post[data-id="' + pid + '"]');
        if (card) {
          card.scrollIntoView({ behavior: 'smooth', block: 'center' });
          recordPostView(card, card.dataset.id);
        }
      }
    } else if (type === 'event') {
      closeSearch();
      window.location.href = '/parties';
    } else if (type === 'listing') {
      closeSearch();
      window.location.href = '/market';
    }
  });
}

// ═══════════════════════════════════════════════════════
// NAV / ACTIONS
// ═══════════════════════════════════════════════════════
if (actionsEl) {
  actionsEl.addEventListener('click', function(e) {
    const action = e.target.closest('.action');
    if (!action) return;
    const kind = action.dataset.action;
    if (kind === 'anonymous') return;
    const routes = {
      market:      '/market',
      assignments: '/assignments',
      chat:        '/chat',
      parties:     '/parties',
      connect:     '/connect',
      pastq:       '/past-questions',
    };
    if (routes[kind]) window.location.href = routes[kind];
  });
}

if (navEl) {
  navEl.addEventListener('click', function(e) {
    const item = e.target.closest('.nav-item');
    if (!item || item.classList.contains('active')) return;
    const tab = item.dataset.tab;
    const routes = { market: '/market', chat: '/chat', me: '/me', connect: '/connect' };
    if (routes[tab]) window.location.href = routes[tab];
  });
}

// ═══════════════════════════════════════════════════════
// KEYBOARD (Escape closes modals)
// ═══════════════════════════════════════════════════════
document.addEventListener('keydown', function(e) {
  if (e.key !== 'Escape') return;
  if (commentsModal && commentsModal.classList.contains('open')) closeComments();
  if (notifModal && notifModal.classList.contains('open')) closeNotifications();
  if (modalBackEl && modalBackEl.classList.contains('open')) closeComposer();
  if (searchOverlay && searchOverlay.classList.contains('open')) closeSearch();
});

// ═══════════════════════════════════════════════════════
// IMAGE LIGHTBOX CLOSE
// ═══════════════════════════════════════════════════════
const lightbox = document.getElementById('imageLightbox');
if (lightbox) {
  lightbox.addEventListener('click', function() {
    this.style.display = 'none';
    const img = document.getElementById('lightboxImg');
    if (img) img.src = '';
    document.body.style.overflow = '';
  });
}

// ═══════════════════════════════════════════════════════
// BADGES & BOOT
// ═══════════════════════════════════════════════════════
async function loadBadges() {
  try {
    const nr = await fetch('/api/notifications/unread-count', { credentials: 'same-origin' });
    if (nr.ok) {
      const nd = await nr.json();
      if (notifBadge && nd.count > 0) {
        notifBadge.textContent = nd.count > 99 ? '99+' : nd.count;
        notifBadge.classList.remove('hidden');
      }
    }
    if (canInteract) {
      const cr = await fetch('/api/chat/total-unread', { credentials: 'same-origin' });
      if (cr.ok) {
        const cd = await cr.json();
        const cb = document.getElementById('chatBadge');
        if (cb && cd.count > 0) {
          cb.textContent = cd.count > 99 ? '99+' : cd.count;
          cb.classList.remove('hidden');
        }
      }
    }
  } catch (_) {}
}

loadBadges();
if (feedEl) {
  loadFeed();
  setInterval(function() {
    if (!document.hidden && !isPosting) {
      loadFeed(currentFilter, { silent: true });
    }
  }, 30000);
}
})();