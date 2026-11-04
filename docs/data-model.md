# Data Model

Source: `core/models.py`. Migrations:

| Migration | Adds |
|---|---|
| `0001_initial.py` | `User` |
| `0002_codingchallenge_selectedchallenge.py` | `CodingChallenge`, `SelectedChallenge` |
| `0003_user_hubspot_id.py` | `User.hubspot_id` |

Every model uses a UUID primary key (`uuid.uuid4`, non-editable).

```mermaid
erDiagram
    USER ||--o{ SELECTED_CHALLENGE : "applicant (3 per user)"
    CODING_CHALLENGE ||--o{ SELECTED_CHALLENGE : "challenge"
    USER |o..o| HUBSPOT_CONTACT : "hubspot_id (external)"

    USER {
        uuid id PK
        string email UK "login"
        string password "hashed"
        bigint hubspot_id "nullable"
        bool completed
        bool is_active
        bool is_staff
    }
    CODING_CHALLENGE {
        uuid id PK
        text mini_lesson
        json tests "never serialized"
        text init_temp
        int order
    }
    SELECTED_CHALLENGE {
        uuid id PK "used in URLs"
        uuid applicant_id FK
        uuid challenge_id FK
        text submission
        bool passed "False to True only"
    }
    HUBSPOT_CONTACT {
        bigint id "HubSpot record id"
        string email
        date coding_challenge_account_created
        string current_coding_challenge_step
        bool coding_challenge_completed
    }
```

`HUBSPOT_CONTACT` lives in HubSpot, not in PostgreSQL. It's shown here only to show how `User.hubspot_id` links to it. See [hubspot.md](hubspot.md).

## `User`

| Field | Type | Notes |
|---|---|---|
| `id` | UUID, pk | |
| `email` | EmailField, unique | Login identifier. Must match a HubSpot contact's email at registration. |
| `hubspot_id` | PositiveBigInteger, nullable | HubSpot contact id from `get_contact_id_by_email`. It's a big integer because newer HubSpot ids can be 11+ digits. `NULL` only for accounts created before the integration, and HubSpot updates are skipped for those users. |
| `password` | (from `AbstractBaseUser`) | Hashed. |
| `completed` | Boolean, default False | Set when the application is submitted. |
| `is_active` | Boolean, default True | |
| `is_staff` | Boolean, default False | Admin access. |
| permissions and groups | from `PermissionsMixin` | |

Manager: `UserManager` (`create_user`, `create_superuser`).

## `CodingChallenge`

Shared challenge content. Seeded by `seed_challenges`, not created through the API.

| Field | Type | Notes |
|---|---|---|
| `id` | UUID, pk | |
| `mini_lesson` | Text | Markdown lesson shown to the applicant. |
| `tests` | JSON | `{"test_code": "<python assert statements>"}`. **Never sent to clients.** |
| `init_temp` | Text | Starter template. |
| `order` | PositiveInteger | Display order. Default ordering is by `order`. |

## `SelectedChallenge`

A per-applicant assignment, which is also where the applicant's work is stored.

| Field | Type | Notes |
|---|---|---|
| `id` | UUID, pk | This is the id used in `/challenges/<uuid>/...` URLs. |
| `applicant` | FK to `User` | `CASCADE`, `related_name='selected_challenges'`. |
| `challenge` | FK to `CodingChallenge` | `CASCADE`. |
| `submission` | Text, default `''` | Latest saved or run code. Seeded from `init_temp` at registration. |
| `passed` | Boolean, default False | Only ever flips False → True. |

Constraint: `unique_together = ('applicant', 'challenge')`, so a user can't be assigned the same challenge twice.

## Invariants

- Each registered user gets exactly 3 `SelectedChallenge` rows.
- `passed` is never reset to False by application code.
- `user.completed` is set only after all 3 assignments have `passed=True`.
- Every user registered since the HubSpot integration has a non-null `hubspot_id`.

## Assignment state

```mermaid
stateDiagram-v2
    direction LR
    [*] --> NotPassed: registration<br/>submission = init_temp
    NotPassed --> NotPassed: save / failing run
    NotPassed --> Passed: run with Judge0 status 3
    Passed --> Passed: save / any run
    note right of Passed: never reverts to NotPassed
```
