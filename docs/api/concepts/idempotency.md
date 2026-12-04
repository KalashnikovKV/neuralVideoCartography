# Idempotency and safe repeats

The API has no `Idempotency-Key` header. Instead each operation is safe to repeat by its own
design. A phone on a mobile network will lose connections mid-call, so the rules matter: this page
says what happens when you send the same call again. Each statement is checked against the code.

## Summary

| Operation | Repeat is safe? | What the repeat does |
| --------- | :-------------: | -------------------- |
| `GET` anything | yes | Reads. `GET /api/jobs/{job_id}` also restarts the retention period of the job |
| `POST /api/jobs`, same bundle | yes | `200` with the existing job; no second build |
| `POST /api/jobs`, same bundle after a service error | yes | `201`: the failed job is queued again |
| `POST /api/samples/{sample_id}/build`, built before | yes | `200` with the existing job |
| `DELETE /api/session` | yes | `204` again |
| `DELETE /api/computers/{computer_id}` | effect yes, answer no | `204` first, `404` after |
| `DELETE /api/jobs/{job_id}` | effect yes, answer no | `204` first, `404` after |
| `POST /api/pairings/approve` | effect yes, answer no | `204` first, `404` after |
| `POST /api/pairings/claim` | yes | `pending`, then `connected` once, then `expired` |
| `POST /api/auth/redeem` | no | `410` after the first success |
| `POST /api/devices` | no | Makes another device and key |
| `POST /api/pairings` | no | Makes another pairing |
| `GET /t/{token}` | partly | With a live session: keeps it. Without: a new reviewer workspace each time |

## Upload: the same bundle

`POST /api/jobs` identifies a capture by the SHA-256 of the whole zip, per owner
(`domain/jobs.py`: `JobService.upload`). The file is received to a temporary file first, so the
whole zip travels again, then:

| Situation | Answer |
| --------- | ------ |
| No job of this owner has this hash | `201`, a new job (`queued`) |
| A job exists and is `queued`, `running`, `success`, or `fail` because of the capture | `200` with that job. A capture that failed on its own merits keeps its reason: record a new capture, a re-send changes nothing |
| The newest job failed because of the service (failure code `service_error`, fault `service`: an unexpected exception, a worker that stopped twice, an unreadable stored capture; its `reason` is "The build stopped because of a service error. Send the same capture again later.") | The zip is stored again, the same job is queued again, `201` |
| Two requests with the same bundle arrive together | One makes the job; the other hits the unique constraint, discards its copy of the file and returns the existing job with `200` |

Consequences for a client:

- After a timeout or a lost answer, send the same file again. You get the same job, not a second
  map. Treat `200` and `201` alike: you have a job.
- Do not change the zip between attempts (a different file is a different capture and a new
  job).
- The quota is checked after the capture is known: a repeat while three maps are in progress
  returns its existing job (`200`), not `429`. A new capture at the quota answers `429` (`busy`).
- Each call counts in the `uploads` bucket ([rate-limits.md](rate-limits.md)).

## Requeue after a service error

Two paths put a job back in the queue:

1. **The same bundle again** after the job failed through the service's fault (above).
2. **The worker's recovery**, without any client call (`src/nvc/service/worker.py`): a job left
   `running` by a dead worker is delivered again by the broker, or queued again after 30 minutes,
   and fails after 2 attempts. A message delivered twice, or for a job that is not queued any
   more, is skipped: the job is claimed with a conditional update.

So a client only ever sees the status move; it needs no retry logic for builds.

## Sample build

`POST /api/samples/{sample_id}/build` copies a sample into the reviewer's workspace. If this
workspace already has a job from that sample, the answer is `200` with it (also when that job
failed), before the quota is checked. The id of the job is in
`SampleCapture.job_id` of `GET /api/samples`.

## Sign-out, disconnect, approve

- `DELETE /api/session` answers `204` also when there is no cookie or the session is gone; it
  always clears the cookie.
- `DELETE /api/computers/{computer_id}` removes the session of one of this phone's computers. A
  second call, or an id of another phone, answers `404` with `"This computer is not connected."`.
  Treat `404` after a delete as done.
- `DELETE /api/jobs/{job_id}` deletes one of this phone's maps with its capture and files. A
  second call, or a job of another owner, answers `404` with `"This map was not found."`. Treat
  `404` after a delete as done. While the map is being built the answer is `409`: nothing is
  deleted, ask again when the job is `success` or `fail`.
- `POST /api/pairings/approve` approves a pairing that still waits. After that it no longer
  waits, so a repeat answers `404` with `"This code is wrong or has expired. Refresh the page on
  the computer and try again."` Treat it as done if the computer is in `GET /api/computers`.

## Sign-in calls

- `claim` can be repeated freely while `pending`. When it answers `connected` the pairing is
  deleted and the session cookie is set once; asking again returns `expired` (and without the
  cookie, also `expired`).
- `redeem` spends a link: a second use is `410`. Do not retry it after a network error without
  checking `GET /api/session`.
- The reviewer link `GET /t/{token}` creates a workspace only for a browser without a live
  session; with one, it redirects and keeps it, so a click on a link on another site does not sign
  anyone out and a repeated click does not lose the reviewer's builds.

## Reads that change something

`GET /api/jobs/{job_id}` records that the owner looked at the job. A job is deleted 90 days after
it was last opened ([lists-and-polling.md](lists-and-polling.md)), so polling a job keeps it. Nothing
else visible changes.
