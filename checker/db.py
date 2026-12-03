"""Database tier: SQLite connection handling, schema, lightweight migrations and seeding."""
import importlib.util
import logging
import os
import sqlite3
from datetime import datetime, timezone

from flask import current_app, g
from werkzeug.security import generate_password_hash

log = logging.getLogger(__name__)

ROLES = {1: 'Administrator', 2: 'Lecturer', 3: 'Student'}
ROLE_IDS = {v: k for k, v in ROLES.items()}

DEFAULT_SETTINGS = {
    'doc_threshold': '0.50',        # mean similarity at which a document is flagged
    'para_threshold': '0.50',       # sentence score treated as a paraphrased match
    'direct_threshold': '0.90',     # sentence score treated as a direct copy
    'review_flagged_pct': '20',     # % of flagged sentences that triggers "Review recommended"
    'allow_registration': '1',
    'compare_submissions': '1',     # also compare against other users' submissions
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS roles(role_id INTEGER PRIMARY KEY, role_name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS users(
    user_id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
    email TEXT COLLATE NOCASE, password TEXT NOT NULL, role_id INTEGER NOT NULL REFERENCES roles,
    is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT, last_login_at TEXT);
CREATE TABLE IF NOT EXISTS documents(
    document_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER REFERENCES users ON DELETE SET NULL, title TEXT,
    file_name TEXT, content TEXT, is_repository INTEGER DEFAULT 0, uploaded_at TEXT, word_count INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS semantic_embeddings(
    embedding_id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER REFERENCES documents ON DELETE CASCADE,
    sentence TEXT, vector BLOB, model_version TEXT);
CREATE TABLE IF NOT EXISTS similarity_reports(
    report_id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER REFERENCES documents ON DELETE CASCADE,
    user_id INTEGER REFERENCES users ON DELETE SET NULL, overall_score REAL, flagged_pct REAL, verdict TEXT, created_at TEXT,
    sentence_count INTEGER DEFAULT 0, direct_count INTEGER DEFAULT 0, para_count INTEGER DEFAULT 0, model_version TEXT);
CREATE TABLE IF NOT EXISTS similarity_results(
    result_id INTEGER PRIMARY KEY AUTOINCREMENT, report_id INTEGER REFERENCES similarity_reports ON DELETE CASCADE,
    sentence TEXT, score REAL, category TEXT, matched_document_id INTEGER, matched_sentence TEXT,
    matched_title TEXT, match_source TEXT, position INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS activity_logs(
    log_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, action TEXT, created_at TEXT, ip_address TEXT);
CREATE TABLE IF NOT EXISTS login_attempts(
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, ip_address TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE INDEX IF NOT EXISTS ix_documents_repo ON documents(is_repository, document_id);
CREATE INDEX IF NOT EXISTS ix_documents_user ON documents(user_id);
CREATE INDEX IF NOT EXISTS ix_reports_user ON similarity_reports(user_id, report_id);
CREATE INDEX IF NOT EXISTS ix_reports_doc ON similarity_reports(document_id);
CREATE INDEX IF NOT EXISTS ix_results_report ON similarity_results(report_id);
CREATE INDEX IF NOT EXISTS ix_embeddings_doc ON semantic_embeddings(document_id);
CREATE INDEX IF NOT EXISTS ix_logs_time ON activity_logs(log_id);
CREATE INDEX IF NOT EXISTS ix_attempts ON login_attempts(username, created_at);
"""

# Columns added after the first release: (table, column, DDL). Applied to databases created by older versions.
MIGRATIONS = [
    ('users', 'is_active', 'INTEGER NOT NULL DEFAULT 1'),
    ('users', 'last_login_at', 'TEXT'),
    ('documents', 'word_count', 'INTEGER DEFAULT 0'),
    ('similarity_reports', 'sentence_count', 'INTEGER DEFAULT 0'),
    ('similarity_reports', 'direct_count', 'INTEGER DEFAULT 0'),
    ('similarity_reports', 'para_count', 'INTEGER DEFAULT 0'),
    ('similarity_reports', 'model_version', 'TEXT'),
    ('similarity_results', 'matched_title', 'TEXT'),
    ('similarity_results', 'match_source', 'TEXT'),
    ('similarity_results', 'position', 'INTEGER DEFAULT 0'),
]


def utcnow():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def connect(path):
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA busy_timeout=15000')
    return conn


def get_db():
    if 'db' not in g:
        g.db = connect(current_app.config['DATABASE'])
    return g.db


def close_db(_exc=None):
    conn = g.pop('db', None)
    if conn is not None:
        conn.close()


def query(sql, args=(), one=False):
    rows = get_db().execute(sql, args).fetchall()
    if one:
        return rows[0] if rows else None
    return rows


def scalar(sql, args=()):
    row = get_db().execute(sql, args).fetchone()
    return row[0] if row else None


def execute(sql, args=()):
    conn = get_db()
    cur = conn.execute(sql, args)
    conn.commit()
    return cur.lastrowid


def get_setting(key):
    v = scalar('SELECT v FROM settings WHERE k=?', (key,))
    return v if v is not None else DEFAULT_SETTINGS.get(key)


def get_settings():
    s = dict(DEFAULT_SETTINGS)
    s.update({r['k']: r['v'] for r in query('SELECT k, v FROM settings')})
    return s


def word_count(text):
    return len((text or '').split())


def _load_passages(data_dir):
    path = os.path.join(data_dir, 'passages.py')
    if not os.path.exists(path):
        return []
    spec = importlib.util.spec_from_file_location('seed_passages', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, 'P', [])


def create_user(conn, full_name, username, email, password, role_id, active=True):
    cur = conn.execute(
        'INSERT INTO users(full_name, username, email, password, role_id, is_active, created_at) VALUES(?,?,?,?,?,?,?)',
        (full_name, username, email, generate_password_hash(password), role_id, int(active), utcnow()))
    return cur.lastrowid


def init_db(app):
    """Create the schema, apply migrations and seed data. Safe to call on every start-up."""
    cfg = app.config
    os.makedirs(os.path.dirname(cfg['DATABASE']) or '.', exist_ok=True)
    conn = connect(cfg['DATABASE'])
    try:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.executescript(SCHEMA)
        for table, column, ddl in MIGRATIONS:
            cols = {r['name'] for r in conn.execute(f'PRAGMA table_info({table})')}
            if column not in cols:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}')
                log.info('Migrated: added %s.%s', table, column)
        conn.executemany('INSERT OR IGNORE INTO roles(role_id, role_name) VALUES(?,?)', ROLES.items())
        conn.executemany('INSERT OR IGNORE INTO settings(k, v) VALUES(?,?)', DEFAULT_SETTINGS.items())
        conn.execute("UPDATE documents SET word_count=(length(content)-length(replace(content,' ',''))+1) "
                     "WHERE (word_count IS NULL OR word_count=0) AND content<>''")

        if cfg.get('ADMIN_USERNAME') and cfg.get('ADMIN_PASSWORD'):
            if not conn.execute('SELECT 1 FROM users WHERE username=?', (cfg['ADMIN_USERNAME'],)).fetchone():
                create_user(conn, 'System Administrator', cfg['ADMIN_USERNAME'], cfg.get('ADMIN_EMAIL'),
                            cfg['ADMIN_PASSWORD'], ROLE_IDS['Administrator'])
                log.info('Created administrator account %r from environment', cfg['ADMIN_USERNAME'])

        if cfg.get('SEED_DEMO_USERS') and not conn.execute('SELECT 1 FROM users').fetchone():
            for name, user, email, pw, role in [
                ('System Administrator', 'admin', 'admin@school.edu', 'admin123', 1),
                ('Dr. Ruth Yakubu', 'lecturer', 'ruth@school.edu', 'password123', 2),
                ('Amina Sani', 'student', 'amina@school.edu', 'password123', 3),
            ]:
                create_user(conn, name, user, email, pw, role)
            log.warning('Seeded demo accounts (admin/admin123 etc.). Disable SEED_DEMO_USERS in production.')

        if cfg.get('SEED_REPOSITORY') and not conn.execute('SELECT 1 FROM documents WHERE is_repository=1').fetchone() \
                and not conn.execute("SELECT 1 FROM settings WHERE k='repository_seeded'").fetchone():
            owner = conn.execute('SELECT user_id FROM users WHERE role_id=1 ORDER BY user_id LIMIT 1').fetchone()
            for i, p in enumerate(_load_passages(cfg['DATA_DIR'])):
                conn.execute(
                    'INSERT INTO documents(user_id, title, file_name, content, is_repository, uploaded_at, word_count) '
                    'VALUES(?,?,?,?,1,?,?)',
                    (owner[0] if owner else None, f'Repository source {i + 1}: {p[0].title()}', f'source_{i + 1}.txt',
                     p[1], utcnow(), word_count(p[1])))
            conn.execute("INSERT OR REPLACE INTO settings(k, v) VALUES('repository_seeded', '1')")
        conn.commit()
    finally:
        conn.close()
