# Lists, polling and retention

## Lists are not paginated

The API has three list operations: `GET /api/jobs`, `GET /api/samples`, `GET /api/computers`.
None takes `limit`, `offset` or a cursor; each answers the whole list in one JSON array.

Why:

- **Small by construction.** A list belongs to one owner, not to everyone. Jobs are kept for 90
  days after they were last opened (see below), a phone has a few dozen at most, a reviewer
  workspace lives 7 days and has a handful. Samples are a fixed set chosen by the team.
  Computers are the live sessions of one phone, each ending after 7 days.
- **The size of one job is small.** A `Job` is a few hundred bytes; the files are fetched
  separately.
- **No consistency problems.** A page cursor over a list that changes while a map builds would
  need a stable order and a token; one answer cannot skip or repeat an item.
- **Polling stays simple.** Both clients ask for the whole list every few seconds and the server
  caches it.

What narrows a list instead:

| Tool | Where |
| ---- | ----- |
| `status` filter: `queued`, `running`, `success`, `fail` | `GET /api/jobs?status=fail`. Another value answers `422` |
| Ask for one job | `GET /api/jobs/{job_id}` |

If an owner's list ever grows past what one answer should hold, pagination can be added as
optional query parameters in a MINOR release ([versioning.md](versioning.md)).

## Order

| List | Order |
| ---- | ----- |
| `GET /api/jobs` | Newest first, by `created_at` |
| `GET /api/computers` | Newest first |
| `GET /api/samples` | As the service returns them (no order is promised); use `id` |

## Polling

There are no webhooks or streams. A client polls.

| Client | What it polls | Interval | Where |
| ------ | ------------- | -------- | ----- |
| Phone app | job list | 5 s (`JOB_POLL_MS = 5000`) | `nvc-capture/src/res/constants.ts` |
| Browser client | job list | 3 s (`JOB_POLL_MS = 3000`) | `nvc-walk/src/res/constants.ts` |
| Browser client | `POST /api/pairings/claim` | 2 s (`PAIRING_POLL_MS = 2000`) | `nvc-walk/src/res/constants.ts` |

Advice for a client:

- Poll only while something is `queued` or `running`; stop on `success` or `fail`.
- Use the single job (`GET /api/jobs/{job_id}`) for one build and the list for a screen of
  jobs.
- Use a fixed interval of 3 to 5 seconds. A build takes seconds to minutes. Faster polling gains
  little: a status change is visible within the cache rules below.
- Do not poll in the background of an app that is not on screen.
- Poll `claim` every 2 seconds while the QR code is shown; stop when the page is left.

## Server-side cache of the job list

`GET /api/jobs` is read far more often than it changes, so the service caches each answer in
Redis (`src/nvc/service/cache.py`, `JobLists`):

- The key holds the owner, the status filter, a global version and the owner's version. The
  value is the JSON answer, kept for at most 60 seconds (`JOB_LIST_TTL_SEC`).
- **Invalidation by version.** Every change of an owner's jobs bumps that owner's version: a job
  added, queued again, claimed by a worker, finished, deleted from the phone. A purge or an erasure, which touch many
  owners, bump the global version. Old answers are never read again and expire on their own.
  The next poll after a change reads the database.
- **Redis is a cache, not the truth.** When Redis cannot be reached every read goes to
  PostgreSQL and a warning is logged at most once a minute. Without Redis configured there is no
  cache.
- The bytes of a cached answer are the same as an answer rendered by FastAPI, so a client cannot
  tell them apart.
- Only the list is cached. A single job, the files, sessions and the samples are read from the
  database. Device keys are cached separately for an hour (hash to owner).

A status change that is missed by a version bump (for example Redis was down at that moment) is
visible within 60 seconds at the latest.

## Retention: how long data lives

| Data | Kept | Then |
| ---- | ---- | ---- |
| Captures and jobs of a phone | 90 days after the job was last opened (`retention_days = 90`); a job `queued` or `running` is not deleted. The phone can delete a map earlier (`DELETE /api/jobs/{job_id}`) | Deleted with their files by the daily purge or at once by the phone; the job answers `404` |
| Reviewer workspace and its builds | 7 days after it was made | Deleted by the purge |
| Browser sessions | 7 days (`session_ttl_sec`) | Deleted after they end |
| One-time and spent links, old pairings | Until they can open nothing | Deleted by the purge |
| Package files of a job | For the life of the job; they never change once it succeeded | |

"Opened" means `GET /api/jobs/{job_id}` by the owner: it restarts the 90 days. The list does not.
The worker runs the purge once a day. Besides captures and reviewer workspaces it deletes expired sessions and spent links, pairings expired over 10 minutes, and stray uploads older than 24 hours. `nvc-service purge` deletes expired captures and reviewer workspaces at once (not sessions, links or pairings).
