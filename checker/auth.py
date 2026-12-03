"""Authentication: sign in (with lockout), self-registration and sign out."""
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from .db import ROLE_IDS, create_user, execute, get_db, get_setting, query, scalar, utcnow
from .security import audit, flash_error, login_user, safe_next

bp = Blueprint('auth', __name__)

USERNAME_RE = re.compile(r'^[A-Za-z0-9_.-]{3,30}$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def password_problem(pw):
    if len(pw) < 8:
        return 'Password must be at least 8 characters.'
    if not re.search(r'[A-Za-z]', pw) or not re.search(r'\d', pw):
        return 'Password must contain at least one letter and one number.'
    return None


def _home_for(user_role):
    return url_for('admin.dashboard') if user_role == 'Administrator' else url_for('main.dashboard')


def _locked_out(username, ip):
    cfg = current_app.config
    since = (datetime.now(timezone.utc) - timedelta(minutes=cfg['LOGIN_LOCKOUT_MINUTES'])).strftime('%Y-%m-%d %H:%M:%S')
    by_user = scalar('SELECT COUNT(*) FROM login_attempts WHERE username=? AND created_at>=?', (username.lower(), since))
    by_ip = scalar('SELECT COUNT(*) FROM login_attempts WHERE ip_address=? AND created_at>=?', (ip, since))
    return by_user >= cfg['LOGIN_MAX_FAILURES'] or by_ip >= cfg['LOGIN_MAX_FAILURES'] * 4


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if g.user:
        return redirect(_home_for(g.user['role']))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        ip = request.remote_addr or ''
        if _locked_out(username, ip):
            flash_error(f'Too many failed attempts. Try again in {current_app.config["LOGIN_LOCKOUT_MINUTES"]} minutes.')
            return render_template('auth/login.html', username=username), 429
        u = query('SELECT u.*, r.role_name FROM users u JOIN roles r USING(role_id) WHERE u.username=? OR u.email=?',
                  (username, username), one=True)
        if u and check_password_hash(u['password'], password):
            if not u['is_active']:
                flash_error('Your account is awaiting approval or has been deactivated. Contact the administrator.')
                return render_template('auth/login.html', username=username), 403
            execute('DELETE FROM login_attempts WHERE username=?', (username.lower(),))
            login_user(u)
            audit('Signed in', u['user_id'])
            return redirect(safe_next(request.args.get('next')) or _home_for(u['role_name']))
        execute('INSERT INTO login_attempts(username, ip_address, created_at) VALUES(?,?,?)',
                (username.lower(), ip, utcnow()))
        audit(f'Failed sign-in for "{username[:60]}"', u['user_id'] if u else None)
        flash_error('Invalid username or password.')
        return render_template('auth/login.html', username=username), 401
    return render_template('auth/login.html', username='',
                           show_demo=current_app.config['SEED_DEMO_USERS'] and not current_app.config['PRODUCTION'])


@bp.route('/register', methods=['GET', 'POST'])
def register():
    if get_setting('allow_registration') != '1':
        flash_error('Self-registration is disabled. Ask the administrator to create an account for you.')
        return redirect(url_for('auth.login'))
    if g.user:
        return redirect(_home_for(g.user['role']))
    form = request.form
    if request.method == 'POST':
        full_name = form.get('full_name', '').strip()
        username = form.get('username', '').strip()
        email = form.get('email', '').strip().lower()
        password = form.get('password', '')
        role = 'Lecturer' if form.get('role') == 'Lecturer' else 'Student'
        error = None
        if not full_name or len(full_name) > 120:
            error = 'Enter your full name.'
        elif not USERNAME_RE.match(username):
            error = 'Username must be 3–30 characters: letters, numbers, dot, dash or underscore.'
        elif not EMAIL_RE.match(email):
            error = 'Enter a valid email address.'
        elif password != form.get('password2', ''):
            error = 'The passwords do not match.'
        else:
            error = password_problem(password)
        if not error and scalar('SELECT 1 FROM users WHERE username=? OR email=?', (username, email)):
            error = 'That username or email is already registered.'
        if error:
            flash_error(error)
            return render_template('auth/register.html', form=form), 400
        # Lecturers can see every student's reports, so their accounts need administrator approval.
        active = role == 'Student'
        try:
            conn = get_db()
            uid = create_user(conn, full_name, username, email, password, ROLE_IDS[role], active=active)
            conn.commit()
        except sqlite3.IntegrityError:
            flash_error('That username or email is already registered.')
            return render_template('auth/register.html', form=form), 400
        audit(f'Registered as {role}' + ('' if active else ' (pending approval)'), uid)
        if active:
            flash('Account created. You can now sign in.', 'success')
        else:
            flash('Account created. A lecturer account must be approved by the administrator before you can sign in.',
                  'info')
        return redirect(url_for('auth.login'))
    return render_template('auth/register.html', form={})


@bp.route('/logout', methods=['POST'])
def logout():
    if g.user:
        audit('Signed out')
    session.clear()
    flash('You have been signed out.', 'info')
    return redirect(url_for('auth.login'))
