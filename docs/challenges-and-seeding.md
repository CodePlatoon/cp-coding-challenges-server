# Challenges and Seeding

Source: `core/management/commands/seed_challenges.py`

## Command

```bash
python manage.py seed_challenges
```

- Creates the challenges listed in the module-level `CHALLENGES` list.
- **Idempotent:** it uses `get_or_create(order=..., defaults={...})`, so an existing `order` is skipped.
- Prints `Created` or `Already exists` per challenge, then a summary count.

```mermaid
flowchart TD
    S["seed_challenges"] --> L["for each dict in CHALLENGES"]
    L --> Q{"CodingChallenge with<br/>this order exists?"}
    Q -- yes --> SK["skip: Already exists<br/>(no fields updated)"]
    Q -- no --> CR["create from defaults:<br/>Created"]
    SK --> L
    CR --> L
    L -- done --> SUM["print summary"]
```

Editing the text of an already-seeded challenge in `CHALLENGES` **does not update** the database row, because only the `defaults` are used on create. To change an existing challenge, edit it in the Django admin, or delete the row and re-seed. Deleting a `CodingChallenge` cascades to every user's `SelectedChallenge` for it.

## Challenge shape

```python
{
    "order": 1,
    "mini_lesson": "<markdown lesson>",
    "init_temp": "<starter code, with blanks left for the applicant>",
    "tests": {"test_code": "<python assert statements>"},
}
```

The `tests` JSON field holds the key `test_code`, which `judge0.build_source` reads. See [code-execution.md](code-execution.md).

## Seeded challenges (9)

| Order | Topic | Applicant must produce |
|---|---|---|
| 1 | Print & variables | `greeting = "Hello, World!"` |
| 2 | String methods | `shout` as the uppercase of `word` |
| 3 | Basic arithmetic | `result = 7 * 6` (42) |
| 4 | Lists & indexing | `first` as the first item of `colors` |
| 5 | Booleans & comparisons | `is_greater = 10 > 3` |
| 6 | Defining functions | `double(n)` returns `n * 2` |
| 7 | If / else | `is_even(n)` |
| 8 | Loops | `sum_list(numbers)` |
| 9 | List comprehensions | `get_evens(numbers)` |

Starter templates are intentionally invalid Python (for example `greeting =` with nothing after it), so an unedited template fails with a `SyntaxError` and never passes.

## Adding a challenge

1. Append a dict to `CHALLENGES` with a new, unused `order`.
2. Make `test_code` a set of `assert` statements followed by `print("All tests passed!")`.
3. Run `python manage.py seed_challenges`.

Existing users keep their current assignments. Only users who register afterwards can be assigned the new challenge.

## Global `order` vs. HubSpot "Challenge #N"

Each applicant gets 3 of the pool, sorted by `order`. The HubSpot step uses the **position** within those 3, not the global `order`:

```mermaid
flowchart LR
    subgraph Pool["CodingChallenge pool (order)"]
        direction TB
        P1["1"] ~~~ P2["2"] ~~~ P3["3"] ~~~ P4["4"] ~~~ P5["5"] ~~~ P6["6"] ~~~ P7["7"] ~~~ P8["8"] ~~~ P9["9"]
    end
    subgraph Applicant["One applicant's assignments"]
        direction TB
        A1["order 2 → Challenge #1"] ~~~ A2["order 5 → Challenge #2"] ~~~ A3["order 8 → Challenge #3"]
    end
    P2 --> A1
    P5 --> A2
    P8 --> A3
```

See [hubspot.md](hubspot.md).
