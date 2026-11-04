# Authentication and Registration

Sources: `core/models.py` (`User`, `UserManager`), `core/serializers.py` (`RegisterSerializer`), `core/views.py` (`RegisterView`), `api_proj/settings.py`, `api_proj/urls.py`.

## Mechanism

JWT through `djangorestframework-simplejwt`. Clients send `Authorization: Bearer <access>`. Access tokens last 60 minutes and refresh tokens last 7 days. See [configuration.md](configuration.md).

`IsAuthenticated` is the global default. A view must opt out explicitly with `AllowAny` to be public. Only `RegisterView` does.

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

## Authorization model

There are no roles or per-object permissions beyond ownership. Every challenge view filters on `applicant=request.user`, so users can only see and modify their own assignments. Staff access to the admin uses Django sessions and `is_staff`.
