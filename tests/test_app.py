"""End-to-end tests through the Flask test client. Run: python -m pytest -q"""
import io
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'data'))

from passages import P  # noqa: E402


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('INSTANCE_DIR', str(tmp_path))
    monkeypatch.setenv('SEED_DEMO_USERS', '1')
    import importlib

    import config
    importlib.reload(config)
    import checker
    importlib.reload(checker)
    from checker.services import index
    index.signature = None  # force a fresh index per test database
    application = checker.create_app({'DATABASE': str(tmp_path / 'test.sqlite'), 'INSTANCE_DIR': str(tmp_path)})
    from checker.db import init_db
    init_db(application)
    application.config['TESTING'] = True
    return application


def token(client, path='/login'):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login(client, user, pw):
    return client.post('/login', data={'username': user, 'password': pw, 'csrf_token': token(client)})


def messages(resp):
    return re.findall(r'class="msg">([^<]+)', resp.get_data(as_text=True))


@pytest.fixture()
def student(app):
    c = app.test_client()
    assert login(c, 'student', 'password123').status_code == 302
    return c


@pytest.fixture()
def admin(app):
    c = app.test_client()
    assert login(c, 'admin', 'admin123').status_code == 302
    return c


def check_text(client, text, title='Essay'):
    return client.post('/check', data={'title': title, 'text': text, 'csrf_token': token(client, '/check')})


# ---------------------------------------------------------------- auth
def test_login_required_redirects(app):
    r = app.test_client().get('/check')
    assert r.status_code == 302 and '/login' in r.location


def test_bad_login_and_lockout(app):
    c = app.test_client()
    for _ in range(5):
        assert login(c, 'student', 'wrong').status_code == 401
    r = login(c, 'student', 'password123')
    assert r.status_code == 429


def test_login_requires_csrf(app):
    c = app.test_client()
    c.get('/login')
    r = c.post('/login', data={'username': 'student', 'password': 'password123'})
    assert r.status_code == 400


def test_logout_is_post_only(student):
    assert student.get('/logout').status_code == 405
    r = student.post('/logout', data={'csrf_token': token(student, '/')})
    assert r.status_code == 302
    assert student.get('/').status_code == 302


def test_student_registration_and_lecturer_approval(app, admin):
    c = app.test_client()
    data = dict(full_name='Bola Ade', username='bola', email='bola@x.edu', password='secret123', password2='secret123',
                role='Student', csrf_token=token(c, '/register'))
    assert c.post('/register', data=data).status_code == 302
    assert login(c, 'bola', 'secret123').status_code == 302

    c2 = app.test_client()
    data.update(username='lect2', email='l2@x.edu', role='Lecturer', csrf_token=token(c2, '/register'))
    assert c2.post('/register', data=data).status_code == 302
    assert login(c2, 'lect2', 'secret123').status_code == 403  # pending approval

    from checker.db import connect
    conn = connect(app.config['DATABASE'])
    uid = conn.execute("SELECT user_id FROM users WHERE username='lect2'").fetchone()[0]
    conn.close()
    admin.post('/admin/users', data={'action': 'activate', 'id': uid, 'csrf_token': token(admin, '/admin/users')})
    assert login(c2, 'lect2', 'secret123').status_code == 302


def test_registration_validation(app):
    c = app.test_client()
    data = dict(full_name='X', username='student', email='new@x.edu', password='secret123', password2='secret123',
                csrf_token=token(c, '/register'))
    r = c.post('/register', data=data)
    assert r.status_code == 400 and 'already registered' in r.get_data(as_text=True)
    data.update(username='fresh', password='short', password2='short')
    assert c.post('/register', data=data).status_code == 400


# ---------------------------------------------------------------- analysis
def test_detects_copy_paraphrase_and_original(student):
    text = P[0][1] + ' ' + P[2][2] + ' My grandmother keeps three goats behind her house in the village.'
    r = check_text(student, text)
    assert r.status_code == 302 and '/reports/' in r.location
    html = student.get(r.location).get_data(as_text=True)
    cats = re.findall(r'data-cat="([^"]+)" data-origin', html)
    assert cats[:2] == ['Direct match', 'Direct match']
    assert all(c != 'Original' for c in cats[2:4])      # synonym-substituted passage is flagged
    assert cats[-1] == 'Original'
    assert 'Repository source 1' in html


def test_original_text_is_not_flagged(student):
    text = ('The orchestra rehearsed the symphony twice before the evening concert. '
            'Violinists tuned their strings while the conductor reviewed the score in silence.')
    html = student.get(check_text(student, text).location).get_data(as_text=True)
    assert 'Likely original' in html


def test_rejects_too_little_text(student):
    r = check_text(student, 'Too short.')
    assert r.status_code == 400 and 'too little text' in r.get_data(as_text=True)


def test_upload_txt_and_bad_extension(student):
    data = {'title': '', 'text': '', 'csrf_token': token(student, '/check'),
            'file': (io.BytesIO(P[3][1].encode()), 'essay.txt')}
    r = student.post('/check', data=data, content_type='multipart/form-data')
    assert r.status_code == 302
    data = {'text': '', 'csrf_token': token(student, '/check'), 'file': (io.BytesIO(b'xx'), 'virus.exe')}
    r = student.post('/check', data=data, content_type='multipart/form-data')
    assert r.status_code == 400 and 'Unsupported file type' in r.get_data(as_text=True)


def test_upload_docx(student):
    docx = pytest.importorskip('docx')
    d = docx.Document()
    d.add_paragraph(P[4][1])
    buf = io.BytesIO()
    d.save(buf)
    buf.seek(0)
    data = {'text': '', 'csrf_token': token(student, '/check'), 'file': (buf, 'essay.docx')}
    r = student.post('/check', data=data, content_type='multipart/form-data')
    assert r.status_code == 302


def test_cross_submission_detection(app, student, admin):
    unique = ('Our team built a solar powered irrigation pump for the cassava farm near the river. '
              'The pump lifts water into a tank that feeds drip lines across the field every morning.')
    check_text(admin, unique, 'Admin essay')
    html = student.get(check_text(student, unique).location).get_data(as_text=True)
    assert 'Direct match' in html
    assert "Another student&#39;s submission" in html  # students never see other users' text


def test_csv_export_and_rerun_and_delete(student):
    loc = check_text(student, P[5][1]).location
    rid = int(loc.rsplit('/', 1)[1])
    csv = student.get(f'/reports/{rid}/export.csv')
    assert csv.status_code == 200 and csv.mimetype == 'text/csv' and 'Direct match' in csv.get_data(as_text=True)
    t = token(student, loc)
    r = student.post(f'/reports/{rid}/rerun', data={'csrf_token': t})
    assert r.status_code == 302 and r.location != loc
    assert student.post(f'/reports/{rid}/delete', data={'csrf_token': t}).status_code == 302
    assert student.get(loc).status_code == 404


# ---------------------------------------------------------------- authorisation
def test_students_cannot_see_others_or_admin(app, student, admin):
    loc = check_text(admin, P[6][1]).location
    assert student.get(loc).status_code == 404
    for path in ('/admin', '/admin/users', '/admin/repository', '/admin/logs', '/admin/settings', '/reports'):
        assert student.get(path).status_code in (403, 308), path


def test_lecturer_can_view_all_reports(app, student):
    loc = check_text(student, P[7][1]).location
    lec = app.test_client()
    login(lec, 'lecturer', 'password123')
    assert lec.get(loc).status_code == 200
    assert lec.get('/reports').status_code == 200
    assert lec.get('/admin/users').status_code == 403


# ---------------------------------------------------------------- admin
def test_admin_pages_render(admin):
    for path in ('/admin/', '/admin/users', '/admin/repository', '/admin/repository?tab=submissions', '/admin/logs',
                 '/admin/settings', '/admin/evaluation', '/reports', '/admin/users?q=stu&role=Student&page=9'):
        assert admin.get(path).status_code == 200, path


def test_admin_cannot_remove_last_admin(admin):
    t = token(admin, '/admin/users')
    r = admin.post('/admin/users', data={'action': 'delete', 'id': 1, 'csrf_token': t}, follow_redirects=True)
    assert 'cannot delete your own account' in r.get_data(as_text=True)


def test_admin_password_reset_is_random(app, admin):
    t = token(admin, '/admin/users')
    r = admin.post('/admin/users', data={'action': 'reset', 'id': 3, 'csrf_token': t}, follow_redirects=True)
    temp = re.search(r'Temporary password for &#34;student&#34;: (\S+)', r.get_data(as_text=True)).group(1)
    assert temp != 'password123'
    c = app.test_client()
    assert login(c, 'student', temp).status_code == 302


def test_repository_add_and_index_rebuild(admin):
    t = token(admin, '/admin/repository')
    text = ('Volcanic eruptions release ash and sulfur dioxide high into the stratosphere. '
            'The particles reflect sunlight and can cool the global climate for several years.')
    r = admin.post('/admin/repository', data={'action': 'add', 'title': 'Volcanoes', 'text': text, 'csrf_token': t},
                   follow_redirects=True)
    assert 'added to the repository' in r.get_data(as_text=True)
    html = admin.get(check_text(admin, text).location).get_data(as_text=True)
    assert 'Volcanoes' in html and 'Plagiarism suspected' in html


def test_settings_validation(admin):
    t = token(admin, '/admin/settings')
    bad = dict(doc_threshold='0.5', para_threshold='0.95', direct_threshold='0.9', review_flagged_pct='20', csrf_token=t)
    assert 'must be lower' in admin.post('/admin/settings', data=bad, follow_redirects=True).get_data(as_text=True)
    good = dict(bad, para_threshold='0.4', compare_submissions='1')
    assert 'Settings saved' in admin.post('/admin/settings', data=good, follow_redirects=True).get_data(as_text=True)


def test_profile_update_and_password_change(app, student):
    t = token(student, '/profile')
    r = student.post('/profile', data={'action': 'details', 'full_name': 'Amina S.', 'email': 'amina2@school.edu',
                                       'csrf_token': t}, follow_redirects=True)
    assert 'Profile updated' in r.get_data(as_text=True)
    r = student.post('/profile', data={'action': 'password', 'old': 'password123', 'new': 'newpass123',
                                       'new2': 'newpass123', 'csrf_token': t}, follow_redirects=True)
    assert 'Password changed' in r.get_data(as_text=True)
    assert login(app.test_client(), 'student', 'newpass123').status_code == 302


def test_security_headers_and_health(app):
    r = app.test_client().get('/healthz')
    body = r.get_json()
    assert r.status_code == 200 and body['status'] == 'ok' and body['version'] and body['revision']
    assert "frame-ancestors 'none'" in r.headers['Content-Security-Policy']
    assert r.headers['X-Content-Type-Options'] == 'nosniff'


def test_404_page(student):
    r = student.get('/reports/99999')
    assert r.status_code == 404 and 'Page not found' in r.get_data(as_text=True)


# ---------------------------------------------------------------- mobile / PWA
def test_service_worker_and_manifest(app):
    import json
    c = app.test_client()
    sw = c.get('/sw.js')
    assert sw.status_code == 200 and 'javascript' in sw.mimetype
    assert sw.headers['Service-Worker-Allowed'] == '/'
    m = c.get('/static/manifest.webmanifest')
    assert m.status_code == 200
    manifest = json.loads(m.get_data(as_text=True))
    assert manifest['display'] == 'standalone'
    for icon in manifest['icons']:
        assert c.get(icon['src']).status_code == 200, icon['src']
    assert c.get('/static/offline.html').status_code == 200
    assert c.get('/static/icons/apple-touch-icon.png').status_code == 200


def test_mobile_shell_rendered(student):
    check_text(student, P[0][1])
    html = student.get('/history').get_data(as_text=True)
    assert 'class="tabbar"' in html and 'viewport-fit=cover' in html
    assert 'data-label="Similarity"' in html and 'data-href="/reports/' in html
    report = student.get('/reports/1').get_data(as_text=True)
    assert 'data-open-sheet' in report and 'sheet-handle' in report


def test_railway_volume_sets_instance_dir(tmp_path, monkeypatch):
    import importlib

    import config
    monkeypatch.setenv('RAILWAY_ENVIRONMENT', 'production')
    monkeypatch.setenv('RAILWAY_VOLUME_MOUNT_PATH', str(tmp_path))
    monkeypatch.delenv('APP_ENV', raising=False)
    importlib.reload(config)
    try:
        assert config.Config.PRODUCTION is True
        assert config.Config.INSTANCE_DIR == str(tmp_path)
        assert config.Config.SESSION_COOKIE_SECURE is True
    finally:
        monkeypatch.delenv('RAILWAY_ENVIRONMENT')
        monkeypatch.delenv('RAILWAY_VOLUME_MOUNT_PATH')
        importlib.reload(config)


def _make_pdf(text):
    """Build a minimal single-page PDF containing `text` (no external libraries)."""
    stream = 'BT /F1 11 Tf 40 760 Td 14 TL ' + ' '.join(
        '(' + line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)') + ") '" for line in text) + ' ET'
    objs = ['<< /Type /Catalog /Pages 2 0 R >>',
            '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R '
            '/Resources << /Font << /F1 5 0 R >> >> >>',
            f'<< /Length {len(stream)} >>\nstream\n{stream}\nendstream',
            '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out, offsets = b'%PDF-1.4\n', []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f'{i} 0 obj\n{o}\nendobj\n'.encode()
    xref = len(out)
    out += f'xref\n0 {len(objs) + 1}\n0000000000 65535 f \n'.encode()
    out += ''.join(f'{o:010d} 00000 n \n' for o in offsets).encode()
    out += f'trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return out


def test_upload_pdf(student):
    lines = ['Global warming is caused mainly by the release of greenhouse',
             'gases from burning fossil fuels. These gases trap heat in the',
             'atmosphere and raise the average temperature of the planet.']
    data = {'text': '', 'csrf_token': token(student, '/check'), 'file': (io.BytesIO(_make_pdf(lines)), 'essay.pdf')}
    r = student.post('/check', data=data, content_type='multipart/form-data')
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    html = student.get(r.location).get_data(as_text=True)
    assert 'Direct match' in html and 'Repository source 1' in html


def test_upload_corrupt_pdf(student):
    data = {'text': '', 'csrf_token': token(student, '/check'), 'file': (io.BytesIO(b'%PDF-1.4 garbage'), 'bad.pdf')}
    r = student.post('/check', data=data, content_type='multipart/form-data')
    assert r.status_code == 400
