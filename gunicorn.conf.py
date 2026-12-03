"""Gunicorn settings. Override any value with environment variables (e.g. WEB_CONCURRENCY=4)."""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
# Each worker holds its own copy of the semantic index in memory; threads share it.
workers = int(os.environ.get('WEB_CONCURRENCY', '2'))
threads = int(os.environ.get('GUNICORN_THREADS', '4'))
worker_class = 'gthread'
timeout = int(os.environ.get('GUNICORN_TIMEOUT', '120'))   # large documents can take a while to analyse
graceful_timeout = 30
keepalive = 5
max_requests = 1000
max_requests_jitter = 100
accesslog = '-'
errorlog = '-'
loglevel = os.environ.get('LOG_LEVEL', 'info').lower()
# Railway (and most PaaS) terminate TLS at a proxy whose address is not fixed.
forwarded_allow_ips = os.environ.get('FORWARDED_ALLOW_IPS', '*' if os.environ.get('RAILWAY_ENVIRONMENT') else '127.0.0.1')
# Load the app once in the master: the schema/migrations run a single time before workers fork.
preload_app = True
