import platform
if platform.system() != 'Windows':
    import eventlet
    eventlet.monkey_patch()

import os
import io
import time
import traceback
import uuid
import json
import hmac
import logging
import requests
import threading
import cloudinary
import cloudinary.uploader
import cloudinary.api
import cloudinary.utils
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import urlparse
import secrets
import hashlib
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from profanity import contains_bullying, censor


_online_lock = threading.Lock()
_online_users = {}          # user_id -> set of sid

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from flask import (Flask, render_template, request, redirect, url_for,
                   session, jsonify, send_from_directory, flash, abort)
from flask_socketio import SocketIO, emit, join_room, leave_room
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from config import Config
from models import (db, User, StudentVerification, Post, Like, Comment,
                    ChatRoom, ChatMember, ChatMessage,
                    Listing, Assignment, Event, EventRSVP, Connection,
                    Follow, ProfileView, AdminAction, AdPayment,
                    PastQuestion,
                    VideoPost, VideoLike, VideoComment, VideoSave,
                    VideoReport, PostRepost, VideoRepost, VideoTag,
                    Notification, PasswordResetToken, EmailOTP,
                    UserBlock, UserReport)
from sqlalchemy.orm import joinedload
from sqlalchemy import func, text, or_
from werkzeug.exceptions import RequestEntityTooLarge


# ─────────────────────────────────────────────
# CONFIG CONSTANTS (defined first so everything below can use them)
# ─────────────────────────────────────────────
PASSWORD_RESET_TOKEN_MINUTES      = int(os.environ.get('PASSWORD_RESET_TOKEN_MINUTES', '30'))
PASSWORD_RESET_RATE_LIMIT_MINUTES = int(os.environ.get('PASSWORD_RESET_RATE_LIMIT_MINUTES', '5'))
APP_BASE_URL                      = os.environ.get('APP_BASE_URL', '').rstrip('/')

SMTP_HOST     = os.environ.get('SMTP_HOST', '')
SMTP_PORT     = int(os.environ.get('SMTP_PORT', '587'))
SMTP_USER     = os.environ.get('SMTP_USER', '')
SMTP_PASSWORD = (os.environ.get('SMTP_PASSWORD') or '').replace(' ', '')
SMTP_FROM     = os.environ.get('SMTP_FROM', 'no-reply@kamupus.com')
SMTP_USE_TLS  = os.environ.get('SMTP_USE_TLS', 'true').lower() == 'true'

IS_DEV = os.environ.get('FLASK_ENV') == 'development'

# Default university choices (custom school input is also supported)
UNIVERSITIES = [
    'Lead City University',
    'University of Ibadan',
    'University of Lagos',
    'Obafemi Awolowo University',
    'Covenant University',
    'Babcock University',
    'University of Nigeria, Nsukka',
    'Ahmadu Bello University',
    'Lagos State University',
    'Federal University of Technology, Akure',
]


def _build_allowed_origins():
    """Origins allowed for Socket.IO and for the CSRF origin check."""
    origins = {
        'https://kamupus.com',
        'https://www.kamupus.com',
        'https://app.kamupus.com',
    }
    if APP_BASE_URL:
        origins.add(APP_BASE_URL)
    for o in os.environ.get('ALLOWED_ORIGINS', '').split(','):
        o = o.strip().rstrip('/')
        if o:
            origins.add(o)
    if IS_DEV:
        port = os.environ.get('PORT', '5000')
        origins.add(f'http://localhost:{port}')
        origins.add(f'http://127.0.0.1:{port}')
    return sorted(origins)


ALLOWED_ORIGINS = _build_allowed_origins()


# ─────────────────────────────────────────────
# SUPABASE STORAGE SETUP
# ─────────────────────────────────────────────
SUPABASE_URL = os.environ.get('SUPABASE_URL', '')
SUPABASE_KEY = os.environ.get('SUPABASE_SERVICE_KEY', '') or os.environ.get('SUPABASE_KEY', '')
SUPABASE_BUCKET = os.environ.get('SUPABASE_BUCKET', 'uploads')
SUPABASE_PRIVATE_BUCKET = os.environ.get('SUPABASE_PRIVATE_BUCKET', '')

_last_upload_error = None

if SUPABASE_URL and SUPABASE_KEY:
    print('✓ Supabase Storage configured (via direct HTTPS API)')
    if not SUPABASE_PRIVATE_BUCKET:
        print('⚠ SUPABASE_PRIVATE_BUCKET not set — admission letters will be stored in the PUBLIC bucket')
else:
    print('⚠ SUPABASE_URL/SUPABASE_SERVICE_KEY not set — uploads disabled')

# ─────────────────────────────────────────────
# CLOUDINARY
# ─────────────────────────────────────────────
cloudinary.config(
    cloud_name=os.environ.get('CLOUDINARY_CLOUD_NAME'),
    api_key=os.environ.get('CLOUDINARY_API_KEY'),
    api_secret=os.environ.get('CLOUDINARY_API_SECRET'),
    secure=True,
)

if os.environ.get('CLOUDINARY_CLOUD_NAME'):
    print('✓ Cloudinary configured')
else:
    print('⚠ CLOUDINARY_* env vars not set — video upload disabled')

# ─────────────────────────────────────────────
# APP SETUP
# ─────────────────────────────────────────────
app = Flask(__name__)
app.config.from_object(Config)

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=APP_BASE_URL.startswith('https'),
)

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
db.init_app(app)

# ─────────────────────────────────────────────
# PAYMENT CONFIG
# ─────────────────────────────────────────────
AD_PAYMENT_BANK    = os.environ.get('AD_PAYMENT_BANK', '')
AD_PAYMENT_ACCOUNT = os.environ.get('AD_PAYMENT_ACCOUNT', '')
AD_PAYMENT_NAME    = os.environ.get('AD_PAYMENT_NAME', '')

FLW_SECRET_KEY   = os.environ.get('FLW_SECRET_KEY', '')
FLW_WEBHOOK_HASH = os.environ.get('FLW_WEBHOOK_HASH', '')

if FLW_SECRET_KEY:
    print('✓ Flutterwave configured')
else:
    print('⚠ FLW_SECRET_KEY not set — marketplace checkout disabled')

# ─────────────────────────────────────────────
# SOCKET.IO
# ─────────────────────────────────────────────
socketio = SocketIO(
    app,
    cors_allowed_origins=ALLOWED_ORIGINS,
    async_mode='eventlet',
    ping_interval=25,
    ping_timeout=60,
    max_http_buffer_size=1_000_000,
)


class _DropDisconnectedSession(logging.Filter):
    def filter(self, record):
        try:
            return 'Session is disconnected' not in record.getMessage()
        except Exception:
            return True

for _name in ('gunicorn.error', 'gunicorn.access',
              'engineio', 'socketio', 'werkzeug'):
    logging.getLogger(_name).addFilter(_DropDisconnectedSession())

# ─────────────────────────────────────────────
# CSRF PROTECTION (origin check for state-changing requests)
# ─────────────────────────────────────────────
_CSRF_EXEMPT_PATHS = ('/flutterwave/webhook', '/cloudinary/webhook')

@app.before_request
def _csrf_origin_check():
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return
    if request.path in _CSRF_EXEMPT_PATHS or request.path.startswith('/socket.io'):
        return

    origin = (request.headers.get('Origin') or '').rstrip('/')
    if not origin:
        ref = request.headers.get('Referer') or ''
        if ref:
            p = urlparse(ref)
            origin = f'{p.scheme}://{p.netloc}'
    if not origin:
        return

    if origin in ALLOWED_ORIGINS or urlparse(origin).netloc == request.host:
        return

    print(f'🚫 [CSRF] blocked {request.method} {request.path} from origin {origin}')
    abort(403)

# ─────────────────────────────────────────────
# AD PRICING
# ─────────────────────────────────────────────
AD_PRICING = [
    {'days': 1,  'price': 200,  'per_day': 200, 'label': 'Quick boost'},
    {'days': 3,  'price': 500,  'per_day': 167, 'label': 'Weekend push', 'saving': 100},
    {'days': 7,  'price': 1000, 'per_day': 143, 'label': 'Best value',   'saving': 400},
    {'days': 14, 'price': 1800, 'per_day': 129, 'label': 'Two weeks',    'saving': 1000},
    {'days': 30, 'price': 3000, 'per_day': 100, 'label': 'Full month',   'saving': 3000},
]

def get_ad_price(days):
    for tier in AD_PRICING:
        if tier['days'] == days:
            return tier['price']
    return days * 200

def generate_ref(prefix):
    u = current_user()
    uid = u.id if u else 0
    return f'KAMUPUS-{prefix}-{uid}-{uuid.uuid4().hex[:10]}'

# ─────────────────────────────────────────────
# JINJA FILTERS
# ─────────────────────────────────────────────
@app.template_filter('fromjson')
def fromjson_filter(s):
    try:
        return json.loads(s) if s else []
    except (ValueError, TypeError):
        return []

# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in app.config['ALLOWED_EXTENSIONS']

def allowed_image(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in {'png', 'jpg', 'jpeg', 'webp'}

def current_user():
    uid = session.get('user_id')
    return db.session.get(User, uid) if uid else None

def client_ip():
    """Best-effort client IP behind a proxy (last X-Forwarded-For hop = what our proxy saw)."""
    xff = request.headers.get('X-Forwarded-For', '')
    if xff:
        return xff.split(',')[-1].strip()
    return request.remote_addr or ''

def get_file_url(path):
    if not path:
        return None
    if path.startswith('http'):
        return path
    if path.startswith('private:'):
        return url_for('private_file', key=path[len('private:'):])
    return url_for('uploaded_file', filename=path)

app.jinja_env.globals['file_url'] = get_file_url

def user_avatar(user):
    if not user:
        return None
    return get_file_url(getattr(user, 'profile_picture_path', None))

def _user_display_name(user):
    """Show nickname if set, otherwise fall back to full_name."""
    if not user:
        return 'Unknown'
    nick = (getattr(user, 'nickname', None) or '').strip()
    return nick or user.full_name

def _resolve_school(user, verification=None):
    """Return the user's school if set on User or StudentVerification."""
    u_school = (getattr(user, 'school', None) or '').strip() if user else ''
    if u_school:
        return u_school
    if verification is None and user is not None:
        verification = getattr(user, 'verification', None)
    return (getattr(verification, 'school', None) or '').strip() if verification else ''

def _university_status_label(user):
    """Human-readable university & verification status for profiles and APIs."""
    if not user:
        return 'Unverified'
    if user.role == 'admin':
        return 'Verified Campus Admin'
    if user.verification_status == 'verified':
        return 'Verified Student'
    if user.verification_status == 'pending':
        return 'Verification Pending'
    if user.verification_status == 'rejected':
        return 'Verification Declined'
    return 'Unverified Student'

def session_login_required(f):
    """Session-based login check."""
    @wraps(f)
    def w(*a, **k):
        if not session.get('user_id'):
            return redirect(url_for('login'))
        return f(*a, **k)
    return w

def login_required_browse(f):
    """Logged in + email-verified — can READ content even if not student-verified."""
    @wraps(f)
    def w(*a, **k):
        u = current_user()
        if not u:
            return redirect(url_for('login'))
        if u.role != 'admin' and not getattr(u, 'email_verified', False):
            if request.path.startswith('/api/'):
                return jsonify({
                    'error': 'Please verify your email first.',
                    'verify_url': url_for('verify_email'),
                }), 403
            return redirect(url_for('verify_email'))
        return f(*a, **k)
    return w

def verified_required(f):
    """Logged in, email-verified, AND student-verified — required for WRITE/interact actions."""
    @wraps(f)
    def w(*a, **k):
        u = current_user()
        if not u:
            return redirect(url_for('login'))
        if u.role != 'admin' and not getattr(u, 'email_verified', False):
            if request.path.startswith('/api/'):
                return jsonify({
                    'error': 'Please verify your email first.',
                    'verify_url': url_for('verify_email'),
                }), 403
            return redirect(url_for('verify_email'))
        if u.role != 'admin' and u.verification_status != 'verified':
            if request.path.startswith('/api/'):
                return jsonify({
                    'error': 'Verify your student status on your profile to do this.',
                    'verify_url': url_for('verify'),
                    'profile_url': url_for('me'),
                }), 403
            return redirect(url_for('me'))
        return f(*a, **k)
    return w

def _recent_reset_exists(user_id, minutes=None):
    if minutes is None:
        minutes = PASSWORD_RESET_RATE_LIMIT_MINUTES
    cutoff = datetime.utcnow() - timedelta(minutes=minutes)
    return PasswordResetToken.query.filter(
        PasswordResetToken.user_id == user_id,
        PasswordResetToken.created_at > cutoff,
    ).first() is not None

def _log_blocked(user_id, surface, content):
    print(f'🚫 [FILTER] user {user_id} blocked on {surface}: {(content or "")[:80]}')

# ── Block helpers ──
def _blocked_ids(me_id):
    """IDs of users who are blocked by me OR who have blocked me."""
    rows = UserBlock.query.filter(
        db.or_(UserBlock.blocker_id == me_id, UserBlock.blocked_id == me_id)
    ).all()
    return {b.blocked_id if b.blocker_id == me_id else b.blocker_id for b in rows}

def _is_blocked_between(a, b):
    return UserBlock.query.filter(
        db.or_(
            db.and_(UserBlock.blocker_id == a, UserBlock.blocked_id == b),
            db.and_(UserBlock.blocker_id == b, UserBlock.blocked_id == a),
        )
    ).first() is not None

def _dm_blocked_for(room, me_id):
    """True if `room` is a DM and either side has blocked the other."""
    if room.is_group:
        return False
    other = next((m for m in room.members if m.user_id != me_id), None)
    return bool(other and _is_blocked_between(me_id, other.user_id))

def _valid_com_email(raw_email):
    """Return normalized lowercase .com email without a trailing dot, else ''."""
    cleaned = (raw_email or '').strip().lower()
    if not cleaned or cleaned.endswith('.') or '@' not in cleaned:
        return ''
    local, _, domain = cleaned.partition('@')
    if not local or not domain or not domain.endswith('.com'):
        return ''
    return cleaned


_normalize_email = _valid_com_email

# ─────────────────────────────────────────────
# SUPABASE UPLOAD & DELETE
# ─────────────────────────────────────────────
def save_upload(file, prefix, private=False):
    """Upload to Supabase Storage via direct HTTPS API.

    private=True stores the file in SUPABASE_PRIVATE_BUCKET (if configured) and
    returns 'private:<key>' instead of a public URL.
    """
    global _last_upload_error
    _last_upload_error = None

    if not SUPABASE_URL or not SUPABASE_KEY:
        _last_upload_error = 'Supabase not configured (SUPABASE_URL/SUPABASE_SERVICE_KEY missing)'
        print(f'❌ [UPLOAD] {_last_upload_error}')
        return None

    use_private = bool(private and SUPABASE_PRIVATE_BUCKET)
    bucket = SUPABASE_PRIVATE_BUCKET if use_private else SUPABASE_BUCKET

    content_type = getattr(file, 'content_type', None) or 'application/octet-stream'
    ext = os.path.splitext(file.filename or '')[1].lower() or '.bin'
    unique_name = f"{prefix}/{uuid.uuid4().hex}{ext}"

    try:
        file_bytes = file.read()
    except Exception as e:
        _last_upload_error = f'Could not read file: {e}'
        print(f'❌ [UPLOAD] {_last_upload_error}')
        return None

    if not file_bytes:
        _last_upload_error = 'File is empty (0 bytes)'
        print(f'❌ [UPLOAD] {_last_upload_error}')
        return None

    try:
        base = SUPABASE_URL.rstrip('/')
        upload_url = f'{base}/storage/v1/object/{bucket}/{unique_name}'

        res = requests.post(
            upload_url,
            headers={
                'Authorization': f'Bearer {SUPABASE_KEY}',
                'Content-Type': content_type,
                'x-upsert': 'false',
            },
            data=file_bytes,
            timeout=30,
        )

        if res.status_code >= 400:
            _last_upload_error = f'HTTP {res.status_code}: {res.text[:200]}'
            print(f'❌ [SUPABASE UPLOAD] {_last_upload_error}')
            return None

        if use_private:
            print(f'✓ [UPLOAD] (private) {unique_name}')
            return f'private:{unique_name}'

        public_url = f'{base}/storage/v1/object/public/{bucket}/{unique_name}'
        print(f'✓ [UPLOAD] {unique_name} → {public_url[:60]}...')
        return public_url

    except Exception as e:
        _last_upload_error = f'{type(e).__name__}: {e}'
        print(f'❌ [SUPABASE UPLOAD EXCEPTION] {_last_upload_error}')
        return None


def _signed_private_url(key, expires=120):
    """Short-lived signed URL for a file in the private bucket."""
    if not SUPABASE_URL or not SUPABASE_KEY or not SUPABASE_PRIVATE_BUCKET:
        return None
    try:
        base = SUPABASE_URL.rstrip('/')
        res = requests.post(
            f'{base}/storage/v1/object/sign/{SUPABASE_PRIVATE_BUCKET}/{key}',
            headers={'Authorization': f'Bearer {SUPABASE_KEY}',
                     'Content-Type': 'application/json'},
            json={'expiresIn': expires},
            timeout=15,
        )
        if res.status_code >= 400:
            print(f'⚠ [SIGN] HTTP {res.status_code}: {res.text[:100]}')
            return None
        signed = res.json().get('signedURL') or ''
        if not signed:
            return None
        return f'{base}/storage/v1{signed}' if signed.startswith('/') else signed
    except Exception as e:
        print(f'⚠ [SIGN EXCEPTION] {type(e).__name__}: {e}')
        return None


def delete_upload(path):
    """Delete a file from Supabase Storage via direct HTTPS API."""
    if not path or not SUPABASE_URL or not SUPABASE_KEY:
        return
    if not isinstance(path, str):
        return

    bucket = None
    key = None
    if path.startswith('private:') and SUPABASE_PRIVATE_BUCKET:
        bucket = SUPABASE_PRIVATE_BUCKET
        key = path[len('private:'):]
    elif path.startswith('http'):
        marker = f'/public/{SUPABASE_BUCKET}/'
        if marker not in path:
            return
        bucket = SUPABASE_BUCKET
        key = path.split(marker, 1)[1]
    else:
        return

    try:
        base = SUPABASE_URL.rstrip('/')
        delete_url = f'{base}/storage/v1/object/{bucket}/{key}'

        res = requests.delete(
            delete_url,
            headers={'Authorization': f'Bearer {SUPABASE_KEY}'},
            timeout=30,
        )
        if res.status_code >= 400:
            print(f'⚠ [DELETE] HTTP {res.status_code}: {res.text[:100]}')
        else:
            print(f'✓ [DELETE] {key}')
    except Exception as e:
        print(f'⚠ [SUPABASE DELETE EXCEPTION] {type(e).__name__}: {e}')

def save_video(file, prefix, max_size_mb=50):
    """Chunked upload to Cloudinary. Returns (url, thumb, duration, public_id)."""
    global _last_upload_error
    _last_upload_error = None

    if not os.environ.get('CLOUDINARY_CLOUD_NAME'):
        _last_upload_error = 'Cloudinary not configured'
        return None, None, None, None

    file.seek(0, os.SEEK_END)
    size_bytes = file.tell()
    file.seek(0)
    if size_bytes > max_size_mb * 1024 * 1024:
        _last_upload_error = f'File exceeds {max_size_mb} MB limit'
        return None, None, None, None

    try:
        file_bytes = file.read()
    except Exception as e:
        _last_upload_error = f'Could not read file: {e}'
        return None, None, None, None

    stream = io.BytesIO(file_bytes)
    stream.name = getattr(file, 'filename', None) or 'video.mp4'

    try:
        result = cloudinary.uploader.upload_large(
            stream,
            resource_type='video',
            folder=f'kamupus/{prefix}',
            chunk_size=6 * 1024 * 1024,
            timeout=180,
            notification_url='https://kamupus.com/cloudinary/webhook',
            eager=[{'width': 400, 'height': 400, 'crop': 'fill', 'format': 'jpg'}],
            eager_async=True,
        )
    except Exception as e:
        _last_upload_error = f'{type(e).__name__}: {e}'
        print(f'❌ [CLOUDINARY UPLOAD] {_last_upload_error}')
        return None, None, None, None

    public_id = result.get('public_id')
    video_url = result.get('secure_url')
    thumb_url = cloudinary.CloudinaryVideo(public_id).build_url(
        resource_type='video',
        transformation=[{'width': 400, 'height': 400, 'crop': 'fill', 'format': 'jpg'}],
    )
    duration = result.get('duration')
    return video_url, thumb_url, duration, public_id

def time_ago(dt):
    if not dt:
        return 'now'
    secs = int((datetime.utcnow() - dt).total_seconds())
    if secs < 60: return 'now'
    if secs < 3600: return f'{secs // 60}m'
    if secs < 86400: return f'{secs // 3600}h'
    return f'{secs // 86400}d'

def _notify(user_id, actor_id, type_, target_type=None, target_id=None, preview=''):
    if not user_id or user_id == actor_id:
        return
    try:
        db.session.add(Notification(
            user_id=user_id, actor_id=actor_id, type=type_,
            target_type=target_type, target_id=target_id,
            preview=(preview or '')[:200],
        ))
    except Exception as e:
        print(f'⚠ notify failed: {e}')

def _smtp_send(msg):
    """Send MIMEMultipart using SSL (port 465) or STARTTLS (port 587) with flushed logs."""
    print(
        f'📨 [SMTP] host={SMTP_HOST!r} port={SMTP_PORT} user={SMTP_USER!r} '
        f'from={SMTP_FROM!r} tls={SMTP_USE_TLS} pass_len={len(SMTP_PASSWORD)}',
        flush=True,
    )
    if SMTP_PORT == 465:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=20) as server:
            if SMTP_PASSWORD:
                server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as server:
            server.ehlo()
            if SMTP_USE_TLS:
                server.starttls()
                server.ehlo()
            if SMTP_PASSWORD:
                server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
    print('✓ [SMTP] message accepted by server', flush=True)

RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '').strip()
RESEND_FROM = os.environ.get('RESEND_FROM', '').strip()


def _send_via_resend(to_email, subject, html, plain):
    """Send a single email via Resend HTTPS API (port 443). Returns (ok, error)."""
    if not RESEND_API_KEY:
        return False, 'RESEND_API_KEY not set'
    from_addr = RESEND_FROM or (SMTP_FROM if '@' in SMTP_FROM else 'KAMUPUS <onboarding@resend.dev>')
    try:
        res = requests.post(
            'https://api.resend.com/emails',
            headers={
                'Authorization': f'Bearer {RESEND_API_KEY}',
                'Content-Type': 'application/json',
            },
            json={
                'from': from_addr,
                'to': [to_email],
                'subject': subject,
                'html': html,
                'text': plain,
            },
            timeout=15,
        )
        if 200 <= res.status_code < 300:
            print('✓ [RESEND] sent once via HTTPS', flush=True)
            return True, None
        err = f'Resend HTTP {res.status_code}: {res.text[:200]}'
        print(f'❌ [RESEND] {err}', flush=True)
        return False, err
    except Exception as e:
        err = f'{type(e).__name__}: {e}'
        print(f'❌ [RESEND] {err}', flush=True)
        return False, err


def _deliver_message(to_email, subject, html, plain):
    """Try HTTPS (Resend) if configured, otherwise use _smtp_send."""
    if RESEND_API_KEY:
        return _send_via_resend(to_email, subject, html, plain)

    msg = MIMEMultipart('alternative')
    msg['Subject'] = subject
    msg['From'] = SMTP_FROM
    msg['To'] = to_email
    msg.attach(MIMEText(plain, 'plain'))
    msg.attach(MIMEText(html, 'html'))
    _smtp_send(msg)
    return True, None


def _send_password_reset_code_email(to_email, code):
    """Send a 6-digit password reset code. Returns (ok, error)."""
    if not RESEND_API_KEY and (not SMTP_HOST or not SMTP_USER):
        if IS_DEV:
            print('\n' + '=' * 60, flush=True)
            print('PASSWORD RESET CODE (SMTP not configured — dev mode)', flush=True)
            print(f'  To:   {to_email}', flush=True)
            print(f'  Code: {code}', flush=True)
            print('=' * 60 + '\n', flush=True)
            return True, None
        print('⚠ [RESET CODE EMAIL] SMTP/Resend not configured — cannot send reset code', flush=True)
        return False, 'SMTP not configured'

    try:
        minutes = PASSWORD_RESET_TOKEN_MINUTES
        subject = 'Your KAMUPUS password reset code'
        plain = (
            f"Hi,\n\n"
            f"Your KAMUPUS password reset code is: {code}\n\n"
            f"Enter this code along with your email and new password within {minutes} minutes.\n"
            f"If you didn't request this, ignore this email — your password won't change.\n\n"
            f"— KAMUPUS\n"
        )
        html = f"""\
        <div style="font-family:system-ui,sans-serif;max-width:520px;margin:auto">
          <h2 style="color:#111">Your KAMUPUS password reset code</h2>
          <p style="font-size:32px;letter-spacing:8px;font-weight:700;
                    background:#f4f4f4;padding:18px;border-radius:8px;text-align:center">
            {code}
          </p>
          <p>Enter this code on the reset page within <b>{minutes} minutes</b> to set a new password.</p>
          <p style="color:#999;font-size:12px">
            Didn't request this? You can ignore this email — nothing will change.
          </p>
        </div>"""

        return _deliver_message(to_email, subject, html, plain)

    except Exception as e:
        print(f'❌ [RESET CODE EMAIL] {type(e).__name__}: {e}', flush=True)
        return False, str(e)


def _send_password_reset_email(to_email, reset_url):
    """Return (ok, error)."""
    if not RESEND_API_KEY and (not SMTP_HOST or not SMTP_USER):
        if IS_DEV:
            print('\n' + '=' * 60, flush=True)
            print('PASSWORD RESET (SMTP not configured — dev mode)', flush=True)
            print(f'  To:   {to_email}', flush=True)
            print(f'  Link: {reset_url}', flush=True)
            print('=' * 60 + '\n', flush=True)
            return True, None
        print('⚠ [RESET EMAIL] SMTP/Resend not configured — cannot send reset email', flush=True)
        return False, 'SMTP not configured'

    try:
        minutes = PASSWORD_RESET_TOKEN_MINUTES
        subject = 'Reset your KAMUPUS password'
        plain = (
            f"Hi,\n\n"
            f"Someone requested a password reset for this KAMUPUS account.\n"
            f"Open the link below within {minutes} minutes to set a new password:\n\n"
            f"{reset_url}\n\n"
            f"If you didn't request this, ignore this email — your password won't change.\n\n"
            f"— KAMUPUS\n"
        )
        html = f"""\
        <div style="font-family:system-ui,sans-serif;max-width:520px;margin:auto">
          <h2 style="color:#111">Reset your KAMUPUS password</h2>
          <p>Someone requested a password reset for this account.
             Click the button below within <b>{minutes} minutes</b>.</p>
          <p style="text-align:center;margin:28px 0">
            <a href="{reset_url}"
               style="background:#111;color:#fff;padding:12px 22px;border-radius:8px;
                      text-decoration:none;display:inline-block">
              Set a new password
            </a>
          </p>
          <p style="color:#666;font-size:13px">
            If the button doesn't work, paste this into your browser:<br>
            <code style="word-break:break-all">{reset_url}</code>
          </p>
          <p style="color:#999;font-size:12px">
            Didn't request this? You can ignore this email — nothing will change.
          </p>
        </div>"""

        return _deliver_message(to_email, subject, html, plain)

    except Exception as e:
        print(f'❌ [RESET EMAIL] {type(e).__name__}: {e}', flush=True)
        return False, str(e)

# ─────────────────────────────────────────────
# SIGNUP EMAIL OTP
# ─────────────────────────────────────────────
def _invalidate_user_otps(user_id):
    """Mark any unused OTPs for this user as used (before issuing a new one)."""
    if not user_id:
        return
    EmailOTP.query.filter_by(user_id=user_id, used_at=None).update(
        {'used_at': datetime.utcnow()}, synchronize_session=False
    )

def _recent_otp_exists(user_id, seconds=60):
    if not user_id:
        return False
    cutoff = datetime.utcnow() - timedelta(seconds=seconds)
    return (
        EmailOTP.query
        .filter(EmailOTP.user_id == user_id, EmailOTP.created_at > cutoff)
        .first()
        is not None
    )

def _create_and_send_otp(user):
    """Generate, hash, store a 6-digit signup OTP and send via Resend/SMTP."""
    if not user or not user.email:
        return False, 'Missing user email'
    try:
        raw_otp = f'{secrets.randbelow(900000) + 100000}'
        code_hash = hashlib.sha256(raw_otp.encode('utf-8')).hexdigest()
        minutes = int(app.config.get('EMAIL_OTP_TTL_MINUTES', 10))
        expires_at = datetime.utcnow() + timedelta(minutes=minutes)

        _invalidate_user_otps(user.id)
        db.session.add(EmailOTP(
            user_id=user.id,
            code_hash=code_hash,
            expires_at=expires_at,
            requested_ip=client_ip(),
        ))
        db.session.commit()
        return _send_otp_email(user.email, raw_otp)
    except Exception as e:
        db.session.rollback()
        print(f'❌ [_create_and_send_otp] {type(e).__name__}: {e}', flush=True)
        return False, f'{type(e).__name__}: {e}'

def _send_otp_email(to_email, otp):
    """Send the signup verification code. Returns (ok, error)."""
    if not to_email:
        return False, 'Missing recipient email'

    if not RESEND_API_KEY and (not SMTP_HOST or not SMTP_USER):
        if IS_DEV:
            print('\n' + '=' * 60, flush=True)
            print('SIGNUP OTP (SMTP not configured — dev mode)', flush=True)
            print(f'  To:  {to_email}', flush=True)
            print(f'  OTP: {otp}', flush=True)
            print('=' * 60 + '\n', flush=True)
            return True, None
        print('⚠ [OTP EMAIL] SMTP/Resend not configured — cannot send OTP', flush=True)
        return False, 'SMTP not configured'

    try:
        minutes = int(app.config.get('EMAIL_OTP_TTL_MINUTES', 10))
        subject = 'Your KAMUPUS verification code'
        plain = (
            f"Hi,\n\n"
            f"Your KAMUPUS signup code is: {otp}\n\n"
            f"It expires in {minutes} minutes. If you didn't sign up, ignore this email.\n\n"
            f"— KAMUPUS\n"
        )
        html = f"""\
        <div style="font-family:system-ui,sans-serif;max-width:520px;margin:auto">
          <h2 style="color:#111">Your KAMUPUS verification code</h2>
          <p style="font-size:32px;letter-spacing:8px;font-weight:700;
                    background:#f4f4f4;padding:18px;border-radius:8px;text-align:center">
            {otp}
          </p>
          <p>Enter this code to finish creating your account.
             It expires in <b>{minutes} minutes</b>.</p>
          <p style="color:#999;font-size:12px">
            Didn't sign up? Ignore this email — no account will be created.
          </p>
        </div>"""

        return _deliver_message(to_email, subject, html, plain)

    except Exception as e:
        print(f'❌ [OTP EMAIL] {type(e).__name__}: {e}', flush=True)
        return False, str(e)

# ─────────────────────────────────────────────
# ADMIN SECURITY
# ─────────────────────────────────────────────
def admin_session_expired():
    last = session.get('admin_last_seen')
    if not last:
        return True
    cutoff = datetime.utcnow() - timedelta(minutes=app.config['ADMIN_SESSION_MINUTES'])
    try:
        return datetime.fromisoformat(last) < cutoff
    except (ValueError, TypeError):
        return True

def touch_admin_session():
    session['admin_last_seen'] = datetime.utcnow().isoformat()

def log_admin_action(action, target_user_id=None, detail=''):
    u = current_user()
    if not u:
        return
    log = AdminAction(
        admin_id=u.id, action=action, target_user_id=target_user_id,
        target_detail=(detail or '')[:255], ip_address=client_ip(),
    )
    db.session.add(log)
    db.session.commit()

def is_admin_unlocked():
    u = current_user()
    if not u or u.role != 'admin':
        return False
    if not session.get('admin_unlocked'):
        return False
    if admin_session_expired():
        session.pop('admin_unlocked', None)
        session.pop('admin_last_seen', None)
        return False
    return True

# ── Admin login brute-force protection (in-memory, per IP) ──
_ADMIN_FAIL_LIMIT = 5
_ADMIN_FAIL_WINDOW = 15 * 60
_admin_fail_lock = threading.Lock()
_admin_fails = {}   # ip -> [timestamps]

def _admin_rate_limited(ip):
    now = time.time()
    with _admin_fail_lock:
        attempts = [t for t in _admin_fails.get(ip, []) if now - t < _ADMIN_FAIL_WINDOW]
        _admin_fails[ip] = attempts
        return len(attempts) >= _ADMIN_FAIL_LIMIT

def _admin_record_fail(ip):
    with _admin_fail_lock:
        _admin_fails.setdefault(ip, []).append(time.time())

def _admin_clear_fails(ip):
    with _admin_fail_lock:
        _admin_fails.pop(ip, None)

def _admin_guard():
    """Return None if the admin may proceed, else a response to return."""
    u = current_user()
    if not u or u.role != 'admin':
        abort(404)
    if not is_admin_unlocked():
        return redirect(url_for('admin_login'))
    touch_admin_session()
    return None


# ─────────────────────────────────────────────
# PRIVATE FILES (admin only, short-lived signed URL)
# ─────────────────────────────────────────────
@app.route('/private-file/<path:key>')
def private_file(key):
    u = current_user()
    if not u or u.role != 'admin':
        abort(404)
    if not is_admin_unlocked():
        return redirect(url_for('admin_login'))
    signed = _signed_private_url(key)
    if not signed:
        abort(404)
    return redirect(signed)

# ─────────────────────────────────────────────
# HEALTH
# ─────────────────────────────────────────────
@app.route('/health')
def health():
    """Fast liveness probe — does NOT touch the DB."""
    return 'ok', 200


@app.route('/health-db')
def health_db():
    """Manual DB check for debugging."""
    try:
        db.session.execute(text('SELECT 1'))
        return 'ok', 200
    except Exception as e:
        return f'db error: {e}', 503


@app.route('/health-lite')
def health_lite():
    return 'ok', 200

# ─────────────────────────────────────────────
# ROOT
# ─────────────────────────────────────────────
@app.route('/')
def index():
    u = current_user()
    host = (request.host or '').split(':')[0].lower()
    is_app_host = host.startswith('app.')

    if is_app_host:
        if not u:
            return redirect(url_for('login'))
        if u.role == 'admin':
            return redirect(url_for('admin'))
        if not getattr(u, 'email_verified', False):
            return redirect(url_for('verify_email'))
        return redirect(url_for('home'))

    if not u:
        return render_template('landing.html')
    if u.role == 'admin':
        return redirect(url_for('admin'))
    if not getattr(u, 'email_verified', False):
        return redirect(url_for('verify_email'))
    return redirect(url_for('home'))

# ─────────────────────────────────────────────
# AUTH + EMAIL OTP
# ─────────────────────────────────────────────
@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        nickname = request.form.get('nickname', '').strip()
        school = (request.form.get('school') or request.form.get('university') or '').strip()[:150]
        raw_email = request.form.get('email', '').strip().lower()
        email = _normalize_email(raw_email)
        phone = request.form.get('phone', '').strip()
        password = request.form.get('password', '')
        confirm = request.form.get('confirm', '')

        errors = []
        if not full_name:
            errors.append('Full legal name is required')
        if not email:
            errors.append('Enter a valid email address without a trailing dot')
        if len(password) < 6:
            errors.append('Password must be at least 6 characters')
        if password != confirm:
            errors.append('Passwords do not match')
        if email and User.query.filter_by(email=email).first():
            errors.append('Email already registered')

        if errors:
            for e in errors:
                flash(e, 'error')
            safe_form = dict(request.form)
            safe_form['email'] = email or raw_email.rstrip('.')
            return render_template('signup.html', form=safe_form, universities=UNIVERSITIES)

        user = User(
            full_name=full_name,
            email=email,
            phone=phone,
            password_hash=generate_password_hash(password),
            avatar_seed=email,
            verification_status='unverified',
            email_verified=False,
        )
        if hasattr(user, 'nickname') and nickname:
            user.nickname = nickname[:60]
        if hasattr(user, 'school') and school:
            user.school = school

        db.session.add(user)
        db.session.commit()
        session.clear()
        session['user_id'] = user.id
        session.permanent = True

        ok, err = _create_and_send_otp(user)
        if not ok:
            print(f'⚠ signup OTP failed for {user.email}: {err}')
            flash('Account created, but we could not send the code yet. Click Resend below.', 'error')
        else:
            flash('We sent a 6-digit verification code to your email.', 'info')

        return redirect(url_for('verify_email'))

    return render_template('signup.html', form={}, universities=UNIVERSITIES)


@app.route('/verify-email', methods=['GET', 'POST'])
@session_login_required
def verify_email():
    u = current_user()
    if getattr(u, 'email_verified', False):
        return redirect(url_for('home'))

    if request.method == 'POST':
        action = (request.form.get('action') or 'verify').strip()

        if action == 'resend':
            if _recent_otp_exists(u.id, 60):
                flash('Please wait 60 seconds before requesting another code.', 'info')
            else:
                ok, err = _create_and_send_otp(u)
                if ok:
                    flash('A new verification code was sent to your email.', 'success')
                else:
                    print(f'⚠ resend OTP failed for {u.email}: {err}')
                    flash('Could not send code right now. Please try again.', 'error')
            return render_template('verify_email.html', user=u)

        code = (request.form.get('code') or request.form.get('otp') or '').strip()
        if not code:
            flash('Please enter the 6-digit verification code.', 'error')
            return render_template('verify_email.html', user=u)

        otp_row = (
            EmailOTP.query
            .filter_by(user_id=u.id, used_at=None)
            .order_by(EmailOTP.created_at.desc())
            .first()
        )
        code_hash = hashlib.sha256(code.encode('utf-8')).hexdigest()

        if (
            not otp_row
            or otp_row.expires_at < datetime.utcnow()
            or not hmac.compare_digest(otp_row.code_hash, code_hash)
        ):
            flash('Invalid or expired verification code.', 'error')
            return render_template('verify_email.html', user=u)

        otp_row.used_at = datetime.utcnow()
        u.email_verified = True
        db.session.commit()

        flash('Email verified! You can browse all posts now. Verify your student status on your profile to like, comment, repost, or chat.', 'success')
        return redirect(url_for('home'))

    return render_template('verify_email.html', user=u)


@app.route('/send-otp', methods=['POST'])
@app.route('/resend-otp', methods=['POST'])
def resend_otp():
    u = current_user()
    if not u:
        data = request.get_json(silent=True) or {}
        req_email = _normalize_email(data.get('email') or request.form.get('email') or '')
        if req_email:
            u = User.query.filter_by(email=req_email).first()
    if not u:
        return jsonify({'error': 'Session expired. Please sign in again.'}), 401
    if getattr(u, 'email_verified', False):
        return jsonify({'message': 'Email is already verified.'}), 200
    if _recent_otp_exists(u.id, 60):
        return jsonify({'error': 'Please wait 60 seconds before requesting another code.'}), 429
    ok, err = _create_and_send_otp(u)
    if not ok:
        print(f'⚠ resend_otp failed for {u.email}: {err}')
        return jsonify({'error': 'Could not send code right now. Please try again.'}), 500
    return jsonify({'message': 'A new verification code has been sent.'}), 200


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        raw_email = request.form.get('email', '')
        email = _normalize_email(raw_email)
        password = request.form.get('password', '')
        if not email:
            flash('Invalid email or password', 'error')
            return render_template('login.html')
        u = User.query.filter_by(email=email).first()
        if not u or not check_password_hash(u.password_hash, password):
            flash('Invalid email or password', 'error')
            return render_template('login.html')
        session['user_id'] = u.id
        session.permanent = True

        if u.role != 'admin' and not getattr(u, 'email_verified', False):
            if not _recent_otp_exists(u.id, 60):
                _create_and_send_otp(u)
            flash('Please enter the verification code sent to your email.', 'info')
            return redirect(url_for('verify_email'))

        return redirect(url_for('index'))
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

# ─────────────────────────────────────────────
# FORGOT / RESET PASSWORD
# ─────────────────────────────────────────────
@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'GET':
        session.clear()
        return render_template('forgot_password.html', email='')

    session.clear()

    raw_email = request.form.get('email') or ''
    email = _normalize_email(raw_email)

    if not email:
        flash('Please enter a valid email address without a trailing dot.', 'error')
        return render_template('forgot_password.html', email=raw_email.strip().rstrip('.').lower())

    user = User.query.filter_by(email=email).first()

    # If the account exists and its email is NOT verified yet, send to verify_email
    if user and user.role != 'admin' and not getattr(user, 'email_verified', False):
        session['user_id'] = user.id
        session.permanent = True
        if _recent_otp_exists(user.id, 60):
            flash('Your email is not verified yet. Please enter the code already sent or wait 60s to resend.', 'info')
        else:
            ok, err = _create_and_send_otp(user)
            if ok:
                flash('Your email is not verified yet. We sent a 6-digit verification code to your inbox.', 'info')
            else:
                print(f'⚠ forgot_password OTP failed for {user.email}: {err}')
                flash('Your email is not verified yet. Click Resend code to get a verification code.', 'error')
        return redirect(url_for('verify_email'))

    generic = (
        'If a verified account exists for that email, we sent a 6-digit reset code. '
        'Check your inbox and spam folder.'
    )

    if user and _recent_reset_exists(user.id):
        flash(
            'A reset code was already sent recently. Check your email or enter your code below.',
            'info',
        )
        return render_template('forgot_password.html', email=email)

    if user:
        try:
            raw_code = f'{secrets.randbelow(900000) + 100000}'
            code_hash = hashlib.sha256(raw_code.encode('utf-8')).hexdigest()
            expires_at = datetime.utcnow() + timedelta(
                minutes=PASSWORD_RESET_TOKEN_MINUTES
            )

            PasswordResetToken.query.filter_by(
                user_id=user.id, used_at=None
            ).update({'used_at': datetime.utcnow()}, synchronize_session=False)

            db.session.add(PasswordResetToken(
                user_id=user.id,
                token_hash=code_hash,
                expires_at=expires_at,
                requested_ip=client_ip(),
            ))
            db.session.commit()

            ok, err = _send_password_reset_code_email(user.email, raw_code)
            if not ok:
                print(f'⚠ reset code email failed for {user.email}: {err}')

        except Exception as e:
            print(f'⚠ forgot_password error: {e}')
            db.session.rollback()

    flash(generic, 'success')
    return redirect(url_for('reset_password', email=email))


@app.route('/reset-password', methods=['GET', 'POST'])
@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token=None):
    if request.method == 'GET':
        session.clear()

    prefill_email = _normalize_email(
        request.args.get('email') or request.form.get('email') or ''
    )
    prefill_code = (
        request.form.get('code')
        or request.form.get('otp')
        or request.form.get('token')
        or (token if token and token.isdigit() and len(token) == 6 else '')
        or ''
    ).strip()

    if request.method == 'POST':
        session.clear()

        email = _normalize_email(
            request.form.get('email') or request.args.get('email') or ''
        )
        code = (
            request.form.get('code')
            or request.form.get('otp')
            or request.form.get('token')
            or (token if token and token.isdigit() and len(token) == 6 else '')
            or ''
        ).strip()
        password = request.form.get('password') or ''
        confirm = request.form.get('confirm') or ''

        errors = []
        if not email:
            errors.append('Please enter a valid email address associated with your account.')
        if not code or len(code) != 6 or not code.isdigit():
            errors.append('Please enter the 6-digit reset code.')
        if len(password) < 6:
            errors.append('Password must be at least 6 characters.')
        if password != confirm:
            errors.append('Passwords do not match.')

        if errors:
            for e in errors:
                flash(e, 'error')
            return render_template('reset_password.html', email=email, code=code)

        user = User.query.filter_by(email=email).first()
        if not user:
            flash('Invalid email or reset code.', 'error')
            return render_template('reset_password.html', email=email, code=code)

        code_hash = hashlib.sha256(code.encode('utf-8')).hexdigest()
        row = (
            PasswordResetToken.query
            .filter_by(user_id=user.id, used_at=None)
            .order_by(PasswordResetToken.created_at.desc())
            .first()
        )

        if not row or not hmac.compare_digest(row.token_hash, code_hash):
            flash('Invalid reset code.', 'error')
            return render_template('reset_password.html', email=email, code=code)

        if row.expires_at < datetime.utcnow():
            flash('This reset code has expired. Please request a new one.', 'error')
            return render_template('reset_password.html', email=email, code=code)

        user.password_hash = generate_password_hash(password)
        row.used_at = datetime.utcnow()

        PasswordResetToken.query.filter(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.id != row.id,
        ).update({'used_at': datetime.utcnow()}, synchronize_session=False)

        db.session.commit()

        session.clear()
        flash('Password reset successful. Please sign in with your new password.', 'success')
        return redirect(url_for('login'))

    return render_template('reset_password.html', email=prefill_email, code=prefill_code)

# ─────────────────────────────────────────────
# VERIFICATION (AI screening + human admin approval)
# ─────────────────────────────────────────────
@app.route('/verify', methods=['GET', 'POST'])
@login_required_browse
def verify():
    u = current_user()
    if u.verification_status == 'verified':
        return redirect(url_for('me'))

    existing_v = StudentVerification.query.filter_by(user_id=u.id).first()

    if request.method == 'POST':
        legal_name = (request.form.get('legal_name') or u.full_name or '').strip()
        matric = request.form.get('matric_no', '').strip()
        school_choice = (request.form.get('school') or request.form.get('university') or '').strip()
        custom_school = (request.form.get('custom_school') or '').strip()
        school = (custom_school or school_choice or getattr(u, 'school', '') or '').strip()[:150]
        faculty = request.form.get('faculty', '').strip()
        department = request.form.get('department', '').strip()
        level = request.form.get('level', '').strip()
        year = request.form.get('admission_year', '').strip()
        file = request.files.get('admission_letter')

        errors = []
        if not legal_name: errors.append('Full legal name (as shown on your ID or admission letter) is required')
        if not matric: errors.append('Matric number required')
        if not school: errors.append('University / school required')
        if not faculty: errors.append('Faculty required')
        if not department: errors.append('Department required')
        if not level: errors.append('Level required')
        if not year: errors.append('Admission year required')
        if not file or file.filename == '': errors.append('Student ID or admission letter required')

        if errors:
            for e in errors: flash(e, 'error')
            return render_template('verify.html', form=request.form, user=u,
                                   verification=existing_v, universities=UNIVERSITIES)

        if not allowed_file(file.filename):
            flash('Only PNG, JPG, JPEG, WEBP, or PDF allowed', 'error')
            return render_template('verify.html', form=request.form, user=u,
                                   verification=existing_v, universities=UNIVERSITIES)

        existing_by_matric = StudentVerification.query.filter_by(matric_no=matric).first()
        if existing_by_matric and existing_by_matric.user_id != u.id:
            flash('This matric number is already registered', 'error')
            return render_template('verify.html', form=request.form, user=u,
                                   verification=existing_v, universities=UNIVERSITIES)

        file_bytes = file.read()
        local_name = secure_filename(f"verify_{u.id}_{int(datetime.utcnow().timestamp())}_{file.filename}")
        local_path = os.path.join(app.config['UPLOAD_FOLDER'], local_name)

        ai_passed = True
        ai_reason = ''
        ai_screening_payload = {}
        score = 0
        flags = []

        try:
            with open(local_path, 'wb') as fh:
                fh.write(file_bytes)
            try:
                import ai_check
                if hasattr(ai_check, 'screen_verification_doc'):
                    screening = ai_check.screen_verification_doc(
                        local_path, full_name=legal_name, matric_no=matric
                    )
                    ai_passed = bool(screening.get('passed', False))
                    ai_reason = (screening.get('reason') or '').strip()
                    score = float(screening.get('ai_score', 0) or 0)
                    flags = list(screening.get('flags') or [])
                    ai_screening_payload = screening
                else:
                    score, flags = ai_check.analyze_image(local_path)
                    if score >= 75:
                        ai_passed = False
                        ai_reason = f'Document appears AI-generated or edited ({int(score)}%).'
                    else:
                        ai_passed = True
                        ai_reason = 'AI image check passed — awaiting admin review.'
                    ai_screening_payload = {
                        'passed': ai_passed,
                        'reason': ai_reason,
                        'ai_score': score,
                        'flags': flags,
                    }
            except Exception as e:
                print(f'⚠ ai_check failed: {e}')
                ai_passed = True
                ai_reason = 'Automated AI check unavailable — queued for manual admin review.'
                ai_screening_payload = {'passed': True, 'reason': ai_reason, 'error': str(e)}
        finally:
            try:
                os.remove(local_path)
            except OSError:
                pass

        class _TmpFile:
            def __init__(self, filename, content_type, data):
                self.filename = filename
                self.content_type = content_type
                self._data = data
                self._read = False
            def read(self):
                if self._read:
                    return b''
                self._read = True
                return self._data

        tmp = _TmpFile(file.filename, file.content_type, file_bytes)
        file_url = save_upload(tmp, f'verify{u.id}', private=True)

        if not file_url:
            flash(f'Upload failed — {_last_upload_error or "please try again"}', 'error')
            return render_template('verify.html', form=request.form, user=u,
                                   verification=existing_v, universities=UNIVERSITIES)

        old_path = existing_v.admission_letter_path if existing_v else None
        if existing_v:
            db.session.delete(existing_v)
            db.session.commit()

        # Store legal name and chosen university on User; display uses nickname if set
        u.full_name = legal_name
        if hasattr(u, 'school') and school:
            u.school = school

        ver_status = 'pending' if ai_passed else 'rejected'
        user_status = 'pending' if ai_passed else 'rejected'
        decline_reason = None if ai_passed else (ai_reason or 'Document did not match your details.')

        v = StudentVerification(
            user_id=u.id,
            matric_no=matric,
            school=school,
            faculty=faculty,
            department=department,
            level=level,
            admission_year=year,
            admission_letter_path=file_url,
            status=ver_status,
            rejection_reason=decline_reason,
            ai_score=score,
            ai_flags=json.dumps(flags),
        )
        if hasattr(v, 'ai_screening'):
            v.ai_screening = json.dumps(ai_screening_payload)

        db.session.add(v)
        u.verification_status = user_status
        db.session.commit()

        if old_path:
            delete_upload(old_path)

        if not ai_passed:
            flash(f'Verification declined by automated review: {decline_reason}', 'error')
            return redirect(url_for('me'))

        flash(f'Submitted for {school} — passed AI screening and awaiting final admin approval.', 'success')
        return redirect(url_for('me'))

    return render_template('verify.html', form={}, user=u,
                           verification=existing_v, universities=UNIVERSITIES)

@app.route('/pending')
@login_required_browse
def pending():
    u = current_user()
    if u.verification_status == 'verified':
        return redirect(url_for('home'))
    v = StudentVerification.query.filter_by(user_id=u.id).first()
    return render_template('pending.html', user=u, verification=v,
                           school=_resolve_school(u, v),
                           university_status=_university_status_label(u))

@app.route('/api/universities')
@login_required_browse
def api_universities():
    u = current_user()
    v = StudentVerification.query.filter_by(user_id=u.id).first()
    return jsonify({
        'universities': UNIVERSITIES,
        'selected_school': _resolve_school(u, v),
        'university_status': _university_status_label(u),
        'verification_status': u.verification_status,
    })

# ─────────────────────────────────────────────
# HOME (browse-only for email-verified users; full access once student-verified)
# ─────────────────────────────────────────────
@app.route('/home')
@login_required_browse
def home():
    u = current_user()
    can_interact = (u.role == 'admin' or u.verification_status == 'verified')
    return render_template('home.html', user=u, can_interact=can_interact,
                           school=_resolve_school(u),
                           university_status=_university_status_label(u))

@app.route('/community-guidelines')
def community_guidelines():
    return render_template('community_guidelines.html')

# ─────────────────────────────────────────────
# FEED
# ─────────────────────────────────────────────
def serialize_post(p, me_id, like_count=None, comment_count=None,
                   liked=None, reposted=None):
    if liked is None:
        liked = any(l.user_id == me_id for l in p.likes)
    if like_count is None:
        like_count = len(p.likes)
    if comment_count is None:
        comment_count = len(p.comments)
    if reposted is None:
        reposted = any(r.user_id == me_id for r in p.reposts)

    if p.anonymous:
        author, avatar, user_id = 'Anonymous Student', None, None
    else:
        author = _user_display_name(p.author)
        avatar = user_avatar(p.author)
        user_id = p.author.id

    author_verified = bool(
        (not p.anonymous) and p.author
        and (getattr(p.author, 'verification_status', None) == 'verified'
             or getattr(p.author, 'role', None) == 'admin')
    )
    author_school = _resolve_school(p.author) if author_verified else ''

    return {
        'id': p.id, 'user_id': user_id, 'author': author, 'avatar': avatar,
        'anonymous': p.anonymous, 'verified': author_verified,
        'school': author_school,
        'university_status': _university_status_label(p.author) if author_verified else '',
        'time': time_ago(p.created_at), 'tag': p.tag, 'content': p.content,
        'image': get_file_url(p.image_path),
        'likes': like_count, 'comments': comment_count, 'liked': liked,
        'views':    p.views or 0,
        'reposts':  p.reposts_count or 0,
        'reposted': reposted,
        'mine': p.user_id == me_id,
    }

def _batch_post_counts(post_ids, me_id):
    """Return (like_map, cmt_map, liked_ids, reposted_ids) — FOUR values."""
    if not post_ids:
        return {}, {}, set(), set()
    like_map = dict(
        db.session.query(Like.post_id, func.count(Like.id))
        .filter(Like.post_id.in_(post_ids))
        .group_by(Like.post_id).all()
    )
    cmt_map = dict(
        db.session.query(Comment.post_id, func.count(Comment.id))
        .filter(Comment.post_id.in_(post_ids))
        .group_by(Comment.post_id).all()
    )
    liked_ids = {r[0] for r in db.session.query(Like.post_id)
                 .filter(Like.user_id == me_id, Like.post_id.in_(post_ids)).all()}
    reposted_ids = {r[0] for r in db.session.query(PostRepost.post_id)
                    .filter(PostRepost.user_id == me_id,
                            PostRepost.post_id.in_(post_ids)).all()}
    return like_map, cmt_map, liked_ids, reposted_ids

@app.route('/api/feed')
@login_required_browse
def api_feed():
    me = current_user()
    f = request.args.get('filter', 'all')
    blocked = _blocked_ids(me.id)

    q = Post.query.options(joinedload(Post.author)).order_by(Post.created_at.desc())
    if f == 'anon':
        q = q.filter_by(anonymous=True)
    elif f in ('gist', 'parties', 'market', 'assign'):
        q = q.filter_by(tag=f)

    posts = [
        p for p in q.limit(200).all()
        if not (not p.anonymous and p.user_id in blocked)
    ]
    posts.sort(key=lambda p: p.created_at or datetime.min, reverse=True)
    posts = posts[:30]

    post_ids = [p.id for p in posts]
    like_map, cmt_map, liked_ids, reposted_ids = _batch_post_counts(post_ids, me.id)

    payload = []
    for p in posts:
        item = serialize_post(
            p, me.id,
            like_count=like_map.get(p.id, 0),
            comment_count=cmt_map.get(p.id, 0),
            liked=(p.id in liked_ids),
            reposted=(p.id in reposted_ids),
        )
        item['views'] = int(p.views or 0)
        payload.append(item)

    return jsonify(payload)

@app.route('/api/posts', methods=['POST'])
@verified_required
def api_create_post():
    if request.content_type and 'multipart/form-data' in request.content_type:
        content = request.form.get('content', '').strip()
        anon = request.form.get('anonymous', 'false').lower() == 'true'
        tag = request.form.get('tag') or ('anon' if anon else 'gist')
        image = request.files.get('image')
        image_path = None

        if content and contains_bullying(content):
            _log_blocked(current_user().id, 'post', content)
            return jsonify({
                'error': 'Your post contains language that violates our community guidelines.'
            }), 400

        if image and image.filename and allowed_image(image.filename):
            image_path = save_upload(image, f'post{current_user().id}')
            if not image_path:
                return jsonify({
                    'error': f'Image upload failed: {_last_upload_error or "unknown"}',
                }), 500
    else:
        d = request.get_json() or {}
        content = (d.get('content') or '').strip()
        anon = bool(d.get('anonymous'))
        tag = d.get('tag') or ('anon' if anon else 'gist')
        image_path = None

        if content and contains_bullying(content):
            _log_blocked(current_user().id, 'post', content)
            return jsonify({
                'error': 'Your post contains language that violates our community guidelines.'
            }), 400

    if not content and not image_path:
        return jsonify({'error': 'Content or image required'}), 400

    p = Post(user_id=current_user().id, content=content,
             anonymous=anon, tag=tag, image_path=image_path)
    db.session.add(p)
    db.session.commit()
    return jsonify(serialize_post(p, current_user().id,
                                  like_count=0, comment_count=0, liked=False))

@app.route('/api/posts/<int:post_id>', methods=['DELETE'])
@login_required_browse
def api_delete_post(post_id):
    me = current_user()
    if not me:
        return jsonify({'error': 'Authentication required'}), 401

    post = Post.query.get(post_id)
    if not post:
        return jsonify({'error': 'Post not found'}), 404
    if post.user_id != me.id:
        return jsonify({'error': 'Not authorized to delete this post'}), 403

    image_to_delete = post.image_path

    try:
        Like.query.filter_by(post_id=post.id).delete(synchronize_session=False)
        PostRepost.query.filter_by(post_id=post.id).delete(synchronize_session=False)

        if hasattr(Comment, 'parent_id'):
            Comment.query.filter_by(post_id=post.id).update(
                {'parent_id': None}, synchronize_session=False
            )
        Comment.query.filter_by(post_id=post.id).delete(synchronize_session=False)

        if hasattr(Notification, 'post_id'):
            Notification.query.filter_by(post_id=post.id).delete(synchronize_session=False)

        db.session.delete(post)
        db.session.commit()

        if image_to_delete:
            delete_upload(image_to_delete)

        return jsonify({'deleted': True, 'id': post.id}), 200
    except Exception as e:
        db.session.rollback()
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

@app.route('/api/posts/<int:pid>/like', methods=['POST'])
@verified_required
def api_like(pid):
    me = current_user().id
    p = Post.query.get_or_404(pid)
    existing = Like.query.filter_by(user_id=me, post_id=pid).first()
    if existing:
        db.session.delete(existing); liked = False
    else:
        db.session.add(Like(user_id=me, post_id=pid)); liked = True
    db.session.commit()
    like_count = Like.query.filter_by(post_id=pid).count()
    return jsonify({'liked': liked, 'likes': like_count})

@app.route('/api/posts/<int:pid>/comments', methods=['GET', 'POST'])
@verified_required
def api_comments(pid):
    p = Post.query.get_or_404(pid)
    me = current_user()

    if request.method == 'POST':
        d = request.get_json() or {}
        content = (d.get('content') or '').strip()
        anon = bool(d.get('anonymous'))
        parent_id = d.get('parent_id')

        if parent_id is not None:
            try:
                parent_id = int(parent_id)
            except (TypeError, ValueError):
                parent_id = None
            if parent_id and not Comment.query.filter_by(id=parent_id, post_id=pid).first():
                parent_id = None

        if not content:
            return jsonify({'error': 'Empty'}), 400

        if contains_bullying(content):
            _log_blocked(me.id, 'comment', content)
            return jsonify({
                'error': 'Comment flagged for inappropriate language.'
            }), 400

        db.session.add(Comment(
            user_id=me.id, post_id=pid,
            parent_id=parent_id,
            content=content, anonymous=anon,
        ))
        db.session.commit()

    all_c = (Comment.query
             .filter_by(post_id=pid)
             .order_by(Comment.created_at.asc())
             .all())

    by_id = {}
    top = []
    for c in all_c:
        item = {
            'id': c.id,
            'author': 'Anonymous' if c.anonymous else _user_display_name(c.user),
            'anonymous': c.anonymous,
            'avatar': None if c.anonymous else user_avatar(c.user),
            'content': c.content,
            'time': time_ago(c.created_at),
            'parent_id': c.parent_id,
            'created_at': c.created_at.isoformat(),
            'replies': [],
        }
        by_id[c.id] = item
        if c.parent_id is None:
            top.append(item)

    for c in all_c:
        if c.parent_id and c.parent_id in by_id:
            by_id[c.parent_id]['replies'].append(by_id[c.id])

    return jsonify(top)

# ─────────────────────────────────────────────
# POST VIEWS + REPOSTS
# ─────────────────────────────────────────────
@app.route('/api/posts/<int:post_id>/view', methods=['POST'])
@login_required_browse
def api_post_view(post_id):
    post = Post.query.get_or_404(post_id)
    Post.query.filter(Post.id == post.id).update(
        {Post.views: func.coalesce(Post.views, 0) + 1},
        synchronize_session=False,
    )
    db.session.commit()
    db.session.refresh(post)
    return jsonify({'id': post.id, 'views': int(post.views or 0)})


@app.route('/api/posts/<int:pid>/repost', methods=['POST'])
@verified_required
def api_post_repost(pid):
    me = current_user().id
    p = Post.query.get_or_404(pid)
    existing = PostRepost.query.filter_by(user_id=me, post_id=pid).first()
    if existing:
        db.session.delete(existing)
        p.reposts_count = max(0, (p.reposts_count or 0) - 1)
        reposted = False
    else:
        db.session.add(PostRepost(user_id=me, post_id=pid))
        p.reposts_count = (p.reposts_count or 0) + 1
        reposted = True
    db.session.commit()
    return jsonify({'reposted': reposted, 'reposts': p.reposts_count})

@app.route('/uploads/<path:filename>')
@session_login_required
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

# ─────────────────────────────────────────────
# VIDEO FEED
# ─────────────────────────────────────────────
ALLOWED_VIDEO_EXT = {'mp4', 'mov', 'avi', 'webm', 'mkv'}

@app.route('/videos')
@login_required_browse
def video_feed():
    u = current_user()
    can_interact = (u.role == 'admin' or u.verification_status == 'verified')
    return render_template('video_feed.html', user=u, can_interact=can_interact)


def serialize_video(v, me_id, liked=False, saved=False, reposted=False):
    return {
        'id': v.id,
        'video_url': v.video_url,
        'thumbnail_url': v.thumbnail_url,
        'caption': v.caption,
        'hashtags': v.hashtags.split(',') if v.hashtags else [],
        'tagged': [{
            'id': t.user.id,
            'name': _user_display_name(t.user),
            'avatar': user_avatar(t.user),
        } for t in v.tags if t.user],
        'music': v.music,
        'duration': v.duration,
        'views': v.views or 0,
        'likes': v.likes_count or 0,
        'comments': v.comments_count or 0,
        'saves': v.saves_count or 0,
        'reposts': v.reposts_count or 0,
        'reposted': reposted,
        'author': _user_display_name(v.author),
        'author_id': v.author.id,
        'author_avatar': user_avatar(v.author),
        'liked': liked,
        'saved': saved,
        'mine': v.user_id == me_id,
        'time': time_ago(v.created_at),
    }


@app.route('/api/videos')
@login_required_browse
def api_videos():
    me = current_user()
    page = request.args.get('page', 1, type=int)
    per_page = 30
    hashtag = (request.args.get('hashtag') or '').strip()
    q = (request.args.get('q') or '').strip()

    q_obj = VideoPost.query.filter_by(is_draft=False, is_hidden=False)

    if hashtag:
        q_obj = q_obj.filter(VideoPost.hashtags.ilike(f'%{hashtag}%'))

    if q:
        q_obj = q_obj.join(User, VideoPost.user_id == User.id).filter(
            or_(
                VideoPost.caption.ilike(f'%{q}%'),
                VideoPost.hashtags.ilike(f'%{q}%'),
                User.full_name.ilike(f'%{q}%'),
            )
        )

    videos = (q_obj.order_by(VideoPost.created_at.desc())
              .limit(per_page)
              .offset((page - 1) * per_page).all())

    video_ids = [v.id for v in videos]
    liked_ids = saved_ids = reposted_ids = set()
    if video_ids:
        liked_ids = {r[0] for r in db.session.query(VideoLike.video_id)
                     .filter(VideoLike.user_id == me.id,
                             VideoLike.video_id.in_(video_ids)).all()}
        saved_ids = {r[0] for r in db.session.query(VideoSave.video_id)
                     .filter(VideoSave.user_id == me.id,
                             VideoSave.video_id.in_(video_ids)).all()}
        reposted_ids = {r[0] for r in db.session.query(VideoRepost.video_id)
                        .filter(VideoRepost.user_id == me.id,
                                VideoRepost.video_id.in_(video_ids)).all()}

    return jsonify([
        serialize_video(v, me.id,
                        v.id in liked_ids,
                        v.id in saved_ids,
                        v.id in reposted_ids)
        for v in videos
    ])

@app.route('/api/videos/trending-hashtags')
@login_required_browse
def api_videos_trending_hashtags():
    videos = (VideoPost.query
              .filter_by(is_draft=False, is_hidden=False)
              .order_by(VideoPost.created_at.desc())
              .limit(200).all())

    counts = {}
    for v in videos:
        if not v.hashtags:
            continue
        for h in v.hashtags.split(','):
            h = h.strip().lstrip('#').lower()
            if h:
                counts[h] = counts.get(h, 0) + 1

    top = sorted(counts.items(), key=lambda x: -x[1])[:15]
    return jsonify([{'tag': t, 'count': c} for t, c in top])


@app.route('/api/videos/upload', methods=['POST'])
@verified_required
def api_video_upload():
    me = current_user()
    file = request.files.get('video')
    if not file or not file.filename:
        return jsonify({'error': 'Video file required'}), 400

    ext = file.filename.rsplit('.', 1)[-1].lower()
    if ext not in ALLOWED_VIDEO_EXT:
        return jsonify({'error': 'Only MP4, MOV, AVI, WEBM, MKV allowed'}), 400

    caption  = (request.form.get('caption')  or '').strip()
    hashtags = (request.form.get('hashtags') or '').strip()
    tagged_raw = (request.form.get('tagged_user_ids') or '').strip()
    is_draft = (request.form.get('draft') or 'false').lower() == 'true'

    if caption and contains_bullying(caption):
        _log_blocked(me.id, 'video_caption', caption)
        return jsonify({
            'error': 'Your caption contains language that violates our community guidelines.'
        }), 400

    video_url, thumb_url, duration, public_id = save_video(file, f'video{me.id}')
    if not video_url:
        return jsonify({'error': f'Upload failed: {_last_upload_error or "unknown"}'}), 500

    if duration and duration > 60:
        try:
            cloudinary.uploader.destroy(public_id, resource_type='video')
        except Exception:
            pass
        return jsonify({'error': 'Video must be 60 seconds or shorter'}), 400

    v = VideoPost(
        user_id=me.id, video_url=video_url, thumbnail_url=thumb_url,
        caption=caption, hashtags=hashtags, music='',
        duration=duration, is_draft=is_draft,
        cloudinary_id=public_id,
        moderation_status='approved'
    )
    db.session.add(v)
    db.session.flush()

    if tagged_raw:
        for uid_str in tagged_raw.split(','):
            try:
                uid = int(uid_str.strip())
            except (TypeError, ValueError):
                continue
            if uid == me.id:
                continue
            if not db.session.get(User, uid):
                continue
            db.session.add(VideoTag(video_id=v.id, user_id=uid))

    db.session.commit()
    return jsonify({'ok': True, 'id': v.id, 'draft': is_draft})


@app.route('/api/videos/<int:vid>/publish', methods=['POST'])
@verified_required
def api_video_publish(vid):
    me = current_user()
    v = VideoPost.query.get_or_404(vid)
    if v.user_id != me.id:
        abort(403)
    v.is_draft = False
    v.moderation_status = 'pending'
    db.session.commit()
    return jsonify({'ok': True})


@app.route('/api/videos/<int:vid>/like', methods=['POST'])
@verified_required
def api_video_like(vid):
    me = current_user().id
    v = VideoPost.query.get_or_404(vid)
    existing = VideoLike.query.filter_by(user_id=me, video_id=vid).first()
    if existing:
        db.session.delete(existing)
        v.likes_count = max(0, (v.likes_count or 0) - 1)
        liked = False
    else:
        db.session.add(VideoLike(user_id=me, video_id=vid))
        v.likes_count = (v.likes_count or 0) + 1
        liked = True
        _notify(v.user_id, me, 'video_like',
                target_type='video', target_id=vid,
                preview=(v.caption or '')[:80])
    db.session.commit()
    return jsonify({'liked': liked, 'likes': v.likes_count})


@app.route('/api/videos/<int:vid>/save', methods=['POST'])
@verified_required
def api_video_save(vid):
    me = current_user().id
    v = VideoPost.query.get_or_404(vid)
    existing = VideoSave.query.filter_by(user_id=me, video_id=vid).first()
    if existing:
        db.session.delete(existing)
        v.saves_count = max(0, (v.saves_count or 0) - 1)
        saved = False
    else:
        db.session.add(VideoSave(user_id=me, video_id=vid))
        v.saves_count = (v.saves_count or 0) + 1
        saved = True
    db.session.commit()
    return jsonify({'saved': saved, 'saves': v.saves_count})

@app.route('/api/videos/<int:vid>/download')
@login_required_browse
def api_video_download(vid):
    v = VideoPost.query.get_or_404(vid)
    if v.is_hidden or v.is_draft:
        abort(404)

    creator = _user_display_name(v.author) if v.author else 'student'
    safe_creator = ''.join(
        c for c in creator if c.isalnum() or c in ('_', '-', ' ')
    ).strip()[:24] or 'student'

    if not v.cloudinary_id or not os.environ.get('CLOUDINARY_CLOUD_NAME'):
        return jsonify({
            'url': v.video_url,
            'filename': f'kamupus_kips_{vid}.mp4',
        })

    raw_watermark = os.environ.get('CLOUDINARY_WATERMARK_ID', 'kamupus_watermark').strip()
    watermark_id = raw_watermark.lstrip('/')

    transformations = [
        # 1. Normalize video to 720x1280
        {'width': 720, 'height': 1280, 'crop': 'fill'},
        # 2. Corner watermark emblem
        {
            'overlay': watermark_id,
            'width': 72,
            'opacity': 85,
            'gravity': 'north_west',
            'x': 20,
            'y': 80,
        },
        # 3. KAMUPUS + creator text placed to the right of the emblem
        {
            'overlay': {
                'font_family': 'Arial',
                'font_size': 18,
                'font_weight': 'bold',
                'text': f'KAMUPUS · @{safe_creator}',
            },
            'color': '#FFFFFF',
            'opacity': 90,
            'gravity': 'north_west',
            'x': 100,
            'y': 98,
        },
        # 4. Trigger file download
        {'flags': f'attachment:kamupus_kips_{vid}'},
    ]

    download_url = cloudinary.CloudinaryVideo(v.cloudinary_id).build_url(
        resource_type='video',
        format='mp4',
        transformation=transformations,
    )

    return jsonify({
        'url': download_url,
        'filename': f'kamupus_kips_{vid}.mp4',
    })

@app.route('/api/videos/<int:vid>/repost', methods=['POST'])
@verified_required
def api_video_repost(vid):
    me = current_user().id
    v = VideoPost.query.get_or_404(vid)
    existing = VideoRepost.query.filter_by(user_id=me, video_id=vid).first()
    if existing:
        db.session.delete(existing)
        v.reposts_count = max(0, (v.reposts_count or 0) - 1)
        reposted = False
    else:
        db.session.add(VideoRepost(user_id=me, video_id=vid))
        v.reposts_count = (v.reposts_count or 0) + 1
        reposted = True
        _notify(v.user_id, me, 'video_repost',
                target_type='video', target_id=vid,
                preview=(v.caption or '')[:80])
    db.session.commit()
    return jsonify({'reposted': reposted, 'reposts': v.reposts_count})


@app.route('/api/videos/<int:vid>/comments', methods=['GET', 'POST'])
@verified_required
def api_video_comments(vid):
    v = VideoPost.query.get_or_404(vid)
    me = current_user()

    if request.method == 'POST':
        d = request.get_json() or {}
        content = (d.get('content') or '').strip()
        anon = bool(d.get('anonymous'))
        parent_id = d.get('parent_id')

        if parent_id is not None:
            try:
                parent_id = int(parent_id)
            except (TypeError, ValueError):
                parent_id = None
            if parent_id and not VideoComment.query.filter_by(id=parent_id, video_id=vid).first():
                parent_id = None

        if not content:
            return jsonify({'error': 'Empty'}), 400

        if contains_bullying(content):
            _log_blocked(me.id, 'video_comment', content)
            return jsonify({
                'error': 'Comment flagged for inappropriate language.'
            }), 400

        c = VideoComment(
            user_id=me.id, video_id=vid,
            parent_id=parent_id,
            content=content[:1000], anonymous=anon,
        )
        db.session.add(c)
        v.comments_count = (v.comments_count or 0) + 1
        _notify(v.user_id, me.id, 'video_comment',
                target_type='video', target_id=vid,
                preview=content[:80])
        db.session.commit()

    all_c = (VideoComment.query
             .filter_by(video_id=vid)
             .order_by(VideoComment.created_at.asc())
             .all())

    by_id = {}
    top = []
    for c in all_c:
        item = {
            'id': c.id,
            'author': 'Anonymous' if c.anonymous else _user_display_name(c.user),
            'anonymous': c.anonymous,
            'avatar': None if c.anonymous else user_avatar(c.user),
            'content': c.content,
            'time': time_ago(c.created_at),
            'parent_id': c.parent_id,
            'created_at': c.created_at.isoformat(),
            'replies': [],
        }
        by_id[c.id] = item
        if c.parent_id is None:
            top.append(item)

    for c in all_c:
        if c.parent_id and c.parent_id in by_id:
            by_id[c.parent_id]['replies'].append(by_id[c.id])

    return jsonify(top)


@app.route('/api/videos/<int:vid>/view', methods=['POST'])
@login_required_browse
def api_video_view(vid):
    v = VideoPost.query.get_or_404(vid)
    v.views = (v.views or 0) + 1
    db.session.commit()
    return jsonify({'views': v.views})


@app.route('/api/videos/<int:vid>/report', methods=['POST'])
@verified_required
def api_video_report(vid):
    me = current_user().id
    v = VideoPost.query.get_or_404(vid)
    if VideoReport.query.filter_by(user_id=me, video_id=vid).first():
        return jsonify({'error': 'Already reported'}), 400
    d = request.get_json() or {}
    db.session.add(VideoReport(user_id=me, video_id=vid,
                               reason=(d.get('reason') or '')[:200]))
    v.report_count = (v.report_count or 0) + 1
    if v.report_count >= 3:
        v.is_hidden = True
        v.moderation_status = 'flagged'
    db.session.commit()
    return jsonify({'ok': True, 'hidden': v.is_hidden})

# ─────────────────────────────────────────────
# MARKETPLACE
# ─────────────────────────────────────────────
@app.route('/market')
@login_required_browse
def market():
    return render_template('market.html', user=current_user())

def serialize_listing(l, me_id):
    now = datetime.utcnow()
    is_featured = bool(l.featured and l.featured_until and l.featured_until > now)
    days_left = 0
    if is_featured:
        days_left = max(0, (l.featured_until - now).days)

    seller = l.seller
    return {
        'id': l.id, 'title': l.title, 'description': l.description,
        'price': l.price, 'category': l.category,
        'image': get_file_url(l.image_path),
        'sold': l.sold,
        'seller': _user_display_name(seller), 'seller_id': seller.id,
        'seller_verified': seller.verification_status == 'verified',
        'seller_school': _resolve_school(seller) if seller.verification_status == 'verified' else '',
        'seller_whatsapp': getattr(seller, 'whatsapp_number', '') or '',
        'mine': l.user_id == me_id, 'time': time_ago(l.created_at),
        'featured': is_featured,
        'featured_until': l.featured_until.isoformat() if l.featured_until else None,
        'days_remaining': days_left,
        'featured_amount_paid': l.featured_amount_paid or 0,
    }

@app.route('/api/listings', methods=['GET', 'POST'])
@verified_required
def api_listings():
    me = current_user()

    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        price = request.form.get('price', '')
        category = request.form.get('category', 'other')
        image = request.files.get('image')

        if not title or not price:
            return jsonify({'error': 'Title and price required'}), 400

        try:
            price = float(price)
        except ValueError:
            return jsonify({'error': 'Invalid price'}), 400
        if price <= 0:
            return jsonify({'error': 'Price must be greater than zero'}), 400

        image_path = None
        if image and image.filename and allowed_image(image.filename):
            image_path = save_upload(image, f'list{me.id}')
            if not image_path:
                return jsonify({'error': f'Image upload failed: {_last_upload_error or "unknown"}'}), 500

        listing = Listing(user_id=me.id, title=title, description=description,
                          price=price, category=category, image_path=image_path)
        db.session.add(listing)
        db.session.commit()
        return jsonify(serialize_listing(listing, me.id))

    category = request.args.get('category', 'all')
    q = Listing.query.order_by(Listing.created_at.desc())
    if category != 'all':
        q = q.filter_by(category=category)

    listings = q.limit(100).all()
    now = datetime.utcnow()
    listings.sort(key=lambda l: (
        0 if (l.featured and l.featured_until and l.featured_until > now) else 1,
        -(l.created_at.timestamp() if l.created_at else 0)
    ))
    return jsonify([serialize_listing(l, me.id) for l in listings])

@app.route('/api/listings/<int:lid>')
@verified_required
def api_listing_single(lid):
    l = Listing.query.get_or_404(lid)
    return jsonify(serialize_listing(l, current_user().id))

@app.route('/api/listings/<int:lid>/sold', methods=['POST'])
@verified_required
def api_listing_sold(lid):
    l = Listing.query.get_or_404(lid)
    if l.user_id != current_user().id and current_user().role != 'admin':
        abort(403)
    l.sold = not l.sold
    db.session.commit()
    return jsonify({'sold': l.sold})

# ─────────────────────────────────────────────
# FLUTTERWAVE
# ─────────────────────────────────────────────
@app.route('/api/market/buy/<int:listing_id>', methods=['POST'])
@verified_required
def buy_listing(listing_id):
    if not FLW_SECRET_KEY:
        return jsonify({'error': 'Payment not configured'}), 500

    listing = Listing.query.get_or_404(listing_id)
    buyer = current_user()

    if listing.sold:
        return jsonify({'error': 'Already sold'}), 400
    if listing.user_id == buyer.id:
        return jsonify({'error': 'You cannot buy your own listing'}), 400

    tx_ref = generate_ref(f'buy{listing.id}')

    try:
        r = requests.post(
            'https://api.flutterwave.com/v3/payments',
            headers={
                'Authorization': f'Bearer {FLW_SECRET_KEY}',
                'Content-Type': 'application/json',
            },
            json={
                'tx_ref': tx_ref,
                'amount': str(listing.price),
                'currency': 'NGN',
                'redirect_url': url_for('market', _external=True),
                'payment_options': 'banktransfer',
                'customer': {'email': buyer.email, 'name': buyer.full_name},
                'customizations': {
                    'title': 'KAMUPUS Marketplace',
                    'description': f'Payment for: {listing.title}',
                },
                'meta': {
                    'type': 'marketplace_sale',
                    'listing_id': listing.id,
                    'buyer_id': buyer.id,
                },
            },
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()

        if data.get('status') == 'success' and data.get('data', {}).get('link'):
            return jsonify({'authorization_url': data['data']['link']})

        return jsonify({'error': data.get('message', 'Could not start payment')}), 400

    except Exception as e:
        print(f'[FLW BUY] {e}')
        return jsonify({'error': 'Payment initialization failed'}), 500

@app.route('/flutterwave/webhook', methods=['POST'])
def flutterwave_webhook():
    incoming = request.headers.get('verif-hash', '')
    if not FLW_WEBHOOK_HASH or not hmac.compare_digest(
            incoming.encode('utf-8'), FLW_WEBHOOK_HASH.encode('utf-8')):
        return 'invalid signature', 401

    payload = request.get_json(silent=True) or {}
    if payload.get('event') != 'charge.completed':
        return 'ok', 200

    data = payload.get('data', {})
    if data.get('status') != 'successful':
        return 'ok', 200

    meta = data.get('meta') or {}
    if meta.get('type') != 'marketplace_sale':
        return 'ok', 200

    listing_id = meta.get('listing_id')
    buyer_id = meta.get('buyer_id')
    ref = data.get('tx_ref')
    tx_id = data.get('id')

    listing = db.session.get(Listing, listing_id) if listing_id else None
    if not listing or listing.sold:
        return 'ok', 200

    if not tx_id or not FLW_SECRET_KEY:
        print(f'⚠ [FLW WEBHOOK] missing tx id / secret key for {ref}')
        return 'cannot verify', 400

    try:
        vr = requests.get(
            f'https://api.flutterwave.com/v3/transactions/{tx_id}/verify',
            headers={'Authorization': f'Bearer {FLW_SECRET_KEY}'},
            timeout=15,
        )
        vr.raise_for_status()
        vdata = (vr.json() or {}).get('data') or {}
    except Exception as e:
        print(f'⚠ [FLW WEBHOOK] verify failed for {ref}: {e}')
        return 'verify failed', 502

    try:
        paid = float(vdata.get('amount') or 0)
        expected = float(listing.price or 0)
    except (TypeError, ValueError):
        return 'bad amount', 400

    ok = (
        vdata.get('status') == 'successful'
        and vdata.get('currency') == 'NGN'
        and vdata.get('tx_ref') == ref
        and paid >= expected
    )
    if not ok:
        print(f'🚫 [FLW WEBHOOK] verification mismatch for {ref}: '
              f'paid={paid} expected={expected} status={vdata.get("status")}')
        return 'ok', 200

    listing.sold = True
    listing.sold_at = datetime.utcnow()
    listing.buyer_id = buyer_id
    listing.payment_reference = ref
    db.session.commit()
    print(f'✓ Sale: listing {listing_id} → buyer {buyer_id} ({ref})')

    return 'ok', 200

@app.route('/cloudinary/webhook', methods=['POST'])
def cloudinary_webhook():
    raw_body = request.get_data(as_text=True)
    timestamp = request.headers.get('X-Cld-Timestamp', '')
    signature = request.headers.get('X-Cld-Signature', '')
    try:
        valid = bool(timestamp and signature and
                     cloudinary.utils.verify_notification_signature(
                         raw_body, timestamp, signature))
    except Exception as e:
        print(f'⚠ [CLOUDINARY WEBHOOK] signature check error: {e}')
        valid = False
    if not valid:
        return 'invalid signature', 401

    payload = request.get_json(silent=True) or {}
    if payload.get('notification_type') != 'moderation':
        return 'ok', 200

    mod = payload.get('moderation', {})
    public_id = payload.get('public_id')
    status = mod.get('status')
    confidence = mod.get('data', {}).get('moderation_confidence', 0)

    v = VideoPost.query.filter_by(cloudinary_id=public_id).first()
    if not v:
        return 'ok', 200

    score = float(confidence) * 100

    if status == 'approved':
        v.moderation_status = 'approved'
        v.is_hidden = False
        v.moderation_score = score
    elif status == 'rejected':
        if score >= 90:
            try:
                cloudinary.uploader.destroy(public_id, resource_type='video')
            except Exception:
                pass
            db.session.delete(v)
            db.session.commit()
            return 'ok', 200
        elif score >= 50:
            v.moderation_status = 'flagged'
            v.is_hidden = True
            v.moderation_score = score
        else:
            v.moderation_status = 'approved'
            v.is_hidden = False
            v.moderation_score = score
    db.session.commit()
    return 'ok', 200

# ─────────────────────────────────────────────
# AD PROMOTION
# ─────────────────────────────────────────────
@app.route('/api/ads/pricing')
@verified_required
def api_ads_pricing():
    return jsonify(AD_PRICING)

@app.route('/api/market/promote/<int:listing_id>', methods=['POST'])
@verified_required
def api_promote_listing(listing_id):
    u = current_user()
    listing = Listing.query.get_or_404(listing_id)

    if listing.user_id != u.id:
        return jsonify({'error': 'You can only promote your own listings'}), 403
    if listing.sold:
        return jsonify({'error': 'Cannot promote a sold listing'}), 400

    d = request.get_json() or {}
    try:
        days = int(d.get('days', 0))
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid duration'}), 400
    if days not in [t['days'] for t in AD_PRICING]:
        return jsonify({'error': 'Invalid duration'}), 400

    amount = get_ad_price(days)
    ref = generate_ref(f'ad{listing.id}')

    payment = AdPayment(listing_id=listing.id, user_id=u.id, days=days,
                        amount=amount, status='pending', reference=ref)
    db.session.add(payment)
    db.session.commit()

    return jsonify({
        'reference': ref, 'days': days, 'amount': amount,
        'bank': AD_PAYMENT_BANK,
        'account_number': AD_PAYMENT_ACCOUNT,
        'account_name': AD_PAYMENT_NAME,
    })

# ─────────────────────────────────────────────
# ADMIN — ad payment activation
# ─────────────────────────────────────────────
@app.route(app.config['ADMIN_PATH'] + '/ads')
def admin_ads():
    g = _admin_guard()
    if g: return g

    pending = AdPayment.query.filter_by(status='pending')        .order_by(AdPayment.created_at.desc()).all()
    recent = AdPayment.query.filter(AdPayment.status != 'pending')        .order_by(AdPayment.approved_at.desc()).limit(30).all()

    return render_template('admin_ads.html', pending=pending, recent=recent)

@app.route(app.config['ADMIN_PATH'] + '/ads/<int:pid>/approve', methods=['POST'])
def admin_ads_approve(pid):
    g = _admin_guard()
    if g: return g
    u = current_user()

    payment = AdPayment.query.get_or_404(pid)
    if payment.status != 'pending':
        flash('Already processed', 'error')
        return redirect(url_for('admin_ads'))

    listing = payment.listing
    if not listing:
        flash('Associated listing no longer exists', 'error')
        return redirect(url_for('admin_ads'))

    if listing.featured_until and listing.featured_until > datetime.utcnow():
        base = listing.featured_until
    else:
        base = datetime.utcnow()

    listing.featured_until = base + timedelta(days=payment.days)
    listing.featured = True
    listing.featured_days = (listing.featured_days or 0) + payment.days
    listing.featured_amount_paid = (listing.featured_amount_paid or 0) + payment.amount
    listing.featured_last_payment_ref = payment.reference

    payment.status = 'approved'
    payment.approved_at = datetime.utcnow()
    payment.approved_by = u.id

    db.session.commit()
    log_admin_action('ad_approve', target_user_id=payment.user_id, detail=payment.reference)
    flash(f'Ad activated for {payment.days} days', 'success')
    return redirect(url_for('admin_ads'))

@app.route(app.config['ADMIN_PATH'] + '/ads/<int:pid>/reject', methods=['POST'])
def admin_ads_reject(pid):
    g = _admin_guard()
    if g: return g
    u = current_user()

    payment = AdPayment.query.get_or_404(pid)
    if payment.status == 'pending':
        payment.status = 'rejected'
        payment.approved_at = datetime.utcnow()
        payment.approved_by = u.id
        db.session.commit()
        log_admin_action('ad_reject', target_user_id=payment.user_id, detail=payment.reference)

    flash('Ad payment rejected', 'success')
    return redirect(url_for('admin_ads'))

# ─────────────────────────────────────────────
# ASSIGNMENTS
# ─────────────────────────────────────────────
ALLOWED_ASSIGNMENT_FILES = {'png', 'jpg', 'jpeg', 'webp', 'pdf', 'doc', 'docx', 'ppt', 'pptx', 'txt'}

def allowed_assignment_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_ASSIGNMENT_FILES

@app.route('/assignments')
@verified_required
def assignments():
    return render_template('assignments.html', user=current_user())

@app.route('/api/assignments', methods=['GET', 'POST'])
@verified_required
def api_assignments():
    me = current_user()

    if request.method == 'POST':
        if request.content_type and 'multipart/form-data' in request.content_type:
            title = request.form.get('title', '').strip()
            due_str = request.form.get('due_date', '').strip()
            course_code = request.form.get('course_code', '').strip()
            course_title = request.form.get('course_title', '').strip()
            description = request.form.get('description', '').strip()
            file = request.files.get('attachment')
        else:
            d = request.get_json() or {}
            title = (d.get('title') or '').strip()
            due_str = d.get('due_date')
            course_code = (d.get('course_code') or '').strip()
            course_title = (d.get('course_title') or '').strip()
            description = (d.get('description') or '').strip()
            file = None

        if not title or not due_str or not course_code:
            return jsonify({'error': 'Title, course code and due date required'}), 400

        try:
            due_date = datetime.fromisoformat(str(due_str).replace('Z', ''))
        except ValueError:
            return jsonify({'error': 'Invalid date'}), 400

        attachment_path = None
        attachment_name = None
        if file and file.filename:
            if not allowed_assignment_file(file.filename):
                return jsonify({'error': 'File type not allowed'}), 400
            attachment_name = file.filename
            attachment_path = save_upload(file, f'assign{me.id}')
            if not attachment_path:
                return jsonify({'error': f'File upload failed: {_last_upload_error or "unknown"}'}), 500

        a = Assignment(user_id=me.id, course_code=course_code, course_title=course_title,
                       title=title, description=description, due_date=due_date,
                       attachment_path=attachment_path, attachment_name=attachment_name)
        db.session.add(a)
        db.session.commit()
        return jsonify(serialize_assignment(a))

    q = Assignment.query.filter_by(user_id=me.id).order_by(Assignment.due_date.asc())
    return jsonify([serialize_assignment(a) for a in q.all()])

def serialize_assignment(a):
    now = datetime.utcnow()
    overdue = a.due_date < now and not a.completed
    days_left = (a.due_date - now).days
    if a.completed: urgency = 'done'
    elif overdue: urgency = 'overdue'
    elif days_left <= 1: urgency = 'urgent'
    elif days_left <= 3: urgency = 'soon'
    else: urgency = 'later'

    return {
        'id': a.id, 'course_code': a.course_code, 'course_title': a.course_title,
        'title': a.title, 'description': a.description,
        'due_date': a.due_date.isoformat(),
        'due_label': a.due_date.strftime('%b %d, %I:%M %p'),
        'completed': a.completed, 'urgency': urgency,
        'attachment_url': get_file_url(a.attachment_path),
        'attachment_name': a.attachment_name,
        'has_image': bool(a.attachment_path and a.attachment_path.lower().rsplit('.', 1)[-1] in {'png', 'jpg', 'jpeg', 'webp'}),
    }

@app.route('/api/assignments/<int:aid>/toggle', methods=['POST'])
@verified_required
def api_assignment_toggle(aid):
    a = Assignment.query.get_or_404(aid)
    if a.user_id != current_user().id: abort(403)
    a.completed = not a.completed
    db.session.commit()
    return jsonify(serialize_assignment(a))

@app.route('/api/assignments/<int:aid>', methods=['DELETE'])
@verified_required
def api_assignment_delete(aid):
    a = Assignment.query.get_or_404(aid)
    if a.user_id != current_user().id: abort(403)
    if a.attachment_path:
        delete_upload(a.attachment_path)
    db.session.delete(a)
    db.session.commit()
    return jsonify({'ok': True})

# ─────────────────────────────────────────────
# PAST QUESTIONS
# ─────────────────────────────────────────────
ALLOWED_PQ_FILES = {'pdf', 'png', 'jpg', 'jpeg', 'webp', 'doc', 'docx'}

def _allowed_pq(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_PQ_FILES


@app.route('/past-questions')
@login_required_browse
def past_questions():
    return render_template('past_questions.html', user=current_user())


def serialize_pq(p, include_path=False):
    d = {
        'id':          p.id,
        'course_code': p.course_code,
        'course_title': p.course_title or '',
        'department':  p.department or '',
        'level':       p.level or '',
        'semester':    p.semester or '',
        'year':        p.year,
        'file_name':   p.file_name or '',
        'file_size':   p.file_size or 0,
        'downloads':   p.downloads or 0,
        'uploader':    _user_display_name(p.uploader) if p.uploader else 'Unknown',
        'approved':    bool(p.approved),
        'time':        time_ago(p.created_at),
    }
    if include_path:
        d['file_path'] = p.file_path
    return d


@app.route('/api/past-questions', methods=['GET', 'POST'])
@verified_required
def api_past_questions():
    me = current_user()

    if request.method == 'POST':
        course_code  = (request.form.get('course_code')  or '').strip().upper()
        course_title = (request.form.get('course_title') or '').strip()
        department   = (request.form.get('department')   or '').strip()
        level        = (request.form.get('level')        or '').strip()
        semester     = (request.form.get('semester')     or '').strip()
        year_str     = (request.form.get('year')         or '').strip()
        file         = request.files.get('file')

        errors = []
        if not course_code: errors.append('Course code required')
        if not level:       errors.append('Level required')
        if not year_str or not year_str.isdigit():
            errors.append('Valid year required')
        if not file or not file.filename:
            errors.append('File required')
        elif not _allowed_pq(file.filename):
            errors.append('File type not allowed (PDF, DOC, DOCX, PNG, JPG, WEBP)')

        if errors:
            return jsonify({'error': '; '.join(errors)}), 400

        file_url = save_upload(file, f'pq{me.id}')
        if not file_url:
            return jsonify({'error': f'Upload failed: {_last_upload_error or "unknown"}'}), 500

        pq = PastQuestion(
            course_code=course_code, course_title=course_title,
            department=department, level=level, semester=semester,
            year=int(year_str), file_path=file_url,
            file_name=file.filename, file_size=0,
            uploader_id=me.id, approved=False,
        )
        db.session.add(pq)
        db.session.commit()
        return jsonify({'ok': True, 'pending': True,
                        'message': 'Submitted — an admin will review it shortly.'})

    q = PastQuestion.query.filter_by(approved=True)

    course = (request.args.get('course') or '').strip().upper()
    dept   = (request.args.get('department') or '').strip()
    level  = (request.args.get('level') or '').strip()
    year   = (request.args.get('year') or '').strip()

    if course:
        q = q.filter(PastQuestion.course_code.ilike(f'%{course}%'))
    if dept:
        q = q.filter(PastQuestion.department == dept)
    if level:
        q = q.filter(PastQuestion.level == level)
    if year and year.isdigit():
        q = q.filter(PastQuestion.year == int(year))

    rows = q.order_by(PastQuestion.year.desc(),
                      PastQuestion.course_code.asc()).limit(200).all()
    return jsonify([serialize_pq(p) for p in rows])


@app.route('/api/past-questions/<int:pqid>/download')
@verified_required
def api_pq_download(pqid):
    pq = PastQuestion.query.get_or_404(pqid)
    if not pq.approved:
        abort(404)
    pq.downloads = (pq.downloads or 0) + 1
    db.session.commit()
    return jsonify({'url': pq.file_path, 'name': pq.file_name or 'past-question'})


@app.route('/api/past-questions/mine')
@verified_required
def api_pq_mine():
    me = current_user()
    rows = (PastQuestion.query.filter_by(uploader_id=me.id)
            .order_by(PastQuestion.created_at.desc()).limit(50).all())
    return jsonify([serialize_pq(p) for p in rows])

# ─────────────────────────────────────────────
# EVENTS
# ─────────────────────────────────────────────
@app.route('/parties')
@login_required_browse
def parties():
    return render_template('parties.html', user=current_user())

@app.route('/api/events', methods=['GET', 'POST'])
@verified_required
def api_events():
    me = current_user()
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        venue = request.form.get('venue', '').strip()
        starts_str = request.form.get('starts_at', '').strip()
        image = request.files.get('image')

        if not title or not starts_str:
            return jsonify({'error': 'Title and start time required'}), 400

        try:
            starts_at = datetime.fromisoformat(starts_str.replace('Z', ''))
        except ValueError:
            return jsonify({'error': 'Invalid date'}), 400

        image_path = None
        if image and image.filename and allowed_image(image.filename):
            image_path = save_upload(image, f'event{me.id}')
            if not image_path:
                return jsonify({'error': f'Image upload failed: {_last_upload_error or "unknown"}'}), 500

        e = Event(user_id=me.id, title=title, description=description,
                  venue=venue, starts_at=starts_at, image_path=image_path)
        db.session.add(e)
        db.session.commit()
        return jsonify(serialize_event(e, me.id))

    events = Event.query.order_by(Event.starts_at.asc()).limit(50).all()
    return jsonify([serialize_event(e, me.id) for e in events])

def serialize_event(e, me_id):
    going = any(r.user_id == me_id for r in e.rsvps)
    return {
        'id': e.id, 'title': e.title, 'description': e.description, 'venue': e.venue,
        'starts_at': e.starts_at.isoformat(),
        'starts_label': e.starts_at.strftime('%a, %b %d · %I:%M %p'),
        'image': get_file_url(e.image_path),
        'host': _user_display_name(e.host), 'host_id': e.host.id,
        'rsvp_count': len(e.rsvps), 'going': going, 'mine': e.user_id == me_id,
    }

@app.route('/api/events/<int:eid>/rsvp', methods=['POST'])
@verified_required
def api_event_rsvp(eid):
    me = current_user().id
    e = Event.query.get_or_404(eid)
    existing = EventRSVP.query.filter_by(event_id=eid, user_id=me).first()
    if existing:
        db.session.delete(existing); going = False
    else:
        db.session.add(EventRSVP(event_id=eid, user_id=me)); going = True
    db.session.commit()
    return jsonify({'going': going, 'rsvp_count': len(e.rsvps)})

# ─────────────────────────────────────────────
# CHAT
# ─────────────────────────────────────────────
@app.route("/chat")
@verified_required
def chat():
    u = current_user()
    return render_template("chat.html", user=u, me_id=u.id if u else None)

def dm_key_for(a, b):
    return '-'.join(map(str, sorted([a, b])))

def serialize_room_for(r, me, unread_count=0):
    last_msg = r.messages[-1] if r.messages else None
    if r.is_group:
        display_name, avatar, other_user_id = r.name, None, None
        other_online = False
        other_last_seen = None
    else:
        other = next((m.user for m in r.members if m.user_id != me.id), None)
        display_name = _user_display_name(other) if other else 'Unknown'
        avatar = user_avatar(other) if other else None
        other_user_id = other.id if other else None
        other_online = bool(other and other.id in _online_users)
        other_last_seen = (other.last_seen.isoformat()
                           if other and other.last_seen else None)

    return {
        'id': r.id,
        'name': display_name,
        'avatar': avatar,
        'is_group': r.is_group,
        'other_user_id': other_user_id,
        'last_message': last_msg.content if last_msg else '',
        'last_time': time_ago(last_msg.created_at) if last_msg else '',
        'last_is_mine': (last_msg.user_id == me.id) if last_msg else False,
        'member_count': len(r.members),
        'unread': unread_count,
        'online': other_online,
        'last_seen': other_last_seen,
    }

@app.route('/api/chat/rooms', methods=['GET'])
@verified_required
def api_chat_rooms_list():
    me = current_user()

    rooms = (ChatRoom.query
             .join(ChatMember)
             .filter(ChatMember.user_id == me.id)
             .options(
                 joinedload(ChatRoom.messages).joinedload(ChatMessage.user),
                 joinedload(ChatRoom.members).joinedload(ChatMember.user),
             )
             .all())

    if not rooms:
        return jsonify([])

    blocked = _blocked_ids(me.id)
    visible = []
    for r in rooms:
        if r.is_group:
            visible.append(r)
            continue
        other = next((m for m in r.members if m.user_id != me.id), None)
        if not other or other.user_id in blocked:
            continue
        visible.append(r)
    rooms = visible

    if not rooms:
        return jsonify([])

    room_ids = [r.id for r in rooms]
    unread_rows = (db.session.query(
        ChatMessage.room_id, func.count(ChatMessage.id)
    ).filter(
        ChatMessage.room_id.in_(room_ids),
        ChatMessage.user_id != me.id,
        ChatMessage.read_at.is_(None),
    ).group_by(ChatMessage.room_id).all())
    unread_map = dict(unread_rows)

    rooms.sort(
        key=lambda r: r.messages[-1].created_at if r.messages else datetime.min,
        reverse=True
    )

    return jsonify([
        serialize_room_for(r, me, unread_map.get(r.id, 0))
        for r in rooms
    ])


@app.route('/api/chat/rooms/<int:rid>/messages', methods=['GET', 'POST'])
@verified_required
def api_chat_messages(rid):
    me = current_user()
    if not ChatMember.query.filter_by(room_id=rid, user_id=me.id).first():
        abort(403)
    room = ChatRoom.query.get_or_404(rid)

    if _dm_blocked_for(room, me.id):
        return jsonify({'error': 'This conversation is unavailable.'}), 403

    if request.method == 'POST':
        d = request.get_json() or {}
        content = (d.get('content') or '').strip()
        if not content:
            return jsonify({'error': 'Empty message'}), 400
        content = content[:2000]

        if contains_bullying(content):
            _log_blocked(me.id, 'chat', content)
            content = censor(content)

        msg = ChatMessage(room_id=rid, user_id=me.id, content=content)
        db.session.add(msg)
        db.session.commit()

        socketio.emit('message', {
            'room_id': rid,
            'id': msg.id,
            'content': msg.content,
            'user_id': msg.user_id,
            'author': _user_display_name(me),
            'avatar': user_avatar(me),
            'time': msg.created_at.strftime('%I:%M %p'),
            'created_at': msg.created_at.isoformat(),
            'read_at': None,
        }, room=f'room_{rid}')

        return jsonify({
            'id': msg.id, 'content': msg.content, 'user_id': msg.user_id,
            'author': _user_display_name(me), 'avatar': user_avatar(me),
            'mine': True, 'time': msg.created_at.strftime('%I:%M %p'),
            'created_at': msg.created_at.isoformat(), 'read_at': None
        })

    return jsonify([{
        'id': m.id, 'content': m.content, 'user_id': m.user_id,
        'author': _user_display_name(m.user), 'avatar': user_avatar(m.user),
        'mine': m.user_id == me.id,
        'time': m.created_at.strftime('%I:%M %p'),
        'created_at': m.created_at.isoformat(),
        'read_at': m.read_at.isoformat() if m.read_at else None,
    } for m in room.messages])


@app.route('/api/chat/rooms/<int:rid>/read', methods=['POST'])
@verified_required
def api_chat_read(rid):
    me = current_user()
    if not ChatMember.query.filter_by(room_id=rid, user_id=me.id).first():
        abort(403)
    ChatMessage.query.filter(
        ChatMessage.room_id == rid,
        ChatMessage.user_id != me.id,
        ChatMessage.read_at.is_(None)
    ).update({'read_at': datetime.utcnow()}, synchronize_session=False)
    db.session.commit()
    return jsonify({'ok': True})


@app.route('/api/chat/rooms/<int:rid>/unread-count')
@verified_required
def api_chat_unread(rid):
    me = current_user()
    if not ChatMember.query.filter_by(room_id=rid, user_id=me.id).first():
        abort(403)
    count = (ChatMessage.query
             .filter(ChatMessage.room_id == rid,
                     ChatMessage.user_id != me.id,
                     ChatMessage.read_at.is_(None))
             .count())
    return jsonify({'count': count})


@app.route('/api/chat/total-unread')
@verified_required
def api_chat_total_unread():
    me = current_user()
    room_ids = [m.room_id for m in ChatMember.query.filter_by(user_id=me.id).all()]
    if not room_ids:
        return jsonify({'count': 0})
    count = (ChatMessage.query
             .filter(ChatMessage.room_id.in_(room_ids),
                     ChatMessage.user_id != me.id,
                     ChatMessage.read_at.is_(None))
             .count())
    return jsonify({'count': count})


# ─────────────────────────────────────────────
# GROUPS, DMS, AND USER LIST
# ─────────────────────────────────────────────
@app.route('/api/chat/group', methods=['POST'])
@verified_required
def api_chat_group_create():
    me = current_user()
    d = request.get_json() or {}
    name = (d.get('name') or '').strip()[:80]

    try:
        member_ids = {int(x) for x in (d.get('member_ids') or [])}
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid member list'}), 400
    member_ids.discard(me.id)

    if not name:
        return jsonify({'error': 'Name required'}), 400
    if len(member_ids) < 1:
        return jsonify({'error': 'Group needs at least 1 other member'}), 400
    if len(member_ids) > 100:
        return jsonify({'error': 'Groups are limited to 100 members'}), 400

    blocked = _blocked_ids(me.id)
    valid_ids = {
        row[0] for row in db.session.query(User.id).filter(
            User.id.in_(member_ids),
            User.verification_status == 'verified',
        ).all()
    } - blocked
    if not valid_ids:
        return jsonify({'error': 'No valid members selected'}), 400

    room = ChatRoom(name=name, is_group=True)
    db.session.add(room)
    db.session.flush()

    for uid in valid_ids | {me.id}:
        db.session.add(ChatMember(room_id=room.id, user_id=uid))
    db.session.commit()

    db.session.refresh(room)
    return jsonify(serialize_room_for(room, me))


@app.route('/api/chat/dm/<int:user_id>', methods=['POST'])
@verified_required
def api_chat_dm_open(user_id):
    me = current_user()
    if user_id == me.id:
        return jsonify({'error': 'Cannot DM yourself'}), 400

    target = User.query.get_or_404(user_id)
    if target.verification_status != 'verified':
        return jsonify({'error': 'User not verified'}), 403

    if _is_blocked_between(me.id, user_id):
        return jsonify({'error': 'Cannot start a conversation with this user.'}), 403

    key = dm_key_for(me.id, user_id)
    existing = ChatRoom.query.filter_by(dm_key=key).first()
    if existing:
        return jsonify(serialize_room_for(existing, me))

    room = ChatRoom(name=_user_display_name(target), is_group=False, dm_key=key)
    db.session.add(room)
    db.session.flush()
    db.session.add(ChatMember(room_id=room.id, user_id=me.id))
    db.session.add(ChatMember(room_id=room.id, user_id=user_id))
    db.session.commit()

    db.session.refresh(room)
    return jsonify(serialize_room_for(room, me))


@app.route('/api/chat/users', methods=['GET'])
@verified_required
def api_chat_users():
    me = current_user()
    blocked = _blocked_ids(me.id)
    users = User.query.filter(
        User.id != me.id,
        User.verification_status == 'verified',
        User.role != 'admin'
    ).limit(100).all()

    return jsonify([{
        'id': u.id,
        'full_name': _user_display_name(u),
        'school': _resolve_school(u),
        'avatar': user_avatar(u)
    } for u in users if u.id not in blocked][:50])


@app.route('/api/users/<int:uid>/block', methods=['POST'])
@verified_required
def api_block_user(uid):
    me = current_user().id
    if uid == me:
        return jsonify({'error': 'You cannot block yourself'}), 400

    User.query.get_or_404(uid)

    existing = UserBlock.query.filter_by(blocker_id=me, blocked_id=uid).first()
    if existing:
        return jsonify({'ok': True, 'blocked': True, 'block_id': existing.id})

    b = UserBlock(blocker_id=me, blocked_id=uid)
    db.session.add(b)
    db.session.commit()
    return jsonify({'ok': True, 'blocked': True, 'block_id': b.id})


@app.route('/api/users/<int:uid>/block', methods=['DELETE'])
@verified_required
def api_unblock_user(uid):
    me = current_user().id
    existing = UserBlock.query.filter_by(blocker_id=me, blocked_id=uid).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
    return jsonify({'ok': True, 'blocked': False})


@app.route('/api/users/<int:uid>/block-status')
@verified_required
def api_block_status(uid):
    me = current_user().id
    blocked = bool(UserBlock.query.filter_by(blocker_id=me, blocked_id=uid).first())
    return jsonify({'blocked': blocked})


@app.route('/api/me/blocked')
@verified_required
def api_me_blocked():
    me = current_user().id
    rows = UserBlock.query.filter_by(blocker_id=me).order_by(UserBlock.created_at.desc()).all()
    out = []
    for b in rows:
        u = db.session.get(User, b.blocked_id)
        if not u:
            continue
        out.append({
            'id': u.id, 'name': _user_display_name(u), 'avatar': user_avatar(u),
            'blocked_at': b.created_at.isoformat(),
        })
    return jsonify(out)

@app.route('/blocked-users')
@verified_required
def blocked_users():
    return render_template('blocked_users.html', user=current_user())


@app.route('/api/users/<int:uid>/report', methods=['POST'])
@verified_required
def api_report_user(uid):
    me = current_user().id
    if uid == me:
        return jsonify({'error': 'You cannot report yourself'}), 400

    User.query.get_or_404(uid)
    d = request.get_json() or {}
    reason  = (d.get('reason')  or '').strip()
    context = (d.get('context') or '').strip()
    room_id = d.get('room_id')

    if not reason:
        return jsonify({'error': 'Reason is required'}), 400

    recent = UserReport.query.filter(
        UserReport.reporter_id == me,
        UserReport.reported_id == uid,
        UserReport.created_at > datetime.utcnow() - timedelta(hours=1),
    ).first()
    if recent:
        return jsonify({'error': 'You already reported this user recently. Please wait.'}), 429

    r = UserReport(
        reporter_id=me, reported_id=uid,
        reason=reason[:200], context=context[:500],
        room_id=room_id if isinstance(room_id, int) else None,
    )
    db.session.add(r)
    db.session.commit()
    return jsonify({'ok': True, 'report_id': r.id})

# ─────────────────────────────────────────────
# USER SEARCH
# ─────────────────────────────────────────────
@app.route('/api/users/search')
@verified_required
def api_users_search():
    me = current_user().id
    q = (request.args.get('q') or '').strip().lower()
    if not q: return jsonify([])

    blocked = _blocked_ids(me)

    candidates = User.query.filter(
        User.id != me, User.role != 'admin',
        User.verification_status == 'verified',
    ).limit(500).all()

    def matches(u):
        if u.id in blocked:
            return False
        name = _user_display_name(u).lower()
        full = (u.full_name or '').lower()
        email = (u.email or '').lower()
        school = _resolve_school(u).lower()
        if q in name or q in full or (school and q in school): return True
        if any(w.startswith(q) for w in name.split()): return True
        if q in email: return True
        local = email.split('@')[0] if '@' in email else ''
        if local and local.startswith(q): return True
        return False

    matched = [u for u in candidates if matches(u)][:20]
    if not matched:
        return jsonify([])

    keys = [dm_key_for(me, u.id) for u in matched]
    existing_rooms = {
        r.dm_key: r.id
        for r in ChatRoom.query.filter(ChatRoom.dm_key.in_(keys)).all()
    }

    return jsonify([{
        'id': u.id, 'name': _user_display_name(u), 'email': u.email,
        'school': _resolve_school(u),
        'avatar': user_avatar(u),
        'existing_room_id': existing_rooms.get(dm_key_for(me, u.id)),
    } for u in matched])

@app.route('/api/search')
@login_required_browse
def api_search():
    me = current_user()
    q = (request.args.get('q') or '').strip()
    if not q:
        return jsonify({'people': [], 'groups': [], 'posts': [], 'events': [], 'listings': []})

    q_lower = q.lower()
    blocked = _blocked_ids(me.id)

    people = []
    for u in User.query.filter(
        User.id != me.id,
        User.verification_status == 'verified',
        User.role != 'admin',
    ).limit(200).all():
        if u.id in blocked:
            continue
        name = _user_display_name(u).lower()
        email = (u.email or '').lower()
        school = _resolve_school(u).lower()
        if q_lower in name or any(w.startswith(q_lower) for w in name.split()) or q_lower in email or (school and q_lower in school):
            v = u.verification
            people.append({
                'id': u.id, 'name': _user_display_name(u), 'avatar': user_avatar(u),
                'school': _resolve_school(u, v),
                'department': v.department if v else '',
                'level': v.level if v else '',
            })
            if len(people) >= 10: break

    groups = []
    my_room_ids = [m.room_id for m in ChatMember.query.filter_by(user_id=me.id).all()]
    if my_room_ids:
        for r in ChatRoom.query.filter(
            ChatRoom.id.in_(my_room_ids),
            ChatRoom.is_group == True,
        ).limit(100).all():
            if q_lower in (r.name or '').lower():
                groups.append({'id': r.id, 'name': r.name, 'member_count': len(r.members)})
                if len(groups) >= 5: break

    posts = []
    for p in Post.query.filter(Post.content.ilike(f'%{q}%'))\
                      .order_by(Post.created_at.desc()).limit(10).all():
        if not p.anonymous and p.user_id in blocked:
            continue
        posts.append({
            'id': p.id,
            'snippet': p.content[:80] + ('…' if len(p.content) > 80 else ''),
            'author': 'Anonymous' if p.anonymous else _user_display_name(p.author),
            'time': time_ago(p.created_at),
            'anonymous': p.anonymous,
        })

    events = []
    for e in Event.query.filter(Event.title.ilike(f'%{q}%')).limit(5).all():
        events.append({
            'id': e.id, 'title': e.title, 'venue': e.venue or '',
            'starts_label': e.starts_at.strftime('%a, %b %d · %I:%M %p'),
        })

    listings = []
    for l in Listing.query.filter(
        db.or_(Listing.title.ilike(f'%{q}%'), Listing.description.ilike(f'%{q}%'))
    ).filter(Listing.sold == False).limit(5).all():
        listings.append({'id': l.id, 'title': l.title, 'price': l.price})

    return jsonify({
        'people': people,
        'groups': groups,
        'posts': posts,
        'events': events,
        'listings': listings,
    })

@app.route('/api/users')
@verified_required
def api_users():
    me = current_user().id
    users = User.query.filter(User.id != me, User.verification_status == 'verified')\
        .limit(200).all()
    return jsonify([{
        'id': u.id, 'name': _user_display_name(u), 'email': u.email,
        'school': _resolve_school(u), 'avatar': user_avatar(u),
    } for u in users])

# ─────────────────────────────────────────────
# PROFILE
# ─────────────────────────────────────────────
@app.route('/me')
@login_required_browse
def me():
    u = current_user()
    v = StudentVerification.query.filter_by(user_id=u.id).first()
    post_count = Post.query.filter_by(user_id=u.id).count()
    listing_count = Listing.query.filter_by(user_id=u.id).count()
    connection_count = Connection.query.filter(
        Connection.status == 'accepted',
        db.or_(Connection.requester_id == u.id, Connection.recipient_id == u.id)
    ).count()
    current_school = _resolve_school(u, v)
    is_student_verified = (u.role == 'admin' or u.verification_status == 'verified')
    return render_template('me.html', user=u, verification=v,
                           school=current_school,
                           verified_school=current_school if is_student_verified else '',
                           university_status=_university_status_label(u),
                           universities=UNIVERSITIES,
                           post_count=post_count, listing_count=listing_count,
                           connection_count=connection_count,
                           avatar=user_avatar(u))

@app.route('/api/me', methods=['PATCH'])
@login_required_browse
def api_me_update():
    u = current_user()
    d = request.get_json() or {}
    if 'full_name' in d and d['full_name'].strip():
        u.full_name = d['full_name'].strip()[:120]
    if 'nickname' in d and hasattr(u, 'nickname'):
        u.nickname = (d['nickname'] or '').strip()[:60]
    if 'school' in d and hasattr(u, 'school'):
        u.school = (d['school'] or '').strip()[:150]
    if 'bio' in d:
        u.bio = (d['bio'] or '')[:200]
    if 'whatsapp_number' in d:
        u.whatsapp_number = (d['whatsapp_number'] or '')[:20]
    db.session.commit()
    return jsonify({
        'ok': True,
        'full_name': u.full_name,
        'nickname': getattr(u, 'nickname', '') or '',
        'display_name': _user_display_name(u),
        'school': _resolve_school(u),
        'university_status': _university_status_label(u),
        'bio': u.bio,
        'whatsapp_number': getattr(u, 'whatsapp_number', '') or '',
    })

@app.route('/api/me/school', methods=['POST', 'PATCH'])
@login_required_browse
def api_me_school():
    u = current_user()
    d = request.get_json(silent=True) or {}
    school = (d.get('school') or d.get('university') or request.form.get('school') or '').strip()[:150]
    if not school:
        return jsonify({'error': 'University / school name is required'}), 400

    if hasattr(u, 'school'):
        u.school = school
    v = StudentVerification.query.filter_by(user_id=u.id).first()
    if v and hasattr(v, 'school'):
        v.school = school
    db.session.commit()
    return jsonify({
        'ok': True,
        'school': school,
        'university_status': _university_status_label(u),
    })

@app.route('/api/me/videos')
@login_required_browse
def api_my_videos():
    me = current_user()
    videos = (VideoPost.query
              .filter_by(user_id=me.id, is_draft=False)
              .order_by(VideoPost.created_at.desc())
              .limit(200).all())
    video_ids = [v.id for v in videos]
    liked_ids = saved_ids = reposted_ids = set()
    if video_ids:
        liked_ids = {r[0] for r in db.session.query(VideoLike.video_id)
                     .filter(VideoLike.user_id == me.id,
                             VideoLike.video_id.in_(video_ids)).all()}
        saved_ids = {r[0] for r in db.session.query(VideoSave.video_id)
                     .filter(VideoSave.user_id == me.id,
                             VideoSave.video_id.in_(video_ids)).all()}
        reposted_ids = {r[0] for r in db.session.query(VideoRepost.video_id)
                        .filter(VideoRepost.user_id == me.id,
                                VideoRepost.video_id.in_(video_ids)).all()}
    return jsonify([
        serialize_video(v, me.id,
                        v.id in liked_ids,
                        v.id in saved_ids,
                        v.id in reposted_ids)
        for v in videos
    ])


@app.route('/api/videos/<int:vid>/likers')
@verified_required
def api_video_likers(vid):
    VideoPost.query.get_or_404(vid)
    likes = (VideoLike.query.filter_by(video_id=vid)
             .order_by(VideoLike.created_at.desc())
             .limit(300).all())
    out = []
    for l in likes:
        u = db.session.get(User, l.user_id)
        if not u:
            continue
        out.append({
            'id': u.id,
            'name': _user_display_name(u),
            'avatar': user_avatar(u),
            'time': time_ago(l.created_at),
        })
    return jsonify(out)


@app.route('/api/notifications')
@login_required_browse
def api_notifications():
    me = current_user()
    rows = (Notification.query
            .filter_by(user_id=me.id)
            .order_by(Notification.created_at.desc())
            .limit(50).all())
    return jsonify([{
        'id': n.id,
        'actor': _user_display_name(n.actor) if n.actor else 'Someone',
        'actor_avatar': user_avatar(n.actor) if n.actor else None,
        'type': n.type,
        'preview': n.preview or '',
        'read': bool(n.read_at),
        'time': time_ago(n.created_at),
    } for n in rows])


@app.route('/api/notifications/unread-count')
@login_required_browse
def api_notifications_unread():
    me = current_user()
    c = Notification.query.filter_by(user_id=me.id, read_at=None).count()
    return jsonify({'count': c})


@app.route('/api/notifications/read', methods=['POST'])
@login_required_browse
def api_notifications_read():
    me = current_user()
    Notification.query.filter_by(user_id=me.id, read_at=None)\
        .update({'read_at': datetime.utcnow()}, synchronize_session=False)
    db.session.commit()
    return jsonify({'ok': True})

@app.route('/api/me/posts')
@login_required_browse
def api_my_posts():
    me = current_user()
    posts = Post.query.options(joinedload(Post.author))\
        .filter_by(user_id=me.id).order_by(Post.created_at.desc()).limit(50).all()
    post_ids = [p.id for p in posts]
    like_map, cmt_map, liked_ids, reposted_ids = _batch_post_counts(post_ids, me.id)
    return jsonify([
        serialize_post(p, me.id,
                       like_count=like_map.get(p.id, 0),
                       comment_count=cmt_map.get(p.id, 0),
                       liked=(p.id in liked_ids),
                       reposted=(p.id in reposted_ids))
        for p in posts
    ])

@app.route('/api/me/picture', methods=['POST'])
@login_required_browse
def api_me_picture():
    u = current_user()
    file = request.files.get('picture')
    if not file or not file.filename:
        return jsonify({'error': 'No file'}), 400
    if not allowed_image(file.filename):
        return jsonify({'error': 'Only PNG, JPG, JPEG, WEBP allowed'}), 400

    file_url = save_upload(file, f'avatar{u.id}')
    if not file_url:
        return jsonify({'error': f'Upload failed: {_last_upload_error or "unknown"}'}), 500

    old_path = u.profile_picture_path
    u.profile_picture_path = file_url
    db.session.commit()

    if old_path:
        delete_upload(old_path)

    return jsonify({'ok': True, 'avatar': user_avatar(u)})

@app.route('/api/me/picture', methods=['DELETE'])
@login_required_browse
def api_me_picture_delete():
    u = current_user()
    if u.profile_picture_path:
        path = u.profile_picture_path
        u.profile_picture_path = None
        db.session.commit()
        delete_upload(path)
    return jsonify({'ok': True})

@app.route('/api/users/<int:uid>/preview')
@login_required_browse
def api_user_preview(uid):
    me = current_user()
    if uid == me.id:
        return jsonify({'error': 'That is you'}), 400

    target = User.query.get_or_404(uid)
    if target.verification_status != 'verified' and target.role != 'admin':
        abort(404)

    db.session.add(ProfileView(viewer_id=me.id, viewed_id=uid))
    db.session.commit()

    v = StudentVerification.query.filter_by(user_id=uid).first()
    post_count      = Post.query.filter_by(user_id=uid, anonymous=False).count()
    follower_count  = Follow.query.filter_by(following_id=uid).count()
    following_count = Follow.query.filter_by(follower_id=uid).count()

    conn = Connection.query.filter(
        db.or_(
            db.and_(Connection.requester_id == me.id, Connection.recipient_id == uid),
            db.and_(Connection.requester_id == uid, Connection.recipient_id == me.id),
        )
    ).first()

    conn_status, conn_id = None, None
    if conn:
        conn_id = conn.id
        if conn.status == 'accepted':
            conn_status = 'connected'
        elif conn.status == 'pending':
            conn_status = 'outgoing' if conn.requester_id == me.id else 'incoming'

    recent_posts = (Post.query
                    .filter_by(user_id=uid, anonymous=False)
                    .order_by(Post.created_at.desc())
                    .limit(3).all())

    return jsonify({
        'id': target.id,
        'name': _user_display_name(target),
        'avatar': user_avatar(target),
        'bio': target.bio or '',
        'school': _resolve_school(target, v),
        'university_status': _university_status_label(target),
        'department': v.department if v else '',
        'faculty': v.faculty if v else '',
        'level': v.level if v else '',
        'post_count': post_count,
        'follower_count': follower_count,
        'following_count': following_count,
        'connection_status': conn_status,
        'connection_id': conn_id,
        'recent_posts': [{
            'id': p.id,
            'content': p.content[:140] + ('…' if len(p.content) > 140 else ''),
            'time': time_ago(p.created_at),
        } for p in recent_posts],
    })

# ─────────────────────────────────────────────
# CONNECT
# ─────────────────────────────────────────────
@app.route('/connect')
@verified_required
def connect():
    return render_template('connect.html', user=current_user())

def serialize_connection_user(u, connection_status=None, connection_id=None):
    return {
        'id': u.id, 'name': _user_display_name(u), 'avatar': user_avatar(u),
        'bio': u.bio or '',
        'school': _resolve_school(u),
        'university_status': _university_status_label(u),
        'department': u.verification.department if u.verification else '',
        'faculty': u.verification.faculty if u.verification else '',
        'level': u.verification.level if u.verification else '',
        'status': connection_status, 'connection_id': connection_id,
    }

@app.route('/api/connect/suggestions')
@verified_required
def api_connect_suggestions():
    me = current_user()
    existing = Connection.query.filter(
        db.or_(Connection.requester_id == me.id, Connection.recipient_id == me.id)
    ).all()
    excluded_ids = {me.id} | _blocked_ids(me.id)
    for c in existing:
        excluded_ids.add(c.requester_id)
        excluded_ids.add(c.recipient_id)

    my_dept = me.verification.department if me.verification else None
    my_faculty = me.verification.faculty if me.verification else None

    candidates = User.query.filter(
        User.id.notin_(excluded_ids),
        User.verification_status == 'verified',
        User.role != 'admin',
    ).limit(100).all()

    def score(u):
        if my_dept and u.verification and u.verification.department == my_dept: return 0
        if my_faculty and u.verification and u.verification.faculty == my_faculty: return 1
        return 2

    candidates.sort(key=score)
    return jsonify([serialize_connection_user(u) for u in candidates[:50]])

@app.route('/api/connect/requests')
@verified_required
def api_connect_requests():
    me = current_user().id
    incoming = Connection.query.filter_by(recipient_id=me, status='pending').all()
    outgoing = Connection.query.filter_by(requester_id=me, status='pending').all()
    return jsonify({
        'incoming': [serialize_connection_user(c.requester, 'incoming', c.id) for c in incoming],
        'outgoing': [serialize_connection_user(c.recipient, 'outgoing', c.id) for c in outgoing],
    })

@app.route('/api/connect/send/<int:user_id>', methods=['POST'])
@verified_required
def api_connect_send(user_id):
    me = current_user().id
    if user_id == me:
        return jsonify({'error': 'Cannot connect to yourself'}), 400
    if _is_blocked_between(me, user_id):
        return jsonify({'error': 'Cannot connect with this user.'}), 403

    target = User.query.get_or_404(user_id)
    if target.verification_status != 'verified' and target.role != 'admin':
        return jsonify({'error': 'User not verified'}), 403

    try:
        reverse = Connection.query.filter_by(
            requester_id=user_id, recipient_id=me, status='pending'
        ).first()
        if reverse:
            reverse.status = 'accepted'
            db.session.commit()
            return jsonify({'ok': True, 'status': 'accepted', 'connection_id': reverse.id})

        existing = Connection.query.filter(
            db.or_(
                db.and_(Connection.requester_id == me, Connection.recipient_id == user_id),
                db.and_(Connection.requester_id == user_id, Connection.recipient_id == me),
            )
        ).first()

        if existing:
            return jsonify({'ok': True, 'status': existing.status, 'connection_id': existing.id})

        conn = Connection(requester_id=me, recipient_id=user_id, status='pending')
        db.session.add(conn)
        db.session.commit()
        return jsonify({'ok': True, 'status': 'pending', 'connection_id': conn.id})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@app.route('/api/connect/accept/<int:cid>', methods=['POST'])
@verified_required
def api_connect_accept(cid):
    me = current_user().id
    c = Connection.query.get_or_404(cid)
    if c.recipient_id != me: abort(403)
    c.status = 'accepted'
    db.session.commit()
    return jsonify({'ok': True})

@app.route('/api/connect/decline/<int:cid>', methods=['POST'])
@verified_required
def api_connect_decline(cid):
    me = current_user().id
    c = Connection.query.get_or_404(cid)
    if c.recipient_id != me: abort(403)
    db.session.delete(c)
    db.session.commit()
    return jsonify({'ok': True})

@app.route('/api/connect/mine')
@verified_required
def api_connect_mine():
    me = current_user().id
    accepted = Connection.query.filter(
        Connection.status == 'accepted',
        db.or_(Connection.requester_id == me, Connection.recipient_id == me)
    ).all()
    result = []
    for c in accepted:
        other = c.recipient if c.requester_id == me else c.requester
        result.append(serialize_connection_user(other, 'connected', c.id))
    return jsonify(result)

# ─────────────────────────────────────────────
# FOLLOW
# ─────────────────────────────────────────────
@app.route('/api/users/<int:uid>/follow', methods=['POST'])
@verified_required
def api_follow(uid):
    me = current_user().id
    if uid == me:
        return jsonify({'error': 'Cannot follow yourself'}), 400
    existing = Follow.query.filter_by(follower_id=me, following_id=uid).first()
    if not existing:
        db.session.add(Follow(follower_id=me, following_id=uid))
        _notify(uid, me, 'follow', target_type='user', target_id=me)
        db.session.commit()
    return jsonify({
        'following': True,
        'followers': Follow.query.filter_by(following_id=uid).count(),
    })

@app.route('/api/users/<int:uid>/follow', methods=['DELETE'])
@verified_required
def api_unfollow(uid):
    me = current_user().id
    existing = Follow.query.filter_by(follower_id=me, following_id=uid).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
    return jsonify({
        'following': False,
        'followers': Follow.query.filter_by(following_id=uid).count(),
    })

@app.route('/api/users/<int:uid>/follow-status')
@verified_required
def api_follow_status(uid):
    me = current_user().id
    following = bool(Follow.query.filter_by(follower_id=me, following_id=uid).first())
    return jsonify({
        'following': following,
        'followers': Follow.query.filter_by(following_id=uid).count(),
        'following_count': Follow.query.filter_by(follower_id=uid).count(),
    })

# ─────────────────────────────────────────────
# PUBLIC USER PROFILE
# ─────────────────────────────────────────────
@app.route('/user/<int:uid>')
@login_required_browse
def user_profile(uid):
    me = current_user()
    target = User.query.get_or_404(uid)
    if target.id == me.id:
        return redirect(url_for('me'))
    if target.verification_status != 'verified' and target.role != 'admin':
        abort(404)

    db.session.add(ProfileView(viewer_id=me.id, viewed_id=uid))
    db.session.commit()

    v = StudentVerification.query.filter_by(user_id=uid).first()
    post_count = Post.query.filter_by(user_id=uid, anonymous=False).count()
    follower_count = Follow.query.filter_by(following_id=uid).count()
    following_count = Follow.query.filter_by(follower_id=uid).count()
    is_following = bool(Follow.query.filter_by(follower_id=me.id, following_id=uid).first())

    verified_school = _resolve_school(target, v)
    public_info = {
        'school': verified_school,
        'university_status': _university_status_label(target),
        'department': v.department if v else '',
        'faculty': v.faculty if v else '',
        'level': v.level if v else '',
    }

    return render_template('user.html', user=target, public_info=public_info,
                           school=verified_school,
                           university_status=_university_status_label(target),
                           post_count=post_count, follower_count=follower_count,
                           following_count=following_count, is_following=is_following,
                           avatar=user_avatar(target))

@app.route('/api/user/<int:uid>/posts')
@login_required_browse
def api_user_posts(uid):
    me = current_user().id
    posts = Post.query.options(joinedload(Post.author))\
        .filter_by(user_id=uid, anonymous=False)\
        .order_by(Post.created_at.desc()).limit(50).all()
    post_ids = [p.id for p in posts]
    like_map, cmt_map, liked_ids, reposted_ids = _batch_post_counts(post_ids, me)
    return jsonify([
        serialize_post(p, me,
                       like_count=like_map.get(p.id, 0),
                       comment_count=cmt_map.get(p.id, 0),
                       liked=(p.id in liked_ids),
                       reposted=(p.id in reposted_ids))
        for p in posts
    ])

@app.route('/api/me/following')
@login_required_browse
def api_me_following():
    me = current_user().id
    blocked = _blocked_ids(me)

    # 1) Users I follow directly via Follow
    followed_users = (User.query
                      .join(Follow, Follow.following_id == User.id)
                      .filter(Follow.follower_id == me)
                      .all())

    # 2) Users I sent an Add Up (Connection) request to that is still pending
    pending_outgoing = (Connection.query
                        .filter_by(requester_id=me, status='pending')
                        .all())

    seen = set()
    result = []

    for c in pending_outgoing:
        u = c.recipient
        if not u or u.id in blocked or u.id in seen:
            continue
        seen.add(u.id)
        result.append(serialize_connection_user(u, 'requested', c.id))

    for u in followed_users:
        if not u or u.id in blocked or u.id in seen:
            continue
        seen.add(u.id)
        result.append(serialize_connection_user(u, 'requested'))

    return jsonify(result)


@app.route('/api/me/followers')
@login_required_browse
def api_me_followers():
    me = current_user().id
    blocked = _blocked_ids(me)

    # People following me
    followers_q = (User.query
                   .join(Follow, Follow.follower_id == User.id)
                   .filter(Follow.following_id == me))

    # IDs of people I am also following
    my_following_ids = {
        r[0] for r in db.session.query(Follow.following_id)
        .filter(Follow.follower_id == me)
        .all()
    }

    mutual_followers = [
        u for u in followers_q.all()
        if u.id in my_following_ids and u.id not in blocked
    ]
    return jsonify([serialize_connection_user(u, 'mutual') for u in mutual_followers])

# ─────────────────────────────────────────────
# ADMIN
# ─────────────────────────────────────────────
@app.route('/admin-login', methods=['GET', 'POST'])
def admin_login():
    u = current_user()
    if u and u.role == 'admin' and session.get('admin_unlocked') and not admin_session_expired():
        touch_admin_session()
        return redirect(url_for('admin'))

    if request.method == 'POST':
        ip = client_ip()

        if _admin_rate_limited(ip):
            flash('Too many failed attempts. Try again in 15 minutes.', 'error')
            return render_template('admin_login.html'), 429

        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        admin_key = request.form.get('admin_key', '').strip()

        user = User.query.filter_by(email=email, role='admin').first()
        if not user or not check_password_hash(user.password_hash, password):
            _admin_record_fail(ip)
            flash('Invalid admin email or password', 'error')
            return render_template('admin_login.html')

        expected_key = str(app.config.get('ADMIN_KEY') or '')
        if not expected_key or not hmac.compare_digest(
                admin_key.encode('utf-8'), expected_key.encode('utf-8')):
            _admin_record_fail(ip)
            flash('Invalid admin key', 'error')
            return render_template('admin_login.html')

        _admin_clear_fails(ip)
        session['user_id'] = user.id
        session['admin_unlocked'] = True
        session.permanent = True
        touch_admin_session()
        log_admin_action('admin_login')
        flash('Admin unlocked', 'success')
        return redirect(url_for('admin'))

    return render_template('admin_login.html')

def admin_view():
    u = current_user()
    if not u or u.role != 'admin':
        return redirect(url_for('admin_login'))
    if not session.get('admin_unlocked') or admin_session_expired():
        session.pop('admin_unlocked', None)
        session.pop('admin_last_seen', None)
        return redirect(url_for('admin_login'))

    touch_admin_session()

    pending = (StudentVerification.query
               .filter_by(status='pending')
               .order_by(StudentVerification.submitted_at.asc())
               .all())
    recent = (StudentVerification.query
              .filter(StudentVerification.status != 'pending')
              .order_by(StudentVerification.reviewed_at.desc())
              .limit(20).all())

    pending_videos = (VideoPost.query
                      .filter(VideoPost.moderation_status == 'flagged')
                      .count())
    pending_pq     = (PastQuestion.query
                      .filter_by(approved=False)
                      .count())
    pending_ads    = (AdPayment.query
                      .filter_by(status='pending')
                      .count())

    recent_reports = (UserReport.query
                      .order_by(UserReport.created_at.desc())
                      .limit(30).all())
    pending_reports_count = (UserReport.query
                             .filter_by(status='pending')
                             .count())

    return render_template(
        'admin.html',
        pending=pending, recent=recent,
        pending_videos=pending_videos,
        pending_pq=pending_pq,
        pending_ads=pending_ads,
        recent_reports=recent_reports,
        pending_reports_count=pending_reports_count,
    )

app.add_url_rule(app.config['ADMIN_PATH'], 'admin', admin_view)

@app.route(app.config['ADMIN_PATH'] + '/reports/<int:rid>/<action>', methods=['POST'])
def admin_report_action(rid, action):
    g = _admin_guard()
    if g: return g

    if action not in ('reviewed', 'dismissed'):
        abort(400)

    r = UserReport.query.get_or_404(rid)
    r.status = action
    db.session.commit()
    log_admin_action(f'report_{action}', target_user_id=r.reported_id, detail=f'report {rid}')
    flash(f'Report marked {action}', 'success')
    return redirect(url_for('admin'))

@app.route(app.config['ADMIN_PATH'] + '/lock')
def admin_lock():
    session.pop('admin_unlocked', None)
    session.pop('admin_last_seen', None)
    flash('Admin locked', 'success')
    return redirect(url_for('admin_login'))

@app.route(app.config['ADMIN_PATH'] + '/approve/<int:vid>', methods=['POST'])
def admin_approve(vid):
    g = _admin_guard()
    if g: return g
    u = current_user()

    v = StudentVerification.query.get_or_404(vid)
    v.status = 'approved'
    v.rejection_reason = None
    v.reviewed_at = datetime.utcnow()
    v.reviewed_by = u.id
    v.user.verification_status = 'verified'
    v_school = _resolve_school(v.user, v)[:150]
    if v_school and hasattr(v.user, 'school'):
        v.user.school = v_school
    db.session.commit()

    log_admin_action('approve', target_user_id=v.user_id, detail=v.matric_no)
    flash(f'{v.user.full_name} approved', 'success')
    return redirect(url_for('admin'))

@app.route(app.config['ADMIN_PATH'] + '/reject/<int:vid>', methods=['POST'])
def admin_reject(vid):
    g = _admin_guard()
    if g: return g
    u = current_user()

    reason = request.form.get('reason', '').strip() or 'Document could not be verified'
    v = StudentVerification.query.get_or_404(vid)
    v.status = 'rejected'
    v.rejection_reason = reason
    v.reviewed_at = datetime.utcnow()
    v.reviewed_by = u.id
    v.user.verification_status = 'rejected'
    db.session.commit()

    log_admin_action('reject', target_user_id=v.user_id, detail=reason)
    flash(f'{v.user.full_name} rejected', 'success')
    return redirect(url_for('admin'))

@app.route(app.config['ADMIN_PATH'] + '/past-questions')
def admin_past_questions():
    g = _admin_guard()
    if g: return g

    pending = (PastQuestion.query.filter_by(approved=False)
               .order_by(PastQuestion.created_at.asc()).all())
    recent  = (PastQuestion.query.filter_by(approved=True)
               .order_by(PastQuestion.created_at.desc()).limit(30).all())
    return render_template('admin_past_questions.html',
                           pending=pending, recent=recent)


@app.route(app.config['ADMIN_PATH'] + '/past-questions/<int:pqid>/approve', methods=['POST'])
def admin_pq_approve(pqid):
    g = _admin_guard()
    if g: return g

    pq = PastQuestion.query.get_or_404(pqid)
    pq.approved = True
    pq.reject_reason = None
    db.session.commit()
    log_admin_action('pq_approve', target_user_id=pq.uploader_id, detail=pq.course_code)
    flash(f'Approved {pq.course_code} ({pq.year})', 'success')
    return redirect(url_for('admin_past_questions'))


@app.route(app.config['ADMIN_PATH'] + '/past-questions/<int:pqid>/reject', methods=['POST'])
def admin_pq_reject(pqid):
    g = _admin_guard()
    if g: return g

    pq = PastQuestion.query.get_or_404(pqid)
    reason = (request.form.get('reason') or '').strip() or 'Rejected'
    code, uploader_id = pq.course_code, pq.uploader_id
    delete_upload(pq.file_path)
    db.session.delete(pq)
    db.session.commit()
    log_admin_action('pq_reject', target_user_id=uploader_id, detail=reason)
    flash(f'Rejected {code}', 'success')
    return redirect(url_for('admin_past_questions'))

@app.route(app.config['ADMIN_PATH'] + '/log')
def admin_log_view():
    g = _admin_guard()
    if g: return g
    logs = AdminAction.query.order_by(AdminAction.created_at.desc()).limit(200).all()
    return render_template('admin_log.html', logs=logs)

@app.route(app.config['ADMIN_PATH'] + '/videos')
def admin_videos():
    g = _admin_guard()
    if g: return g
    flagged = (VideoPost.query
               .filter(VideoPost.moderation_status == 'flagged')
               .order_by(VideoPost.created_at.asc()).all())
    reported = (VideoPost.query
                .filter(VideoPost.report_count >= 3, VideoPost.is_hidden == True)
                .order_by(VideoPost.report_count.desc()).all())
    return render_template('admin_videos.html',
                           flagged=flagged, reported=reported)


@app.route(app.config['ADMIN_PATH'] + '/videos/<int:vid>/approve', methods=['POST'])
def admin_video_approve(vid):
    g = _admin_guard()
    if g: return g
    v = VideoPost.query.get_or_404(vid)
    v.is_hidden = False
    v.moderation_status = 'approved'
    db.session.commit()
    log_admin_action('video_approve', target_user_id=v.user_id, detail=str(v.id))
    flash('Video approved', 'success')
    return redirect(url_for('admin_videos'))


@app.route(app.config['ADMIN_PATH'] + '/videos/<int:vid>/delete', methods=['POST'])
def admin_video_delete(vid):
    g = _admin_guard()
    if g: return g
    v = VideoPost.query.get_or_404(vid)
    owner_id = v.user_id
    if v.cloudinary_id:
        try:
            cloudinary.uploader.destroy(v.cloudinary_id, resource_type='video')
        except Exception:
            pass
    db.session.delete(v)
    db.session.commit()
    log_admin_action('video_delete', target_user_id=owner_id, detail=str(vid))
    flash('Video deleted', 'success')
    return redirect(url_for('admin_videos'))

# ─────────────────────────────────────────────
# WEBSOCKET
# ─────────────────────────────────────────────
@socketio.on('connect')
def ws_connect():
    u = current_user()
    if not u:
        return False

    sid = request.sid
    with _online_lock:
        was_online = bool(_online_users.get(u.id))
        _online_users.setdefault(u.id, set()).add(sid)

    join_room(f'user_{u.id}')
    print(f'[WS] connect: user={u.id} ({"re" if was_online else "new"})')

    if not was_online:
        for m in ChatMember.query.filter_by(user_id=u.id).all():
            emit('presence',
                 {'user_id': u.id, 'online': True},
                 to=f'room_{m.room_id}')

@socketio.on('disconnect')
def ws_disconnect():
    u = current_user()
    if not u:
        return

    sid = request.sid
    now_offline = False
    with _online_lock:
        sids = _online_users.get(u.id)
        if sids:
            sids.discard(sid)
            if not sids:
                _online_users.pop(u.id, None)
                now_offline = True

    if now_offline:
        u.last_seen = datetime.utcnow()
        db.session.commit()
        print(f'[WS] disconnect: user={u.id} (offline)')
        for m in ChatMember.query.filter_by(user_id=u.id).all():
            emit('presence',
                 {'user_id': u.id, 'online': False,
                  'last_seen': u.last_seen.isoformat()},
                 to=f'room_{m.room_id}')

@socketio.on('join')
def ws_join(data):
    rid = (data or {}).get('room_id')
    if not rid: return
    u = current_user()
    if not u or (u.role != 'admin' and u.verification_status != 'verified'):
        return
    if not ChatMember.query.filter_by(room_id=rid, user_id=u.id).first():
        return

    room = db.session.get(ChatRoom, rid)
    if not room or _dm_blocked_for(room, u.id):
        return
    join_room(f'room_{rid}')

@socketio.on('leave')
def ws_leave(data):
    rid = (data or {}).get('room_id')
    if rid: leave_room(f'room_{rid}')

@socketio.on('message')
def ws_message(data):
    data = data or {}
    rid = data.get('room_id')
    content = (data.get('content') or '').strip()
    u = current_user()
    if not rid or not content or not u:
        return
    if u.role != 'admin' and u.verification_status != 'verified':
        emit('error_message', {'room_id': rid, 'error': 'Verify your student status to chat.'})
        return
    if not ChatMember.query.filter_by(room_id=rid, user_id=u.id).first():
        return

    room = db.session.get(ChatRoom, rid)
    if not room:
        return

    if _dm_blocked_for(room, u.id):
        emit('error_message', {'room_id': rid, 'error': 'This conversation is unavailable.'})
        return

    content = content[:2000]

    if contains_bullying(content):
        _log_blocked(u.id, 'chat-ws', content)
        content = censor(content)

    msg = ChatMessage(room_id=rid, user_id=u.id, content=content)
    db.session.add(msg)
    db.session.commit()

    payload = {
        'room_id': rid,
        'id': msg.id,
        'content': msg.content,
        'user_id': u.id,
        'author': _user_display_name(u),
        'avatar': user_avatar(u),
        'time': msg.created_at.strftime('%I:%M %p'),
        'created_at': msg.created_at.isoformat(),
        'read_at': None,
    }
    emit('message', payload, to=f'room_{rid}')

    unread_by_sender = dict(
        db.session.query(ChatMessage.user_id, func.count(ChatMessage.id))
        .filter(ChatMessage.room_id == rid, ChatMessage.read_at.is_(None))
        .group_by(ChatMessage.user_id)
        .all()
    )
    total_unread = sum(unread_by_sender.values())

    for m in room.members:
        if m.user_id == u.id:
            continue
        unread = total_unread - unread_by_sender.get(m.user_id, 0)
        unread_label = (f'{unread} new message' + ('s' if unread != 1 else '')) if unread > 0 else ''
        emit('room_update',
             {
                 'room_id': rid,
                 'last_message': msg.content[:80],
                 'last_time': time_ago(msg.created_at),
                 'unread': unread,
                 'unread_label': unread_label,
                 'from_user_id': u.id,
                 'from_name': _user_display_name(u),
                 'from_avatar': user_avatar(u),
             },
             to=f'user_{m.user_id}')

@socketio.on('typing')
def ws_typing(data):
    rid = (data or {}).get('room_id')
    u = current_user()
    if not rid or not u or (u.role != 'admin' and u.verification_status != 'verified'):
        return
    if not ChatMember.query.filter_by(room_id=rid, user_id=u.id).first():
        return
    emit('typing',
         {'room_id': rid, 'user_id': u.id, 'name': _user_display_name(u)},
         to=f'room_{rid}', include_self=False)

@socketio.on('stop_typing')
def ws_stop_typing(data):
    rid = (data or {}).get('room_id')
    u = current_user()
    if not rid or not u or (u.role != 'admin' and u.verification_status != 'verified'):
        return
    if not ChatMember.query.filter_by(room_id=rid, user_id=u.id).first():
        return
    emit('stop_typing',
         {'room_id': rid, 'user_id': u.id},
         to=f'room_{rid}', include_self=False)

@socketio.on('read')
def ws_read(data):
    rid = (data or {}).get('room_id')
    u = current_user()
    if not rid or not u or (u.role != 'admin' and u.verification_status != 'verified'):
        return
    if not ChatMember.query.filter_by(room_id=rid, user_id=u.id).first():
        return

    updated = (ChatMessage.query
               .filter(ChatMessage.room_id == rid,
                       ChatMessage.user_id != u.id,
                       ChatMessage.read_at.is_(None))
               .update({'read_at': datetime.utcnow()}, synchronize_session=False))
    db.session.commit()

    if updated:
        emit('read',
             {'room_id': rid, 'user_id': u.id},
             to=f'room_{rid}', include_self=False)
        emit('room_read',
             {'room_id': rid},
             to=f'user_{u.id}')

# ─────────────────────────────────────────────
# DEBUG (admin only)
# ─────────────────────────────────────────────
@app.route('/api/debug/users')
@verified_required
def api_debug_users():
    u = current_user()
    if not u or u.role != 'admin':
        abort(404)
    users = User.query.all()
    return jsonify([{
        'id': u2.id, 'name': u2.full_name, 'nickname': getattr(u2, 'nickname', '') or '',
        'school': _resolve_school(u2),
        'email': u2.email, 'role': u2.role, 'status': u2.verification_status,
        'has_picture': bool(u2.profile_picture_path),
        'whatsapp': getattr(u2, 'whatsapp_number', '') or '',
    } for u2 in users])

@app.route('/api/debug/supabase')
@session_login_required
def debug_supabase():
    u = current_user()
    if not u or u.role != 'admin':
        abort(404)

    result = {
        'env_url_set': bool(SUPABASE_URL),
        'env_key_set': bool(SUPABASE_KEY),
        'bucket_name': SUPABASE_BUCKET,
        'private_bucket_set': bool(SUPABASE_PRIVATE_BUCKET),
    }
    if not SUPABASE_URL or not SUPABASE_KEY:
        result['error'] = 'Supabase not configured (env vars missing)'
        return jsonify(result), 500

    try:
        base = SUPABASE_URL.rstrip('/')
        check_url = f'{base}/storage/v1/bucket/{SUPABASE_BUCKET}'
        res = requests.get(
            check_url,
            headers={'Authorization': f'Bearer {SUPABASE_KEY}'},
            timeout=10,
        )
        result['bucket_status_code'] = res.status_code
        result['bucket_exists'] = (res.status_code == 200)
        if res.status_code >= 400:
            result['error'] = res.text[:200]
    except Exception as e:
        result['error'] = f'{type(e).__name__}: {e}'

    return jsonify(result)

@app.route('/api/debug/cloudinary')
@session_login_required
def debug_cloudinary():
    u = current_user()
    if not u or u.role != 'admin':
        abort(404)

    result = {
        'cloud_name_set': bool(os.environ.get('CLOUDINARY_CLOUD_NAME')),
        'api_key_set': bool(os.environ.get('CLOUDINARY_API_KEY')),
        'api_secret_set': bool(os.environ.get('CLOUDINARY_API_SECRET')),
    }
    if not result['cloud_name_set']:
        result['error'] = 'CLOUDINARY_CLOUD_NAME missing'
        return jsonify(result), 500
    try:
        usage = cloudinary.api.usage()
        result['plan'] = usage.get('plan', 'unknown')
        result['credits_used'] = usage.get('credits', {}).get('used_percent', 0)
    except Exception as e:
        result['error'] = f'{type(e).__name__}: {e}'
    return jsonify(result)

# ─────────────────────────────────────────────
# INIT — non-blocking, background thread
# ─────────────────────────────────────────────
def _ensure_admin():
    """Create or update the admin user. Called once after DB is ready."""
    admin_email = (os.environ.get('ADMIN_EMAIL') or '').strip().lower()
    admin_pass = os.environ.get('ADMIN_PASSWORD') or ''

    if not admin_email or not admin_pass:
        print('⚠ ADMIN_EMAIL / ADMIN_PASSWORD not set — skipping admin bootstrap')
        return

    existing = User.query.filter_by(email=admin_email).first()
    if existing:
        if existing.role != 'admin':
            existing.role = 'admin'
            existing.verification_status = 'verified'
            db.session.commit()
        print(f'✓ Admin exists: {admin_email}')
    else:
        other_admin = User.query.filter_by(role='admin').first()
        if other_admin:
            other_admin.email = admin_email
            other_admin.password_hash = generate_password_hash(admin_pass)
            db.session.commit()
            print(f'✓ Admin credentials updated: {admin_email}')
        else:
            db.session.add(User(
                full_name='KAMUPUS Admin', email=admin_email, phone='',
                password_hash=generate_password_hash(admin_pass),
                role='admin', verification_status='verified', avatar_seed='admin'
            ))
            db.session.commit()
            print(f'✓ Admin created: {admin_email}')


def _init_db():
    """Runs in a background thread so gunicorn worker startup never blocks."""
    with app.app_context():
        for attempt in range(20):
            try:
                db.create_all()

                from sqlalchemy import inspect
                insp = inspect(db.engine)
                tables = set(insp.get_table_names())
                wanted = {
                    'users': {
                        'nickname':                'VARCHAR(60)',
                        'school':                  'VARCHAR(150)',
                        'whatsapp_number':         'VARCHAR(20)',
                        'bio':                     'VARCHAR(200)',
                        'subaccount_code':         'VARCHAR(50)',
                        'paystack_recipient_code': 'VARCHAR(50)',
                        'last_seen':               'TIMESTAMP',
                        'email_verified':          'BOOLEAN',
                        'last_digest_sent_at':     'TIMESTAMP',
                    },
                    'chat_messages': {
                        'read_at':                 'TIMESTAMP',
                    },
                    'posts': {
                        'views':                   'INTEGER DEFAULT 0',
                        'reposts_count':           'INTEGER DEFAULT 0',
                    },
                    'video_posts': {
                        'reposts_count':           'INTEGER DEFAULT 0',
                        'cloudinary_id':           'VARCHAR(200)',
                        'moderation_score':        'FLOAT',
                    },
                    'comments': {
                        'parent_id':               'INTEGER',
                    },
                    'video_comments': {
                        'parent_id':               'INTEGER',
                    },
                    'student_verifications': {
                        'school':                  'VARCHAR(150)',
                        'ai_screening':            'TEXT',
                    },
                }
                with db.engine.begin() as conn:
                    for table, cols in wanted.items():
                        if table not in tables:
                            continue
                        have = {c['name'] for c in insp.get_columns(table)}
                        for col, typ in cols.items():
                            if col not in have:
                                try:
                                    conn.execute(text(
                                        f'ALTER TABLE "{table}" ADD COLUMN "{col}" {typ}'
                                    ))
                                    print(f'✓ auto-migrate: {table}.{col}')
                                except Exception as e:
                                    print(f'⚠ auto-migrate {table}.{col}: {e}')

                _ensure_admin()
                print(f'✓ DB ready (attempt {attempt + 1})')
                return
            except Exception as e:
                print(f'⚠ DB init attempt {attempt + 1} failed: {e}')
                time.sleep(3)
        print('❌ DB never came up after 20 attempts — app will serve 500s')


threading.Thread(target=_init_db, daemon=True).start()

@app.errorhandler(RequestEntityTooLarge)
def handle_413(e):
    return jsonify({
        'error': 'File too large — maximum is 50 MB for videos, 20 MB for images'
    }), 413


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug = IS_DEV

    print('=' * 60)
    print(f'  LOCAL URL  : http://localhost:{port}')
    print(f'  ADMIN LOGIN: http://localhost:{port}/admin-login')
    print(f'  FLW READY  : {"YES" if FLW_SECRET_KEY else "NO"}')
    print(f'  SUPABASE   : {"YES" if (SUPABASE_URL and SUPABASE_KEY) else "NO"}')
    print(f'  PRIVATE BKT: {"YES" if SUPABASE_PRIVATE_BUCKET else "NO"}')
    print(f'  CLOUDINARY : {"YES" if os.environ.get("CLOUDINARY_CLOUD_NAME") else "NO"}')
    print('=' * 60)

    import platform
    if platform.system() == 'Windows':
        print('⚙  Windows detected — using threading backend for local dev', flush=True)
        from flask_socketio import SocketIO as _SIO
        _local_sio = _SIO(app, cors_allowed_origins=ALLOWED_ORIGINS,
                          async_mode='threading',
                          ping_interval=25, ping_timeout=60)
        for event in list(socketio.server.handlers.keys()):
            for handler in socketio.server.handlers[event]:
                _local_sio.on_event(event, handler)
        _local_sio.run(app, debug=debug, host='0.0.0.0', port=port,
                       allow_unsafe_werkzeug=True)
    else:
        socketio.run(app, debug=debug, host='0.0.0.0', port=port,
                     allow_unsafe_werkzeug=True)