import os
from datetime import timedelta

try:
    from dotenv import load_dotenv
    load_dotenv(override=False)
except ImportError:
    print('python-dotenv not installed - run: pip install python-dotenv')

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def env_or(key, default):
    """Return env var if set and non-empty, else default."""
    val = os.environ.get(key)
    return val if (val is not None and val.strip() != '') else default


def env_int(key, default, min_val=None):
    """Safely parse an integer environment variable with optional lower bound."""
    raw = os.environ.get(key)
    if raw is None or raw.strip() == '':
        return default
    try:
        parsed = int(raw.strip())
    except ValueError:
        return default
    if min_val is not None and parsed < min_val:
        return default
    return parsed


def env_bool(key, default=False):
    """Safely parse a boolean environment variable."""
    raw = os.environ.get(key)
    if raw is None or raw.strip() == '':
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def normalize_db_url(url):
    """
    Rewrite Railway/Heroku-style postgres:// to postgresql:// so SQLAlchemy
    accepts it. Do NOT force a driver suffix - let SQLAlchemy use psycopg2
    (the default for postgresql://).
    """
    if not url:
        return url
    url = url.strip()
    if url.startswith('postgres://'):
        return 'postgresql://' + url[len('postgres://'):]
    return url


class Config:
    SECRET_KEY = env_or('SECRET_KEY', 'fundar-dev-secret-change-in-prod')

    # ── Database ──
    db_url = normalize_db_url(env_or('DATABASE_URL', ''))
    if db_url:
        SQLALCHEMY_DATABASE_URI = db_url
    else:
        SQLALCHEMY_DATABASE_URI = 'sqlite:///' + os.path.join(BASE_DIR, 'fundar.db')

    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # ── Connection pool ──
    # pool_pre_ping + pool_recycle handle idle disconnects.
    # connect_args sends TCP keepalives so the server *sees* the connection
    # as alive and doesn't close it mid-idle. This is what fixes
    # "SSL SYSCALL error: EOF detected" on Neon / Supabase / RDS.
    # Only applied for PostgreSQL — SQLite doesn't accept these args.
    if (SQLALCHEMY_DATABASE_URI or '').startswith('postgresql'):
        SQLALCHEMY_ENGINE_OPTIONS = {
            'pool_pre_ping': True,
            'pool_recycle': 300,
            'connect_args': {
                'keepalives': 1,
                'keepalives_idle': 30,
                'keepalives_interval': 5,
                'keepalives_count': 5,
                'connect_timeout': 10,
                'sslmode': env_or('DB_SSLMODE', 'require'),
            },
        }
    else:
        SQLALCHEMY_ENGINE_OPTIONS = {
            'pool_pre_ping': True,
            'pool_recycle': 300,
        }

    # ── Uploads ──
    UPLOAD_FOLDER = env_or('UPLOAD_FOLDER', os.path.join(BASE_DIR, 'uploads'))

    # Must be > 50 MB (video cap) + buffer for multipart overhead.
    MAX_CONTENT_LENGTH = env_int('MAX_CONTENT_LENGTH', 60 * 1024 * 1024, min_val=1)
    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp', 'pdf'}

    # ── Admin ──
    ADMIN_PATH = env_or('ADMIN_PATH', '/admin')
    ADMIN_KEY = env_or('ADMIN_KEY', 'kamupus-admin-2026')
    ADMIN_SESSION_MINUTES = env_int('ADMIN_SESSION_MINUTES', 30, min_val=1)

    # ── Sessions ──
    _app_base_url_raw = env_or('APP_BASE_URL', '').rstrip('/')
    _default_cookie_secure = _app_base_url_raw.startswith('https://')
    PERMANENT_SESSION_LIFETIME = timedelta(days=env_int('SESSION_DAYS', 365, min_val=1))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = env_or('SESSION_COOKIE_SAMESITE', 'Lax')
    SESSION_COOKIE_SECURE = env_bool('SESSION_COOKIE_SECURE', default=_default_cookie_secure)

    # ── Password reset ──
    PASSWORD_RESET_TOKEN_MINUTES = env_int('PASSWORD_RESET_TOKEN_MINUTES', 30, min_val=1)
    PASSWORD_RESET_RATE_LIMIT_MINUTES = env_int('PASSWORD_RESET_RATE_LIMIT_MINUTES', 5, min_val=0)
    APP_BASE_URL = _app_base_url_raw

    # ── Resend & SMTP ──
    RESEND_API_KEY = env_or('RESEND_API_KEY', '')
    RESEND_FROM = env_or('RESEND_FROM', '')
    SMTP_HOST = env_or('SMTP_HOST', '')
    SMTP_PORT = env_int('SMTP_PORT', 587, min_val=1)
    SMTP_USER = env_or('SMTP_USER', '')
    SMTP_PASSWORD = env_or('SMTP_PASSWORD', '').replace(' ', '')
    SMTP_FROM = env_or('SMTP_FROM', 'no-reply@kamupus.com')
    SMTP_USE_TLS = env_bool('SMTP_USE_TLS', default=True)

    # ── Signup email OTP ──
    EMAIL_OTP_TTL_MINUTES = env_int('EMAIL_OTP_TTL_MINUTES', 10, min_val=1)
    EMAIL_OTP_RESEND_SECONDS = env_int('EMAIL_OTP_RESEND_SECONDS', 60, min_val=0)

    # ── Weekly digest ──
    DIGEST_INTERVAL_DAYS = env_int('DIGEST_INTERVAL_DAYS', 7, min_val=1)
    DIGEST_CRON_SECRET = env_or('DIGEST_CRON_SECRET', '')  # required; if empty /internal/send-digest returns 503
    DIGEST_MAX_POSTS = env_int('DIGEST_MAX_POSTS', 5, min_val=1)
    DIGEST_MAX_EVENTS = env_int('DIGEST_MAX_EVENTS', 5, min_val=1)

    # ── L1 AI screening (Gemini) ──
    GEMINI_API_KEY = env_or('GEMINI_API_KEY', '')  # if empty, bot silently skips
    AI_VERIFY_MODEL = env_or('AI_VERIFY_MODEL', 'gemini-2.5-flash')