# Examples

Runnable scripts that call the API the way the two clients do, and real answers of the service.
They need `curl` and `jq` and run against the local stack (`docker compose up --build`, then
http://localhost:8000) or the Azure server.

| Script | What it does | Run |
| --- | --- | --- |
| [`phone-flow.sh`](phone-flow.sh) | What the phone app does: register a device, send a capture zip, wait for the build, download the five package files, list the jobs | `docs/api/examples/phone-flow.sh <capture.zip> [base URL]` |
| [`reviewer-flow.sh`](reviewer-flow.sh) | What a reviewer does in the browser: open the reviewer link, list the sample captures, build one, wait, download `package.zip`, sign out | `docs/api/examples/reviewer-flow.sh <reviewer link>` |

Both scripts save every answer to `./nvc-example/phone/` or `./nvc-example/reviewer/` (set `OUT=` to change it) and stop at the
first error answer, printing what the service said. `phone-flow.sh` registers a new device each
time: on the local stack that is test data, and the scripts do not delete it.

A capture zip holds `video.mp4`, `poses.json`, `metadata.json` and `depth/index.json` with the
depth frames, as the phone app writes it (see the `bundle` field of
[`POST /api/jobs`](../reference/endpoints.md#post-apijobs)). The reviewer link is printed by
`nvc-service test-link` (it replaces the previous link).

## Real answers

[`responses/`](responses/) holds answers of the service captured on 2026-11-19 from the local
stack with `phone-flow.sh` and `curl`, using the sample captures S1 (a good capture) and N1 (broken camera
poses). The file name is `<operationId>-<case>.<status>.json`. The device, its jobs and the
pairing were deleted afterwards, so the ids and codes in them no longer work.

| File | Request | What it shows |
| --- | --- | --- |
| `create_job-again.200.json` | `POST /api/jobs` with a zip this phone sent before | 200 and the existing job, already built: `metrics` of a success |
| `create_job-N1.201.json` | `POST /api/jobs` with a new zip | 201 and a new job in `queued` |
| `get_job-failed.200.json` | `GET /api/jobs/{job_id}` after N1 was built | A `fail` with the `reason` the user sees |
| `create_job-not-a-zip.400.json` | `POST /api/jobs` with a file that is not a zip | 400 and the bundle problem object |
| `create_job-anonymous.401.json` | `POST /api/jobs` without credentials | 401 from the guard, before the upload is read |
| `create_job-other-site.403.json` | `POST /api/jobs` with `Origin: https://evil.example` | 403: unsafe methods only from the service's own site |
| `list_jobs-anonymous.401.json` | `GET /api/jobs` without credentials | 401 with the sign-in hint |
| `get_job-unknown.404.json` | `GET /api/jobs/job_000000000000` | 404, the same as a job of another owner |
| `job_file-not-ready.409.json` | `GET /api/jobs/{job_id}/files/map.glb` of the failed job | 409: a failed job has nothing to download |
| `inspect_pairing-empty.400.json` | `POST /api/pairings/inspect` with `{}` | 400: send the QR code or the typed code |
| `inspect_pairing-wrong-code.404.json` | `POST /api/pairings/inspect` with a code nobody shows | 404 |
| `list_computers.200.json` | `GET /api/computers` from a new phone | An empty list |
| `start_pairing.201.json` | `POST /api/pairings` | The QR code text, the code to type and the expiry |
