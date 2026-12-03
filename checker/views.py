"""Student / lecturer pages: dashboard, new check, reports, documents and profile."""
import csv
import io
import os

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request,
                   send_from_directory, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from .auth import EMAIL_RE, password_problem
from .db import execute, get_db, query, scalar
from .pagination import like, paginate
from .security import audit, flash_error, is_admin, is_staff, login_required, roles_required
from .services import (VERDICTS, ExtractionError, extract_text, normalise_text, run_analysis, store_document,
                       validate_document_text)

bp = Blueprint('main', __name__)

REPORT_SELECT = ('SELECT r.*, d.title, d.file_name, d.word_count, d.is_repository, u.full_name, u.username '
                 'FROM similarity_reports r JOIN documents d USING(document_id) LEFT JOIN users u ON u.user_id=r.user_id')


def _report_filters(base_where, args):
    """Apply ?q= and ?verdict= filters shared by report list pages."""
    where, args = list(base_where), list(args)
    q = request.args.get('q', '').strip()
    verdict = request.args.get('verdict', '')
    if q:
        where.append("(d.title LIKE ? ESCAPE '\\' OR u.full_name LIKE ? ESCAPE '\\' OR u.username LIKE ? ESCAPE '\\')")
        args += [like(q)] * 3
    if verdict in VERDICTS:
        where.append('r.verdict=?')
        args.append(verdict)
    sql = REPORT_SELECT + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY r.report_id DESC'
    return sql, args, q, verdict


def _load_report(rid):
    r = query(REPORT_SELECT + ' WHERE r.report_id=?', (rid,), one=True)
    if not r or (r['user_id'] != g.user['user_id'] and not is_staff()):
        abort(404)
    return r


@bp.route('/healthz')
def healthz():
    from . import __version__
    info = {'version': __version__, 'revision': current_app.config.get('REVISION', 'dev')}
    try:
        scalar('SELECT 1')
        return {'status': 'ok', **info}
    except Exception:  # noqa: BLE001
        return {'status': 'error', **info}, 503


@bp.route('/sw.js')
def service_worker():
    """Served from the site root so the worker's scope covers the whole app."""
    resp = send_from_directory(current_app.static_folder, 'sw.js', mimetype='application/javascript', max_age=0)
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp


@bp.route('/')
@login_required
def dashboard():
    if g.user['role'] == 'Administrator':
        return redirect(url_for('admin.dashboard'))
    uid = g.user['user_id']
    mine = query('SELECT COUNT(*) n, AVG(overall_score) avg, '
                 "SUM(verdict='Plagiarism suspected') sus, SUM(verdict='Review recommended') rev "
                 'FROM similarity_reports WHERE user_id=?', (uid,), one=True)
    recent = query(REPORT_SELECT + ' WHERE r.user_id=? ORDER BY r.report_id DESC LIMIT 5', (uid,))
    ctx = dict(mine=mine, recent=recent, repo_docs=scalar('SELECT COUNT(*) FROM documents WHERE is_repository=1'))
    if g.user['role'] == 'Lecturer':
        ctx['overview'] = query("SELECT COUNT(*) n, SUM(verdict='Plagiarism suspected') sus, "
                                "SUM(verdict='Review recommended') rev FROM similarity_reports", one=True)
        ctx['flagged'] = query(REPORT_SELECT + " WHERE r.verdict<>'Likely original' ORDER BY r.report_id DESC LIMIT 6")
    return render_template('dashboard.html', **ctx)


@bp.route('/check', methods=['GET', 'POST'])
@login_required
def check():
    if request.method == 'POST':
        f = request.files.get('file')
        text = normalise_text(request.form.get('text', ''))
        title = request.form.get('title', '').strip()[:200]
        file_name = 'Pasted text'
        try:
            if f and f.filename:
                text = extract_text(f)
                file_name = secure_filename(f.filename) or 'upload'
                title = title or os.path.splitext(f.filename)[0][:200]
        except ExtractionError as e:
            flash_error(str(e))
            return render_template('check.html', title=title, text=text), 400
        error = validate_document_text(text)
        if error:
            flash_error(error)
            return render_template('check.html', title=title, text=text), 400
        did = store_document(g.user['user_id'], title or 'Untitled document', file_name, text)
        rid = run_analysis(did, text, g.user['user_id'])
        audit(f'Analysed document #{did} (report #{rid})')
        return redirect(url_for('main.report', rid=rid))
    return render_template('check.html', title='', text='')


@bp.route('/history')
@login_required
def history():
    sql, args, q, verdict = _report_filters(['r.user_id=?'], [g.user['user_id']])
    return render_template('reports.html', page=paginate(sql, args), q=q, verdict=verdict, scope='mine')


@bp.route('/reports')
@roles_required('Administrator', 'Lecturer')
def all_reports():
    sql, args, q, verdict = _report_filters([], [])
    return render_template('reports.html', page=paginate(sql, args), q=q, verdict=verdict, scope='all')


@bp.route('/admin/reports')
def legacy_reports():
    return redirect(url_for('main.all_reports'), 301)


@bp.route('/report/<int:rid>')
def legacy_report(rid):
    return redirect(url_for('main.report', rid=rid), 301)


@bp.route('/reports/<int:rid>')
@login_required
def report(rid):
    r = _load_report(rid)
    rows = query('SELECT * FROM similarity_results WHERE report_id=? ORDER BY position, result_id', (rid,))
    sources = {}
    for x in rows:
        if x['category'] == 'Original' or x['matched_document_id'] is None:
            continue
        s = sources.setdefault(x['matched_document_id'], dict(
            id=x['matched_document_id'], title=x['matched_title'] or f'Document #{x["matched_document_id"]}',
            origin=x['match_source'] or 'repository', count=0, best=0.0, direct=0))
        s['count'] += 1
        s['best'] = max(s['best'], x['score'])
        s['direct'] += x['category'] == 'Direct match'
    sources = sorted(sources.values(), key=lambda s: (-s['count'], -s['best']))
    n = max(1, len(rows))
    for s in sources:
        s['share'] = s['count'] / n
    live = {d['document_id'] for d in query('SELECT document_id FROM documents WHERE document_id IN (%s)' %
                                             ','.join('?' * len(sources)), [s['id'] for s in sources])} if sources else set()
    composition = dict(direct=r['direct_count'], para=r['para_count'], original=len(rows) - r['direct_count'] - r['para_count'])
    audit(f'Viewed report #{rid}')
    return render_template('report.html', r=r, rows=rows, sources=sources, live=live, composition=composition,
                           total=len(rows),
                           can_delete=r['user_id'] == g.user['user_id'] or is_admin())


@bp.route('/reports/<int:rid>/export.csv')
@login_required
def report_csv(rid):
    r = _load_report(rid)
    rows = query('SELECT * FROM similarity_results WHERE report_id=? ORDER BY position, result_id', (rid,))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['Report', rid, 'Document', r['title'], 'Overall similarity', f'{r["overall_score"]:.4f}',
                'Flagged %', f'{r["flagged_pct"]:.1f}', 'Verdict', r['verdict']])
    w.writerow([])
    w.writerow(['#', 'Submitted sentence', 'Similarity', 'Category', 'Matched source', 'Source type', 'Matched sentence'])
    for i, x in enumerate(rows, 1):
        w.writerow([i, x['sentence'], f'{x["score"]:.4f}', x['category'], x['matched_title'] or '',
                    x['match_source'] or '', x['matched_sentence'] or ''])
    audit(f'Exported report #{rid}')
    name = secure_filename(f'similarity-report-{rid}-{r["title"]}')[:80] or f'report-{rid}'
    return Response('﻿' + buf.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{name}.csv"'})


@bp.route('/reports/<int:rid>/rerun', methods=['POST'])
@login_required
def report_rerun(rid):
    r = _load_report(rid)
    doc = query('SELECT * FROM documents WHERE document_id=?', (r['document_id'],), one=True)
    new = run_analysis(doc['document_id'], doc['content'], r['user_id'] or g.user['user_id'])
    audit(f'Re-ran analysis of document #{doc["document_id"]} (report #{new})')
    flash('Analysis re-run with the current repository and thresholds.', 'success')
    return redirect(url_for('main.report', rid=new))


@bp.route('/reports/<int:rid>/delete', methods=['POST'])
@login_required
def report_delete(rid):
    r = _load_report(rid)
    if r['user_id'] != g.user['user_id'] and not is_admin():
        abort(403)
    conn = get_db()
    conn.execute('DELETE FROM similarity_reports WHERE report_id=?', (rid,))
    # Remove the submitted document too once no report references it (repository documents are kept).
    if not r['is_repository'] and not conn.execute('SELECT 1 FROM similarity_reports WHERE document_id=?',
                                                   (r['document_id'],)).fetchone():
        conn.execute('DELETE FROM documents WHERE document_id=? AND is_repository=0', (r['document_id'],))
    conn.commit()
    audit(f'Deleted report #{rid}')
    flash('Report deleted.', 'success')
    return redirect(url_for('main.all_reports') if r['user_id'] != g.user['user_id'] else url_for('main.history'))


@bp.route('/documents/<int:did>')
@login_required
def document(did):
    d = query('SELECT d.*, u.full_name FROM documents d LEFT JOIN users u USING(user_id) WHERE document_id=?',
              (did,), one=True)
    if not d:
        abort(404)
    # Repository sources are reference material visible to all signed-in users; submissions to owner and staff.
    if not d['is_repository'] and d['user_id'] != g.user['user_id'] and not is_staff():
        abort(404)
    reports = query('SELECT report_id, overall_score, verdict, created_at FROM similarity_reports '
                    'WHERE document_id=? ORDER BY report_id DESC', (did,)) \
        if (is_staff() or d['user_id'] == g.user['user_id']) else []
    highlight = request.args.get('s', '')[:1000]
    return render_template('document.html', d=d, reports=reports, highlight=highlight,
                           paragraphs=[p for p in d['content'].split('\n') if p.strip()])


@bp.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    uid = g.user['user_id']
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'details':
            name = request.form.get('full_name', '').strip()
            email = request.form.get('email', '').strip().lower()
            if not name or len(name) > 120:
                flash_error('Enter your full name.')
            elif not EMAIL_RE.match(email):
                flash_error('Enter a valid email address.')
            elif scalar('SELECT 1 FROM users WHERE email=? AND user_id<>?', (email, uid)):
                flash_error('That email is already used by another account.')
            else:
                execute('UPDATE users SET full_name=?, email=? WHERE user_id=?', (name, email, uid))
                audit('Updated profile details')
                flash('Profile updated.', 'success')
        elif action == 'password':
            u = query('SELECT password FROM users WHERE user_id=?', (uid,), one=True)
            new = request.form.get('new', '')
            if not check_password_hash(u['password'], request.form.get('old', '')):
                flash_error('Your current password is incorrect.')
            elif new != request.form.get('new2', ''):
                flash_error('The new passwords do not match.')
            elif password_problem(new):
                flash_error(password_problem(new))
            else:
                execute('UPDATE users SET password=? WHERE user_id=?', (generate_password_hash(new), uid))
                audit('Changed password')
                flash('Password changed.', 'success')
        return redirect(url_for('main.profile'))
    stats = query('SELECT COUNT(*) n, AVG(overall_score) avg FROM similarity_reports WHERE user_id=?', (uid,), one=True)
    details = query('SELECT created_at, last_login_at FROM users WHERE user_id=?', (uid,), one=True)
    return render_template('profile.html', stats=stats, details=details)
