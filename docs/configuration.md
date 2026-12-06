# Project Configuration

Source: `api_proj/settings.py`

## Installed apps

Django contrib apps (admin, auth, contenttypes, sessions, messages, staticfiles), plus:

- `rest_framework`
- `corsheaders`
- `rest_framework_simplejwt.token_blacklist`: tracks issued refresh tokens (`OutstandingToken`) and revoked ones (`BlacklistedToken`). Its migrations ship with simplejwt and must be applied with `migrate`. The tables grow with every login, so periodically run `python manage.py flushexpiredtokens` to delete expired rows (e.g. from cron).
- `core`, the project's only app

## Middleware order

1. `corsheaders.middleware.CorsMiddleware` (must be first so CORS headers are added to every response)
2. `SecurityMiddleware`
3. `SessionMiddleware`
4. `CommonMiddleware`
5. `CsrfViewMiddleware`
6. `AuthenticationMiddleware`
7. `MessageMiddleware`
8. `XFrameOptionsMiddleware`

How a request moves through the stack:

```mermaid
flowchart LR
    R["HTTP request"] --> CORS["CorsMiddleware"] --> SEC["Security"] --> SES["Session"] --> COM["Common"] --> CSRF["Csrf"] --> AUTH["Authentication"] --> MSG["Message"] --> XF["XFrameOptions"]
    XF --> URL["ROOT_URLCONF<br/>api_proj.urls"]
    URL --> DRF["DRF APIView"]
    DRF --> JWT{"JWTAuthentication +<br/>permission check"}
    JWT -- "AllowAny view or valid token" --> VIEW["View method"]
    JWT -- "missing / invalid token" --> E401["401"]
```

## Database

PostgreSQL via `django.db.backends.postgresql`. Every setting comes from the environment, with `postgres@localhost:5432` as the default. There is no SQLite fallback. `DEFAULT_AUTO_FIELD` is `BigAutoField`, but all of this project's models declare UUID primary keys explicitly.

## Custom user model

`AUTH_USER_MODEL = 'core.User'`. See [data-model.md](data-model.md).

## Django REST Framework

```python
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ('rest_framework_simplejwt.authentication.JWTAuthentication',),
    'DEFAULT_PERMISSION_CLASSES': ('rest_framework.permissions.IsAuthenticated',),
}
```

Every view requires a valid JWT unless it sets `permission_classes = [AllowAny]`. `RegisterView`, `PasswordResetRequestView` and `PasswordResetConfirmView` do (and also set `authentication_classes = []`). The login and refresh views are simplejwt's own, and they are public because simplejwt's `TokenObtainPairView` and `TokenRefreshView` set `AllowAny` themselves.

## JWT (simplejwt)

| Setting | Value |
|---|---|
| Access token lifetime | 60 minutes |
| Refresh token lifetime | 7 days |
| Header type | `Bearer` |

## Password reset and email

| Setting | Env var | Default |
|---|---|---|
| `FRONTEND_URL` | `FRONTEND_URL` | `http://localhost:5173` (base of the reset link; a trailing slash is stripped) |
| `PASSWORD_RESET_TIMEOUT` | none | `3600` seconds (hard-coded) |
| `EMAIL_BACKEND` | `EMAIL_BACKEND` | `django.core.mail.backends.console.EmailBackend` (prints emails to the server console) |
| `EMAIL_HOST` / `EMAIL_PORT` | `EMAIL_HOST` / `EMAIL_PORT` | `localhost` / `25` |
| `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | same names | empty |
| `EMAIL_USE_TLS` | `EMAIL_USE_TLS` | `False` (the string `"True"` enables it, like `DEBUG`) |
| `EMAIL_TIMEOUT` | `EMAIL_TIMEOUT` | `10` seconds (socket timeout for SMTP) |
| `DEFAULT_FROM_EMAIL` | `DEFAULT_FROM_EMAIL` | `webmaster@localhost` |

For real delivery set `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend` plus the SMTP variables. The production values (Google Workspace SMTP relay, no auth) and the DNS status are in [deployment.md](deployment.md#production-email-google-workspace-smtp-relay).

## CORS

`CORS_ALLOWED_ORIGINS` comes from the comma-separated env var (default `http://localhost:5173`).

## External services

These are configured outside `settings.py`, in modules that read `os.environ` at import time:

| Service | Module | Env vars | Behaviour if unset |
|---|---|---|---|
| Judge0 (RapidAPI) | `core/judge0.py` | `JUDGE0_API_KEY`, `JUDGE0_API_HOST` | The app starts, but `/run/` returns 502. |
| HubSpot CRM | `core/hub_spot.py` | `HS_SERVICE_KEY` | **The app fails to start** (exception at import). |

## Logging

No `LOGGING` setting is configured. The HubSpot failure warnings from the `core.views` logger go to stderr through Python's last-resort handler. See [hubspot.md](hubspot.md).

## Other

| Setting | Value |
|---|---|
| `TIME_ZONE` / `USE_TZ` | `UTC` / `True` |
| `LANGUAGE_CODE` | `en-us` |
| `STATIC_URL` | `static/` (no `STATIC_ROOT` is configured, so the admin's static files are not collected for production) |
| Password validators | Django's four defaults (similarity, min length, common, numeric) |
| `ROOT_URLCONF` | `api_proj.urls` |
| `WSGI_APPLICATION` | `api_proj.wsgi.application` |

## Entry points

- `api_proj/wsgi.py`: used by gunicorn in the Docker image.
- `api_proj/asgi.py`: standard Django ASGI entry. It is unused by the shipped Dockerfile.
- `manage.py`: management CLI.
