"""CSRF protection, authentication helpers, role checks and HTTP security headers."""
import hmac
import secrets
from functools import wraps

from flask import abort, current_app, flash, g, redirect, request, session, url_for

from .db import execute, query, utcnow

CSRF_EXEMPT = {'static', 'main.healthz', 'main.service_worker'}


def csrf_token():
    if 'csrf' not in session:
        session['csrf'] = secrets.token_urlsafe(32)
    return session['csrf']


def check_csrf():
    if request.method in ('GET', 'HEAD', 'OPTIONS') or request.endpoint in CSRF_EXEMPT:
        return
    sent = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token') or ''
    if not session.get('csrf') or not hmac.compare_digest(sent, session['csrf']):
        abort(400, description='Your session expired or the form was submitted twice. Please try again.')


def load_user():
    g.user = None
    uid = session.get('uid')
    if uid:
        u = query('SELECT u.user_id, u.full_name, u.username, u.email, u.is_active, r.role_name AS role '
                  'FROM users u JOIN roles r USING(role_id) WHERE u.user_id=?', (uid,), one=True)
        if u and u['is_active']:
            g.user = u
        else:
            session.clear()


def login_user(user):
    csrf = session.get('csrf')
    session.clear()
    session.permanent = True
    session['uid'] = user['user_id']
    session['csrf'] = csrf or secrets.token_urlsafe(32)
    execute('UPDATE users SET last_login_at=? WHERE user_id=?', (utcnow(), user['user_id']))


def login_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        if g.user is None:
            return redirect(url_for('auth.login', next=request.full_path if request.method == 'GET' else None))
        return view(*a, **kw)
    return wrapper


def roles_required(*roles):
    def deco(view):
        @wraps(view)
        @login_required
        def wrapper(*a, **kw):
            if g.user['role'] not in roles:
                abort(403)
            return view(*a, **kw)
        return wrapper
    return deco


def is_staff():
    return g.user is not None and g.user['role'] in ('Administrator', 'Lecturer')


def is_admin():
    return g.user is not None and g.user['role'] == 'Administrator'


def audit(action, user_id=None):
    execute('INSERT INTO activity_logs(user_id, action, created_at, ip_address) VALUES(?,?,?,?)',
            (user_id if user_id is not None else (g.user['user_id'] if g.get('user') else None),
             action[:500], utcnow(), request.remote_addr))


def safe_next(target):
    """Only allow relative redirects back into the app."""
    if target and target.startswith('/') and not target.startswith('//') and '\\' not in target:
        return target
    return None


def set_security_headers(resp):
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'DENY')
    resp.headers.setdefault('Referrer-Policy', 'same-origin')
    resp.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    resp.headers.setdefault(
        'Content-Security-Policy',
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
    if current_app.config.get('SESSION_COOKIE_SECURE'):
        resp.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    if g.get('user') is not None and resp.mimetype == 'text/html':
        resp.headers.setdefault('Cache-Control', 'no-store')
    return resp


def flash_error(msg):
    flash(msg, 'error')
