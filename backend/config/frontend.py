import re


def immutable_asset(path, url):
    # Vite asset names and Django manifest filenames both contain a content hash.
    return bool(re.search(r'/assets/[^/]+-[A-Za-z0-9_-]{8,}\.(js|css)$', url)
                or re.search(r'\.[a-f0-9]{12}\.[^/]+$', url))


def static_headers(headers, path, url):
    if str(path).endswith('/index.html'):
        headers['Cache-Control'] = 'no-store'


class FrontendSecurityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Validate Host even when WhiteNoise serves a file before Django's views.
        request.get_host()
        response = self.get_response(request)
        response['Content-Security-Policy'] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self' https://accounts.google.com"
        )
        response['Referrer-Policy'] = 'same-origin'
        return response
