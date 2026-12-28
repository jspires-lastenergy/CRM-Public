from pathlib import Path
from tempfile import TemporaryDirectory
from django.conf import settings
from django.test import SimpleTestCase, override_settings
from .frontend import immutable_asset, static_headers


class PackagedFrontendTests(SimpleTestCase):
    def setUp(self):
        self.bundle = TemporaryDirectory()
        self.addCleanup(self.bundle.cleanup)
        root = Path(self.bundle.name)
        (root / 'assets').mkdir()
        (root / 'brand').mkdir()
        (root / 'index.html').write_text('<html><script src="/assets/index-AbCdef123.js"></script></html>')
        (root / 'assets/index-AbCdef123.js').write_text('/* packaged application */')
        (root / 'brand/logo.svg').write_text('<svg></svg>')
        self.config = override_settings(
            DEBUG=False, ALLOWED_HOSTS=['testserver'], STATIC_ROOT=root, STATIC_URL='/',
            WHITENOISE_AUTOREFRESH=False, WHITENOISE_USE_FINDERS=False, WHITENOISE_INDEX_FILE=True,
            WHITENOISE_IMMUTABLE_FILE_TEST=immutable_asset,
            WHITENOISE_ADD_HEADERS_FUNCTION=static_headers,
            MIDDLEWARE=[settings.MIDDLEWARE[0], 'config.frontend.FrontendSecurityMiddleware', *settings.MIDDLEWARE[1:]],
        )
        self.config.enable()
        self.addCleanup(self.config.disable)

    def test_index_and_assets_have_cache_and_security_headers(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertIn("frame-ancestors 'none'", response['Content-Security-Policy'])
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        response = self.client.get('/assets/index-AbCdef123.js')
        self.assertEqual(response.status_code, 200)
        self.assertIn('immutable', response['Cache-Control'])
        self.assertEqual(self.client.get('/brand/logo.svg').status_code, 200)

    def test_static_handler_does_not_expose_source_or_replace_api_errors(self):
        for path in ['/.env', '/config/settings.py', '/frontend_dist/index.html', '/api/does-not-exist/']:
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get('/api/admin/users/').status_code, 403)
        self.assertIsNone(self.client.get('/api/session/').json()['user'])
        self.assertEqual(self.client.get('/', HTTP_HOST='unapproved.example.invalid').status_code, 400)
