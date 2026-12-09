# Database of the NVC Maps job service

The job service turns a phone capture into a game map package: the phone uploads a capture,
a worker builds it, the browser shows the status, the report and the walk check, and the user
downloads the package. PostgreSQL holds who uploaded what, every build and what it produced,
and how the browser signs in. The files themselves (capture zips, meshes) live in the object
store; the database keeps their keys, sizes and hashes.

Everything here is created by migrations and scripts in [`db/`](../db):

| What | Where |
|------|-------|
| Migrations (Alembic, plain PostgreSQL inside) | [`db/migrations/versions/`](../db/migrations/versions) |
| DDL script of the whole schema, generated from the migrations | [`db/schema.sql`](../db/schema.sql) |
| Roles and passwords for a new server | [`db/init/01-roles.sh`](../db/init/01-roles.sh) |
| Reference data (fixed lists) | [`db/seed/reference.sql`](../db/seed/reference.sql) |
| Demo data with edge cases | [`db/seed/demo.sql`](../db/seed/demo.sql) |
| Logical schema | [`docs/database-schema.png`](database-schema.png) (source [`database-schema.mmd`](database-schema.mmd)) |
| Tests of the schema | [`tests/integration/test_database.py`](../tests/integration/test_database.py) |

## Decision record

| Attribute | Value |
|-----------|-------|
| Criterion | Database — transactional (OLTP) |
| Status | Accepted, 2026-11-11 |
| DBMS | PostgreSQL 17 |
| Access from code | SQLAlchemy 2.0 ORM: entities in `models.py` mapped onto the table definitions of `db.py`, all queries in `repositories/`; driver psycopg 3 |
| Schema versions | Alembic 1.14, migrations with plain SQL in Git |
| Runs in | Docker Compose locally and in tests; any managed PostgreSQL in production |

**Context.** The product turns a capture into a map through a queue of builds. Several
writers touch the same records: the API creates captures and jobs, workers take jobs from the
queue and record what they produced, the service team runs retention and erasure. A job must
never be built twice, never be handed out without its files, and never change its status out
of order; a user may only see their own jobs; personal data must be minimal and deletable on
request (GDPR Art. 17). These are transactional rules on linked records.

**Decision.** A normalised PostgreSQL schema (3NF) in which the rules live in the database
itself: keys, `CHECK` constraints, partial unique indexes, status triggers, a status view and
retention/erasure functions. Separate roles for the schema owner, the application and read-only
support; no superuser at run time. The schema is created only by migrations.

**Alternatives considered.**

| Alternative | Pros | Cons | Why not chosen |
|-------------|------|------|----------------|
| SQLite (the service used it before) | No server, one file | No roles, one writer at a time, weak typing | Cannot hold the access and concurrency rules |
| MongoDB | Flexible documents for the build report | Integrity between captures, jobs and files falls on the code; no transactional status rules | The data is relational and the rules matter more than flexibility |
| PostgreSQL with the report as one JSON column | Fewer tables | Metrics without types or checks; not 3NF | Metrics are queried and checked against budgets, so they need columns |
| The queue only in RabbitMQ, without a job status in the database | No second record of the job | A redelivered message could start a second build; the status and the results would not be in one transaction | RabbitMQ delivers job ids (`docs/backend.md`), but the `jobs` row decides: a worker claims a job with a conditional `UPDATE`, and the status and results are written in one transaction |

**Consequences.**

- Positive: rules are checked for every writer, not only for the API; a successful job always
  has its metrics and files (one transaction); several workers can take ids from one RabbitMQ queue, and a job is still built once; the
  support role sees only views and masked e-mails.
- Negative: the service needs PostgreSQL even for a local run (Docker); roles must be created
  on a new server before the migrations (`db/init/01-roles.sh` or the hosting console).
- Neutral: files stay in the object store; the database holds their keys, sizes and hashes.

## 1. Choice of DBMS

**PostgreSQL 17**, a transactional (OLTP) relational database. The data is a set of linked
records with strict rules: a job belongs to one capture, a rejection has exactly one reason,
a package file belongs to one successful job. These rules are expressed as keys, constraints
and triggers and checked by the database for every writer: the API, the worker and the
service team's commands. PostgreSQL also gives what the service needs beyond that:

- conditional `UPDATE … RETURNING`, so a job id that RabbitMQ delivers twice is built once:
  only one worker can move a job from `queued` to `running`;
- partial indexes for the queue and the "one unfinished job per capture" rule;
- roles and grants down to a single view or function;
- transactional DDL, so a failed migration leaves no half-built schema.

There is no analytical load and no unstructured data, so no OLAP or NoSQL store is used.
Data layers (raw → staging → data mart) are not needed either: raw input is the capture zip in
the object store, the database holds only validated records, and the read model the API needs
is the view `v_job_status`.
Hosted PostgreSQL (for example Supabase) runs the same migrations.

## 2. Logical schema

![Logical schema of the job service database](database-schema.png)

Colours: **blue** — access without accounts (owners, links, sessions); **green** — captures,
builds and their results; **yellow** — reference tables (fixed data); **red** — the only table
with personal data.

| Group | Table | One row is |
|-------|-------|------------|
| Access | `owners` | A registered phone, the owner of the sample captures, or a reviewer |
| | `pairings` | A computer waiting to be connected by the phone app (QR code or typed code) |
| | `links` | How a browser got access: connected computer, reviewer link, one-time team link |
| | `sessions` | A browser session opened through a link |
| Builds | `captures` | An uploaded capture bundle |
| | `jobs` | One build of a capture |
| | `job_metrics` | Measurements of a successful package |
| | `job_warnings` | One warning of the build report |
| | `job_checks` | Result of one acceptance check for one job |
| | `artifacts` | One file of a successful job in the object store |
| | `job_events` | One status change of a job |
| Reference | `job_statuses`, `failure_reasons`, `quality_checks`, `artifact_kinds` | Fixed lists the code and the messages rely on |
| Personal data | `erasure_requests` | A request to delete a user's data, received by e-mail |

**Relationship types.**

- One-to-many: owner → captures, capture → jobs, job → warnings, files and events, link → sessions.
- One-to-one (optional): job → `job_metrics`. Only successful jobs have metrics, so they
  live in their own table instead of nine nullable columns in `jobs`.
- Many-to-many: jobs ↔ `quality_checks` through `job_checks`.
- Optional reference: `jobs.failure_code` → `failure_reasons`, set only for a rejected job.

## 3. Normalisation (3NF)

Every table has a primary key, every column holds one value (1NF), every non-key column
depends on the whole key (2NF) and on nothing but the key (3NF). The decisions that made it so:

| Earlier design | Problem | Now |
|----------------|---------|-----|
| `jobs.reason` held the full message text | The text depends on the reason, not on the job: transitive dependency, the same text in many rows | `jobs.failure_code` → `failure_reasons(code, message, fault)` |
| `jobs.metrics` was a JSON document | Not atomic; no types or checks inside | `job_metrics` with typed columns and checks |
| Warnings inside that JSON as a list | Repeating group (violates 1NF) | `job_warnings(job_id, position, message)` |
| `jobs.owner_id` next to `jobs.capture_sha256` | Owner depends on the capture, not on the build | `captures(owner_id, sha256, …)`; `jobs.capture_id` |
| `sessions.owner_id` | Owner depends on the link that opened the session | Owner is found through `sessions.link_hash` → `links.owner_id` |
| Status as free text | Any string could be written | `jobs.status` → `job_statuses` |

Deliberate exceptions, with reasons:

- `v_job_status.warnings` is an array, but it is a view built for the API answer, not storage.
- `jobs_finished_iff_final` repeats which statuses are final (`job_statuses.is_final`):
  a CHECK cannot read another table, and the rule must hold for every row.

## 4. Integrity and transactions

**Constraints.** Every table has a primary key; every link between tables is a foreign key
with an explicit `ON DELETE` rule (a capture takes its jobs, metrics, checks, files and events
with it; reference rows cannot be deleted while used). Columns are `NOT NULL` unless absence
has a meaning written in the dictionary below. `CHECK` constraints hold the business rules:

- hashes are 64 lowercase hex characters, job numbers are `job_` and 12 hex characters;
- a job has a failure reason exactly when it failed (`jobs_failure_iff_fail`), a finish time
  exactly when it is final, a start time when it is running;
- a phone owner has a key, the reference owner and reviewers have none; there is one reference
  owner and one active test link (partial unique indexes);
- a pairing is approved by an owner exactly when it has an approval time, and only before it
  expires;
- a one-time link has an expiry, only a one-time link can be used, expiry is after issue;
- collision triangles never exceed visual ones; coverage is between 0 and 1; sizes are positive;
- an erasure request has a result exactly when it is done.

Data types follow the meaning: `uuid` for owners, `bigint` identity for internal keys,
`timestamptz` for every moment, `numeric(6,3)` for meters, `bigint` for bytes,
`char(64)` for SHA-256.

**Transactions in the code.** Each step that changes several rows is one transaction:

| Step | What happens in one transaction |
|------|---------------------------------|
| Upload | Insert the capture and its job. The unique key `(owner_id, sha256)` makes a parallel upload of the same zip fail and return the job created by the other request |
| Worker takes a job | RabbitMQ delivers the job id; `UPDATE jobs SET status = 'running' … WHERE id = … AND status = 'queued' RETURNING …` claims it. A job still marked `running` is taken again only when the broker redelivers it and its start is older than the stale limit |
| Success | Insert metrics, warnings, check results and file rows, set the status to `success`. A reader never sees a successful job without its files |
| Over budget | Insert check results and set the status to `fail` with `over_budget` |
| Purge, erasure, a phone or the team deletes a map | The function deletes rows and returns the file keys; the files are deleted after commit, so a failure can leave a stray file but never a row without its file. `delete_phone_job` and `nvc-service delete-map` lock the jobs of the capture first, so the worker cannot take one while it is deleted, and a job the worker took first is refused |
| Computer connected | The browser's request locks its pairing (`FOR UPDATE`); if approved, the pairing is deleted and a `pair` link and a session are inserted. A second request finds nothing, so the session is handed out once |

**Triggers.** `jobs_check_status` allows only the job life cycle: a new job is `queued`;
then `queued → running → success | fail`; `running → queued` when a worker stopped; and
`fail → queued` only when the rejection was the service's fault. `jobs_log_status` writes each
change to `job_events`; it runs as the schema owner, so the application can read the history
but cannot write or change it.

## 5. Roles and access

The application never connects as a superuser. Roles (created by
[`db/init/01-roles.sh`](../db/init/01-roles.sh) on a new server):

| Role | Login | Purpose |
|------|-------|---------|
| `postgres` | yes | Superuser of the container; used only to create the roles below |
| `nvc_admin` | yes | Owns the database and the schema; runs the migrations (`migrate` container) |
| `app_write` | no | Group: reads and writes the service data |
| `app_read` | no | Group: reads reference data, history and views only |
| `nvc_app` | yes | Member of `app_write`; the API and the worker connect as it |
| `nvc_support` | yes | Member of `app_read`; read-only access for support, sees e-mails masked |

Privilege matrix (S = SELECT, I = INSERT, U = UPDATE, D = DELETE, X = EXECUTE):

| Object | app_read | app_write |
|--------|----------|-----------|
| `job_statuses`, `failure_reasons`, `quality_checks`, `artifact_kinds` | S | S |
| `owners`, `captures`, `jobs`, `job_metrics`, `job_warnings`, `job_checks`, `artifacts`, `links`, `sessions`, `pairings` | — | SIUD |
| `job_events` | S | S (written only by the trigger) |
| `erasure_requests` | — | SIU (a log: no delete) |
| `v_job_status`, `erasure_requests_masked` | S | S |
| `purge_expired`, `delete_captures`, `erase_job_data`, `delete_phone_job` | — | X |
| `mask_email` | X | X |
| `alembic_version` | — | — |

How it is kept true:

- `PUBLIC` loses all rights on the schema, the database and new functions; nothing is
  granted by default, so a new table is closed until a migration grants it.
- `tests/integration/test_database.py` compares the real grants with this matrix and fails when a
  relation or function is missing from it, so adding an object forces a decision about rights.
- Passwords are set from `.env` (see [`.env.example`](../.env.example)), which git ignores,
  and stored by PostgreSQL as SCRAM-SHA-256.
- The service stores no user passwords. Device keys, link tokens and session cookies are
  256-bit random values; only their SHA-256 is stored. A slow password hash is not needed for
  such values: they cannot be guessed from a dictionary. MD5 and SHA-1 are not used.

## 6. Indexes

| Index | Query it serves |
|-------|-----------------|
| `captures_owner_sha256_key` (unique) | "Has this phone sent this zip before?" on every upload; also lists an owner's captures |
| `jobs_capture_idx (capture_id, created_at DESC)` | Newest job of a capture; foreign key lookups when a capture is deleted |
| `jobs_one_active_per_capture` (unique, partial: queued or running) | Rule: a capture is built by at most one job at a time |
| `jobs_queue_idx (created_at)`, partial: queued | Queued jobs, oldest first: the worker publishes them again when the RabbitMQ queue is empty, so a job whose message was lost is still built; stays small because finished jobs are not in it |
| `jobs_last_opened_idx` | Retention: jobs not opened for 90 days |
| `job_checks_check_idx (check_code, passed)` | "Which jobs failed Q3?" across the many-to-many table |
| `job_events_job_idx (job_id, at)` | History of one job |
| `links_owner_idx`, `sessions_link_idx` | Foreign keys: deleting an owner, replacing the test link ends its sessions |
| `owners_single_reference`, `links_single_active_test` (unique, partial) | Rules: one reference owner, one active test link |
| `pairings` unique `browser_hash`, `scan_hash`, `code_hash` | Finding a pairing by the browser cookie, the scanned QR code or the typed code; a code never matches two pairings |
| `pairings_expires_idx` | Clearing expired pairings when a new one is made |
| `pairings_approved_by_idx` | Foreign key: deleting an owner |
| `erasure_requests_open_idx`, partial: not done | Open requests by date, to answer within 30 days |

Primary keys and unique constraints have their own indexes. `artifacts.kind` has none: the
kinds table has eight rows and its rows are never deleted.

## 7. Views, functions and triggers

| Object | Kind | What it does |
|--------|------|--------------|
| `v_job_status` | View | A job with status title, rejection message and fault, queue and build time, metrics and warnings. The API reads job lists and reports from it |
| `erasure_requests_masked` | View | Erasure requests with masked e-mail, due date (+30 days) and state: open, overdue, done |
| `jobs_check_status` | Trigger | Allows only the job life cycle (section 4) |
| `jobs_log_status` | Trigger | Writes every status change to `job_events` |
| `delete_captures(ids)` | Function | Deletes captures with everything that depends on them; returns object-store keys |
| `purge_expired(days, guest_days)` | Function | Retention: removes phone captures whose jobs were not opened for `days` and reviewer workspaces older than `guest_days` (7); never sample captures or unfinished phone jobs |
| `erase_job_data(request)` | Function | Carries out an erasure request and marks it done; refuses to run twice |
| `delete_phone_job(phone, job)` | Function | A phone deletes one of its maps: checks that the job is this phone's (no rows otherwise, as for a job that does not exist), refuses a job being built, then deletes the capture like `delete_captures` |
| `mask_email(email)` | Function | `kirill@example.com` → `k***@e***.com` |

## 8. Personal data and masking

The service has no accounts: no names, e-mails or phone numbers are collected for normal use.
Owners are pseudonymous (`uuid` plus a hash of the device key). The only personal data in the
database is the e-mail in `erasure_requests`. A user deletes a map from the phone app (My maps →
⋯ → Delete from service, `DELETE /api/jobs/{id}`): the function `delete_phone_job` removes the
job, its capture and the file rows at once, and the files go right after. Without the phone the
data goes by itself 90 days after the map was last opened, as the privacy notice of both apps
says. An erasure request that reaches the team in another way (GDPR Art. 17, business analysis
section 2.8) is recorded and carried out:

```bash
nvc-service erasure-add --email user@example.com --job job_1a2b3c4d5e6f
nvc-service erasure-run 4        # deletes the capture and its files, marks the request done
nvc-service erasure-list         # masked e-mails, due dates and states
```

The service team can also delete a map without the phone, for example a test map or one a user
asked to remove: `nvc-service delete-map <job_id> …` takes the ids from the map links
(`/maps/<job_id>`), deletes each job with its capture and files through `delete_captures`,
whoever sent it, and says what became of each. It refuses a map being built and a sample map of
the reviewers unless `--reference` is given.

`app_read` has no access to the table, only to `erasure_requests_masked`, where the e-mail is
masked by `mask_email`. `app_write` sees the full address because the team has to answer it.
Captures and packages are deleted 90 days after the last opening (`nvc-service purge`).

Before sending a capture the user accepts the capture terms: they record their own place or have
the owner's permission, and there are no people, documents or screens in the frame. The phone app
asks once on first launch and again when the text changes; the web dialog asks with a checkbox.
The version of the text (its date) is kept in `captures.terms_version`, so each capture shows
what its sender agreed to.

Connecting a computer needs no e-mail or account either. The login page shows a QR code and an
8-character code; the phone app approves one of them; the browser that holds the third secret
(an httpOnly cookie) gets the session. All three secrets are random, live two minutes and are
stored only as SHA-256 hashes in `pairings`. The phone shows which browser asks (for example
"Chrome on macOS", derived from the User-Agent header) before the user approves, and lists the
connected computers with a way to disconnect each.

Reviewers open the test link and get a workspace of their own (`owners.kind = 'guest'`). They
pick one of the sample captures that the team recorded with the phone app (captures of the
reference owner, with a `note` on what to expect); the service copies it into the workspace and
builds it, so the reviewer goes through the whole flow without a phone. Nothing identifies the
reviewer; the workspace is removed after 7 days.

## 9. Versioning

- The schema is changed only by migrations in `db/migrations/versions`, kept in Git. Each
  migration has plain PostgreSQL in `UPGRADE` and the reverse in `DOWNGRADE`.
- Alembic records the applied revision in `alembic_version`; `nvc-service migrate` applies the
  missing ones in order and then upserts the reference data. In Docker this is the `migrate`
  container, which runs before the API starts.
- A new migration starts from the template:
  `alembic -c db/alembic.ini revision -m "what changes"`, then `nvc-service migrate`.
- `db/schema.sql` is generated (`nvc-service schema-sql > db/schema.sql`); a test fails when
  it differs from the migrations. Another test migrates a fresh database up, down to empty and
  up again.

| Revision | Content | Date |
|----------|---------|------|
| 0001 | Tables, keys, constraints, indexes, comments | 2026-11-11 |
| 0002 | Grants for `app_read` and `app_write`, `v_job_status`, status triggers, retention functions | 2026-11-11 |
| 0003 | `erasure_requests`, `mask_email`, the masked view, `erase_job_data` | 2026-11-11 |
| 0004 | `pairings`: connecting a computer by QR code or typed code; public id and browser of sessions | 2026-11-15 |
| 0005 | Reviewer workspaces (`guest` owners and links), retention of reviewer workspaces | 2026-11-15 |
| 0006 | `delete_phone_job`: a phone deletes one of its maps | 2026-11-25 |
| 0007 | `captures.terms_version`: the capture terms the sender accepted | 2026-11-26 |

## 10. Test data

- **Reference data** — [`db/seed/reference.sql`](../db/seed/reference.sql): 4 job statuses,
  10 rejection reasons with the texts users see, 7 quality checks with their thresholds,
  8 file kinds. Loaded by every `nvc-service migrate`; repeatable.
- **Demo data** — [`db/seed/demo.sql`](../db/seed/demo.sql), `nvc-service seed-demo`:
  4 phones and 25 captures with one job each, links, sessions and erasure requests.
  It runs as the application role and can be loaded again. Edge cases it covers:
  - every status and every rejection reason;
  - a package exactly at every budget (50 000 triangles, 25% collision, 25 MB, 8 MB) and one
    with the minimum collision mesh (100 faces);
  - jobs opened 89 days ago (kept) and 120 days ago (removed by `purge_expired(90)`);
  - a job sent again after a service error (`fail → queued` in its history) and a running
    job left by a stopped worker;
  - a capture without depth frames and one longer than the phone allows (31.2 s);
  - active, used, expired and replaced links; live and ended sessions;
  - open, overdue and done erasure requests.
- **Real captures** — the reference captures S1, N1, N2 are added with
  `nvc-service add-reference <zip> --label S1` and built by the worker.

## 11. Running it

```bash
cp .env.example .env                              # fill in seven passwords (Telegram is optional)
docker compose up --build                         # db → migrate → api, worker → web
docker compose stop worker                        # demo files do not exist: keep the worker
docker compose exec api nvc-service seed-demo     #   from rejecting the demo's queued jobs
docker compose start worker
docker compose exec db psql -U nvc_support -d nvc # read-only session as app_read
```

Queries to try in that session:

```sql
SELECT status_title, count(*) FROM v_job_status GROUP BY 1;
SELECT job_id, reason, fault FROM v_job_status WHERE status = 'fail';
SELECT * FROM erasure_requests_masked;
SELECT * FROM jobs;              -- permission denied: app_read sees only views
```

An existing volume from an earlier version (before the roles) is not migrated: remove it once
with `docker compose down -v`.

Tests of the schema use a disposable server:

```bash
docker compose --profile test up -d db-test
NVC_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55432/postgres pytest
```

## 12. Requirements checklist

Rubric of the Database criterion, transactional databases (OLTP). ✅ met, ⚠️ partly, — not
applicable with the reason.

| # | Requirement | Status | Evidence |
|---|-------------|--------|----------|
| 1 | Data dictionary: tables, columns, types, keys, data quality expectations | ✅ | Section 15, generated from the database; expectations are in the descriptions and the checks of each table |
| 2 | How integrity is kept and transactions are handled | ✅ | Section 4 |
| 3 | Logical schema, clear blocks, colour coding | ✅ | Section 2, `database-schema.png` |
| 4 | DDL script | ✅ | `db/schema.sql` (generated from the migrations, checked by a test) |
| 5 | Modern relational DBMS | ✅ | PostgreSQL 17, section 1 |
| 6 | Normalised to 3NF | ✅ | Section 3 |
| 7 | Enough tables and different relationship types | ✅ | 16 tables; one-to-many, one-to-one, many-to-many (section 2) |
| 8 | Primary and foreign keys, constraints, meaningful types | ✅ | Sections 4 and 15 |
| 9 | Structure created by scripts or migrations, kept in Git | ✅ | `db/migrations/versions/`, section 9 |
| 10 | Enough test records, edge cases | ✅ | `db/seed/demo.sql`, section 10 |
| 11 | Scripts for reference tables | ✅ | `db/seed/reference.sql` |
| 12 | Roles app_read, app_write, admin | ✅ | Section 5, `db/init/01-roles.sh` |
| 13 | Application does not run as superuser | ✅ | Services connect as `nvc_app`; test `test_application_role_is_not_a_superuser…` |
| 14 | Permissions updated when objects are added | ✅ | No default grants; test `test_privileges_match_the_matrix` fails on an object missing from the matrix |
| 15 | Passwords only encrypted, no MD5 or SHA-1 | ✅ | No user passwords; tokens stored as SHA-256 (section 5); role passwords SCRAM-SHA-256 |
| 16 | Integrity through constraints and transactions | ✅ | Section 4 |
| 17 | No plain-text passwords, no CSV as storage, no unstructured JSON | ✅ | The former JSON metrics are typed tables (section 3) |
| 18 | Different DBMS types when needed | — | Not needed: one transactional store (section 1) |
| 19 | Data layers when needed | — | Not needed: no analytics; raw input stays in the object store (section 1) |
| 20 | Structure versioning described | ✅ | Section 9 |
| 21 | Indexes, justified | ✅ | Section 6 |
| 22 | Triggers, procedures, functions with business logic | ✅ | Section 7 |
| 23 | Views | ✅ | `v_job_status`, `erasure_requests_masked` |
| 24 | Masking of personal data | ✅ | Section 8 |

## 13. Known limitations

| Limitation | Impact | Potential solution |
|------------|--------|--------------------|
| One build worker in Compose | Builds wait in the queue one by one (about 12 s each) | Start more worker containers: they share the RabbitMQ queue, and the conditional claim keeps one build per job |
| Files are deleted after the database commit | A failure in between can leave a stray file in the object store | A periodic sweep of keys that have no row |
| Roles are created outside the migrations | A new server needs `01-roles.sh` or the console first | Keep the script as the single source; migration 0002 stops with a clear message if roles are missing |
| Erasure requests are recorded with the CLI | No form for the user; the team enters the e-mail | Acceptable without an admin panel (business analysis 2.3) |
| No load test | Behaviour on large tables is judged from query plans | Load test with generated data before production |

## 14. References

- PostgreSQL 17 documentation: constraints, privileges on views and functions, `UPDATE … RETURNING`, `SECURITY DEFINER` functions.
- Alembic and SQLAlchemy 2.0 documentation.
- Regulation (EU) 2016/679 (GDPR), Art. 5, 6, 17.
- Code: [`src/nvc/service/db.py`](../src/nvc/service/db.py), [`api/`](../src/nvc/service/api/), [`worker.py`](../src/nvc/service/worker.py), [`migrate.py`](../src/nvc/service/migrate.py).

## 15. Data dictionary

Generated from the migrated database and its `COMMENT`s by `nvc-service data-dictionary`;
a test fails when this section differs from the database.

<!-- dictionary:start -->
### Table `job_statuses`

Reference: the states of a build job.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `code` | text | no | PK |  | Status code stored in jobs.status: queued, running, success, fail. |
| `title` | text | no |  |  | Status as the user sees it. |
| `is_final` | boolean | no |  |  | True when the job will not change any more by itself. |

Checks:

- `CHECK ((code ~ '^[a-z]+$'::text))`
- `CHECK ((title <> ''::text))`

### Table `failure_reasons`

Reference: why a build was rejected, with the one-phrase message shown to the user.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `code` | text | no | PK |  | Reason code stored in jobs.failure_code. |
| `message` | text | no |  |  | One phrase for the user that names the next step; at most 120 characters. |
| `fault` | text | no |  |  | capture: a new capture is needed; service: sending the same capture again builds it again. |

Checks:

- `CHECK ((code ~ '^[a-z_]+$'::text))`
- `CHECK ((fault = ANY (ARRAY['capture'::text, 'service'::text])))`
- `CHECK (((char_length(message) >= 1) AND (char_length(message) <= 120)))`

### Table `artifact_kinds`

Reference: the files a successful build produces.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `name` | text | no | PK |  | File name inside the job folder of the object store. |
| `media_type` | text | no |  |  | Content type the API sends with the file. |
| `in_package` | boolean | no |  |  | True for the five files of the map package that goes into a game engine. |
| `description` | text | no |  |  | What the file is for. |

Checks:

- `CHECK ((description <> ''::text))`
- `CHECK ((media_type ~ '^[a-z]+/[a-z0-9.+-]+$'::text))`
- `CHECK ((name ~ '^[a-z_]+\.[a-z]+$'::text))`

### Table `quality_checks`

Reference: acceptance checks of a map package (technical specification, section 7).

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `code` | text | no | PK |  | Check code used by the pipeline: Q1-Q5, METERS, ZONE. |
| `title` | text | no |  |  | Short name of the check. |
| `rule` | text | no |  |  | The threshold or condition the package must meet. |

Checks:

- `CHECK ((code ~ '^[A-Z0-9]+$'::text))`
- `CHECK ((rule <> ''::text))`
- `CHECK ((title <> ''::text))`

### Table `owners`

Owner of captures: a registered phone, the single owner of the sample captures, or a reviewer. No names, e-mails or accounts.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `id` | uuid | no | PK | gen_random_uuid() | Pseudonymous owner identifier. |
| `kind` | text | no |  |  | device: a phone; reference: the owner of the sample captures; guest: a reviewer who opened the test link (removed after 7 days). |
| `key_hash` | character(64) | yes | UQ |  | SHA-256 of the device key (256 random bits); the key itself is never stored. Empty for the reference owner and for reviewers. |
| `created_at` | timestamp with time zone | no |  | now() | When the phone registered. |

Checks:

- `CHECK (((kind = 'device'::text) = (key_hash IS NOT NULL)))`
- `CHECK ((key_hash ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((kind = ANY (ARRAY['device'::text, 'reference'::text, 'guest'::text])))`

### Table `captures`

An uploaded capture bundle (zip): video, camera poses, metadata and LiDAR depth frames.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `id` | bigint | no | PK | identity | Surrogate key. |
| `owner_id` | uuid | no | FK → owners, UQ |  | Who uploaded the capture. |
| `sha256` | character(64) | no | UQ |  | SHA-256 of the zip; the same zip from the same owner is the same capture. |
| `label` | text | yes |  |  | Name of a reference capture (S1, S2, N1, N2); empty for phone captures. |
| `size_bytes` | bigint | no |  |  | Size of the zip; the API accepts at most 400 MB. |
| `duration_sec` | numeric(6,2) | yes |  |  | Video length from metadata.json; empty when the bundle does not state it. |
| `video_width` | integer | yes |  |  | Video width in pixels from metadata.json; empty when not stated. |
| `video_height` | integer | yes |  |  | Video height in pixels from metadata.json; empty when not stated. |
| `depth_frames` | integer | no |  |  | Number of LiDAR depth files in the bundle. |
| `storage_key` | text | no | UQ |  | Key of the zip in the object store. |
| `uploaded_at` | timestamp with time zone | no |  | now() | When the capture was received. |
| `note` | text | yes |  |  | What a sample capture shows and what the reviewer should expect; empty for other captures. |
| `terms_version` | text | yes |  |  | Date of the capture terms the sender accepted (YYYY-MM-DD); empty for sample captures and captures sent before the terms were asked. |

Checks:

- `CHECK ((depth_frames >= 0))`
- `CHECK ((duration_sec > (0)::numeric))`
- `CHECK (((char_length(label) >= 1) AND (char_length(label) <= 32)))`
- `CHECK (((char_length(note) >= 1) AND (char_length(note) <= 200)))`
- `CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((size_bytes > 0))`
- `CHECK ((storage_key ~ '^captures/'::text))`
- `CHECK ((terms_version ~ '^\d{4}-\d{2}-\d{2}$'::text))`
- `CHECK ((video_height > 0))`
- `CHECK ((video_width > 0))`

### Table `jobs`

One build of a capture into a map package.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `id` | text | no | PK |  | Public job number shown to the user and used in URLs. |
| `capture_id` | bigint | no | FK → captures |  | The capture being built. |
| `status` | text | no | FK → job_statuses | 'queued'::text | Current state; only the transitions allowed by the jobs_check_status trigger. |
| `failure_code` | text | yes | FK → failure_reasons |  | Why the build was rejected; set exactly when status is fail. |
| `detail` | text | yes |  |  | Technical detail of a rejection for the service team; never shown to the user. |
| `method` | text | yes |  |  | Reconstruction method from the manifest, e.g. metric_depth_fusion. |
| `attempts` | smallint | no |  | 0 | How many times a worker has taken the job; a job that stopped a worker twice fails. |
| `created_at` | timestamp with time zone | no |  | now() | When the job was queued. |
| `started_at` | timestamp with time zone | yes |  |  | When a worker took the job. |
| `finished_at` | timestamp with time zone | yes |  |  | When the job reached success or fail. |
| `last_opened_at` | timestamp with time zone | no |  | now() | Last time the owner opened the job; captures are deleted 90 days after it. |

Checks:

- `CHECK (((attempts >= 0) AND (attempts <= 10)))`
- `CHECK ((char_length(detail) <= 2000))`
- `CHECK (((status = 'fail'::text) = (failure_code IS NOT NULL)))`
- `CHECK ((finished_at >= started_at))`
- `CHECK (((status = ANY (ARRAY['success'::text, 'fail'::text])) = (finished_at IS NOT NULL)))`
- `CHECK ((id ~ '^job_[0-9a-f]{12}$'::text))`
- `CHECK ((method ~ '^[a-z0-9_]+$'::text))`
- `CHECK (((status <> 'running'::text) OR (started_at IS NOT NULL)))`

### Table `job_metrics`

Measurements of a successful map package (one row per successful job).

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `job_id` | text | no | FK → jobs, PK |  | The successful job. |
| `visual_triangles` | integer | no |  |  | Triangles in map.glb; the budget is 50 000. |
| `collision_triangles` | integer | no |  |  | Triangles in collision.glb; at least 100 and at most 25% of the visual mesh. |
| `map_bytes` | bigint | no |  |  | Size of map.glb; the budget is 25 MB. |
| `collision_bytes` | bigint | no |  |  | Size of collision.glb; the budget is 8 MB. |
| `zone_x_m` | numeric(6,3) | no |  |  | Map width along X in sensor meters. |
| `zone_z_m` | numeric(6,3) | no |  |  | Map depth along Z in sensor meters. |
| `height_m` | numeric(6,3) | no |  |  | Map height along Y (up) in sensor meters. |
| `coverage` | numeric(4,3) | yes |  |  | Share of the zone covered by the surface, 0 to 1; empty when the report does not state it. |
| `frame_count` | integer | yes |  |  | Video frames used by the build; empty when the report does not state it. |

Checks:

- `CHECK ((collision_bytes > 0))`
- `CHECK ((collision_triangles > 0))`
- `CHECK ((collision_triangles <= visual_triangles))`
- `CHECK (((coverage >= (0)::numeric) AND (coverage <= (1)::numeric)))`
- `CHECK ((frame_count > 0))`
- `CHECK ((height_m >= (0)::numeric))`
- `CHECK ((map_bytes > 0))`
- `CHECK ((visual_triangles > 0))`
- `CHECK ((zone_x_m > (0)::numeric))`
- `CHECK ((zone_z_m > (0)::numeric))`

### Table `job_warnings`

Warnings from the build report of a successful job, in report order.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `job_id` | text | no | FK → jobs, PK |  | The job. |
| `position` | smallint | no | PK |  | Order of the warning in report.json, from 0. |
| `message` | text | no |  |  | Warning text. |

Checks:

- `CHECK ((message <> ''::text))`
- `CHECK (("position" >= 0))`

### Table `job_checks`

Result of each acceptance check for a job whose package was checked (many-to-many: jobs and quality_checks).

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `job_id` | text | no | FK → jobs, PK |  | The job. |
| `check_code` | text | no | FK → quality_checks, PK |  | The check. |
| `passed` | boolean | no |  |  | True when the package met the rule. |
| `detail` | text | no |  |  | Measured value or reason, as written by the pipeline. |

### Table `artifacts`

Files of a successful job in the object store.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `job_id` | text | no | FK → jobs, PK |  | The job that produced the file. |
| `kind` | text | no | FK → artifact_kinds, PK |  | Which file it is. |
| `storage_key` | text | no | UQ |  | Key of the file in the object store. |
| `size_bytes` | bigint | no |  |  | File size. |
| `sha256` | character(64) | no |  |  | SHA-256 of the file, to check a download. |
| `created_at` | timestamp with time zone | no |  | now() | When the file was stored. |

Checks:

- `CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((size_bytes > 0))`
- `CHECK ((storage_key ~ '^packages/'::text))`

### Table `job_events`

History of job status changes, written only by the jobs_log_status trigger.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `id` | bigint | no | PK | identity | Surrogate key. |
| `job_id` | text | no | FK → jobs |  | The job. |
| `from_status` | text | yes | FK → job_statuses |  | Status before the change; empty when the job was created. |
| `to_status` | text | no | FK → job_statuses |  | Status after the change. |
| `attempt` | smallint | no |  |  | jobs.attempts at the moment of the change. |
| `at` | timestamp with time zone | no |  |  | When the change happened. |

Checks:

- `CHECK ((attempt >= 0))`

### Table `links`

How a browser got access: one-time link of the service team, the reusable reviewer link, a computer connected by the phone app, or one reviewer workspace.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `token_hash` | character(64) | no | PK |  | SHA-256 of the link token (256 random bits); the token itself is never stored. |
| `owner_id` | uuid | no | FK → owners |  | Whose jobs the link opens. |
| `kind` | text | no |  |  | once: one-time link for the service team; test: reusable reviewer link; pair: a computer connected by the phone app; guest: the session of one reviewer. |
| `created_at` | timestamp with time zone | no |  | now() | When the link was issued. |
| `expires_at` | timestamp with time zone | yes |  |  | End of a one-time link; empty for the other kinds. |
| `used_at` | timestamp with time zone | yes |  |  | When a one-time link was used. |
| `revoked_at` | timestamp with time zone | yes |  |  | When the test link was replaced by a new one. |

Checks:

- `CHECK ((expires_at > created_at))`
- `CHECK ((kind = ANY (ARRAY['once'::text, 'test'::text, 'pair'::text, 'guest'::text])))`
- `CHECK (((kind = 'once'::text) = (expires_at IS NOT NULL)))`
- `CHECK (((used_at IS NULL) OR (kind = 'once'::text)))`
- `CHECK ((token_hash ~ '^[0-9a-f]{64}$'::text))`

### Table `sessions`

Browser sessions opened by a link; the owner is the owner of the link.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `token_hash` | character(64) | no | PK |  | SHA-256 of the session cookie; the cookie itself is never stored. |
| `link_hash` | character(64) | no | FK → links |  | The link that opened the session; replacing the test link ends its sessions. |
| `created_at` | timestamp with time zone | no |  | now() | When the session was opened. |
| `expires_at` | timestamp with time zone | no |  |  | End of the session, 7 days after opening. |
| `id` | bigint | no | UQ | identity | Public number of the session, so the phone app can list and disconnect computers without seeing the cookie hash. |
| `browser` | text | yes |  |  | Browser and system of the connected computer; empty for sessions opened by a link. |

Checks:

- `CHECK (((char_length(browser) >= 1) AND (char_length(browser) <= 80)))`
- `CHECK ((expires_at > created_at))`
- `CHECK ((token_hash ~ '^[0-9a-f]{64}$'::text))`

### Table `erasure_requests`

Requests to delete a user's captures, received by e-mail; answered within 30 days.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `id` | bigint | no | PK | identity | Surrogate key. |
| `email` | text | no |  |  | Personal data: the address to answer. app_read sees it only masked. |
| `job_id` | text | no |  |  | Job number the user gave; not a foreign key, because the job is deleted when the request is done. |
| `received_at` | timestamp with time zone | no |  | now() | When the e-mail arrived; the answer is due 30 days later. |
| `done_at` | timestamp with time zone | yes |  |  | When the captures were deleted. |
| `captures_deleted` | integer | yes |  |  | How many captures the request removed; 0 when they were already gone. |

Checks:

- `CHECK ((captures_deleted >= 0))`
- `CHECK ((done_at >= received_at))`
- `CHECK (((done_at IS NULL) = (captures_deleted IS NULL)))`
- `CHECK (((char_length(email) <= 254) AND (email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'::text)))`
- `CHECK ((job_id ~ '^job_[0-9a-f]{12}$'::text))`

### Table `pairings`

A computer waiting to be connected to a phone; deleted when the browser signs in or soon after it expires.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `id` | uuid | no | PK | gen_random_uuid() | Surrogate key. |
| `browser_hash` | character(64) | no | UQ |  | SHA-256 of the secret in the httpOnly cookie of the browser that asked; only that browser can take the session. |
| `scan_hash` | character(64) | no | UQ |  | SHA-256 of the secret inside the QR code on the login page. |
| `code_hash` | character(64) | no | UQ |  | SHA-256 of the 8-character code shown under the QR code, for typing into the app instead of scanning. |
| `browser` | text | no |  |  | Browser and system of the computer, e.g. Chrome on macOS, shown on the phone before approval. |
| `created_at` | timestamp with time zone | no |  | now() | When the login page asked. |
| `expires_at` | timestamp with time zone | no |  |  | Two minutes later the QR code and the code stop working. |
| `approved_by` | uuid | yes | FK → owners |  | The phone owner who approved; empty while waiting. |
| `approved_at` | timestamp with time zone | yes |  |  | When the phone approved. |

Checks:

- `CHECK (((approved_by IS NULL) = (approved_at IS NULL)))`
- `CHECK ((approved_at <= expires_at))`
- `CHECK (((char_length(browser) >= 1) AND (char_length(browser) <= 80)))`
- `CHECK ((browser_hash ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((code_hash ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((expires_at > created_at))`
- `CHECK ((scan_hash ~ '^[0-9a-f]{64}$'::text))`

### View `v_job_status`

Job with status title, rejection message, timings, metrics and warnings: what the API returns for a job.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `job_id` | text | yes |  |  |  |
| `owner_id` | uuid | yes |  |  |  |
| `owner_kind` | text | yes |  |  |  |
| `label` | text | yes |  |  |  |
| `status` | text | yes |  |  |  |
| `status_title` | text | yes |  |  |  |
| `is_final` | boolean | yes |  |  |  |
| `failure_code` | text | yes |  |  |  |
| `reason` | text | yes |  |  |  |
| `fault` | text | yes |  |  |  |
| `method` | text | yes |  |  |  |
| `attempts` | smallint | yes |  |  |  |
| `created_at` | timestamp with time zone | yes |  |  |  |
| `started_at` | timestamp with time zone | yes |  |  |  |
| `finished_at` | timestamp with time zone | yes |  |  |  |
| `last_opened_at` | timestamp with time zone | yes |  |  |  |
| `queue_wait` | interval | yes |  |  |  |
| `build_time` | interval | yes |  |  |  |
| `visual_triangles` | integer | yes |  |  |  |
| `collision_triangles` | integer | yes |  |  |  |
| `map_bytes` | bigint | yes |  |  |  |
| `collision_bytes` | bigint | yes |  |  |  |
| `zone_x_m` | numeric(6,3) | yes |  |  |  |
| `zone_z_m` | numeric(6,3) | yes |  |  |  |
| `height_m` | numeric(6,3) | yes |  |  |  |
| `coverage` | numeric(4,3) | yes |  |  |  |
| `frame_count` | integer | yes |  |  |  |
| `warnings` | text[] | yes |  |  |  |

### View `erasure_requests_masked`

Erasure requests with masked e-mails, due dates and state: the only way app_read sees them.

| Column | Type | Null | Keys | Default | Description |
|--------|------|------|------|---------|-------------|
| `id` | bigint | yes |  |  |  |
| `email` | text | yes |  |  |  |
| `job_id` | text | yes |  |  |  |
| `received_at` | timestamp with time zone | yes |  |  |  |
| `due_at` | timestamp with time zone | yes |  |  |  |
| `done_at` | timestamp with time zone | yes |  |  |  |
| `captures_deleted` | integer | yes |  |  |  |
| `state` | text | yes |  |  |  |
<!-- dictionary:end -->
