# Criterion: Automated tests

NVC Maps is three repositories that ship as one product: the phone app (`nvc-capture`), the job
service with the map pipeline (`neuralVideoCartography`) and the web client (`nvc-walk`). Each has
its own automated tests, its own coverage threshold and its own GitHub Actions workflow. This
document describes the tests as they are on disk. Numbers were measured on 2026-12-04.

| Repository | Tests | Coverage | Threshold that fails the build | Tool |
| --- | --- | --- | --- | --- |
| `neuralVideoCartography` | 304 | about 88 % of `src/nvc` | 70 % (`fail_under` in `pyproject.toml`) | pytest, pytest-cov |
| `nvc-walk` | 215 (212 Vitest + 3 browser end-to-end) | 100 % statements, branches, functions, lines | 100 % (`vite.config.ts`) | Vitest, React Testing Library, jsdom; Playwright |
| `nvc-capture` | 278 | 98.3 % lines, 91.5 % branches | 70 % (`jest.config.js`) | jest-expo, React Native Testing Library, fast-check |
| Total | 797 | | | |

## Architecture Decision Record

### Status

**Status:** Accepted

**Date:** 2026-11-24

### Context

- **Wrong output looks like right output.** The pipeline turns a phone capture into a 3D map.
  A change that shifts a vertex still produces a valid file. Only a test that compares results
  notices it.
- **The database is part of the logic.** Roles, a status trigger, views that mask e-mails and
  the data retention purge exist only in PostgreSQL (`docs/database.md`). A test on another
  database engine would not see them.
- **The service has moving parts that fail on their own.** A build is queued in RabbitMQ, run
  by a worker in a child process, cached and rate-limited in Redis. Redelivery, a lost broker
  and a dead cache are the cases that break in production, not the happy path.
- **A stranger's file reaches the service.** The upload is a zip of up to 400 MB that the
  service has to refuse early when it is bad (zip bomb, wrong parts, wrong owner).
- **Two clients, one API.** The phone and the browser both call the same endpoints. A change of
  the API must not leave the documented reference behind.
- **One developer, three toolchains.** Tests have to run on every push without a person
  starting them.

### Decision

Each repository tests with the tool of its own toolchain, and all three run the full suite in
CI on every push and pull request:

- The job service is tested against real PostgreSQL 17, Redis and RabbitMQ (compose profile
  `test` locally, CI service containers in the pipeline). The API is called through the FastAPI
  `TestClient` with the real database behind it.
- The pipeline is tested on small synthetic frames, meshes and capture files, so a test takes
  milliseconds. The service tests replace only the heavy build (`fake_package`, `build_ok`).
- The web client is tested with React Testing Library on every screen and component, with a
  hand-written fetch double for the API and a real physics engine (Rapier) on a real collision
  mesh.
- The phone app is tested with Testing Library for React Native. The native ARKit module and
  the file system are replaced by test doubles that behave like the originals (an in-memory
  file store).
- The API reference is a contract: a test fails when `docs/api/reference/openapi.json` is not
  what the code generates, and Redocly lints the document in CI.
- Coverage thresholds fail the build: 70 % for the job service and the phone app, 100 % for the
  web client.

### Alternatives Considered

| Alternative | Pros | Cons | Why Not Chosen |
| --- | --- | --- | --- |
| SQLite in memory instead of PostgreSQL | Fast, no container | No roles, no triggers, no views, other SQL dialect; the migrations and the privilege matrix could not be tested | The database rules are business rules. A test that passes on SQLite says nothing about them. PostgreSQL 17 starts in seconds as a CI service |
| Mocks for RabbitMQ and Redis instead of real containers | No services to start; easy to force failures | A mock repeats what the author believes the broker does, not what it does (acknowledgement, redelivery, sliding window) | Real services are used for the behaviour tests (`test_published_jobs_reach_a_worker_once_acknowledged`, `test_redis_rate_limit_is_the_same_sliding_window`). Fakes (`RecordingQueue`, `DownCache`, `MemoryCache`) are used only to force a failure the real service does not produce on demand |
| Browser end-to-end tests against the whole compose stack | Tests the real server too | A stack with database, queue, worker and a 3D build in every run; slow | Chosen instead: Playwright on the built site with the service replaced by recorded answers (`nvc-walk/e2e/`). The browser, the code chunks, WebGL and the physics `.wasm` are real; the service side is covered by the integration tests and the scripts `docs/api/examples/*.sh` |
| Detox (or Maestro) for the React Native app | Drives the real app on a simulator | Needs a built iOS app and a simulator in CI; the main screen is the ARKit camera, which a simulator does not have | The camera flow is tested at the hook and screen level with a native double. The native module is tested by hand on a phone |
| Snapshot tests everywhere | Cheap to write, catch any change | Break on every harmless change; people accept the new snapshot without reading it; do not state what is expected | One snapshot only (`ErrorBoundary.test.tsx.snap`), where the whole output is the contract. Other tests assert named values and roles |
| Mutation testing (mutmut, Stryker) | Shows tests that run code but check nothing | Slow on a build of meshes; needs a tuned run per repository | Not done. Thresholds plus assertions on values stand in for it. Listed as a future step |
| Load tests (k6, Locust) | Show limits of the API | The only server is one small VM that is off most of the time; the heavy part is the build, not the HTTP layer | Not done. Limits are tested as rules (upload cap, active jobs per device, rate limits), not as throughput |

### Consequences

**Positive:**

- The tests found real defects (see Implementation Details, section "What the tests found").
- A refactor of the pipeline can be checked: 304 tests, among them a whole LiDAR build of a
  synthetic capture, plus the byte comparison on real captures made on the developer machine.
- A change of the API without a new reference fails in CI.
- The database roles, triggers, views and migrations (down and up again) are tested on the
  real engine.

**Negative:**

- The service tests need three containers. Without them they are skipped on a developer
  machine, and they are an error in CI (`tests/conftest.py`), so a missing service cannot hide.
- The suite is tied to PostgreSQL, Redis and RabbitMQ versions (17, 8.8, 4.4 in CI).
- The browser end-to-end tests replace the service with recorded answers: a change of the service's answers is caught by the contract test, not by them.

**Neutral:**

- Linux and macOS produce different map bytes (floating point), so a byte baseline belongs to
  one platform. `tests/unit/test_platform_baseline.py` locks which platform runs which code.

## Implementation Details

### The test pyramid per repository

Counts come from the runners (304, 212 + 3 end-to-end, and 278 in total). The per-file counts below come from
reading the test files; a file that uses `parametrize` or `it.each` runs more cases than it
declares, so the per-kind rows may differ from the totals by that expansion. Where this
happens the row says so.

**neuralVideoCartography (pytest, 304 tests):**

| Kind | Count | Files | What it checks |
| --- | --- | --- | --- |
| Integration: API, auth, database, queue, cache (`tests/integration/`) | 140 | `test_service.py` 66, `test_operations.py` 20, `test_worker_builds.py` 19, `test_database.py` 14, `test_storage_uploads.py` 11, `test_cli_and_web.py` 9, `test_api_examples.py` 1 | Endpoints through `TestClient` with real PostgreSQL; device key, session cookie, phone-only 403, owner isolation 404; upload limits; worker success, failure, timeout, stale-job retry; RabbitMQ publish, acknowledge and redelivery; Redis cache and shared rate limit; migrations down and up, roles, privilege matrix, status trigger, purge, erasure, a phone deleting its map (only its own, not while it is built, with every file); the team's commands (erasure by e-mail, purge, deleting a map without the phone, login and test links); the web client never served from outside its folder |
| Contract (`tests/contract/`) | 19 | `test_api_docs.py` | OpenAPI document equals the code; every operation names who may call it; examples validate against the models (parametrised). Redocly lint runs in CI as the job `API document` |
| Unit and pipeline (`tests/unit/`) | 145 | `test_lidar_build.py`, `test_frame_colours.py`, `test_meshing.py`, `test_tsdf.py`, `test_fusion.py`, `test_zone_crop.py`, `test_quality_criteria.py`, `test_metadata.py`, `test_metadata_baseline.py`, `test_depth_bundle.py`, `test_depth_inpaint.py`, `test_floater_cleanup.py`, `test_gap_bridge.py`, `test_simplify_mesh.py`, `test_center_mesh.py`, `test_unification.py`, `test_frames.py`, `test_poses.py`, `test_capture_frame.py`, `test_capture_errors.py`, `test_export_writer.py`, `test_pipeline.py`, `test_cli_extended.py`, `test_platform_baseline.py` | Each step of the capture-to-map pipeline on small synthetic data; the whole LiDAR build of a synthetic capture of a known scene (a box on a floor, depth ray-cast from ARKit poses) with both TSDF paths, checked against the scene; the colours of the map taken from a painted synthetic video (a checkerboard floor, a green box); the invisible walls (their geometry, the collision budget, a build with and without them); quality rules; refusal of broken captures with a named reason; the command line |
| End-to-end | 0 through the service in the suite | | The pipeline runs end to end in `test_lidar_build.py`; the service flows are scripted, see below |
| Property-based, snapshot, mutation, load | 0 | | Not used in this repository |

Tests that use the real Redis and RabbitMQ containers: `test_redis_keeps_answers_and_versions`,
`test_redis_rate_limit_is_the_same_sliding_window` and
`test_published_jobs_reach_a_worker_once_acknowledged` in `tests/integration/test_operations.py`. All
tests that use the `client` or `database_url` fixture use the real PostgreSQL.

**nvc-walk (Vitest, 212 tests):** 187 `it(` declarations in 35 test files; the other 25 are the
cases of one `it.each`, the grid of `physics.test.ts`.

| Kind | Declared | Files | What it checks |
| --- | --- | --- | --- |
| UI: screens | 46 | `__tests__/screens/` (`SignIn`, `Maps`, `Map`, `Walk`, `Privacy`, `JobList`, `JobOutcome`, `StatusFilter`) | Whole screens rendered in jsdom with a router and a query client: sign-in by code and by QR, list, filter, open a map, walk with the keys, and with the stick and the jump button of a touch screen |
| UI: components and navigation | 25 | `__tests__/components/` 19, `__tests__/navigation/` 6 | Shared components, the job gate, routes, redirects |
| Data and hooks (unit) | 59 | `__tests__/data/*.test.ts(x)`, `data/hooks/hooks.test.tsx` | The API client against a fetch double (errors, 401, network failure), pairing, job polling, capture bundle reading, the walk check |
| 3D scene | 42 | `__tests__/data/scene/` | Walk scene, keyboard, touch stick and jump button, the mannequin (its height, turning, swing, legs tucked in the air), mesh conversion, camera, map surface; the stick walks the character on the real physics, and a first frame stamped before the scene existed does not throw it through the map |
| Integration with real physics | 7 | `__tests__/data/scene/physics.test.ts` | The character stands everywhere on the 80 cm zone and crosses it edge to edge, stops at the invisible walls on the edges instead of falling off, jumps half its height and lands, jumps again only on a new press and from anything that holds it up, ends a jump at a ceiling, on `__tests__/fixtures/collision.glb`, a real collision mesh from the pipeline, with the real Rapier engine |
| Utilities | 15 | `__tests__/utils/` | Formatting, zip reading, logger, page reload, clock hook, finger-or-mouse hook |
| End-to-end in a real browser | 3 | `e2e/flows.e2e.ts` (Playwright, CI job `Browser e2e`) | A reviewer builds a sample map, opens the report and walks it: the physics `.wasm` loads from the build, WebGL draws, the character stands on a real pipeline mesh. The sign-in page shows the QR code and the code. On a phone-sized screen with touch, the stick in the corner of the map follows a real touch, and the jump button is there |

The 7 physics tests are also counted in the 3D scene row.

**nvc-capture (jest-expo, 278 tests):** 51 test files; the rows count the `it(` declarations by
kind, and `it.each` adds the rest.

| Kind | Declared | Files | What it checks |
| --- | --- | --- | --- |
| UI: screens | 28 | `__tests__/screens/` (`ScanScreen`, `ConnectScreen`, `MapsScreen`, `SettingsScreen`, `PrivacyScreen`) | Screens rendered with Testing Library for React Native |
| UI: components | 37 | `__tests__/components/` | Buttons, tab bar, capture controls, overlay with the legend of the coverage dots, cards, result sheet, error boundary, onboarding, capture terms, splash |
| Data, hooks and logic (unit) | 158 | `__tests__/data/` | Capture zone rules, poses, pairing codes, the map options (safety square, invisible walls), API client (21 tests), export, records, captures found on disk, onboarding, hooks of the scan, maps and session screens |
| Integration | 3 | `__tests__/data/capturePipeline.integration.test.ts` | Finish a recording, write the files into an in-memory file store, read them back |
| End-to-end (inside the app, native module replaced) | 2 | `__tests__/screens/scanJourney.e2e.test.tsx` | The scan journey: screen, recording, result, export, with a test double for the ARKit module and the file system |
| Property-based | 4 | `__tests__/data/captureZone.property.test.ts` (fast-check) | For any pose track the zone metrics are finite and inside physical bounds, and the validator never throws |
| Snapshot | 1 | `__tests__/components/ErrorBoundary.test.tsx` and `__snapshots__/ErrorBoundary.test.tsx.snap` | The fallback screen |
| Utilities and resources | 15 | `__tests__/utils/`, `__tests__/res/`, `__tests__/navigation/` | Safe paths, constants, locale strings, navigation root |

The rows by directory declare 238 tests, and `it.each` adds the rest of the 278. The 3
integration, 2 end-to-end, 4 property-based and 1 snapshot tests are also inside the other rows
of their directories.

**Scripted end-to-end flows (not part of any CI run):**

| Script | What it drives | Where it was run |
| --- | --- | --- |
| `docs/api/examples/phone-flow.sh` | Register a device, send a capture zip, wait for the build, download the five package files, list jobs | The local compose stack and the Azure server |
| `docs/api/examples/reviewer-flow.sh` | Open the reviewer link, list samples, build one, download `package.zip`, sign out | The local compose stack and the Azure server |

These run the whole path (upload, queue, worker, package) against a live stack. They need
`curl` and `jq` and a running stack, so they are run by hand. The real answers in
`docs/api/examples/responses/` were captured with them.

### Directory structure and naming

```
neuralVideoCartography/
├── tests/
│   ├── conftest.py            # fixtures: PostgreSQL, Redis, RabbitMQ, settings, TestClient
│   ├── fixtures/metadata/     # four capture metadata files (JSON)
│   ├── unit/                  # pipeline and pure logic, no services: 24 files, 145 tests
│   ├── integration/           # the service on real PostgreSQL, Redis and RabbitMQ: 7 files, 140 tests
│   │   └── helpers.py         # MemoryCache, next_queued (shared test doubles)
│   └── contract/              # the API document equals the code: test_api_docs.py, 19 tests
nvc-walk/
└── __tests__/
    ├── setup.ts               # jest-dom, cleanup, jsdom patches (dialog, Blob)
    ├── helpers.tsx            # render with router and query client
    ├── fixtures/              # zip builder, collision.glb
    ├── screens/ components/ navigation/ utils/
    └── data/                  # api, hooks/, scene/
nvc-capture/
└── __tests__/
    ├── fixtures/poses.ts      # pose frame builders
    ├── screens/ components/ navigation/ utils/ res/
    └── data/                  # logic, hooks/
```

Conventions:

| Repository | File name | Test name |
| --- | --- | --- |
| `neuralVideoCartography` | `test_<area>.py` (`testpaths = ["tests"]`) | `test_<what happens>` as a sentence, for example `test_other_owner_job_is_not_found` |
| `nvc-walk` | `<Subject>.test.ts(x)` in a folder that mirrors `src/` | `describe(subject)` and `it('does something')` |
| `nvc-capture` | `<Subject>.test.ts(x)`, `*.property.test.ts`, `*.integration.test.ts`, `*.e2e.test.tsx` (`testMatch` in `jest.config.js`) | the same |

### Fixtures and test doubles

| Repository | Item | What it is |
| --- | --- | --- |
| `neuralVideoCartography` | `postgres` (session), `database_url` | A disposable PostgreSQL database per test, created with the roles of `db/init/01-roles.sh` and the Alembic migrations. A missing server is a skip locally and an error when `CI` is set |
| | `redis_url`, `rabbitmq_url` | URLs of disposable Redis and RabbitMQ, same skip and error rule |
| | `settings`, `client` | Service settings in a temporary folder; a `TestClient` of the real application |
| | `zone_poses_path`, `room_poses_path`, `metadata_fixture_dir` | Capture files written to `tmp_path` |
| | `tests/integration/helpers.py` `MemoryCache` | A cache in the process with a clock the test moves, so expiry is tested without sleeping |
| | `RecordingQueue`, `DownCache`, `FakeConsumer`, `Heartbeats` (in `test_operations.py`, `test_worker_builds.py`) | Doubles that record what was published or fail on demand |
| | `fake_package`, `build_ok`, `quality_passes` | Replace the heavy build, so a service test does not run Open3D |
| | `bundle_bytes` (`test_service.py`) | Builds a capture zip with fixed file dates (`date_time=(2026, 1, 1, 0, 0, 0)`), so the same bytes come out on every run |
| `nvc-walk` | `setup.ts`, `helpers.tsx` | jsdom patches and a render helper with router and query client |
| | `fetch` double (`vi.stubGlobal('fetch', ...)`) in `api.test.ts` | Answers of the service, including errors and a network failure |
| | `fixtures/collision.glb`, `fixtures/zip.ts` | A real collision mesh from the pipeline; a zip builder |
| `nvc-capture` | `jest.setup.js` | Default doubles for the native ARKit module, Reanimated and worklets |
| | `fixtures/poses.ts` (`makePoseFrame`, `makePosesDocument`) | Pose data for zone tests and property tests |
| | In-memory `expo-file-system` double (`scanJourney.e2e.test.tsx`, `capturePipeline.integration.test.ts`) | A file store in a `Map` |

The service tests use real PostgreSQL, Redis and RabbitMQ. Doubles replace the build, the clock
and the failure of a service. They do not replace the code under test.

### How to run locally

| Repository | Command |
| --- | --- |
| `neuralVideoCartography` | `docker compose --profile test up -d db-test redis-test rabbitmq-test` |
| | `NVC_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55432/postgres NVC_TEST_REDIS_URL=redis://127.0.0.1:56379/0 NVC_TEST_RABBITMQ_URL=amqp://test:test@127.0.0.1:55672/%2F pytest --cov --cov-report=term --cov-report=html` |
| | Pipeline tests only, no containers: `pytest tests/unit/test_meshing.py` (service tests are skipped without the URLs) |
| `nvc-walk` | `npm ci`, then `npm run test:coverage` (the whole gate: `npm run check` runs typecheck, lint, format check and tests) |
| `nvc-capture` | `npm ci`, then `npm test` (runs Jest with `--coverage`) |

### Where the coverage reports are

| Repository | Local HTML report | CI artifact | Job summary |
| --- | --- | --- | --- |
| `neuralVideoCartography` | `htmlcov/index.html` (with `--cov-report=html`) | `service-<sha>`: `reports/junit.xml`, `reports/coverage.xml`, `reports/htmlcov/`, and the built wheel; kept 30 days | Table of tests, passed, failed, errors, skipped, and line coverage |
| `nvc-walk` | `coverage/index.html` | `web-coverage-<sha>` | Test counts and coverage |
| `nvc-capture` | `coverage/lcov-report/index.html` | `coverage` (the folder `coverage/`) | Test counts and coverage |

Every CI run keeps these artifacts for 30 days. They are on the Actions pages of the
repositories:
[neuralVideoCartography](https://github.com/KalashnikovKV/neuralVideoCartography/actions/workflows/ci.yml),
[nvc-walk](https://github.com/KalashnikovKV/nvc-walk/actions/workflows/ci.yml),
[nvc-capture](https://github.com/KalashnikovKV/nvc-capture/actions/workflows/ci.yml).
The numbers are also printed to the log of every run (`--cov-report=term`, the
`text` reporter, the `text` and `lcov` reporters of Jest).

### CI and quality gates

The workflows of `nvc-walk` and `nvc-capture` run on every push to any branch, and the one of `neuralVideoCartography` on every push to `main`; all three run on every pull request. A failing test, a
failing lint or coverage below the threshold fails the job.

| Gate | `neuralVideoCartography` | `nvc-walk` | `nvc-capture` |
| --- | --- | --- | --- |
| Lint | Job `Lint`: `ruff check` and `ruff format --check` on `src` and `tests` | `npm run lint` (ESLint with jsx-a11y), `format:check` (Prettier) | `npm run lint` (`expo lint --max-warnings 0`) |
| Type check | `pyright` in the `Test` job (`[tool.pyright]` in `pyproject.toml`) | `npm run typecheck` (`tsc --noEmit`) | `npm run typecheck` |
| Tests and coverage | Job `Test`: `pytest --cov`, fails below 70 % | `Check`: tests fail below 100 % | Job `Test`: Jest fails below 70 % |
| Dependency audit | `pip-audit --skip-editable` | `npm audit --omit=dev` | not run |
| Contract | Job `API document`: Redocly lint of `docs/api/reference/openapi.json`; `test_api_docs.py` in `Test` | | |
| Config tests | Job `Monitoring config`: `promtool test rules alerts.test.yml`, `promtool check`, `amtool check-config`; job `Azure template`: Bicep lint and build | | |
| Build check | Job `Docker image` builds the image and imports the packages in it | `Build` and `Docker image` (nginx config check) | `Bundle` (JS bundle) and `iOS` (Xcode compile for the simulator) |
| Reports | junit, coverage XML, HTML | coverage HTML | `reports/jest.json`, coverage |

Job order in the job service: `Lint` then `Test`, then `Docker image` after `Test` and `API
document`. In the phone app: `Lint`, `Test`, `Bundle`, `iOS`, `Publish`. The dependency audit of the job
service runs inside `Test`, before pytest. The deploy script `deploy/azure/server.sh` refuses
to deploy a commit without a green CI run (`docs/ci-cd.md`).

Evidence of stable runs: the Actions tab of each repository, the job summaries, and the CI status
badge at the top of each README.

### Business-critical areas that are covered

| Area | Test (file) | What it proves |
| --- | --- | --- |
| Input validation | `test_upload_rejects_incomplete_bundle`, `test_oversized_body_is_rejected_before_parsing`, `test_zip_bomb_is_rejected`, `test_huge_zip_directory_is_refused_before_zipfile_reads_it`, `test_a_zip64_end_of_nothing_but_directory_records_is_refused_before_zipfile_opens_it`, `test_a_second_end_record_inside_the_real_one_does_not_hide_a_huge_directory`, `test_a_zip64_record_with_small_classic_fields_is_still_checked`, `test_unreadable_metadata_leaves_the_values_unknown_instead_of_failing`, `test_a_zip_python_cannot_read_is_named_so_instead_of_a_500`, `test_a_file_that_is_not_a_zip_is_still_named_so`, `test_a_zip_with_a_file_outside_it_is_refused_on_upload`, `test_terms_with_digits_other_than_0_to_9_are_a_validation_error`, `test_codes_qr_texts_and_browsers_are_read_strictly` (`tests/integration/test_service.py`) | Bad uploads and codes are refused before they are parsed or read |
| | `test_the_web_client_never_serves_a_file_outside_its_folder`, `test_an_unknown_api_path_is_a_404_not_the_page` (`tests/integration/test_cli_and_web.py`) | No path traversal (`../`, absolute paths, a link pointing out) through the web client served by the API |
| | `test_a_malformed_poses_file_is_a_pose_error` and the metadata and depth cases (`tests/unit/test_capture_errors.py`) | A broken capture is refused with a named reason, not a crash |
| | `__tests__/data/captureZone.property.test.ts`, `__tests__/utils/safePath.test.ts` (`nvc-capture`) | Zone rules hold for any pose track; unsafe paths are rejected |
| | `__tests__/data/pairing.test.ts`, `__tests__/utils/readZipEntries.test.ts` (`nvc-walk`) | Pairing input and zip reading |
| Error handling | `test_an_unexpected_error_is_a_json_500_with_the_request_id`, `test_worker_fail_has_reason_and_no_package`, `test_worker_timeout_fails_with_reason`, `test_stale_job_is_retried_once_then_failed` (`test_service.py`) | Every failure ends as a named reason, and a stuck build is given up |
| | `test_a_broker_failure_does_not_fail_the_upload`, `test_a_job_given_back_by_the_broker_is_built_again_then_given_up`, `test_a_redis_that_is_down_never_lifts_a_limit`, `test_a_cache_that_does_not_answer_sends_reads_to_the_database` (`test_operations.py`) | A lost broker or cache does not lose a job or open a limit |
| | `__tests__/components/ErrorBoundary.test.tsx` (`nvc-capture`), `__tests__/data/api.test.ts` (both clients) | The app shows a message on a crash, on 401 and on a network failure |
| Permission checks | `test_other_owner_job_is_not_found`, `test_cross_site_post_is_rejected`, `test_anonymous_upload_is_refused_before_it_is_read`, `test_the_guard_refuses_an_upload_before_reading_a_byte_of_it`, `test_free_refusals_come_before_the_admission_that_counts_the_rate_limit`, `test_the_same_capture_at_the_cap_of_three_builds_returns_its_job`, `test_refusals_of_the_guard_carry_the_security_headers`, `test_a_reviewer_builds_a_sample_again_after_a_service_failure`, `test_an_upload_with_an_unknown_key_is_refused_like_the_route_would`, `test_over_https_the_cookies_carry_the_host_prefix`, `test_a_plain_session_cookie_is_believed_only_for_a_session_opened_before_the_prefix`, the 403 checks of the reviewer and pairing endpoints (`test_service.py`) | Owner isolation (404), phone-only endpoints (403), cross-site POST, no anonymous or fake-key upload reaches the disk, a session cookie another site cannot plant |
| | `test_application_role_is_not_a_superuser_and_cannot_change_the_schema`, `test_privileges_match_the_matrix`, `test_support_role_sees_e_mails_only_masked` (`test_database.py`) | The database enforces the privileges itself |
| Data processing | `test_safety_square_off_leaves_the_mesh_alone`, `test_gap_under_the_map_is_filled_down_to_the_square` (`test_meshing.py`), `test_capture_can_turn_the_safety_square_off` (`test_metadata_baseline.py`) | The safety square is added by default, closes the gap under the map and can be turned off per capture |
| | `test_meshing.py`, `test_tsdf.py`, `test_fusion.py`, `test_zone_crop.py`, `test_quality_criteria.py`, `test_depth_bundle.py` | Each step of the pipeline and the quality rules that refuse a bad map |
| | `test_a_cached_job_list_is_byte_identical_to_fastapis_own_answer` (`test_operations.py`) | The cache returns exactly what the API returns |
| | `test_purge_*`, `test_erasure_request_deletes_the_capture_once` (`test_database.py`) | Retention (90 days, reviewer workspaces 7 days) and erasure |
| | `test_a_phone_deletes_only_its_own_job_and_not_while_it_is_built` (`test_database.py`), `test_the_phone_deletes_its_map_with_every_file`, `test_a_map_being_built_is_not_deleted_and_a_queued_one_is_not_built` (`test_service.py`) | A phone deletes its map: a browser gets 403, another phone 404, the capture and package files leave the store, a job being built is refused |

### What the tests found

| Finding | How it was found | Result |
| --- | --- | --- |
| A flaky service test | The test zips carried the current time in their entries, so the same capture could give different bytes | Fixed zip dates, commit `98c5360` in `neuralVideoCartography` (`bundle_bytes` in `tests/integration/test_service.py`) |
| Pipeline changes shifting the output | A byte-for-byte comparison of the built map on the real captures S1 (builds) and N1 (fails with `bad_poses`), run by hand on the developer machine | Refactors of the pipeline were checked against it. The baseline of `map.glb` was renewed on 2026-11-26, when the map got a matte material, normals and linear vertex colours; `collision.glb` and `bounds.json` did not change. On 2026-12-07 the vertex colours started to come from the full-size frames: only the colours in `map.glb` change (S1 still builds with 10,298 triangles and 270 KB), so its baseline is renewed again at the next comparison. The captures and baseline are not in the repository |
| The API reference drifting from the code | `test_the_committed_reference_is_what_the_code_generates` | The reference is regenerated with the code; the test fails otherwise |
| The browser-built Rapier `.wasm` problem | Found first by hand in a real browser, not by any unit test | Led to the browser end-to-end test; re-introducing the bug makes `e2e/flows.e2e.ts` fail (checked) |

### Test architecture rationale

- **Real services where the behaviour is the product.** Roles, triggers, acknowledgement and the
  sliding window differ from a mock. Test doubles are only used to force a failure or to skip a
  slow build.
- **Test the rule, not the implementation.** Names are sentences about behaviour. Tests assert
  status codes, stored rows, queue contents and metrics, not private calls.
- **Small data.** The pipeline tests use synthetic frames and meshes so the suite runs in
  CI without a GPU or large files.
- **Independence.** Each service test gets its own database; time is a parameter (`MemoryCache`
  clock, fixed zip dates), so a test does not wait or depend on the date.
- **Fail closed in CI.** A missing test service is a skip on a laptop and an error with `CI` set.
- **Thresholds by risk.** The web client has few branches that are all reachable in jsdom, so it
  is held to 100 %. The phone app has native code and a camera that jsdom-like tests cannot
  reach, so 70 % applies and the real figure is 98.3 % lines; the `.web` variants, Expo's
  fallbacks for a browser preview that is not shipped, are left out of the count.

## Requirements Checklist

### Minimum

| # | Requirement | Status | Evidence/Notes |
| --- | --- | --- | --- |
| 1 | Structured, documented test setup; core business logic validated | ✅ | This document; `tests/`, `__tests__/` in each repository |
| 2 | At least 70 % coverage, with numbers and a report | ✅ | about 88 %, 100 %, 98.3 % lines; HTML reports and CI artifacts above |
| 3 | Unit tests in isolation, FIRST principles, common and edge cases | ✅ | 134 pipeline tests in `tests/unit/`; `__tests__/data/`, `__tests__/utils/` in the clients. Edge cases: `test_capture_errors.py`, `captureZone.property.test.ts`. Time and database are controlled, tests are independent and self-validating |
| 4 | Integration tests: API, database, auth, configuration | ✅ | 140 tests in `test_service.py`, `test_database.py`, `test_operations.py`, `test_worker_builds.py`, `test_storage_uploads.py`, `test_cli_and_web.py`; the real PostgreSQL, not in-memory. Configuration: `test_demo_data_is_refused_on_a_real_address`, `test_the_build_gets_no_service_settings`, Alertmanager and Prometheus config checks in CI |
| 5 | UI layer tests (component tests and/or end-to-end) | ✅ | 45 screen and 23 component tests in `nvc-walk` plus 3 Playwright end-to-end tests in a real browser; 27 screen and 39 component tests in `nvc-capture` |
| 6 | All tests run in CI; results visible | ✅ | `.github/workflows/ci.yml` in each repository; job summaries with counts and coverage; junit and coverage artifacts |
| 7 | Strategy described: types, tools, local run, gaps with justification | ✅ | This document |
| 8 | Naming convention and directory structure | ✅ | Section "Directory structure and naming" |

### Maximum

| # | Requirement | Status | Evidence/Notes |
| --- | --- | --- | --- |
| 1 | Strategy with unit, integration, component and end-to-end tests | ✅ | Unit (`tests/unit/`, clients' `__tests__/data`), integration (`tests/integration/` on real PostgreSQL, Redis, RabbitMQ), component and screen tests in both clients, end-to-end: Playwright in a real browser (`nvc-walk/e2e/`, CI job `Browser e2e`), 2 in-app journeys in `nvc-capture`, scripted API flows (`docs/api/examples/*.sh`) |
| 2 | Business-critical areas; mocking, doubles, fixtures, in-memory infrastructure | ✅ | Section "Business-critical areas that are covered"; section "Fixtures and test doubles". Real containers instead of in-memory infrastructure, on purpose |
| 3 | Complex integration: multi-service, migrations, async workflows, queues | ✅ | `test_migrations_go_down_and_up_again`, `test_schema_sql_matches_the_migrations` (`test_database.py`); `test_published_jobs_reach_a_worker_once_acknowledged`, `test_a_job_given_back_by_the_broker_is_built_again_then_given_up`, `test_queued_jobs_without_a_message_are_published_again` (`test_operations.py`); upload to worker to package in `test_worker_success_serves_package` (`test_service.py`) |
| 4 | Property-based, mutation, snapshot or contract tests | ⚠️ | Property-based: 4 fast-check tests in `nvc-capture` only. Snapshot: 1. Contract: `test_api_docs.py` (19) and Redocly. Mutation testing: not done |
| 5 | Pipeline with quality gates; evidence of stable runs | ✅ | Thresholds 70 / 100 / 70 %, lint, type checks in all three repositories (pyright, tsc), `pip-audit`, `npm audit`, Redocly, promtool; CI summaries, artifacts and a status badge in every README |
| 6 | Rationale, defects found, recommendations | ✅ | Architecture Decision Record; "What the tests found"; "Future work" below |
| 7 | Performance or load tests | ❌ | Not done. Limits are tested as rules (`test_active_jobs_are_capped_per_device`, `test_device_registration_is_rate_limited`), not as throughput |

### Major errors and shortcomings

| Category | Issue | Status | Evidence/Notes |
| --- | --- | --- | --- |
| Coverage | Coverage below 70 % | Not present | about 88 %, 100 %, 98.3 % lines (91.5 % branches); the build fails below the threshold |
| Test quality | Critical logic untested or edge cases missing | Not present, with one exception | Critical areas listed above. The native Swift ARKit module is only compiled in CI and tested by hand on a phone |
| CI/CD | Tests not run in CI or failures ignored | Not present | All three pipelines run all tests on every push and pull request and fail on any failure |
| Documentation | Missing strategy or unclear instructions | Not present | This document, with exact commands |
| Stability | Flaky or unstable tests | Not present | One flaky test was found and fixed (`98c5360`). Tests use fixed zip dates, an injected clock and a database per test |
| Architecture | No integration tests or no checks of critical flows | Not present | 140 integration tests; the upload, queue, worker and package flow is covered in `test_service.py`. Browser flows are not covered end to end |
| Logic | Hardcoded outputs or tests that do not validate logic | Not present | Tests run the real code on real data; the byte-identity test compares two real code paths (`test_a_cached_job_list_is_byte_identical_to_fastapis_own_answer`) |
| Code use | Inappropriate mocking or coupling to implementation | Not present, a risk | Databases, queue and cache are real. Mocks are used for the native module, the file system and for forcing failures. Some worker tests fake the child process (`fake_run`) |

## Known Limitations

| Limitation | Impact | Potential Solution |
| --- | --- | --- |
| Browser end-to-end tests use recorded service answers | A change on the service side reaches them only through the contract test | One run against the compose stack before a release |
| The real-capture byte regression (S1, N1) is a local check, not in the repository or CI | A pipeline change is checked only when the developer runs it; the captures are not versioned | Commit small captures or hashes of their output as a test fixture, one baseline per platform |
| Linux and macOS produce different map bytes (floating point) | A byte baseline holds for one platform only | Keep one baseline per platform, or compare with a tolerance |
| No mutation testing | A test that runs code but asserts little would not be noticed | mutmut on the service rules, Stryker on the web client |
| No load or performance tests | Throughput and the memory use of parallel builds are not measured | A k6 script against the compose stack for the HTTP layer; a separate measurement of the build |
| The native Swift ARKit module is only compiled in CI (`iOS` job) and tested by hand on a device | A defect in recording is found only on a phone | A small protocol around the module so more of it is testable; Detox or a device farm |
| Property-based tests only in `nvc-capture`; one snapshot test | Other validators (zip, pose and metadata parsing in the service) get example-based tests only | Hypothesis for the capture parsers in the job service |
| `npm audit` is not a gate in the phone app's CI | Advisories in the Expo build tooling (6 left, none critical, not in the shipped app) are checked by hand | Gate on `npm audit --omit=dev --audit-level=critical` once Expo's tooling is clean |
| Service tests need three containers | Skipped on a machine without them (an error in CI) | Run the compose `test` profile before `pytest` (documented above) |

Future work, in order: the committed real-capture baseline, mutation
testing of the service rules, a load script for the API.

## References

- `tests/`, `tests/conftest.py`, `tests/integration/helpers.py`, `pyproject.toml` (`[tool.pytest.ini_options]`, `[tool.coverage.report]`) in `neuralVideoCartography`
- `.github/workflows/ci.yml` in each of the three repositories
- [`__tests__/`](https://github.com/KalashnikovKV/nvc-walk/tree/main/__tests__) in `nvc-walk`, `vite.config.ts` (coverage thresholds)
- [`__tests__/`](https://github.com/KalashnikovKV/nvc-capture/tree/main/__tests__) in `nvc-capture`, `jest.config.js`, `jest.setup.js`
- `docs/api/examples/README.md`, `phone-flow.sh`, `reviewer-flow.sh`
- `docs/api/reference/openapi.json`, `redocly.yaml`, `tests/contract/test_api_docs.py`
- `deploy/monitoring/prometheus/alerts.test.yml`
- `docs/backend.md`, `docs/database.md`, `docs/ci-cd.md`
- pytest: https://docs.pytest.org/
- Vitest: https://vitest.dev/
- Testing Library: https://testing-library.com/
- fast-check: https://fast-check.dev/
