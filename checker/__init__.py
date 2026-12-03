"""Plagiarism Checker Using Semantic Similarity Analysis.

Four tiers: presentation (Jinja templates + static assets), application (Flask blueprints),
semantic processing (services.py + engine.py) and database (db.py, SQLite).
"""
import logging
import os
import sys
from datetime import datetime

import click
from flask import Flask, g, render_template, request, url_for
from werkzeug.exceptions import HTTPException

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from config import Config  # noqa: E402

from . import db as dbmod  # noqa: E402
from .security import check_csrf, csrf_token, is_admin, is_staff, load_user, set_security_headers  # noqa: E402

__version__ = '2.1.0'


def create_app(overrides=None):
    app = Flask(__name__, instance_path=Config.INSTANCE_DIR, instance_relative_config=False)
    app.config.from_object(Config())
    if overrides:
        app.config.update(overrides)

    logging.basicConfig(level=app.config['LOG_LEVEL'],
                        format='%(asctime)s %(levelname)s [%(name)s] %(message)s', stream=sys.stdout)

    if app.config['TRUST_PROXY']:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    _production_checks(app)

    app.config['REVISION'] = _revision()
    dbmod.init_db(app)
    app.teardown_appcontext(dbmod.close_db)

    @app.before_request
    def _before():
        load_user()
        check_csrf()

    app.after_request(set_security_headers)

    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .views import bp as main_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)

    _register_template_helpers(app)
    _register_error_handlers(app)
    _register_cli(app)
    return app


def _revision():
    """Deployed commit: the REVISION file written by CI, else Railway's git SHA, else 'dev'."""
    try:
        with open(os.path.join(ROOT, 'REVISION')) as f:
            rev = f.read().strip()
            if rev:
                return rev
    except OSError:
        pass
    return os.environ.get('RAILWAY_GIT_COMMIT_SHA') or 'dev'


def _production_checks(app):
    """Log loud, actionable warnings for risky production configuration (never block start-up)."""
    cfg, log = app.config, app.logger
    if not cfg.get('PRODUCTION'):
        return
    if cfg.get('SEED_DEMO_USERS'):
        log.warning('SEED_DEMO_USERS is enabled in production: demo accounts with known passwords exist.')
    if not os.environ.get('SECRET_KEY'):
        log.warning('SECRET_KEY is not set; using a key stored in %s. Set SECRET_KEY explicitly.', cfg['INSTANCE_DIR'])
    if cfg.get('ON_RAILWAY') and not os.environ.get('RAILWAY_VOLUME_MOUNT_PATH'):
        log.warning('No Railway volume is attached: the SQLite database will be LOST on every redeploy. '
                    'Attach a volume (mount path /app/instance) to this service.')
    if not (cfg.get('ADMIN_USERNAME') and cfg.get('ADMIN_PASSWORD')):
        log.warning('ADMIN_USERNAME / ADMIN_PASSWORD are not set; no administrator will be bootstrapped.')
    elif len(cfg['ADMIN_PASSWORD']) < 12:
        log.warning('ADMIN_PASSWORD is shorter than 12 characters; use a stronger password.')


def _register_template_helpers(app):
    def url_with(**changes):
        """Current URL with some query arguments replaced (used for pagination and filters)."""
        args = request.args.to_dict()
        args.update(changes)
        args = {k: v for k, v in args.items() if v not in (None, '')}
        return url_for(request.endpoint, **(request.view_args or {}), **args)

    app.add_template_global(csrf_token)
    app.add_template_global(url_with)
    app.add_template_global(is_staff)
    app.add_template_global(is_admin)

    @app.context_processor
    def inject():
        user = g.get('user')
        pending = 0
        if user is not None and user['role'] == 'Administrator':
            pending = dbmod.scalar('SELECT COUNT(*) FROM users WHERE is_active=0') or 0
        return dict(current_user=user, app_version=__version__, max_upload_mb=app.config['MAX_UPLOAD_MB'],
                    pending_users=pending)

    @app.template_filter('dt')
    def fmt_dt(value, fmt='%d %b %Y, %H:%M'):
        if not value:
            return '—'
        try:
            return datetime.strptime(value[:19], '%Y-%m-%d %H:%M:%S').strftime(fmt)
        except ValueError:
            return value

    @app.template_filter('first_name')
    def first_name(full_name):
        titles = {'dr', 'prof', 'professor', 'mr', 'mrs', 'ms', 'miss', 'engr', 'rev', 'sir'}
        parts = [p for p in (full_name or '').split() if p.lower().rstrip('.') not in titles]
        return parts[0] if parts else (full_name or '')

    @app.template_filter('pct')
    def fmt_pct(value, scale=100):
        return f'{(value or 0) * scale:.0f}%'

    @app.template_filter('num')
    def fmt_num(value):
        return f'{value or 0:,}'


def _register_error_handlers(app):
    messages = {
        400: ('Bad request', 'The request could not be processed.'),
        403: ('Access denied', 'You do not have permission to view this page.'),
        404: ('Page not found', 'The page or record you are looking for does not exist or was removed.'),
        405: ('Method not allowed', 'This action is not available here.'),
        413: ('File too large', f'Uploads are limited to {app.config["MAX_UPLOAD_MB"]} MB.'),
        500: ('Something went wrong', 'An unexpected error occurred. The problem has been logged.'),
    }

    @app.errorhandler(HTTPException)
    def http_error(e):
        title, default = messages.get(e.code, (e.name, e.description))
        desc = e.description if e.code == 400 and e.description else default
        if request.path.startswith('/api/') or request.accept_mimetypes.best == 'application/json':
            return {'error': title, 'message': desc}, e.code
        return render_template('errors/error.html', code=e.code, title=title, message=desc), e.code

    @app.errorhandler(Exception)
    def unhandled(e):
        app.logger.exception('Unhandled error on %s %s', request.method, request.path)
        title, desc = messages[500]
        return render_template('errors/error.html', code=500, title=title, message=desc), 500


def _register_cli(app):
    @app.cli.command('init-db')
    def init_db_cmd():
        """Create or migrate the database schema."""
        dbmod.init_db(app)
        click.echo(f'Database ready at {app.config["DATABASE"]}')

    @app.cli.command('create-admin')
    @click.option('--username', prompt=True)
    @click.option('--full-name', prompt=True, default='System Administrator')
    @click.option('--email', prompt=True, default='')
    @click.password_option()
    def create_admin(username, full_name, email, password):
        """Create an administrator account."""
        if len(password) < 8:
            raise click.BadParameter('Password must be at least 8 characters.')
        conn = dbmod.connect(app.config['DATABASE'])
        try:
            dbmod.create_user(conn, full_name, username, email or None, password, dbmod.ROLE_IDS['Administrator'])
            conn.commit()
        except Exception as e:  # noqa: BLE001
            raise click.ClickException(f'Could not create user: {e}')
        finally:
            conn.close()
        click.echo(f'Administrator {username!r} created.')

    @app.cli.command('rebuild-index')
    def rebuild_index():
        """Re-fit the semantic model on the current repository."""
        from .services import index
        with app.app_context():
            index.ensure(force=True)
            click.echo(index.status())
