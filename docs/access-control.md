# Access control: roles and invest scope

Who may read or change which invest data. This is the reference for OpenSpec
`security-hardening` task 9.5 (spec `access-control`, tasks 9.1–9.4), written against the code:

| Concern | Source of truth |
|---|---|
| Effective role, scope helpers, denial audit | `apitokenStellar/api/v1/services/access.py` |
| Role constants | `apitokenStellar/api/v1/roles.py` |
| Principal loading, `require_invest_scope` dependency | `apitokenStellar/api/v1/base/base_login.py` |
| Scope table, audit table | `apitokenStellar/api/v1/models/models_security.py` |
| Role column and audit event | `apitokenStellar/alembic/versions/a1b7c3e5f9d2_admin_invest_role.py` |
| Scope table DDL | `apitokenStellar/alembic/versions/9a1c4e7d2b30_security_hardening_schema.py` |
| Executable proof | `apitokenStellar/tests/test_access_control.py`, `apitokenStellar/tests/test_schema_constraints.py` |

Every route below is registered in `apitokenStellar/api/v1/router.py`; the prefix shown is the
prefix it is mounted under.

## 1. Roles

Two values exist in `users_admins.role`, and only those two are meaningful:

| Role | Constant | Authority |
|---|---|---|
| `ROLE_SUPERADMIN` | `roles.ROLE_SUPERADMIN` | Global. Every invest, every administrative operation. |
| `ROLE_PROJECT_ADMIN` | `roles.ROLE_PROJECT_ADMIN` | Only the invests granted in `admin_invest_scope`. |

The transport role stays `ROLE_ADMIN` in the access token, so every pre-existing role check keeps
working. The *effective* back-office role is read from `users_admins.role` on **every request**
(`_principal_from_db`) and exposed as `UserCurrentLogin.admin_role`; the token never carries it. A
demotion, a promotion or a scope change therefore applies to the next request, not the next login.

Fail-closed resolution (`access.effective_admin_role`):

| Stored `users_admins.role` | Effective role | Consequence |
|---|---|---|
| `ROLE_SUPERADMIN` | `ROLE_SUPERADMIN` | Global. |
| `ROLE_PROJECT_ADMIN` | `ROLE_PROJECT_ADMIN` | Scoped. |
| `NULL` | `ROLE_PROJECT_ADMIN` | Scoped, and with no grants: denied everywhere. |
| Anything else (future value, typo) | `ROLE_PROJECT_ADMIN` | Scoped, never "global". |

`admin_role` is always `None` for an investor. `access.is_admin()` only tests
`principal.role == ROLE_ADMIN`; `access.is_superadmin()` requires both an administrator and the
superadmin effective role.

There is no role-assignment API. Changing a role is the SQL in §7.

## 2. The `admin_invest_scope` table

Created by the `9a1c4e7d2b30` revision.

| Column | Type | Notes |
|---|---|---|
| `id` | `INT` PK, autoincrement | |
| `admin_id` | `INT` FK → `users_admins.id`, indexed, NOT NULL | The scoped administrator. |
| `invest_id` | `INT` FK → `invest.id`, indexed, NOT NULL | The granted tenant. |
| `granted_by` | `INT` FK → `users_admins.id`, NULL | Who granted it; informational, not enforced. |
| `date_created` | `DATETIME` NOT NULL | |

`UNIQUE(admin_id, invest_id)` (`uq_admin_invest_scope_admin_invest`). A superadmin is **not**
represented in this table: the role is checked before the table is consulted, so a superadmin with
zero rows is still global. Duplicate grants are rejected by the constraint
(`test_project_scope_is_unique_per_admin_and_invest`).

### Helper semantics

All in `api/v1/services/access.py`:

| Helper | Returns | Behaviour |
|---|---|---|
| `scoped_invest_ids(db, admin_id)` | `list[int]` | The invest ids granted to that administrator, deduplicated and sorted. |
| `scope_filter(db, principal)` | `str \| None` | Value stored as `UserCurrentLogin.invest_ids`. `None` = no restriction, and is only returned for a superadmin or a non-admin. A scoped admin with grants gets `"3,7"`; a scoped admin with **no** grants gets `"-1"`, the sentinel the list helpers parse into `[-1]`, which matches nothing. |
| `has_invest_scope(db, principal, invest_id)` | `bool` | `True` for a non-admin (investor routes enforce ownership themselves) and for a superadmin; otherwise a single indexed lookup of `(admin_id, invest_id)`. A non-numeric `invest_id` returns `False`. |
| `require_invest_access(db, principal, invest_id, request)` | `None` | Raises `404 server.Invest not found` and writes the denial when `has_invest_scope` is `False`. |
| `require_platform_admin(db, principal, request)` | `None` | Global-only action. `403` for a non-admin, `403 server.Only a superadmin can perform this action` for a scoped admin, with a `global_action` denial row. |

**Default deny.** Nothing is open by omission:

- No scope row ⇒ `404`, never a fallback to "all invests".
- No `invest_id` in the request of an administrative endpoint ⇒ `403 server.Invest scope is
  required` for a scoped admin (`require_invest_scope`, branch `missing_target`). This is a guard for
  future routes; every route that mounts the dependency today carries an invest in the path.
- Unknown or `NULL` role ⇒ scoped, therefore denied until explicitly granted.

**404, not 403.** A scope denial answers exactly like a missing resource, so a scoped administrator
cannot use the status code to probe which invests exist outside their tenant.

### The `require_invest_scope` dependency

`base_login.require_invest_scope(param="invest_id")` resolves the target in this order:

1. `request.path_params[param]`
2. `request.query_params[param]`

then calls `access.require_invest_access`. It is used as `Depends(require_invest_scope())`. Investors
pass through unchanged, because investor endpoints bind results to `current_user.id` instead.

Where the invest cannot come from the path or query — an order id, a receipt hash, a profit id, a
slug, a form field — the handler resolves the parent and calls `access.require_invest_access`
explicitly. Those routes are listed separately in §3.3.

## 3. Which endpoints require which role

### 3.1 Superadmin only

| Method | Path | Enforcement |
|---|---|---|
| `POST` | `/v1/private/invest` | `require_platform_admin` in the handler (`create_invest`), after the `ROLE_ADMIN` dependency. |

A new invest has no scope row yet, so only a global administrator may create the tenant that a later
grant would point at. A `project_admin` gets `403` and a `global_action` denial row; the invest is
not created.

### 3.2 Administrative endpoints scoped by `invest_id`

Role required is `ROLE_ADMIN`; a `ROLE_PROJECT_ADMIN` must also hold the grant. Enforcement is
`Depends(require_invest_scope())` unless stated otherwise.

**Invest**

| Method | Path |
|---|---|
| `GET` | `/v1/private/invest/by_id/{invest_id}` |
| `GET` | `/v1/private/invest/invest_white_list/{invest_id}` |
| `GET` | `/v1/private/invest/invest_white_list_total/{invest_id}` |
| `GET` | `/v1/private/invest/totals_pending_verified_and_verified/{invest_id}` |
| `GET` | `/v1/private/invest/investors_to_close_invest/{invest_id}` |
| `POST` | `/v1/private/invest/close_project/{invest_id}` |
| `PUT` | `/v1/private/invest/{invest_id}` |

**Phases, deployment and phase data**

| Method | Path |
|---|---|
| `GET` | `/v1/private/invest/phases_mint/list/{invest_id}` |
| `POST` | `/v1/private/invest/phases_mint/{invest_id}` |
| `PUT` | `/v1/private/invest/phases_mint/{invest_id}` |
| `PUT` | `/v1/private/invest/phases_mint/data_phase_completed/{invest_id}` |
| `PUT` | `/v1/private/invest/phases_mint/mark_deploy/{invest_id}` |
| `PUT` | `/v1/private/invest/phases_mint/update_phase_to_buy/{invest_id}/{user_id}/{preference_to_buy}` |
| `DELETE` | `/v1/private/invest/phases_mint/{invest_id}/{phase}` |
| `POST` | `/v1/private/invest/phases_mint/deploy_contract/{invest_id}` |

`deploy_contract` runs the scope check **before** any Vault read, wasm upload or contract creation, so
a cross-tenant attempt is a `404` and never a side effect (`test_scoped_admin_cannot_deploy_other_invest`).

**Profits**

| Method | Path |
|---|---|
| `GET` | `/v1/private/invest/profits/list/{invest_id}` |
| `POST` | `/v1/private/invest/profits/generate/{invest_id}/{profit}` |
| `POST` | `/v1/private/invest/profits/generate_percentage/{invest_id}` |

**Child resources** (media, documents, news, team, questions, status descriptions) — every route
carries `{invest_id}` and the dependency:

| Method | Path |
|---|---|
| `GET` | `/v1/private/invest/{media,documents,news,team,questions,status_description}/list/{invest_id}` |
| `POST` | `/v1/private/invest/{media,documents,news,team,questions,status_description}/{invest_id}` |
| `PUT` | `/v1/private/invest/{news,team,questions}/{invest_id}/{child_id}` |
| `DELETE` | `/v1/private/invest/{media,documents,news,team,questions,status_description}/{invest_id}/{child_id}` |

**Marketplace (custodial administration)**

| Method | Path |
|---|---|
| `GET` | `/v1/private/marketplace/promoter_contribution/list/{invest_id}` |
| `GET` | `/v1/private/marketplace/investors/{invest_id}` |
| `GET` | `/v1/private/marketplace/investors_refund/{invest_id}` |
| `POST` | `/v1/private/marketplace/promoter_contribution/{invest_id}/{num_tokens}` |
| `POST` | `/v1/private/marketplace/user_contribution/{invest_id}/{user_id}/{num_tokens}/{user_invest_parent_id}/{signature_documents_id}` |
| `POST` | `/v1/private/marketplace/user_contribution_refund/{invest_id}/{user_id}/{user_invest_id}` |

**Tokens**

| Method | Path | Role |
|---|---|---|
| `GET` | `/v1/private/tokens/contract_address/{invest_id}` | `ROLE_ADMIN` or `ROLE_USER`; scoped for admins |
| `GET` | `/v1/private/tokens/mint_signature_token_stellar/{invest_id}` | `ROLE_ADMIN` or `ROLE_USER`; scoped for admins |

These two are mixed-role: an investor reaches their own invest and `has_invest_scope` returns `True`
for a non-admin, so the dependency is a no-op for them. The contract address is a per-invest secret
of sorts, which is why an administrator outside the scope gets `404`.

### 3.3 Administrative endpoints that resolve the invest indirectly

No `invest_id` in the path, so the handler resolves the parent and calls
`access.require_invest_access` explicitly. Role required is `ROLE_ADMIN`.

| Method | Path | Parent resolved from |
|---|---|---|
| `POST` | `/v1/private/marketplace/buy_tokens` | `invest_id` **form field** (admins only; investors buy for themselves) |
| `GET` | `/v1/private/marketplace/buy_tokens/{order_id}` | `order.invest_id`; a non-admin owner is checked against `current_user.id` first |
| `POST` | `/v1/private/marketplace/buy_tokens/{order_id}/approve` | `order.invest_id`, before minting |
| `POST` | `/v1/private/marketplace/buy_tokens/{order_id}/reject` | `order.invest_id` |
| `POST` | `/v1/private/marketplace/buy_tokens/reconcile` | `receipt.tx_hash` → `receipt.order_id` → `order.invest_id`, before any confirmation work |
| `GET` | `/v1/private/invest/profits/list/users/{profit_id}` | `InvestProfit.invest_id` |
| `GET` | `/v1/private/tokens/phase_tokens_data/{invest_slug}` | slug → `invest.id` |
| `GET` | `/v1/private/portfolio/admin/user/{user_id}` | `invest_id` **query** when non-zero; otherwise the result set is filtered by `current_user.invest_ids` |

`buy_tokens/{order_id}/confirm` and `/proof` are investor-only (`ROLE_USER`) and never reach an
administrator.

### 3.4 Administrative endpoints scoped by filtering, without a per-object check

The list is narrowed to `current_user.invest_ids`; an object outside it simply does not appear.

| Method | Path | Role |
|---|---|---|
| `GET` | `/v1/private/invest/list` | `ROLE_ADMIN` or `ROLE_USER` |
| `GET` | `/v1/private/invest/totals_status` | `ROLE_ADMIN` |
| `GET` | `/v1/private/invest/for_select` | `ROLE_ADMIN` |
| `GET` | `/v1/private/invest/for_select/{user_id}` | `ROLE_ADMIN` |

For an investor, `invest_ids` is `None`, so these return the full public catalogue; that is intended,
the catalogue is not tenant data.

### 3.5 What the scope check deliberately does not cover

Administrative endpoints with **no** invest dimension. They are global by design, and a
`project_admin` reaches them the same as a superadmin (some are also self-service for investors,
which is noted where it matters):

| Area | Endpoints | Why |
|---|---|---|
| Identity and KYC | `/v1/private/users/list/paginated`, `/for_select`, `/numbers_kyc`, `POST /v1/private/users`, `/update_is_active/{user_id}/{is_active}`, `/update_kyc_status/{user_id}`, `/documents_others/{user_id}`, `DELETE /v1/private/users/documents_others/{user_id}/{documents_id}`. Mixed-role and self-service for the caller: `/users/user`, `/update_password`, `/upload_file_profile`, `/wallet/{user_id}`, `/upload_kyc_images/{user_id}`, `/documents_others`. | An investor account is a platform entity, not an invest tenant. KYC state is global and feeds the compliance registry, so it is not per-invest. |
| Wallet ledger | `/v1/private/wallet/wallet_data_all_users`, `/wallet_validate_claim/{user_invest_id}/{user_id}` | Platform-wide fiat wallet data. |
| Portfolio aggregate | `/v1/private/portfolio/last_invest_collected_by_month` | Global chart aggregate, no invest parameter. |
| Investor mint | `/v1/private/mint/quote`, `/v1/private/mint/sign` | `ROLE_USER` only. The investor signs for their own wallet; the contract credits the caller. Not an administrative operation, so no administrative scope applies. |
| Compliance probes | `/v1/private/stellar/is_trusted_issuer`, `/is_compliant` | Registry queries about an address, not about an invest. |
| Deprecated | `GET /v1/private/tokens/check_transaction/{invest_id}/{tx_hash}/{signature_documents_id}` | Takes an `invest_id` but answers `410 Gone` before any lookup, so no data is reachable through it. |

If any of these ever gains an invest dimension, it must adopt the same scope check rather than
inherit the global behaviour.

### 3.6 Investor endpoints

Routes an investor reaches are bound to the authenticated account, not to a scope. The `ROLE_USER`
ones:

`/v1/private/marketplace/buy_tokens/{order_id}/confirm`, `/buy_tokens/{order_id}/proof`,
`/v1/private/mint/quote`, `/mint/sign`, `/v1/private/wallet/binding/challenge`, `/wallet/binding`,
`/wallet_total_balance`, `/wallet_refund/{value_to_refund}`, `/v1/private/users/kyc_valid`,
`/my_iban_number_and_wallet`, `/v1/private/follows/invest/{invest_id}`.

The portfolio routes (`/my_invest_active`, `/portfolio_table`, `/activity`,
`/list_count_type_invest`, `/portfolio_nuevo/*`) and `POST /v1/private/marketplace/buy_tokens` are
mixed-role: they admit `ROLE_ADMIN` too, and an administrator is then limited by
`admin_invest_scope` (§3.3, §3.4, §4). For an investor they force the owner to `current_user.id`.

`GET /v1/private/invest/by_slug/{slug}` is `ROLE_USER` only: the administrator console reads invests
through `/by_id/{invest_id}`, which is the scoped route.

## 4. Investor portfolio ownership (task 9.3)

For an investor, `user_id` is not a parameter — it is overwritten with `current_user.id` before the
query (`read_list_my_invest_active`, `read_portfolio_table`, `read_activity_list`,
`read_list_count_type_invest`, and the two `portfolio_nuevo` handlers). An `invest_id` filter only
narrows the result inside that ownership: it can never widen the result set to another investor.

Administrative reads of investor-level portfolio data use a **separate** route,
`GET /v1/private/portfolio/admin/user/{user_id}`, which requires `ROLE_ADMIN` and applies
`admin_invest_scope`. An investor calling it gets `404`. Passing an `invest_id` outside the
administrator's scope gets `404`; passing none returns only the invests in scope.

The mixed-role routes (`/my_invest_active`, `/portfolio_table`, `/activity`,
`/list_count_type_invest`, `/portfolio_nuevo/*`) additionally pass `only_invest_ids=current_user.invest_ids`
for every caller, so an administrator reading through them is still limited to their grants. For an
investor that value is `None`, and the ownership filter above is what isolates the result.

## 5. Child resources (task 9.4)

A child row is only reachable through a parent that owns it: the query filters by `child_id` **and**
`invest_id`, so a valid child id under the wrong parent is a `404` with no data disclosed
(`test_child_under_foreign_parent_returns_404`, `test_cross_parent_mutation_refused`). Creating a
child under a missing parent is refused by the handler's own parent lookup, answered as `404`
(`test_orphan_child_create_refused`); under a parent outside the caller's scope, the scope check
rejects it first (`test_orphan_child_create_outside_scope_refused`).

The database reinforces the relationship: `invest_id` foreign keys on every child table, so a row
written around the handler is still rejected (`test_child_requires_an_existing_parent`), plus the
uniqueness constraints asserted in `test_schema_constraints.py` (for example `(invest_id, phase)` for
phases).

## 6. Denial auditing

Every rejected scope check appends one row to `security_audit_event` through
`access.record_denial` → `audit.record`:

| Field | Value |
|---|---|
| `event` | `invest_scope` |
| `outcome` | `denied` |
| `user_id` | The administrator's `users_admins.id`. |
| `detail` | `invest_scope` (scope denial), `missing_target` (administrative route with no invest), or `global_action` (scoped admin on a superadmin-only action). |
| `ip_address`, `user_agent`, `request_id` | From the request, when available. |
| `account_hash` | `NULL`; the principal is identified by `user_id`, no identifier is copied. |

`audit.record` commits its own row and swallows its own failure, so a denial is never turned into a
`500` and a broken audit write never masks the denial. Repeated attempts each produce a row
(`test_cross_tenant_attempts_are_audited` asserts at least two). `detail` is a reason code; no
payload, token or body is written.

Query the trail:

```sql
SELECT date_created, user_id, detail, ip_address, request_id
FROM security_audit_event
WHERE event = 'invest_scope' AND outcome = 'denied'
ORDER BY date_created DESC
LIMIT 100;
```

## 7. Granting and revoking a scope (runbook)

**There is no HTTP API for scopes and none is planned in this change.** `admin_invest_scope` is
written by SQL. This is deliberate: granting tenancy is a rare, reviewed operation, and an endpoint
would be a privilege-escalation target. Do not invent one; do not add a console button.

Preconditions: the target `users_admins.id` exists, the target `invest.id` exists, and the operator
has write access to the schema (either database user works; see §7.4; no migration is required).

### 7.1 Grant

```sql
-- 1. Identify the administrator and the invest.
SELECT id, user, role FROM users_admins WHERE user = 'ops.partner';
SELECT id, slug, name FROM invest WHERE slug = 'solar-andalucia-i';

-- 2. Demote to scoped, if the account is not already scoped.
UPDATE users_admins SET role = 'ROLE_PROJECT_ADMIN' WHERE id = <admin_id>;

-- 3. Grant the tenant.
INSERT INTO admin_invest_scope (admin_id, invest_id, granted_by, date_created)
VALUES (<admin_id>, <invest_id>, <granting_admin_id>, UTC_TIMESTAMP());
```

`UNIQUE(admin_id, invest_id)` rejects a duplicate grant; `granted_by` is recorded but not enforced, so
set it to the operator's own `users_admins.id` for the trail.

### 7.2 Revoke

```sql
DELETE FROM admin_invest_scope WHERE admin_id = <admin_id> AND invest_id = <invest_id>;
```

Deleting the last grant leaves the administrator scoped with nothing: `scope_filter` returns `-1`
and every invest route answers `404`. To restore global authority instead, promote:

```sql
UPDATE users_admins SET role = 'ROLE_SUPERADMIN' WHERE id = <admin_id>;
```

### 7.3 Verify

No restart, no re-login and no token reissue is needed: the role and the scope rows are read on every
request. Log in as the affected administrator and confirm:

```bash
# Only the granted invest should be listed.
curl -fsS -H "Authorization: Bearer <admin access token>" \
  http://localhost:8123/v1/private/invest/list

# A foreign invest must be 404, not 403.
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer <admin access token>" \
  http://localhost:8123/v1/private/invest/by_id/<foreign_invest_id>
```

Then check that the denial produced its audit row (§6).

### 7.4 Applying it locally

With the compose stack the API user is `eara_app` (DML only), which is enough:

```bash
docker compose exec mysql mysql -ueara_app -p"$MYSQL_APP_PASSWORD" apitoken \
  -e "INSERT INTO admin_invest_scope (admin_id, invest_id, granted_by, date_created) \
      VALUES (2, 1, 1, UTC_TIMESTAMP());"
```

Use the migration user (`eara_migrate`) only if you also need DDL.

## 8. Migration and bootstrap

| Revision | Effect |
|---|---|
| `9a1c4e7d2b30` | Creates `admin_invest_scope` with its foreign keys, indexes and `UNIQUE(admin_id, invest_id)`. |
| `a1b7c3e5f9d2` (head) | Adds `users_admins.role` (`VARCHAR(30)`, `NOT NULL`, `server_default='ROLE_SUPERADMIN'`) and extends `ck_security_audit_event_type` with `invest_scope`. |

Bootstrap of the existing administrator:

- `apitokenStellar/docker/seed_admin.py` inserts one `users_admins` row and does **not** set `role`,
  so the server default applies and that account is `ROLE_SUPERADMIN`. This is required: it is the
  only administrator that exists, and there is no admin-registration endpoint.
- The migration backfills every pre-existing row the same way, through the `server_default`. No
  administrator is silently downgraded.
- The account therefore keeps global authority until someone runs the `UPDATE` in §7.1. That is the
  intended cut-over: create scoped accounts explicitly, do not demote the bootstrap one by accident.

Rollback (`alembic downgrade -1`) reclassifies `invest_scope` audit rows to `login` before restoring
the old `CHECK`, then drops the column. Scope rows in `admin_invest_scope` are unaffected; the table
belongs to an earlier revision and is dropped only by downgrading past `9a1c4e7d2b30`.

## 9. Tests and negative cases

`apitokenStellar/tests/test_access_control.py` — maps to `AC-01`…`AC-12` in
[`docs/security-test-matrix.md`](security-test-matrix.md). Run with `uv run pytest tests/test_access_control.py`
from `apitokenStellar/`.

| Test | Asserts |
|---|---|
| `test_superadmin_reads_any_invest` | A superadmin with no scope rows reads any invest. |
| `test_missing_scope_denies` | A `project_admin` with no grant: `404` by id, empty list, empty `for_select`. |
| `test_unscoped_principal_sees_only_its_grant` | One grant ⇒ that invest only, in list and by id. |
| `test_scoped_admin_cannot_read_other_invest` | Foreign read `404`; foreign `PUT` `404` and the row is unchanged. |
| `test_scoped_admin_cannot_manage_phases_elsewhere` | Foreign phase `POST` `404`, no phase row created. |
| `test_scoped_admin_cannot_deploy_other_invest` | Foreign deploy `404` (not `503`), `contract_address` still `NULL`. |
| `test_scoped_admin_cannot_run_governance_elsewhere` | Foreign console read and `mark_deploy` both `404`. |
| `test_scoped_order_endpoints_are_limited_to_the_scope` | Order read and approve resolve to the foreign invest ⇒ `404`, status unchanged. |
| `test_cross_tenant_attempts_are_audited` | Two denials ⇒ at least two `invest_scope`/`denied` rows for that admin. |
| `test_investor_portfolio_ignores_foreign_user_filter` | `?user_id=<other>` is ignored; only the caller's records return. |
| `test_invest_filter_does_not_widen_portfolio` | `invest_id` shared by two investors returns only the caller's row. |
| `test_admin_portfolio_endpoint_requires_scope` | Admin route returns in-scope data; foreign `invest_id` `404`. |
| `test_admin_portfolio_endpoint_rejects_investors` | An investor gets `404` on the admin route. |
| `test_child_under_foreign_parent_returns_404` | Child id under the wrong parent `404`, row intact. |
| `test_cross_parent_mutation_refused` | Cross-parent `PUT` `404`, value unchanged. |
| `test_orphan_child_create_refused` | Child under a non-existent parent `404`. |
| `test_orphan_child_create_outside_scope_refused` | Child under a foreign parent `404`, no row. |

Schema-level proof in `tests/test_schema_constraints.py`:
`test_project_scope_is_unique_per_admin_and_invest` (duplicate grant rejected) and
`test_child_requires_an_existing_parent` (orphan child rejected by the foreign key).

What is **not** covered by an automated test: the `require_platform_admin` refusal on
`POST /v1/private/invest`, and the `403 server.Invest scope is required` branch. Both are
verifiable manually — log in as a `project_admin` and attempt the call, expecting `403` and a
`global_action` / `missing_target` audit row.

## 10. Limitations

- **No self-service scope management.** Grants are SQL (§7). There is no UI, no endpoint, and no
  audit row for the grant itself beyond `granted_by` and `date_created`.
- **Scope is per invest, not per phase.** A grant covers every phase, document, news item and order
  of that invest.
- **Global administrative surfaces stay global.** Identity, KYC and the platform wallet ledger
  (§3.5) are reachable by any administrator, including a scoped one. If those need tenancy, it is a
  separate change.
- **No cascade on deletion.** Deleting an invest leaves its `admin_invest_scope` rows; they point at
  an id that no longer exists and grant nothing. Clean them up in the same operation if you care.
- **The model metadata is slightly behind the database.** `SecurityAuditEvent` in
  `models_security.py` still lists only the five original event values in its `CheckConstraint`,
  while the `a1b7c3e5f9d2` revision already allows `invest_scope`. Runtime is unaffected — the schema
  comes from migrations, not `create_all()` — but an autogenerate would try to revert the constraint.
  Fix the model before the next `alembic revision --autogenerate`.
- **Investor routes are ownership-based, not scope-based.** `require_invest_access` is a no-op for a
  non-admin by design; an investor's isolation comes from `current_user.id` in each query (§4), so a
  new investor route must repeat that pattern rather than rely on the dependency.
