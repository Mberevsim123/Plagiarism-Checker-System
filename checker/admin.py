"""Administrator pages: dashboard, users, repository, activity logs, settings and evaluation results."""
import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, send_from_directory, url_for
from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename

from .auth import EMAIL_RE, USERNAME_RE, password_problem
from .db import ROLE_IDS, ROLES, create_user, execute, get_db, get_settings, query, scalar
from .pagination import like, paginate
from .security import audit, flash_error, roles_required
from .services import ExtractionError, extract_text, index, normalise_text, store_document, validate_document_text

bp = Blueprint('admin', __name__, url_prefix='/admin')
admin_only = roles_required('Administrator')


@bp.route('')
@bp.route('/')
@admin_only
def dashboard():
    c = lambda sql, a=(): scalar(sql, a) or 0  # noqa: E731
    kpi = dict(
        users=c('SELECT COUNT(*) FROM users'),
        pending=c('SELECT COUNT(*) FROM users WHERE is_active=0'),
        repo=c('SELECT COUNT(*) FROM documents WHERE is_repository=1'),
        submissions=c('SELECT COUNT(*) FROM documents WHERE is_repository=0'),
        reports=c('SELECT COUNT(*) FROM similarity_reports'),
        suspected=c("SELECT COUNT(*) FROM similarity_reports WHERE verdict='Plagiarism suspected'"),
        avg=scalar('SELECT AVG(overall_score) FROM similarity_reports') or 0,
    )
    verdicts = {r['verdict']: r['n'] for r in query('SELECT verdict, COUNT(*) n FROM similarity_reports GROUP BY verdict')}
    today = datetime.now(timezone.utc).date()
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    per_day = {r['d']: r['n'] for r in query(
        'SELECT substr(created_at,1,10) d, COUNT(*) n FROM similarity_reports WHERE created_at>=? GROUP BY d',
        (days[0].isoformat(),))}
    trend = [dict(day=d, n=per_day.get(d.isoformat(), 0)) for d in days]
    index.ensure()
    return render_template(
        'admin/dashboard.html', kpi=kpi, verdicts=verdicts, trend=trend, trend_max=max([t['n'] for t in trend] + [1]),
        index_status=index.status(),
        recent=query('SELECT r.*, d.title, u.full_name FROM similarity_reports r JOIN documents d USING(document_id) '
                     'LEFT JOIN users u ON u.user_id=r.user_id ORDER BY r.report_id DESC LIMIT 6'),
        activity=query('SELECT l.*, u.full_name FROM activity_logs l LEFT JOIN users u USING(user_id) '
                       'ORDER BY l.log_id DESC LIMIT 8'))


# ---------------------------------------------------------------- users
def _active_admins(excluding=None):
    return scalar('SELECT COUNT(*) FROM users WHERE role_id=1 AND is_active=1 AND user_id<>?', (excluding or -1,))


@bp.route('/users', methods=['GET', 'POST'])
@admin_only
def users():
    if request.method == 'POST':
        _user_action(request.form)
        return redirect(request.full_path if request.args else url_for('admin.users'))
    where, args = [], []
    q, role, status = request.args.get('q', '').strip(), request.args.get('role', ''), request.args.get('status', '')
    if q:
        where.append("(u.full_name LIKE ? ESCAPE '\\' OR u.username LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\')")
        args += [like(q)] * 3
    if role in ROLE_IDS:
        where.append('u.role_id=?')
        args.append(ROLE_IDS[role])
    if status in ('active', 'inactive'):
        where.append('u.is_active=?')
        args.append(1 if status == 'active' else 0)
    sql = ('SELECT u.*, r.role_name, (SELECT COUNT(*) FROM similarity_reports s WHERE s.user_id=u.user_id) reports '
           'FROM users u JOIN roles r USING(role_id)' + (' WHERE ' + ' AND '.join(where) if where else '') +
           ' ORDER BY u.is_active ASC, u.user_id DESC')
    return render_template('admin/users.html', page=paginate(sql, args), q=q, role=role, status=status, roles=ROLES)


def _user_action(f):
    action = f.get('action')
    me = g.user['user_id']
    if action == 'create':
        name, username = f.get('full_name', '').strip(), f.get('username', '').strip()
        email, pw, role = f.get('email', '').strip().lower(), f.get('password', ''), f.get('role', 'Student')
        error = None
        if not name:
            error = 'Enter a full name.'
        elif not USERNAME_RE.match(username):
            error = 'Username must be 3–30 characters: letters, numbers, dot, dash or underscore.'
        elif email and not EMAIL_RE.match(email):
            error = 'Enter a valid email address.'
        elif role not in ROLE_IDS:
            error = 'Choose a valid role.'
        else:
            error = password_problem(pw)
        if not error and scalar("SELECT 1 FROM users WHERE username=? OR (?<>'' AND email=?)", (username, email, email)):
            error = 'That username or email is already registered.'
        if error:
            return flash_error(error)
        try:
            conn = get_db()
            uid = create_user(conn, name, username, email or None, pw, ROLE_IDS[role])
            conn.commit()
        except sqlite3.IntegrityError:
            return flash_error('That username is already registered.')
        audit(f'Created {role} account "{username}" (#{uid})')
        return flash(f'Account "{username}" created.', 'success')

    try:
        uid = int(f.get('id', ''))
    except ValueError:
        return flash_error('Unknown user.')
    u = query('SELECT u.*, r.role_name FROM users u JOIN roles r USING(role_id) WHERE user_id=?', (uid,), one=True)
    if not u:
        return flash_error('That user no longer exists.')
    last_admin = u['role_name'] == 'Administrator' and u['is_active'] and not _active_admins(excluding=uid)

    if action == 'role':
        new = f.get('role')
        if new not in ROLE_IDS:
            return flash_error('Choose a valid role.')
        if uid == me:
            return flash_error('You cannot change your own role.')
        if last_admin and new != 'Administrator':
            return flash_error('At least one active administrator is required.')
        execute('UPDATE users SET role_id=? WHERE user_id=?', (ROLE_IDS[new], uid))
        audit(f'Changed role of "{u["username"]}" to {new}')
        flash(f'{u["full_name"]} is now a {new}.', 'success')
    elif action in ('activate', 'deactivate'):
        if uid == me:
            return flash_error('You cannot deactivate your own account.')
        if action == 'deactivate' and last_admin:
            return flash_error('At least one active administrator is required.')
        execute('UPDATE users SET is_active=? WHERE user_id=?', (int(action == 'activate'), uid))
        audit(f'{action.title()}d account "{u["username"]}"')
        flash(f'Account "{u["username"]}" {action}d.', 'success')
    elif action == 'reset':
        temp = secrets.token_urlsafe(9)
        execute('UPDATE users SET password=? WHERE user_id=?', (generate_password_hash(temp), uid))
        audit(f'Reset password of "{u["username"]}"')
        flash(f'Temporary password for "{u["username"]}": {temp} — share it securely; it is shown only once.', 'warning')
    elif action == 'delete':
        if uid == me:
            return flash_error('You cannot delete your own account.')
        if last_admin:
            return flash_error('At least one active administrator is required.')
        execute('DELETE FROM users WHERE user_id=?', (uid,))
        audit(f'Deleted account "{u["username"]}"')
        flash(f'Account "{u["username"]}" deleted. Their reports are kept.', 'success')
    else:
        flash_error('Unknown action.')


# ---------------------------------------------------------------- repository
@bp.route('/repository', methods=['GET', 'POST'])
@admin_only
def repository():
    tab = request.args.get('tab', 'repository')
    if request.method == 'POST':
        _repository_action(request.form)
        return redirect(url_for('admin.repository', tab=tab, q=request.args.get('q') or None,
                                page=request.args.get('page') or None))
    q = request.args.get('q', '').strip()
    is_repo = 0 if tab == 'submissions' else 1
    where, args = ['d.is_repository=?'], [is_repo]
    if q:
        where.append("(d.title LIKE ? ESCAPE '\\' OR d.file_name LIKE ? ESCAPE '\\' OR u.full_name LIKE ? ESCAPE '\\')")
        args += [like(q)] * 3
    sql = ('SELECT d.document_id, d.title, d.file_name, d.uploaded_at, d.word_count, d.user_id, u.full_name, '
           '(SELECT COUNT(*) FROM similarity_reports s WHERE s.document_id=d.document_id) reports '
           'FROM documents d LEFT JOIN users u USING(user_id) WHERE ' + ' AND '.join(where) + ' ORDER BY d.document_id DESC')
    counts = dict(repository=scalar('SELECT COUNT(*) FROM documents WHERE is_repository=1'),
                  submissions=scalar('SELECT COUNT(*) FROM documents WHERE is_repository=0'))
    index.ensure()
    return render_template('admin/repository.html', page=paginate(sql, args), q=q, tab=tab if is_repo == 0 else 'repository',
                           counts=counts, index_status=index.status())


def _repository_action(f):
    action = f.get('action')
    if action == 'add':
        storage = request.files.get('file')
        text = normalise_text(f.get('text', ''))
        title = f.get('title', '').strip()[:200]
        name = 'Pasted text'
        try:
            if storage and storage.filename:
                text = extract_text(storage)
                name = secure_filename(storage.filename) or 'upload'
                title = title or os.path.splitext(storage.filename)[0][:200]
        except ExtractionError as e:
            return flash_error(str(e))
        error = validate_document_text(text)
        if error:
            return flash_error(error)
        did = store_document(g.user['user_id'], title or name, name, text, repository=True)
        audit(f'Added repository document #{did}')
        return flash(f'"{title or name}" added to the repository. The semantic index will update on the next analysis.',
                     'success')
    if action == 'rebuild':
        index.ensure(force=True)
        s = index.status()
        audit('Rebuilt semantic index')
        return flash(f'Semantic index rebuilt: {s["sentences"]:,} sentences from {s["documents"]:,} documents '
                     f'in {s["build_seconds"]:.1f}s.', 'success')
    try:
        did = int(f.get('id', ''))
    except ValueError:
        return flash_error('Unknown document.')
    d = query('SELECT document_id, title, is_repository FROM documents WHERE document_id=?', (did,), one=True)
    if not d:
        return flash_error('That document no longer exists.')
    if action == 'delete':
        if not d['is_repository']:
            return flash_error('Submitted documents are removed by deleting their reports.')
        execute('DELETE FROM documents WHERE document_id=?', (did,))
        audit(f'Removed repository document #{did}')
        flash(f'"{d["title"]}" removed from the repository.', 'success')
    elif action == 'promote':
        execute('UPDATE documents SET is_repository=1 WHERE document_id=?', (did,))
        audit(f'Added submission #{did} to the repository')
        flash(f'"{d["title"]}" added to the repository.', 'success')
    elif action == 'demote':
        execute('UPDATE documents SET is_repository=0 WHERE document_id=?', (did,))
        audit(f'Removed document #{did} from the repository (kept as submission)')
        flash(f'"{d["title"]}" moved out of the repository.', 'success')
    else:
        flash_error('Unknown action.')


# ---------------------------------------------------------------- logs & settings
@bp.route('/logs')
@admin_only
def logs():
    q = request.args.get('q', '').strip()
    where, args = [], []
    if q:
        where.append("(l.action LIKE ? ESCAPE '\\' OR u.full_name LIKE ? ESCAPE '\\' OR l.ip_address LIKE ? ESCAPE '\\')")
        args += [like(q)] * 3
    sql = ('SELECT l.*, u.full_name, u.username FROM activity_logs l LEFT JOIN users u USING(user_id)' +
           (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY l.log_id DESC')
    return render_template('admin/logs.html', page=paginate(sql, args, per_page=40), q=q)


@bp.route('/settings', methods=['GET', 'POST'])
@admin_only
def settings():
    if request.method == 'POST':
        f = request.form
        try:
            v = {k: float(f[k]) for k in ('doc_threshold', 'para_threshold', 'direct_threshold', 'review_flagged_pct')}
        except (KeyError, ValueError):
            flash_error('Enter numeric values for every threshold.')
            return redirect(url_for('admin.settings'))
        if not all(0 < v[k] <= 1 for k in ('doc_threshold', 'para_threshold', 'direct_threshold')):
            flash_error('Similarity thresholds must be between 0 and 1.')
        elif v['para_threshold'] >= v['direct_threshold']:
            flash_error('The paraphrase threshold must be lower than the direct-match threshold.')
        elif not 0 < v['review_flagged_pct'] <= 100:
            flash_error('The review percentage must be between 1 and 100.')
        else:
            conn = get_db()
            for k, x in v.items():
                conn.execute('INSERT OR REPLACE INTO settings(k, v) VALUES(?,?)', (k, f'{x:g}'))
            for k in ('allow_registration', 'compare_submissions'):
                conn.execute('INSERT OR REPLACE INTO settings(k, v) VALUES(?,?)', (k, '1' if f.get(k) else '0'))
            conn.commit()
            audit('Updated system settings')
            flash('Settings saved. New thresholds apply to analyses run from now on.', 'success')
        return redirect(url_for('admin.settings'))
    return render_template('admin/settings.html', s=get_settings())


@bp.route('/evaluation')
@admin_only
def evaluation():
    path = os.path.join(current_app.config['DATA_DIR'], 'eval_results.json')
    results = None
    if os.path.exists(path):
        with open(path) as fh:
            results = json.load(fh)
    charts = [c for c in ('roc.png', 'bytype.png', 'scores.png')
              if os.path.exists(os.path.join(current_app.config['DATA_DIR'], c))]
    return render_template('admin/evaluation.html', results=results, charts=charts)


@bp.route('/evaluation/<name>')
@admin_only
def evaluation_chart(name):
    if name not in ('roc.png', 'bytype.png', 'scores.png'):
        return redirect(url_for('admin.evaluation'))
    return send_from_directory(current_app.config['DATA_DIR'], name)
