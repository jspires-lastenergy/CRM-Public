"""Exercise a packaged image locally with synthetic settings and no real database credentials."""
import json
import re
import subprocess
import sys
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    image = sys.argv[1] if len(sys.argv) > 1 else 'crm-cloudrun:local'
    name = 'crm-cloudrun-check-' + uuid.uuid4().hex[:12]
    environment = {
        'APP_ENV': 'staging', 'DEV_LOGIN_ENABLED': 'false', 'PORT': '9091',
        'DJANGO_SECRET_KEY': 'disposable-image-check-not-a-live-secret',
        'DJANGO_ALLOWED_HOSTS': 'localhost,127.0.0.1', 'CSRF_TRUSTED_ORIGINS': 'https://localhost',
        'TRUST_PROXY_HTTPS': 'true', 'GOOGLE_CLIENT_ID': 'synthetic-client',
        'GOOGLE_CLIENT_SECRET': 'synthetic-secret', 'GOOGLE_ALLOWED_DOMAINS': 'example.invalid',
        'POSTGRES_DB': 'unused', 'POSTGRES_USER': 'unused', 'POSTGRES_PASSWORD': 'unused',
        'DB_HOST': '127.0.0.1', 'DB_PORT': '1', 'REPORT_EMAIL_ENABLED': 'false',
    }
    command = ['docker', 'run', '--detach', '--name', name, '--publish', '127.0.0.1::9091']
    for key, value in environment.items():
        command += ['--env', f'{key}={value}']
    command.append(image)
    opener = build_opener(NoRedirect())
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
        port = subprocess.check_output(['docker', 'port', name, '9091/tcp'], text=True).strip().rsplit(':', 1)[1]
        base = 'http://127.0.0.1:' + port

        def fetch(path, forwarded=True, headers=None, data=None):
            values = ({'X-Forwarded-Proto': 'https'} if forwarded else {}) | (headers or {})
            try:
                response = opener.open(Request(base + path, headers=values, data=data), timeout=5)
            except HTTPError as error:
                response = error
            with response:
                return response.status, response.headers, response.read()

        for _ in range(100):
            try:
                if fetch('/health/live/')[0] == 200:
                    break
            except (URLError, ConnectionError, TimeoutError):
                pass
            time.sleep(0.2)
        else:
            raise AssertionError('Packaged service did not start on PORT=9091.')

        status, headers, html = fetch('/')
        assert status == 200 and b'<div id="root">' in html
        assert headers['Cache-Control'] == 'no-store'
        assert headers['X-Content-Type-Options'] == 'nosniff'
        assert "frame-ancestors 'none'" in headers['Content-Security-Policy']
        assets = re.findall(r'(?:src|href)="(/assets/[^\"]+)"', html.decode())
        assert assets, 'Missing compiled assets'
        for asset in assets:
            status, headers, _ = fetch(asset)
            assert status == 200 and 'immutable' in headers['Cache-Control'], asset
        for asset in ['/brand/logo.svg', '/brand/blinker-regular.ttf', '/favicon.svg']:
            assert fetch(asset)[0] == 200, asset
        status, headers, body = fetch('/api/session/')
        session = json.loads(body)
        assert status == 200 and session['user'] is None and not session['devLoginEnabled']
        assert session['googleConfigured'] and 'Secure' in headers['Set-Cookie']
        assert fetch('/api/admin/users/')[0] == 403
        assert fetch('/accounts/google/login/', data=b'')[0] == 403  # CSRF protection
        assert fetch('/health/ready/')[0] == 503  # Deliberately absent database
        for path in ['/.env', '/config/settings.py', '/api/not-a-route/', '/api/dev-login/']:
            assert fetch(path)[0] == 404, path
        assert fetch('/', headers={'Host': 'unapproved.example.invalid'})[0] == 400
        assert fetch('/', forwarded=False)[0] == 301
        metadata = json.loads(subprocess.check_output(['docker', 'inspect', image], text=True))[0]
        assert metadata['Config']['User'] == 'app'
        assert not any(e.startswith(('DJANGO_SECRET_KEY=', 'POSTGRES_PASSWORD=', 'GOOGLE_CLIENT_SECRET=')) for e in metadata['Config']['Env'])
        subprocess.run(['docker', 'exec', name, 'python', '-c',
                        "from pathlib import Path; assert not Path('/app/.env').exists(); assert not list(Path('/app/templates').glob('*.pptx'))"], check=True)
        print('Cloud Run image passed: PORT, UI/assets, cache/security headers, session/CSRF, access denial, TLS redirect, missing-DB readiness, and image isolation.')
    finally:
        subprocess.run(['docker', 'rm', '--force', name], capture_output=True)


if __name__ == '__main__':
    main()
