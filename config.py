"""Application configuration, read from environment variables (see .env.example)."""
import os
import secrets
from datetime import timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _bool(name, default=False):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ('1', 'true', 'yes', 'on')


def _load_secret_key(instance_dir):
    """Use SECRET_KEY from the environment, else a key persisted in instance/ so sessions survive restarts
    and are shared by every worker process."""
    key = os.environ.get('SECRET_KEY')
    if key:
        return key
    os.makedirs(instance_dir, exist_ok=True)
    path = os.path.join(instance_dir, 'secret.key')
    if not os.path.exists(path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


ON_RAILWAY = bool(os.environ.get('RAILWAY_ENVIRONMENT') or os.environ.get('RAILWAY_PROJECT_ID'))


class Config:
    # On Railway the app defaults to production even if APP_ENV is not set.
    ENV = os.environ.get('APP_ENV', 'production' if ON_RAILWAY else 'development').lower()
    PRODUCTION = ENV == 'production'
    ON_RAILWAY = ON_RAILWAY
    # A mounted Railway volume takes precedence so the database survives redeploys.
    INSTANCE_DIR = (os.environ.get('RAILWAY_VOLUME_MOUNT_PATH') or os.environ.get('INSTANCE_DIR')
                    or os.path.join(BASE_DIR, 'instance'))
    DATABASE = os.environ.get('DATABASE_PATH', os.path.join(INSTANCE_DIR, 'plagiarism.sqlite'))
    DATA_DIR = os.path.join(BASE_DIR, 'data')

    MAX_UPLOAD_MB = int(os.environ.get('MAX_UPLOAD_MB', '10'))
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024
    MAX_DOCUMENT_CHARS = int(os.environ.get('MAX_DOCUMENT_CHARS', '300000'))
    MAX_SUBMISSIONS_COMPARED = int(os.environ.get('MAX_SUBMISSIONS_COMPARED', '500'))

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _bool('SESSION_COOKIE_SECURE', PRODUCTION)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=int(os.environ.get('SESSION_HOURS', '8')))

    TRUST_PROXY = _bool('TRUST_PROXY', PRODUCTION)
    SEED_DEMO_USERS = _bool('SEED_DEMO_USERS', not PRODUCTION)
    SEED_REPOSITORY = _bool('SEED_REPOSITORY', True)
    ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME')
    ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD')
    ADMIN_EMAIL = os.environ.get('ADMIN_EMAIL')

    LOGIN_MAX_FAILURES = int(os.environ.get('LOGIN_MAX_FAILURES', '5'))
    LOGIN_LOCKOUT_MINUTES = int(os.environ.get('LOGIN_LOCKOUT_MINUTES', '15'))
    LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO')
    # Static assets are cache-busted with ?v=<version>, so browsers may keep them for a week.
    SEND_FILE_MAX_AGE_DEFAULT = 7 * 24 * 3600 if PRODUCTION else 0

    def __init__(self):
        self.SECRET_KEY = _load_secret_key(self.INSTANCE_DIR)
