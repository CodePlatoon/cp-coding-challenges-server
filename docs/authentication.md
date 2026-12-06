# Authentication and Registration

Sources: `core/models.py` (`User`, `UserManager`), `core/serializers.py` (`RegisterSerializer`), `core/views.py` (`RegisterView`), `api_proj/settings.py`, `api_proj/urls.py`.

## Mechanism

JWT through `djangorestframework-simplejwt`. Clients send `Authorization: Bearer <access>`. Access tokens last 60 minutes and refresh tokens last 7 days. See [configuration.md](configuration.md).

`IsAuthenticated` is the global default. A view must opt out explicitly with `AllowAny` to be public. `RegisterView`, `PasswordResetRequestView` and `PasswordResetConfirmView` do (simplejwt's login and refresh views are public themselves).

## Custom user

`core.User` extends `AbstractBaseUser` and `PermissionsMixin`:

- `email` is the `USERNAME_FIELD` and is unique, so there is no username.
- The primary key is a UUID.
- `hubspot_id` is the id of the applicant's HubSpot contact, set at registration. It is `None` only for accounts created before the HubSpot integration.
- `completed` is a boolean that is set to true by `PATCH /api/user/complete/`.
- `is_active` and `is_staff` follow the usual Django semantics.

`UserManager.create_user` requires an email, normalizes it, and hashes the password with `set_password`. `create_superuser` defaults `is_staff` and `is_superuser` to true.

## Registration flow (`RegisterView.post`)

1. Validate with `RegisterSerializer` (valid email, unique, password of 8+ characters). On failure it returns 400.
2. **HubSpot gate:** `RegisterSerializer.validate_email` calls `get_contact_id_by_email`. If it returns `None`, validation fails with a 400: *"This email is not found, ensure to use the same email from step 1 of the application"*. Otherwise the contact id is kept for step 3.
3. Create the user with `hubspot_id` set.
4. Load all `CodingChallenge` rows. If there are fewer than 3, return 500 ("Run seed_challenges first").
5. `random.sample(all_challenges, 3)` picks the assignments.
6. `bulk_create` makes 3 `SelectedChallenge` rows, each with `submission = challenge.init_temp`.
7. **HubSpot update:** `sync_hubspot` sets `coding_challenge_account_created` (today, UTC), `current_coding_challenge_step = "Challenge #1"` and `coding_challenge_completed = "false"`. A failure is logged and doesn't affect the response.
8. Issue a `RefreshToken.for_user(user)` and return both the access and refresh tokens (201).

The client is therefore logged in immediately after registering.

```mermaid
flowchart TD
    A["POST /api/auth/register/"] --> B{"Serializer field checks<br/>email format, unique,<br/>password >= 8"}
    B -- fail --> E400["400 field errors"]
    B -- ok --> C{"get_contact_id_by_email<br/>(HubSpot)"}
    C -- None --> E400H["400: This email is not found,<br/>ensure to use the same email<br/>from step 1 of the application"]
    C -- id --> D["create_user(email, password, hubspot_id)"]
    D --> F{">= 3 CodingChallenges?"}
    F -- no --> E500["500 Run seed_challenges first<br/>(user row already saved)"]
    F -- yes --> G["random.sample 3,<br/>bulk_create SelectedChallenge"]
    G --> H["sync_hubspot: account_created,<br/>step = Challenge #1, completed = false"]
    H --> I["201 access + refresh"]
```

See [hubspot.md](hubspot.md) for the HubSpot sequence in detail.

## Login and refresh

These use simplejwt's stock views (`/api/auth/login/`, `/api/auth/refresh/`). Login takes `email` and `password`, because `email` is the user model's `USERNAME_FIELD`. Login does not contact HubSpot.

```mermaid
sequenceDiagram
    actor FE as Frontend
    participant L as /api/auth/login/
    participant R as /api/auth/refresh/
    participant P as Protected view
    FE->>L: {email, password}
    L-->>FE: access (60 min) + refresh (7 days)
    FE->>P: Authorization: Bearer access
    P-->>FE: 200
    Note over FE,P: access token expires
    FE->>P: Authorization: Bearer expired access
    P-->>FE: 401
    FE->>R: {refresh}
    R-->>FE: new access
    FE->>P: Authorization: Bearer new access
    P-->>FE: 200
```

## Password reset

Two public endpoints (`PasswordResetRequestView`, `PasswordResetConfirmView`) use Django's `default_token_generator` and `urlsafe_base64_encode(force_bytes(user.pk))`. No model changes and no HubSpot calls.

- Request: the email is looked up with `email__iexact` among active users. The lookup prefers an exact email match, then falls back to a case-insensitive one ordered by pk. The response is always the same generic 200 (a malformed email gets 400, which reveals nothing about accounts). If a user matches, the email is sent through a bounded `ThreadPoolExecutor` (2 workers, `EMAIL_TIMEOUT` seconds per SMTP connection) so SMTP latency doesn't distinguish known from unknown emails. Send failures are logged.
- Link: `{FRONTEND_URL}/reset-password?uid=<uid>&token=<token>`. Tokens expire after `PASSWORD_RESET_TIMEOUT` (3600 s) and are single-use, because the token hash includes the password hash and `last_login`.
- Confirm: decode uid, load the user, reject inactive users, check the token, then `set_password`. Every uid or token failure returns the same 400 `{"token": [...]}`.

```mermaid
sequenceDiagram
    actor U as User
    participant FE as Frontend
    participant API as Django API
    participant M as Email
    U->>FE: enter email
    FE->>API: POST /api/auth/password-reset/ {email}
    API-->>FE: 200 generic detail (always)
    API--)M: reset link (only for an active match, async)
    M-->>U: email with /reset-password?uid&token
    U->>FE: open link, enter new password
    FE->>API: POST /api/auth/password-reset/confirm/ {uid, token, password}
    API-->>FE: 200 (or 400 invalid link / short password)
    FE->>U: redirect to /auth
```

`RegisterView` and both reset views set `authentication_classes = []`, so a stale or invalid `Authorization: Bearer` header is ignored instead of causing a 401.

### Session revocation on reset

`rest_framework_simplejwt.token_blacklist` is installed. Every refresh token issued by login, registration (`RefreshToken.for_user`) and refresh gets an `OutstandingToken` row. On a successful confirm, inside one `transaction.atomic()` with the password change, every `OutstandingToken` of that user is added to `BlacklistedToken`. `/api/auth/refresh/` then returns 401 for those refresh tokens, so every existing session is signed out once its access token expires.

**Access-token window:** access tokens are stateless and are not blacklisted, so already-issued access tokens keep working until they expire (at most 60 minutes). Logging in again after the reset issues fresh, working tokens.

## Authorization model

There are no roles or per-object permissions beyond ownership. Every challenge view filters on `applicant=request.user`, so users can only see and modify their own assignments. Staff access to the admin uses Django sessions and `is_staff`.
