from pathlib import Path
import os
from dotenv import load_dotenv
from datetime import timedelta

load_dotenv(Path(__file__).resolve().parent.parent / '.env')

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ['SECRET_KEY'] if os.environ.get('SECRET_KEY') else 'dev-only-insecure-key-replace-in-env'
DEBUG = os.environ.get('DEBUG', 'True') == 'True'
ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'corsheaders',
    'rest_framework_simplejwt.token_blacklist',
    'core',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'api_proj.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'api_proj.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME') or 'postgres',
        'USER': os.environ.get('DB_USER') or 'postgres',
        'PASSWORD': os.environ.get('DB_PASSWORD') or '',
        'HOST': os.environ.get('DB_HOST') or 'localhost',
        'PORT': os.environ.get('DB_PORT') or '5432',
    }
}

AUTH_USER_MODEL = 'core.User'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

CORS_ALLOWED_ORIGINS = os.environ.get('CORS_ALLOWED_ORIGINS', 'http://localhost:5173').split(',')
# Let the browser read Retry-After on 429 responses from cross-origin calls.
CORS_EXPOSE_HEADERS = ['Retry-After']

# Shared cache (throttle counters, run-result cache). 'db' uses the
# django_cache table (run `manage.py createcachetable`); 'locmem' is per-process.
if (os.environ.get('CACHE_BACKEND') or 'db') == 'locmem':
    CACHES = {'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'OPTIONS': {'MAX_ENTRIES': 50000},
    }}
else:
    CACHES = {'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': 'django_cache',
        # Default is 300 with alphabetical culling, which would evict run
        # results and throttle counters early.
        'OPTIONS': {'MAX_ENTRIES': 50000},
    }}

THROTTLE_DEFAULTS = {
    'password_reset': '5/hour',
    'password_reset_email': '3/hour',
    'password_reset_confirm': '10/hour',
    'login': '10/min',
    'register': '10/hour',
    'refresh': '30/min',
    'code_run': '10/min',
}

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    # Throttles are attached per view; there are no global throttle classes.
    'DEFAULT_THROTTLE_RATES': {
        scope: os.environ.get(f'THROTTLE_{scope.upper()}') or rate
        for scope, rate in THROTTLE_DEFAULTS.items()
    },
    # Number of trusted reverse proxies in front of the app (1 = nginx/Caddy).
    # 0 (default) = use REMOTE_ADDR only and ignore X-Forwarded-For. Do NOT use
    # None: DRF then keys on the whole client-sent X-Forwarded-For header,
    # which any client can randomize to bypass the IP throttles.
    'NUM_PROXIES': int(os.environ.get('NUM_PROXIES') or 0),
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'AUTH_HEADER_TYPES': ('Bearer',),
}

# Password reset / email
FRONTEND_URL = os.environ.get('FRONTEND_URL') or 'http://localhost:5173'
PASSWORD_RESET_TIMEOUT = 3600  # seconds (1 hour)

EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND') or 'django.core.mail.backends.console.EmailBackend'
EMAIL_HOST = os.environ.get('EMAIL_HOST') or 'localhost'
EMAIL_PORT = int(os.environ.get('EMAIL_PORT') or 25)
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER') or ''
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD') or ''
EMAIL_TIMEOUT = int(os.environ.get('EMAIL_TIMEOUT') or 10)
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'False') == 'True'
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL') or 'webmaster@localhost'
