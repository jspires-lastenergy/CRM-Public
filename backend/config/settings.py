import os
import sys
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
APP_ENV = os.getenv('APP_ENV', 'development')
if APP_ENV not in {'development', 'staging', 'production', 'test'}:
    raise ImproperlyConfigured('Invalid APP_ENV')
if 'test' in sys.argv and APP_ENV != 'test':
    raise ImproperlyConfigured('Run tests with APP_ENV=test and DEV_LOGIN_ENABLED=false')
DEBUG = APP_ENV == 'development'
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', '')
if not SECRET_KEY:
    raise ImproperlyConfigured('DJANGO_SECRET_KEY is required')
ALLOWED_HOSTS = [v.strip() for v in os.getenv('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',') if v.strip()]
DEV_LOGIN_ENABLED = os.getenv('DEV_LOGIN_ENABLED', 'false').lower() == 'true'
if DEV_LOGIN_ENABLED and APP_ENV != 'development':
    raise ImproperlyConfigured('Development login is only permitted in development')
INSTALLED_APPS = [
    'django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions',
    'django.contrib.messages', 'django.contrib.staticfiles', 'rest_framework',
    'allauth', 'allauth.account', 'allauth.socialaccount',
    'allauth.socialaccount.providers.google', 'identity', 'crm',
]
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware', 'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware', 'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware', 'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware', 'allauth.account.middleware.AccountMiddleware',
]
ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'
TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'DIRS': [BASE_DIR / 'templates'], 'APP_DIRS': True, 'OPTIONS': {'context_processors': [
    'django.template.context_processors.request', 'django.contrib.auth.context_processors.auth',
    'django.contrib.messages.context_processors.messages',
]}}]
AUTH_USER_MODEL = 'identity.User'
AUTHENTICATION_BACKENDS = ['django.contrib.auth.backends.ModelBackend', 'allauth.account.auth_backends.AuthenticationBackend']
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]
DATABASES = {'default': {
    'ENGINE': 'django.db.backends.postgresql', 'NAME': os.environ['POSTGRES_DB'],
    'USER': os.environ['POSTGRES_USER'], 'PASSWORD': os.environ['POSTGRES_PASSWORD'],
    'HOST': os.getenv('DB_HOST', 'db'), 'PORT': os.getenv('DB_PORT', '5432'), 'CONN_MAX_AGE': 0 if APP_ENV == 'test' else 60, 'OPTIONS': {'connect_timeout': 5},
    'TEST': {'NAME': 'test_crm'},
}}
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ['rest_framework.authentication.SessionAuthentication'],
    'DEFAULT_PERMISSION_CLASSES': ['identity.permissions.AppPermission'],
    'DEFAULT_PAGINATION_CLASS': 'config.pagination.Pagination', 'PAGE_SIZE': 50,
    'DEFAULT_THROTTLE_CLASSES': ['rest_framework.throttling.UserRateThrottle'],
    'DEFAULT_THROTTLE_RATES': {'user': os.getenv('API_USER_RATE', '300/min')},
}
GOOGLE_ALLOWED_DOMAINS = [d.strip().lower() for d in os.getenv('GOOGLE_ALLOWED_DOMAINS', '').split(',') if d.strip()]
GOOGLE_CONFIGURED = bool(os.getenv('GOOGLE_CLIENT_ID') and os.getenv('GOOGLE_CLIENT_SECRET') and GOOGLE_ALLOWED_DOMAINS)
SOCIALACCOUNT_PROVIDERS = {'google': {
    'APP': {'client_id': os.getenv('GOOGLE_CLIENT_ID', ''), 'secret': os.getenv('GOOGLE_CLIENT_SECRET', ''), 'key': ''},
    'SCOPE': ['profile', 'email'], 'AUTH_PARAMS': {'prompt': 'select_account'}, 'OAUTH_PKCE_ENABLED': True,
}}
ACCOUNT_ADAPTER = 'identity.adapters.ClosedAccountAdapter'
SOCIALACCOUNT_ADAPTER = 'identity.adapters.ApprovedGoogleAdapter'
SOCIALACCOUNT_STORE_TOKENS = False
SOCIALACCOUNT_AUTO_SIGNUP = False
SOCIALACCOUNT_LOGIN_ON_GET = False
SOCIALACCOUNT_EMAIL_AUTHENTICATION = False
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = False
ACCOUNT_EMAIL_VERIFICATION = 'none'
LOGIN_REDIRECT_URL = '/'
ACCOUNT_LOGOUT_REDIRECT_URL = '/'
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_AGE = 28800
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_TRUSTED_ORIGINS = [v.strip() for v in os.getenv('CSRF_TRUSTED_ORIGINS', '').split(',') if v.strip()]
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
if APP_ENV in {'staging', 'production'}:
    for required in ['DJANGO_ALLOWED_HOSTS', 'CSRF_TRUSTED_ORIGINS', 'GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'GOOGLE_ALLOWED_DOMAINS']:
        if not os.getenv(required):
            raise ImproperlyConfigured(f'{required} is required outside development')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    if os.getenv('TRUST_PROXY_HTTPS') == 'true':
        SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_TZ = True
TIME_ZONE = 'UTC'
BUSINESS_TIME_ZONE = os.getenv('BUSINESS_TIME_ZONE', 'America/Chicago')
REPORT_EMAIL_ENABLED = os.getenv('REPORT_EMAIL_ENABLED', 'false').lower() == 'true'
REPORT_EMAIL_TRANSPORT = os.getenv('REPORT_EMAIL_TRANSPORT', 'smtp')
GMAIL_SENDING_ENABLED = os.getenv('GMAIL_SENDING_ENABLED', 'false').lower() == 'true'
GMAIL_TOKEN_ENCRYPTION_KEY = os.getenv('GMAIL_TOKEN_ENCRYPTION_KEY', '')
if REPORT_EMAIL_TRANSPORT not in {'smtp', 'gmail'}:
    raise ImproperlyConfigured('REPORT_EMAIL_TRANSPORT must be smtp or gmail.')
if GMAIL_SENDING_ENABLED:
    from cryptography.fernet import Fernet
    try:
        Fernet(GMAIL_TOKEN_ENCRYPTION_KEY.encode())
    except (ValueError, TypeError):
        raise ImproperlyConfigured('Gmail sending requires a dedicated Fernet GMAIL_TOKEN_ENCRYPTION_KEY.') from None
    if not GOOGLE_CONFIGURED:
        raise ImproperlyConfigured('Configure Google OAuth before enabling Gmail sending.')
if REPORT_EMAIL_ENABLED and REPORT_EMAIL_TRANSPORT == 'gmail' and not GMAIL_SENDING_ENABLED:
    raise ImproperlyConfigured('Enable and configure Gmail sending before enabling Gmail report delivery.')
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.getenv('EMAIL_HOST', '')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'true').lower() == 'true'
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', '')
# Dedicated CRM mailbox: emails forwarded to it are staged in Email Staging (read over IMAP).
# The address and app password default to the outbound SMTP account, since one mailbox does both.
INTAKE_IMAP_ENABLED = os.getenv('INTAKE_IMAP_ENABLED', 'false').lower() == 'true'
INTAKE_IMAP_HOST = os.getenv('INTAKE_IMAP_HOST', 'imap.gmail.com')
INTAKE_IMAP_PORT = int(os.getenv('INTAKE_IMAP_PORT', '993'))
INTAKE_IMAP_USER = os.getenv('INTAKE_IMAP_USER', '') or EMAIL_HOST_USER
INTAKE_IMAP_PASSWORD = os.getenv('INTAKE_IMAP_PASSWORD', '') or EMAIL_HOST_PASSWORD
# One mailbox can serve every environment: each reads its own folder (a Gmail label filled by a filter on a plus address,
# e.g. crm+staging@ -> "CRM Staging"), so environments never take each other's forwards. Production reads the inbox.
INTAKE_IMAP_FOLDER = os.getenv('INTAKE_IMAP_FOLDER', 'INBOX').strip() or 'INBOX'
# Non-production emails are tagged so recipients can tell test mail from real mail.
EMAIL_SUBJECT_TAG = {'development': '[Dev] ', 'staging': '[Staging] '}.get(APP_ENV, '')
if INTAKE_IMAP_ENABLED and not (INTAKE_IMAP_USER and INTAKE_IMAP_PASSWORD):
    raise ImproperlyConfigured('The intake mailbox needs INTAKE_IMAP_USER/PASSWORD (or EMAIL_HOST_USER/PASSWORD).')
CRM_PUBLIC_URL = os.getenv('CRM_PUBLIC_URL', 'http://localhost:3000')
REPORT_MESSAGE_DOMAIN = os.getenv('REPORT_MESSAGE_DOMAIN', 'crm.invalid')
if REPORT_EMAIL_ENABLED and REPORT_EMAIL_TRANSPORT == 'smtp' and (not EMAIL_HOST or not DEFAULT_FROM_EMAIL or '\n' in DEFAULT_FROM_EMAIL or '\r' in DEFAULT_FROM_EMAIL):
    raise ImproperlyConfigured('Report email requires EMAIL_HOST and a valid DEFAULT_FROM_EMAIL.')
from zoneinfo import ZoneInfo
ZoneInfo(BUSINESS_TIME_ZONE)
LANGUAGE_CODE = 'en-us'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
SERVE_FRONTEND = os.getenv('SERVE_FRONTEND', 'false').lower() == 'true'
if SERVE_FRONTEND:
    from .frontend import immutable_asset, static_headers
    frontend_dist = BASE_DIR / 'frontend_dist'
    if not (frontend_dist / 'index.html').is_file():
        raise ImproperlyConfigured('SERVE_FRONTEND requires the built frontend bundle. Use Dockerfile.cloudrun.')
    # The SPA uses hash routes and root-relative brand/assets. Serve only collected files.
    STATIC_URL = '/'
    # Private uploads remain in PostgreSQL behind /api/attachments/, never static files.
    MEDIA_URL = '/media/'
    STATICFILES_DIRS = [frontend_dist]
    WHITENOISE_INDEX_FILE = True
    WHITENOISE_IMMUTABLE_FILE_TEST = immutable_asset
    WHITENOISE_ADD_HEADERS_FUNCTION = static_headers
    MIDDLEWARE.insert(1, 'config.frontend.FrontendSecurityMiddleware')
STORAGES = {'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}, 'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'}}
LOGGING = {'version': 1, 'disable_existing_loggers': False, 'handlers': {'console': {'class': 'logging.StreamHandler'}}, 'root': {'handlers': ['console'], 'level': 'INFO'}}
