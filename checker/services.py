"""Semantic processing tier: text extraction, the in-memory semantic index and similarity analysis."""
import hashlib
import io
import logging
import os
import re
import threading
import time

import numpy as np
from flask import current_app

from engine import Engine, best_matches, sentences

from .db import get_db, get_settings, utcnow, word_count

log = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = ('.txt', '.pdf', '.docx')
CATEGORIES = ('Direct match', 'Paraphrased match', 'Original')
VERDICTS = ('Plagiarism suspected', 'Review recommended', 'Likely original')
MIN_FLAGGED_FOR_REVIEW = 3


class ExtractionError(ValueError):
    """Raised with a user-facing message when a document cannot be turned into text."""


# ---------------------------------------------------------------- text extraction
def normalise_text(text):
    text = (text or '').replace('\x00', '').replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'[ \t ]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def _unwrap_lines(text):
    """PDFs break lines mid-sentence; join single line breaks, keep paragraph breaks and de-hyphenate."""
    text = re.sub(r'(\w)-\n(\w)', r'\1\2', text)
    return re.sub(r'(?<!\n)\n(?!\n)', ' ', text)


def extract_text(storage):
    """Extract text from an uploaded werkzeug FileStorage (PDF, DOCX or TXT)."""
    name = (storage.filename or '').lower()
    ext = os.path.splitext(name)[1]
    if ext not in ALLOWED_EXTENSIONS:
        raise ExtractionError('Unsupported file type. Upload a PDF, DOCX or TXT file.')
    raw = storage.read()
    if not raw:
        raise ExtractionError('The uploaded file is empty.')
    try:
        if ext == '.txt':
            for enc in ('utf-8-sig', 'utf-16', 'cp1252', 'latin-1'):
                try:
                    text = raw.decode(enc)
                    if enc != 'utf-16' or raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
                        break
                except UnicodeDecodeError:
                    continue
        elif ext == '.docx':
            import docx
            d = docx.Document(io.BytesIO(raw))
            parts = [p.text for p in d.paragraphs]
            for table in d.tables:
                for row in table.rows:
                    parts.append(' '.join(c.text for c in row.cells))
            text = '\n'.join(parts)
        else:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted:
                try:
                    reader.decrypt('')
                except Exception:
                    raise ExtractionError('This PDF is password-protected. Remove the password and try again.')
            text = _unwrap_lines('\n\n'.join((p.extract_text() or '') for p in reader.pages))
    except ExtractionError:
        raise
    except Exception:
        log.exception('Failed to extract %s', name)
        raise ExtractionError('The file could not be read. Check that it is a valid, uncorrupted document.')
    text = normalise_text(text)
    if ext == '.pdf' and len(text) < 30:
        raise ExtractionError('No text could be extracted from this PDF. Scanned/image PDFs are not supported.')
    return text


def validate_document_text(text):
    """Return an error message, or None when the text can be analysed."""
    if len(text) < 30 or not sentences(text):
        return 'The document contains too little text to analyse. Provide at least one full sentence of four or more words.'
    if len(text) > current_app.config['MAX_DOCUMENT_CHARS']:
        return f'The document is too long ({len(text):,} characters). The limit is {current_app.config["MAX_DOCUMENT_CHARS"]:,}.'
    return None


# ---------------------------------------------------------------- semantic index
class SemanticIndex:
    """Holds the fitted engine and the stacked sentence vectors of the reference repository.

    The index is rebuilt lazily whenever the repository signature changes, so every worker process stays in sync
    with the database without extra coordination. Other users' submissions are embedded with the same engine on
    demand and cached by document id until the next rebuild.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self.signature = None
        self.engine = None
        self.meta = []            # (document_id, title, sentence)
        self.matrix = None
        self.built_at = None
        self.build_seconds = 0.0
        self._background = None
        self._subs = {}           # document_id -> (meta list, matrix)

    @staticmethod
    def _signature(conn):
        rows = conn.execute('SELECT document_id, length(content) FROM documents WHERE is_repository=1 '
                            'ORDER BY document_id').fetchall()
        return hashlib.sha1(','.join(f'{a}:{b}' for a, b in rows).encode()).hexdigest()

    def _load_background(self):
        if self._background is None:
            path = os.path.join(current_app.config['DATA_DIR'], 'background.txt')
            try:
                with open(path, encoding='utf-8') as f:
                    self._background = [ln for ln in f.read().split('\n') if ln.strip()]
            except FileNotFoundError:
                log.warning('Background corpus %s not found; the semantic model will be fitted on the repository only', path)
                self._background = []
        return self._background

    def ensure(self, force=False):
        conn = get_db()
        sig = self._signature(conn)
        if not force and sig == self.signature:
            return self
        with self._lock:
            if not force and sig == self.signature:
                return self
            t0 = time.time()
            rows = conn.execute('SELECT document_id, title, content FROM documents WHERE is_repository=1 '
                                'ORDER BY document_id').fetchall()
            meta = [(r['document_id'], r['title'], s) for r in rows for s in sentences(r['content'] or '')]
            engine = Engine('semantic', self._load_background()).fit([m[2] for m in meta])
            matrix = np.asarray(engine.embed([m[2] for m in meta]), dtype=np.float32) if meta else None
            version = engine.version
            conn.execute('DELETE FROM semantic_embeddings')
            if meta:
                conn.executemany(
                    'INSERT INTO semantic_embeddings(document_id, sentence, vector, model_version) VALUES(?,?,?,?)',
                    [(d, s, v.tobytes(), version) for (d, _t, s), v in zip(meta, matrix)])
            conn.commit()
            self.engine, self.meta, self.matrix = engine, meta, matrix
            self._subs = {}
            self.signature, self.built_at = sig, utcnow()
            self.build_seconds = time.time() - t0
            log.info('Semantic index built: %d sentences from %d documents in %.2fs (%s)',
                     len(meta), len(rows), self.build_seconds, version)
        return self

    def status(self):
        docs = len({m[0] for m in self.meta})
        return dict(sentences=len(self.meta), documents=docs, built_at=self.built_at,
                    build_seconds=self.build_seconds, model=self.engine.version if self.engine else 'not built',
                    cached_submissions=len(self._subs))

    def _submission_pool(self, exclude_doc_id, exclude_user_id):
        rows = get_db().execute(
            'SELECT document_id, title, content FROM documents WHERE is_repository=0 AND document_id<>? '
            'AND (user_id IS NULL OR user_id<>?) ORDER BY document_id DESC LIMIT ?',
            (exclude_doc_id or -1, exclude_user_id or -1, current_app.config['MAX_SUBMISSIONS_COMPARED'])).fetchall()
        metas, mats = [], []
        for r in rows:
            cached = self._subs.get(r['document_id'])
            if cached is None:
                sm = [(r['document_id'], r['title'], s) for s in sentences(r['content'] or '')]
                mat = np.asarray(self.engine.embed([m[2] for m in sm]), dtype=np.float32) if sm else None
                cached = self._subs[r['document_id']] = (sm, mat)
            if cached[0]:
                metas.extend(cached[0])
                mats.append(cached[1])
        return metas, (np.vstack(mats) if mats else None)

    def match(self, text, exclude_doc_id=None, exclude_user_id=None, include_submissions=True):
        """Best match for every sentence of `text` across the repository (and optionally other submissions)."""
        self.ensure()
        with self._lock:
            engine = self.engine
            meta = [(m, 'repository') for m in self.meta if m[0] != exclude_doc_id]
            matrix = self.matrix
            if matrix is not None and exclude_doc_id is not None and len(meta) != len(self.meta):
                keep = np.array([m[0] != exclude_doc_id for m in self.meta])
                matrix = matrix[keep]
            if include_submissions:
                smeta, smat = self._submission_pool(exclude_doc_id, exclude_user_id)
                if smeta:
                    meta += [(m, 'submission') for m in smeta]
                    matrix = smat if matrix is None or len(matrix) == 0 else np.vstack([matrix, smat])
        qs = sentences(text)
        idx, scores = best_matches(engine, qs, matrix)
        out = []
        for i, q in enumerate(qs):
            j = int(idx[i])
            m, src = meta[j] if j >= 0 else ((None, None, ''), None)
            out.append(dict(sentence=q, score=float(scores[i]), doc_id=m[0], title=m[1], source=m[2], origin=src))
        return out, engine.version


index = SemanticIndex()


# ---------------------------------------------------------------- analysis
def classify(score, para, direct):
    if score >= direct:
        return 'Direct match'
    if score >= para:
        return 'Paraphrased match'
    return 'Original'


def run_analysis(doc_id, text, user_id):
    """Analyse a stored document, persist a similarity report and return its id."""
    cfg = get_settings()
    para, direct = float(cfg['para_threshold']), float(cfg['direct_threshold'])
    matches, version = index.match(text, exclude_doc_id=doc_id, exclude_user_id=user_id,
                                   include_submissions=cfg.get('compare_submissions') == '1')
    rows, direct_n, para_n = [], 0, 0
    for pos, m in enumerate(matches):
        cat = classify(m['score'], para, direct)
        direct_n += cat == 'Direct match'
        para_n += cat == 'Paraphrased match'
        rows.append((m['sentence'], m['score'], cat, m['doc_id'], m['source'], m['title'], m['origin'], pos))
    n = len(rows)
    overall = float(np.mean([r[1] for r in rows])) if rows else 0.0
    flagged_pct = 100.0 * (direct_n + para_n) / max(1, n)
    # The document-level verdict uses the evaluated operating point (mean similarity, F1 0.90 at ~0.49).
    # Sentence scores are noisier, so "review" needs a direct copy or several paraphrased sentences.
    if overall >= float(cfg['doc_threshold']):
        verdict = 'Plagiarism suspected'
    elif direct_n >= 1 or (direct_n + para_n >= MIN_FLAGGED_FOR_REVIEW
                           and flagged_pct >= float(cfg['review_flagged_pct'])):
        verdict = 'Review recommended'
    else:
        verdict = 'Likely original'
    conn = get_db()
    cur = conn.execute(
        'INSERT INTO similarity_reports(document_id, user_id, overall_score, flagged_pct, verdict, created_at, '
        'sentence_count, direct_count, para_count, model_version) VALUES(?,?,?,?,?,?,?,?,?,?)',
        (doc_id, user_id, overall, flagged_pct, verdict, utcnow(), n, direct_n, para_n, version))
    rid = cur.lastrowid
    conn.executemany(
        'INSERT INTO similarity_results(report_id, sentence, score, category, matched_document_id, matched_sentence, '
        'matched_title, match_source, position) VALUES(?,?,?,?,?,?,?,?,?)', [(rid, *r) for r in rows])
    conn.commit()
    return rid


def store_document(user_id, title, file_name, text, repository=False):
    conn = get_db()
    cur = conn.execute(
        'INSERT INTO documents(user_id, title, file_name, content, is_repository, uploaded_at, word_count) '
        'VALUES(?,?,?,?,?,?,?)', (user_id, title, file_name, text, int(repository), utcnow(), word_count(text)))
    conn.commit()
    return cur.lastrowid
