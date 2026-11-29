# C6 preference memory verification

## HTTP contract and identity

Both routes operate on the user identified by the server dependency `trusted_user_id`. Its default implementation always returns HTTP 401 with `{"detail":{"code":"user_context_required"}}`. The app has no development impersonation setting. Local tests override that dependency and the session provider in process, and restore the overrides after each test. A real user-facing deployment requires a trusted identity provider in C9. A trusted context for an unknown user receives 404 with code `unknown_user`.

GET returns the latest validated snapshot. Version 0 is the virtual default for a known user with no preference history. PUT receives a Preferences object and replaces the complete snapshot. Omitted fields take their defaults. The following examples come from the HTTP integration test with a disposable user.

| Request | HTTP | Response |
|---|---:|---|
| GET before first write | 200 | Version 0, all lists empty, both scalars null |
| PUT `{"roles":["Backend"],"remote":true}` | 200 | Version 1, role Backend, remote true, all other fields at defaults |
| PUT `{"locations":["Boston"]}` | 200 | Version 2, shown below |
| GET after second write | 200 | Same version 2 and same snapshot |

```json
{"version":2,"preferences":{"roles":[],"locations":["Boston"],"remote":null,"min_salary":null,"must_have_skills":[],"dealbreakers":[],"nice_to_have":[]}}
```

## Values, normalization and conflicts

The three label lists hold desired role titles, locations and required skills. Each entry in `dealbreakers` is a hard exclusion. Each entry in `nice_to_have` is a soft preference. Both use the same exact field/value structure. `role` denotes a job title label, `skill` a normalized skill label, and the other fields use their C3 names. Example terms are `{"field":"work_type","value":"Part-time"}` and `{"field":"skill","value":"C++"}`.

Each list accepts up to 32 supplied entries before deduplication. Each label has 1–256 characters after trimming, excludes NUL, and preserves case, punctuation and internal spacing. Repeated labels and repeated field/value pairs retain their first position. Different cases remain distinct. Extra fields, invalid types, numeric strings, scalar booleans in salary, non-finite numbers and negative salaries fail validation.

`min_salary` is a JSON number in annual USD, from 0 through one trillion, or null for unspecified. The service does no conversion. C3 stores salary bounds only for explicitly yearly USD postings. `remote` accepts true, false or null for unspecified. The normalized jobs table has no reliable remote-work field. Work type records employment arrangement. A future retrieval path enforcing a remote constraint must report that it cannot verify it until suitable metadata exists.

A direct match between an excluded field/value pair and a desirable pair rejects the snapshot. This includes desired roles, locations, must-have skills and all nice-to-have terms. Conflicts use exact label equality after trimming. The validator does not infer synonyms or hierarchies. A validation error returns 422 with a field or model location, message and type. Responses omit raw invalid input. Database failures or unreadable stored snapshots return a sanitized 503.

<details>
<summary>Complete generated Preferences JSON Schema</summary>

```json
{
  "$defs": {
    "PreferenceTerm": {
      "additionalProperties": false,
      "properties": {
        "field": {
          "enum": [
            "role",
            "location",
            "skill",
            "work_type",
            "seniority"
          ],
          "title": "Field",
          "type": "string"
        },
        "value": {
          "maxLength": 256,
          "minLength": 1,
          "pattern": "^[^\\x00]*$",
          "title": "Value",
          "type": "string"
        }
      },
      "required": [
        "field",
        "value"
      ],
      "title": "PreferenceTerm",
      "type": "object"
    }
  },
  "additionalProperties": false,
  "properties": {
    "roles": {
      "items": {"type": "string", "minLength": 1, "maxLength": 256, "pattern": "^[^\\x00]*$"},
      "maxItems": 32,
      "title": "Roles",
      "type": "array"
    },
    "locations": {
      "items": {"type": "string", "minLength": 1, "maxLength": 256, "pattern": "^[^\\x00]*$"},
      "maxItems": 32,
      "title": "Locations",
      "type": "array"
    },
    "remote": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Remote"
    },
    "min_salary": {
      "anyOf": [
        {
          "description": "Minimum annual salary in USD",
          "maximum": 1000000000000,
          "minimum": 0,
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Min Salary"
    },
    "must_have_skills": {
      "items": {"type": "string", "minLength": 1, "maxLength": 256, "pattern": "^[^\\x00]*$"},
      "maxItems": 32,
      "title": "Must Have Skills",
      "type": "array"
    },
    "dealbreakers": {
      "items": {
        "$ref": "#/$defs/PreferenceTerm"
      },
      "maxItems": 32,
      "title": "Dealbreakers",
      "type": "array"
    },
    "nice_to_have": {
      "items": {
        "$ref": "#/$defs/PreferenceTerm"
      },
      "maxItems": 32,
      "title": "Nice To Have",
      "type": "array"
    }
  },
  "title": "Preferences",
  "type": "object"
}
```

</details>

## Patches and persistence

The pure `apply_patch(current, patch)` merges only explicitly set fields into a copy, then validates the entire result. A supplied list replaces the previous list. An empty list clears it. Explicit null clears either optional scalar and fails validation for a list. For example, `{"locations":[],"roles":["Engineer"],"remote":null}` clears the locations and remote flag, replaces the roles, and keeps the current salary and skills. The patch operation is available to Python callers. The HTTP write contract is full replacement.

The memory service uses the existing `users` and `preference_versions` tables. Call it with a session outside an active transaction. GET checks that the user exists and reads the highest version, without creating a row. For a write, a single transaction locks the target user row with `SELECT ... FOR UPDATE`, then selects that user's latest snapshot. Under the verified PostgreSQL READ COMMITTED isolation level, this second statement sees the preceding writer's commit. The service validates the replacement or merged patch, inserts one full JSONB snapshot with the successor version, and returns after commit. Separate users lock separate rows. The existing unique constraint on `(user_id, version)` protects version allocation. Exceptions roll back the transaction.

Every accepted call creates one version, even an empty patch or an identical replacement. A repeated client request therefore counts as another write. Updates never edit prior versions. Full PUTs serialize as complete replacements. Patches to the same field take effect in commit order.

## Acceptance observations

| Scenario | Observed result |
|---|---|
| A and B · successive PUTs | Two accepted writes created versions 1 and 2. A new session read both JSONB rows and confirmed the version 1 payload was unchanged. GET returned version 2. |
| C · service patch | A separate history accepted the same snapshot twice as versions 1 and 2. Version 3 replaced roles, cleared locations and remote, and retained the annual minimum of 85,000.50 USD. |
| D · rejected and failed writes | A patch excluding the current Engineer role failed merged validation. The latest snapshot stayed at version 3. Contradictory HTTP input returned 422. A deliberately duplicated version in a disposable transaction raised a database integrity error, left zero rows, and a subsequent valid write in the same session received version 1. |
| E · concurrent writers | Five workers each acquired an independent connection and synchronized on a barrier before patching one user. Starting at version 1, they received exactly versions 2–6. Each intermediate row equaled the accumulated changes in observed version order. The final row retained the initial role and all five changes to location, remote, salary, required skills and a nice-to-have skill. |
| F · user isolation | The second disposable user saw version 0, then its own version 1, while the first user's two rows remained intact. Caller-supplied identity headers and query parameters could not select the first user's records. The running app returned 401 to both GET and PUT without trusted context. |
| G · regression and data preservation | Live non-personalized search for Java backend developer returned HTTP 200 and job IDs 356, 1429 and 2304. Personalized search returned 422. Health returned HTTP 200. Before and after C6, the development database had 20,000 jobs with 20,000 current active 384-dimensional embeddings, zero users and zero preference versions. All preference test data stayed in disposable databases. |

## Verification runs

| Check | Result |
|---|---|
| Baseline | Clean master at C5 commit `c383ad342d2f5cc6bfc427996d153abaff3ca93c`. Ordinary suite 40 passed, 2 resource skips in 11.15 s. Both resource tests passed separately in 39.80 s. Health 200 and Alembic at head without drift. |
| Final offline suite | 73 passed, 2 resource skips in 12.22 s. |
| Final suite with both resources | 75 passed in 48.51 s, including real sample ingestion and cached model inference. Both runs emitted the existing Starlette TestClient deprecation warning. |
| Runtime and schema | Ruff lint passed, 65 files passed formatting, pip found no broken requirements, and Alembic reported head `0002_create_core_schema` with no new upgrade operations. |
| Database cleanup | Only the development and postgres databases remained alongside the PostgreSQL templates. The existing volume and embedding corpus were reused. |

From the repository root in PowerShell, with the existing C3 sample and C4 model cache:

```powershell
docker compose up --build -d --wait
docker compose exec -T app pytest -q tests/unit/test_preferences.py tests/integration/test_preference_memory.py
docker compose exec -T -e HF_HUB_OFFLINE=1 app pytest -q -rs
docker compose run --rm --no-deps -e HF_HUB_OFFLINE=1 -e C4_LIVE=1 -e C3_SAMPLE=/input/sample.csv -v "${PWD}/data:/input:ro" app pytest -q
docker compose exec -T app sh -ec 'ruff check . && ruff format --check . && pip check && alembic current && alembic check'
curl.exe -i http://127.0.0.1:8000/v1/preferences
```

The test command verifies successful GET and PUT requests using injected identities. The last command checks the live default-deny response. The OpenAPI document at `/openapi.json` publishes both route contracts.
