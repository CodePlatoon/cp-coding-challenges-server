# API Reference

Routing: `api_proj/urls.py`. Views: `core/views.py`. Serializers: `core/serializers.py`.

All API routes are under `/api/`. Unless marked **public**, send `Authorization: Bearer <access token>`.

| Method | Path | View | Auth |
|---|---|---|---|
| POST | `/api/auth/register/` | `RegisterView` | public |
| POST | `/api/auth/login/` | simplejwt `TokenObtainPairView` | public |
| POST | `/api/auth/refresh/` | simplejwt `TokenRefreshView` | public |
| POST | `/api/auth/password-reset/` | `PasswordResetRequestView` | public |
| POST | `/api/auth/password-reset/confirm/` | `PasswordResetConfirmView` | public |
| GET | `/api/challenges/` | `ChallengeListView` | required |
| PATCH | `/api/challenges/<uuid>/save/` | `SaveSubmissionView` | required |
| POST | `/api/challenges/<uuid>/run/` | `RunCodeView` | required |
| PATCH | `/api/user/complete/` | `UserCompleteView` | required |
| — | `/admin/` | Django admin | session login |

> The `<uuid>` in the challenge routes is a **`SelectedChallenge` id**, not a `CodingChallenge` id. Lookups are scoped to `request.user`, so another user's id returns 404.

### Endpoint map and external side effects

```mermaid
flowchart LR
    subgraph Public["Public (AllowAny)"]
        REG["POST /api/auth/register/"]
        LOGIN["POST /api/auth/login/"]
        REF["POST /api/auth/refresh/"]
        PRR["POST /api/auth/password-reset/"]
        PRC["POST /api/auth/password-reset/confirm/"]
    end
    subgraph Auth["JWT required"]
        LIST["GET /api/challenges/"]
        SAVE["PATCH /api/challenges/{id}/save/"]
        RUN["POST /api/challenges/{id}/run/"]
        DONE["PATCH /api/user/complete/"]
    end
    DB[("PostgreSQL")]
    J0(["Judge0"])
    HS(["HubSpot"])
    MAIL(["SMTP / email backend"])

    PRR --> DB
    PRR -- "reset link (only if account is active)" --> MAIL
    PRC --> DB
    REG --> DB
    REG -- "verify email + set 3 properties" --> HS
    LOGIN --> DB
    LIST --> DB
    SAVE --> DB
    RUN --> DB
    RUN -- "execute code" --> J0
    RUN -- "advance step (first pass only)" --> HS
    DONE --> DB
    DONE -- "completed = true" --> HS
```

Typical call order from the frontend:

```mermaid
sequenceDiagram
    actor FE as Frontend
    participant API as Django API
    FE->>API: POST /api/auth/register/ (or /login/)
    API-->>FE: access + refresh tokens
    FE->>API: GET /api/challenges/
    API-->>FE: 3 assignments
    loop for each challenge
        FE->>API: PATCH /api/challenges/{id}/save/ (as the user types)
        FE->>API: POST /api/challenges/{id}/run/
        API-->>FE: passed / stdout / stderr
    end
    FE->>API: PATCH /api/user/complete/
    API-->>FE: 200 Application submitted
    Note over FE,API: When the access token expires (60 min), POST /api/auth/refresh/
```

---

## Rate limiting (429)

Throttled endpoints return `429` with body `{ "detail": "Request was throttled. Expected available in N seconds." }` and a `Retry-After: N` header (integer seconds). The body and status are identical for existing and non-existing accounts. Defaults (each overridable via `THROTTLE_<SCOPE>`, see [configuration.md](configuration.md)):

| Endpoint | Scope | Key | Default |
|---|---|---|---|
| `POST /api/auth/login/` | `login` | IP | 10/min |
| `POST /api/auth/refresh/` | `refresh` | IP | 30/min |
| `POST /api/auth/register/` | `register` | IP | 10/hour |
| `POST /api/auth/password-reset/` | `password_reset` | IP | 5/hour |
| `POST /api/auth/password-reset/` | `password_reset_email` | sha256 of normalized email | 3/hour |
| `POST /api/auth/password-reset/confirm/` | `password_reset_confirm` | IP | 10/hour |
| `POST /api/challenges/<uuid>/run/` | `code_run` | user | 10/min |

`save/` and `GET /api/challenges/` are not throttled. Response bodies of login, refresh and register are unchanged apart from the new 429.

## POST `/api/auth/register/`

Creates a user, linked to an existing HubSpot contact, and assigns 3 random challenges. See [authentication.md](authentication.md) and [hubspot.md](hubspot.md).

Request:
```json
{ "email": "a@example.com", "password": "at-least-8-chars" }
```

| Status | Body |
|---|---|
| 201 | `{ "access": "...", "refresh": "..." }` |
| 400 | DRF field errors (invalid or duplicate email, password under 8 characters) |
| 400 | `{ "email": ["This email is not found, ensure to use the same email from step 1 of the application"] }`: the email isn't a HubSpot contact, or the HubSpot lookup failed |
| 429 | throttled (see above) |
| 500 | `{ "detail": "Not enough challenges in the database. Run seed_challenges first." }` |

**HubSpot side effects on 201:** `coding_challenge_account_created` = today (UTC), `current_coding_challenge_step` = `"Challenge #1"`, `coding_challenge_completed` = `"false"`. A failed update is logged and does not change the response.

## POST `/api/auth/login/`

Body `{ "email", "password" }`. Returns `{ "access", "refresh" }` (simplejwt standard).

## POST `/api/auth/refresh/`

Body `{ "refresh" }`. Returns `{ "access" }`.

## POST `/api/auth/password-reset/`

Public, with authentication disabled (a stale `Authorization` header is ignored, never a 401). Requests a password-reset email. Makes no HubSpot calls. See [authentication.md](authentication.md).

Request:
```json
{ "email": "a@example.com" }
```

| Status | Body |
|---|---|
| 200 | `{ "detail": "If an account exists for that email, a reset link has been sent." }` |
| 400 | `{ "email": ["Enter a valid email address."] }` (also `"This field is required."`): malformed or missing email only |
| 429 | throttled per IP and per email (see above) |

The 200 is identical whether or not an active account matches (case-insensitive). When one does, an email with this link is sent: `{FRONTEND_URL}/reset-password?uid=<urlsafe base64 of user pk>&token=<token>`. The link expires after `PASSWORD_RESET_TIMEOUT` (1 hour) and stops working once the password changes. Sending is queued on a small thread pool (2 workers, SMTP timeout `EMAIL_TIMEOUT`), and a failure is logged and does not change the response.

## POST `/api/auth/password-reset/confirm/`

Public, with authentication disabled (a stale `Authorization` header is ignored). Sets a new password from a reset link.

Request:
```json
{ "uid": "<from link>", "token": "<from link>", "password": "at-least-8-chars" }
```

| Status | Body |
|---|---|
| 200 | `{ "detail": "Your password has been reset." }` |
| 400 | `{ "token": ["This reset link is invalid or has expired."] }`: bad, tampered, expired or reused token, unknown or malformed uid, or inactive user |
| 400 | `{ "password": ["Ensure this field has at least 8 characters."] }` (or required) |
| 400 | `{ "uid": ["This field is required."] }` / `{ "token": [...] }` when missing |

The password rule is the same as registration (min 8, no Django validators). **Side effect on 200:** all of the user's outstanding refresh tokens are blacklisted (in the same transaction as the password change), so `/api/auth/refresh/` returns 401 for them. Already-issued access tokens keep working until they expire (at most 60 minutes).

## GET `/api/challenges/`

Returns the current user's 3 assignments, ordered by `challenge.order`.

```json
[
  {
    "id": "<selected-challenge uuid>",
    "challenge": {
      "id": "<coding-challenge uuid>",
      "mini_lesson": "# Lesson ...",
      "init_temp": "starter code",
      "order": 3
    },
    "submission": "user's current code",
    "passed": false
  }
]
```

The `tests` field is never serialized.

## PATCH `/api/challenges/<uuid>/save/`

Body `{ "submission": "<code>" }`. Stores the code and does **not** call Judge0.

- 200 `{ "status": "saved" }`
- 404 if the id doesn't belong to the user

A missing `submission` key saves an empty string.

## POST `/api/challenges/<uuid>/run/`

Body `{ "submission": "<code>" }` (optional; it falls back to the stored submission). Saves the code, then runs it with the challenge's tests on Judge0. See [code-execution.md](code-execution.md).

| Status | Body |
|---|---|
| 200 | `{ "passed": bool, "stdout": "...", "stderr": "..." }` |
| 400 | `{ "detail": "No code submitted." }` (empty or whitespace-only) |
| 404 | not the user's challenge |
| 429 | throttled (see above) |
| 502 | `{ "detail": "<Judge0 connection error>" }` |
| 504 | `{ "detail": "Code execution timed out. Please try again." }` |

`passed` in the response is the stored value. Once true it stays true, even if this particular run failed. Use `stderr` to see why the latest run failed.

**Result cache:** results are cached for 24 h per (assignment, submitted code, challenge test code), and a repeat identical run returns the cached `{ passed, stdout, stderr }` without calling Judge0. The response shape is the same. Only user-code outcomes are cached (Accepted, Wrong Answer, Compilation Error, Runtime Errors). 502/504 and Judge0-side errors (Internal Error, Time Limit Exceeded, Exec Format Error) are never cached. A cache hit still counts against the `code_run` throttle and still applies the `passed` flip and HubSpot sync.

**HubSpot side effect:** only on the run that first flips `passed` to true, `current_coding_challenge_step` is set to `"Challenge #2"`, `"Challenge #3"` or `"Completed"`, based on this challenge's position (1–3) among the user's assignments. See [hubspot.md](hubspot.md).

## PATCH `/api/user/complete/`

Marks the application as submitted. No body.

| Status | Body |
|---|---|
| 200 | `{ "detail": "Application submitted successfully." }` |
| 400 | `{ "detail": "Challenges not yet assigned." }` (fewer than 3 assignments) |
| 403 | `{ "detail": "All challenges must be passed before submitting." }` |

**HubSpot side effect on 200:** `coding_challenge_completed` = `"true"`.

## Serializers

| Serializer | Fields | Notes |
|---|---|---|
| `RegisterSerializer` | `email`, `password` (write-only, min 8 chars) | `validate_email` requires the email to exist in HubSpot and keeps the contact id. `create` calls `User.objects.create_user(..., hubspot_id=...)`. |
| `PasswordResetRequestSerializer` | `email` (`EmailField`) | Format check only. |
| `PasswordResetConfirmSerializer` | `uid`, `token`, `password` (write-only, min 8 chars) | uid and token are checked in the view. |
| `CodingChallengeSerializer` | `id`, `mini_lesson`, `init_temp`, `order` | `tests` is deliberately excluded. |
| `SelectedChallengeSerializer` | `id`, `challenge` (nested, read-only), `submission`, `passed` | |
