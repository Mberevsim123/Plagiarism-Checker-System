# Plagiarism Checker Using Semantic Similarity Analysis

A Flask web application that detects copied **and paraphrased** text. Every sentence of a submitted document is
compared by meaning against a reference repository (and, optionally, other users' submissions), then classified as
a *direct match*, *paraphrased match* or *original*.

On the labelled evaluation set the semantic engine reaches **F1 0.90 / ROC AUC 0.97**, compared with 0.67 / 0.75 for
lexical n-gram matching (`python evaluate.py`; results are shown on the admin *Evaluation* page).

## Features

| Role | Capabilities |
|---|---|
| **Student** | Upload PDF/DOCX/TXT or paste text · sentence-level report with highlighted matches and a match inspector · CSV export, print/PDF · re-run and delete own reports |
| **Lecturer** | Everything a student can do · view all submissions and reports · filter by verdict. Self-registered lecturer accounts need administrator approval |
| **Administrator** | Dashboard (KPIs, daily trend, verdict mix, index health) · user management (create, approve, roles, deactivate, random temporary passwords) · repository management (add, remove, promote submissions, rebuild index) · thresholds and options · audit log · evaluation results |

**Verdicts.** `Plagiarism suspected` when mean document similarity ≥ the verdict threshold (default 0.50, the
evaluated operating point); `Review recommended` when any sentence is a direct copy, or at least 3 sentences and the
configured share of sentences are flagged; otherwise `Likely original`.

## Architecture

```
app.py               entry point (python app.py / gunicorn app:app)
config.py            environment-driven configuration
engine.py            semantic engine: preprocessing, synonym lexicon, TF-IDF + LSA (or Sentence-BERT)
evaluate.py          benchmark against lexical / TF-IDF / LSA baselines
checker/
  __init__.py        app factory, error pages, CLI commands
  db.py              SQLite schema, migrations, seeding
  services.py        text extraction, in-memory semantic index, analysis
  security.py        CSRF, auth decorators, security headers, audit log
  auth.py            sign in (DB-backed lockout), registration, sign out
  views.py           dashboard, checks, reports, documents, profile
  admin.py           admin pages
  templates/, static/
data/                seed passages, background corpus, evaluation results
tests/               pytest suite (python -m pytest -q)
railway.json         Railway build/deploy settings
.github/workflows/   CI: tests, production smoke test, Docker build
```

The semantic index is rebuilt automatically whenever the repository changes (each worker detects the change from
the database), and other submissions are embedded on demand and cached.

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python app.py                     # http://127.0.0.1:5000
```

The database is created in `instance/` on first start. In development, demo accounts are seeded:
`student / password123`, `lecturer / password123`, `admin / admin123`.

Run the tests with `python -m pytest -q`.

## Mobile & cross-platform

The interface is responsive from 320 px phones to wide desktops and is an installable **Progressive Web App**:

- **Phones:** a bottom tab bar with a floating *Check* button, a swipe-to-close drawer, tables that become tappable cards, a bottom-sheet match inspector on reports, safe-area support for notched iPhones and Android gesture bars, and 16 px inputs so iOS Safari does not zoom.
- **Install:** "Add to Home Screen" on iOS/Android, or *Install app* in Chrome/Edge on desktop. Static assets are cached and an offline page is shown without a connection. Private pages and reports are never cached.
- **Accessibility:** light and dark themes (follows the OS, with a manual toggle), keyboard navigation, reduced-motion and Windows high-contrast support, and status shown with icon + label, never colour alone.

## Deploy to Railway

The repository is ready for Railway: `railway.json` (Dockerfile build, `/healthz` health check, restart policy),
`Dockerfile` + `docker-entrypoint.sh` (non-root, volume permissions handled), and GitHub Actions CI.

1. **Push to GitHub.** CI (`.github/workflows/ci.yml`) runs the test suite, a production Gunicorn smoke test and a
   Docker build/run on every push.
2. **Create the service.** Railway → *New Project* → *Deploy from GitHub repo* → pick this repository. Railway
   detects `railway.json` and builds the Dockerfile.
3. **Attach a volume** (required, because data lives in SQLite): service → *Settings → Volumes* → *Add volume*, mount path
   **`/app/instance`**. Without it the database is reset on every deploy (the app logs a warning).
4. **Set variables:** service → *Variables → Raw Editor* → paste the contents of `deploy/railway.production.env`
   (generated locally with a random `SECRET_KEY` and admin password; the file is git-ignored). `PORT` is provided by Railway.
5. **Auto-deploy only green builds:** service → *Settings → Source* → enable **Wait for CI**. Each push to `main` then
   deploys automatically once GitHub Actions passes.
6. **Domain:** *Settings → Networking → Generate Domain* (or add a custom domain). Sign in with `ADMIN_USERNAME` /
   `ADMIN_PASSWORD`, then change the password from *Profile*.

Keep **one replica**: SQLite and the volume belong to a single instance. Scale up with `WEB_CONCURRENCY` (each
worker holds the semantic index in memory, roughly 150–250 MB).

### Other hosts (Docker)

```bash
docker build -t plagiarism-checker .
docker run -d -p 8000:8000 --env-file .env -v plagiarism-data:/app/instance plagiarism-checker
```

Without Docker: `pip install -r requirements.txt && gunicorn -c gunicorn.conf.py app:app`. Health check: `GET /healthz`.

### CLI

```bash
flask --app app init-db          # create / migrate the schema
flask --app app create-admin     # interactive administrator creation
flask --app app rebuild-index    # refit the semantic model
```

### Notes

- SQLite runs in WAL mode and is well suited to a single server. Each Gunicorn worker keeps its own copy of the
  semantic index in memory; tune `WEB_CONCURRENCY` to the available RAM.
- Installing `sentence-transformers` switches the engine to Sentence-BERT automatically. Re-tune the thresholds on
  the Settings page afterwards, because the score distribution changes.
- Scanned (image-only) PDFs are rejected because no text can be extracted; OCR is not included.
