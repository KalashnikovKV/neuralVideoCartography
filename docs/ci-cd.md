# Criterion: CI/CD

NVC Maps is three repositories that ship as one product: the phone app (`nvc-capture`), the job
service (`neuralVideoCartography`: API, build worker and the monitoring stack) and the web client
(`nvc-walk`). Each has its own GitHub Actions workflow `.github/workflows/ci.yml`. The production
server is one Azure VM, deployed by `deploy/azure/server.sh` in this repository. This document
describes the pipelines as they are on disk.

## Architecture Decision Record

### Status

**Status:** Accepted

**Date:** 2026-11-19

### Context

- **Three repositories, three toolchains.** Python 3.12 (job service), Node 22 with Vite
  (web client), Node 22 with Expo and Xcode (phone app). One pipeline file per repository keeps
  each toolchain in one place.
- **A heavy build.** The job service installs Open3D and OpenCV (hundreds of MB) and the tests
  need a real PostgreSQL (roles, triggers and views exist only there), RabbitMQ and Redis. A
  build job can use up to 6 GB of memory, so the Docker image is built and started in CI too.
- **A phone app that needs Xcode.** The iOS app can only be compiled on macOS. CI compiles it
  for the simulator without code signing. Signing and installing on a device stay on the
  developer's machine (free 7-day provisioning profile).
- **A server that is off most of the time.** The Azure VM is switched on only to deploy or to
  check something, so the student credit lasts. There is no always-on machine that could host a
  runner, and the project does not want cloud credentials or an SSH key stored in GitHub.
- **Three private repositories on a free plan.** No paid features such as branch protection.

### Decision

GitHub Actions runs CI on every push and pull request in all three repositories: lint, type
check, tests with a coverage threshold, dependency audit, build, and a Docker image build with a
smoke check. CD is a script run by hand from the developer's computer:
`deploy/azure/server.sh deploy`. The script refuses to deploy unless both server repositories
are committed and their CI run for that exact commit is green. It switches the VM on, ships
`git archive` of both repositories over SSH, rebuilds with Docker Compose, lets the `migrate`
service apply database migrations, and waits for `https://.../api/health`. `server.sh rollback`
goes back to the previous release. The deploy is manual on purpose: the server is off, and no
secret that could reach the server is kept in GitHub. The rubric accepts a manual trigger for CD.

### Alternatives Considered

| Alternative | Pros | Cons | Why Not Chosen |
| --- | --- | --- | --- |
| GitLab CI | Built-in registry, environments and deploy approvals | The code is already on GitHub; a mirror or a move is needed | No gain over GitHub Actions for three small repositories |
| Jenkins | Full control, runs on own hardware | A server to run and patch; plugins to maintain | Needs a machine that is always on; the only server is off most of the time |
| Deploy from CI over SSH (key in GitHub Secrets) | Deploy on every green push, no manual step | The key and the Azure access live in GitHub; CI must switch the VM on and renew the SSH firewall rule for its changing address | A stolen token or a bad workflow would reach production; the project keeps those credentials on one computer |
| Self-hosted runner on the Azure VM | Runner sits next to the deploy target | The VM is off most of the time; a runner on the production host runs untrusted pull request code there | Wrong machine, and it needs the VM on for every build |
| Push images to GHCR or another registry | Build once, deploy the same image everywhere; faster deploy | Needs a registry login on the server and a CI write token; images of 1+ GB to store | One server, so building on it from the shipped source is enough. Images are still built and checked in CI and tagged with the commit |
| Kubernetes (AKS or k3s) | Rolling updates, self-healing, standard tooling | Cost and weight far above one VM; much to learn and operate | One host, one `compose.yaml`; the rubric says Kubernetes is not needed |
| Terraform / Pulumi for the VM | Reproducible infrastructure, versioned | Another tool and a state file to keep | Bicep does the same for Azure without a state file: `deploy/azure/main.bicep` (see `docs/cloud.md`) |

### Consequences

**Positive:**

- Every push is linted, tested, audited and built in a clean environment. A red check is visible
  before a deploy.
- A deploy cannot ship uncommitted code or a commit whose CI is not green. What runs in
  production is always a commit that built and passed its tests.
- No cloud credentials, SSH keys or passwords are stored in GitHub. The CI token is read-only.
- Rollback is one command and does not need the network of a registry.
- The VM is off between deploys, so the CD process costs nothing while idle.

**Negative:**

- Deploy needs the developer's computer with `az`, `gh` and the SSH key. There is no deploy on
  merge.
- The server builds the images itself, so a deploy takes minutes (the first one longer), and the
  image that ran in CI is not the same file as the one in production. Both are built from the
  same commit and the same Dockerfile.
- `docker compose up` recreates containers, so a deploy has a short downtime. This is not a
  zero-downtime deploy.
- Rollback rebuilds the previous source, it does not start an old image.

**Neutral:**

- Images are tagged with the commit (`nvc-service:<12 characters of the sha>`,
  `nvc-walk:<12 characters>`) in CI only. On the server the compose files use the tag `:local`;
  the commit is in the file `REVISION` of each release folder.
- Branch protection is not available for private repositories on the free GitHub plan (see
  Requirements Checklist).

## Implementation Details

### Project Structure

```text
neuralVideoCartography/
├── .github/workflows/ci.yml      CI of the job service: Lint, Test, API document, Monitoring config, Azure template, Docker image
├── Dockerfile                    one image for the API, the worker and the migrate step
├── compose.yaml                  the whole stack, with the `test` profile for disposable services
├── pyproject.toml                pytest and coverage settings (fail_under = 70)
├── redocly.yaml                  rule set for the OpenAPI lint
└── deploy/
    ├── azure/
    │   ├── server.sh             start, stop, deploy, rollback, tunnel, logs, ssh
    │   ├── compose.azure.yaml    production overrides: Caddy with HTTPS, restart policies, fixed subnet
    │   └── Caddyfile             HTTPS at the edge (Let's Encrypt), proxy to the web client
    └── monitoring/               Prometheus, Alertmanager, Grafana + README.md

nvc-walk/
├── .github/workflows/ci.yml      CI of the web client: Check, Build, Docker image
├── Dockerfile                    multi-stage: node build, nginx runtime
└── vite.config.ts                vitest coverage thresholds (100 %)

nvc-capture/
├── .github/workflows/ci.yml      CI of the phone app: Lint, Test, Bundle, iOS, Publish
├── jest.config.js                coverage thresholds (70 %)
└── package.json                  scripts: lint, typecheck, test, build
```

### Pipeline Diagram

```mermaid
flowchart LR
    subgraph BE["neuralVideoCartography: ci.yml"]
        direction LR
        BL[Lint<br/>ruff check, ruff format] --> BT[Test<br/>type check, pip-audit,<br/>pytest + coverage 70 %<br/>build wheel]
        BT --> BI[Docker image<br/>build, import check]
        BA[API document<br/>Redocly lint] --> BI
        BM[Monitoring config<br/>promtool, amtool, JSON]
        BZ[Azure template<br/>bicep lint and build]
        BT -.-> BTA[(service-sha<br/>reports + wheel)]
        BA -.-> BAA[(api-reference-sha)]
    end

    subgraph WEB["nvc-walk: ci.yml"]
        direction LR
        WC[Check<br/>npm audit, typecheck, lint,<br/>format, vitest 100 %] --> WB[Build<br/>vite build]
        WC --> WI[Docker image<br/>build, nginx -t]
        WC --> WE[Browser e2e<br/>vite build, Playwright]
        WE -.-> WEA[(e2e-report-sha)]
        WB -.-> WBA[(web-sha<br/>dist/)]
    end

    subgraph APP["nvc-capture: ci.yml"]
        direction LR
        AL[Lint<br/>expo lint, prettier, tsc] --> AT[Test<br/>jest, coverage 70 %]
        AT --> AB[Bundle<br/>expo export] --> AI[iOS<br/>prebuild, xcodebuild] --> AP[Publish<br/>check artifacts]
        AT -.-> ATA[(coverage)]
        AB -.-> ABA[(ios-js-bundle)]
        AI -.-> AIA[(ios-simulator-app)]
    end

    BI --> GATE{{"server.sh deploy: CI of both commits green?"}}
    WI --> GATE
    GATE -->|yes| SHIP[git archive of both repos over SSH<br/>REVISION written, previous release kept]
    SHIP --> HOST[host_setup<br/>journald, sshd, metadata block]
    HOST --> UP[docker compose up -d --build]
    UP --> MIG[migrate service<br/>applies SQL migrations]
    MIG --> API[API and worker start]
    API --> HEALTH{https /api/health<br/>answers?}
    HEALTH -->|yes| PROD[(Production: Azure VM)]
    HEALTH -->|no, after 5 min| FAIL[deploy fails, logs command shown]
    PROD -. server.sh rollback .-> SHIP
```

The phone app has no deploy step. Its pipeline ends with a checked simulator build; the signed
build on a real device is made on the developer's machine with `npx expo run:ios`.

### Tool

GitHub Actions. A workflow is a YAML file in `.github/workflows/`; it runs jobs on GitHub-hosted
virtual machines (`ubuntu-latest`, `macos-latest` for iOS). Jobs run in parallel unless
`needs:` orders them. Reasons: the code is already on GitHub, the runners are free for private
repositories within the plan limits, and the actions used (`checkout`, `setup-node`, `cache`,
`upload-artifact`) are maintained by GitHub.

### What Each Stage Automates and Why

#### neuralVideoCartography (`.github/workflows/ci.yml`, workflow name `CI`)

| Job (`name:`) | Step | What it does | Why |
| --- | --- | --- | --- |
| `lint` (Lint), in container `python:3.12-slim-bookworm` | Install ruff | `pip install "ruff==0.16.1"` | Pinned version: the same result on every run |
| | Ruff check | `ruff check --output-format=github src tests` | Findings appear as annotations on the changed lines |
| | Ruff format | `ruff format --check src tests` | One code style, checked, not changed |
| | Summary | Writes a line to `$GITHUB_STEP_SUMMARY` | Readable result on the run page |
| `test` (Test), needs `lint`, same container, service containers `postgres:17`, `redis:8.8-alpine`, `rabbitmq:4.4-alpine` | Cache downloaded packages | `actions/cache@v4` on `/github/home/.cache/pip`, key from `hashFiles('pyproject.toml')` | Open3D and OpenCV are not downloaded again |
| | Install system libraries for OpenCV and Open3D | `apt-get install libgl1 libgomp1 libglib2.0-0 libatomic1` (`libatomic1` is for the Node that pyright runs on) | Native libraries of the geometry packages |
| | Install package | Upgrades pip to `>=26.2`, then `pip install -c constraints.txt -e ".[dev,service,worker]"` (no PyTorch: tests do not use the depth model) | Same extras and the same exact versions as the image (`constraints.txt`), so tests and the audit see what the server runs; current pip because the base image's pip has advisories |
| | Type check | `pip install "pyright==1.1.414"`, then `pyright` | Type errors in `src` fail the build; pyright resolves imports to the installed package |
| | Audit dependencies | `pip-audit --skip-editable --progress-spinner off` | Known vulnerabilities in installed packages fail the build |
| | Pytest with coverage | `pytest -q --cov --cov-report=term --cov-report=xml:reports/coverage.xml --cov-report=html:reports/htmlcov --junitxml=reports/junit.xml` | Unit and integration tests against real PostgreSQL, Redis and RabbitMQ. `fail_under = 70` in `pyproject.toml` fails the step below 70 % coverage. The tests also check that `docs/api/reference` is what the code generates |
| | Summary (`if: always()`) | A Python snippet reads `reports/junit.xml` and `reports/coverage.xml` and writes a table of tests (total, passed, failed, errors, skipped) and the line coverage | Numbers visible on the run page without opening logs |
| | Build the package | `pip wheel --no-deps --wheel-dir dist .` | Proves the package builds; the wheel is an artifact |
| | Keep the test reports and the package (`if: always()`) | `actions/upload-artifact@v4`, name `service-${{ github.sha }}`, 30 days | Reports survive a failed run |
| `api` (API document) | Lint the OpenAPI document with Redocly | `npx --yes @redocly/cli@2.73.0 lint docs/api/reference/openapi.json`, rules in `redocly.yaml` (`recommended`) | The API description is checked like code; an error fails the build |
| | Keep the API reference | Uploads `docs/api/reference/` as `api-reference-${{ github.sha }}` | The web client generates its types from this document |
| `monitoring` (Monitoring config) | Prometheus config, alert rules and their unit tests | `promtool check config`, `check rules`, `test rules alerts.test.yml` in `prom/prometheus:v3.16.0` | A broken alert rule is found before it is deployed |
| | Alertmanager config, without and with Telegram | `amtool check-config` for both renderings of the template, in `prom/alertmanager:v0.35.0` | The two start modes of Alertmanager both produce a valid config |
| | Grafana dashboard is valid JSON | `python3 -m json.tool` on `deploy/monitoring/grafana/dashboards/nvc-maps.json` | The provisioned dashboard loads |
| `azure` (Azure template) | Lint and build `deploy/azure/main.bicep` | `az bicep install --version v0.49.2`, then `az bicep lint` and `az bicep build`; no Azure login | The template compiles and passes the linter; it is not deployed |
| | The server helper compiles | `python3 -m py_compile deploy/azure/azure_rest.py` | A syntax error in the helper fails the build |
| `image` (Docker image), needs `test` and `api` | Build the API and worker image | `docker build --tag "nvc-service:${GITHUB_SHA::12}"` with labels `org.opencontainers.image.revision` and `.source` | The Dockerfile that production uses builds; the image is tagged and labelled with the commit |
| | Check the geometry and service imports | `docker run --rm ... python -c "import cv2, open3d, fastapi, nvc.service.api, nvc.service.worker"` | The container starts and its native libraries load |
| | Summary | Writes the image size to the step summary | Size is visible per commit |

The `monitoring` and `azure` jobs have no dependants and no dependencies: they run in parallel with the rest.

#### nvc-walk (`.github/workflows/ci.yml`, workflow name `CI`)

| Job (`name:`) | Step | What it does | Why |
| --- | --- | --- | --- |
| `check` (Check) | `actions/setup-node@v4` with `cache: npm`, Install dependencies | `npm ci` | Exact versions from the lock file; npm cache |
| | Audit dependencies | `npm audit --omit=dev` | Advisories in what the site ships fail the build |
| | Typecheck | `npm run typecheck` (`tsc --noEmit`) | Type errors fail the build |
| | Lint | `npm run lint` (`eslint .`) | Code checks |
| | Format | `npm run format:check` (`prettier --check .`) | Format check |
| | Test (fails below 100 % coverage) | `npm run test:coverage` (`vitest run --coverage`) with a JSON test report and a JSON coverage summary | `thresholds` of 100 % statements, branches, functions and lines in `vite.config.ts` |
| | Summary (`if: always()`) | Writes the test counts and the coverage to the job summary | Numbers on the run page, not only in the log |
| `build` (Build), needs `check` | Build | `npm run build` (`tsc --noEmit && vite build`) | Production bundle |
| | Keep the built site | Uploads `dist/` as `web-${{ github.sha }}`, 30 days | Build artifact |
| `image` (Docker image), needs `check` | Build the web image | `docker build --tag "nvc-walk:${GITHUB_SHA::12}"` with the same two labels | The multi-stage Dockerfile builds |
| | Check the nginx config | `docker run ... /docker-entrypoint.sh nginx -t` with `NVC_API_URL=http://127.0.0.1:8000` | Runs the real entrypoint (it fills the config template) and tests the result |
| `e2e` (Browser e2e), needs `check` | Install Chromium, Build, End-to-end tests | `npx playwright install --with-deps chromium`, `npm run build`, `npm run test:e2e` | The built site in a real browser with WebGL and the physics `.wasm`; the service is replaced by recorded answers |
| | Keep the report (`if: always()`) | Uploads `e2e-report/` and `test-results/` as `e2e-report-${{ github.sha }}`, 30 days | The report survives a failed run |

#### nvc-capture (`.github/workflows/ci.yml`, workflow name `CI`)

The jobs form a chain, each `needs:` the one before.

| Job (`name:`) | Step | What it does | Why |
| --- | --- | --- | --- |
| `lint` (Lint) | Install dependencies | `npm ci` with `setup-node` npm cache | Exact versions |
| | Lint | `npm run lint` (`expo lint --max-warnings 0`) | A warning fails the build |
| | Formatting | `npm run format:check` (`prettier --check .`) | One code style, checked, not changed |
| | Type check | `npm run typecheck` (`tsc --noEmit`) | Type errors fail the build |
| `test` (Test), needs `lint` | Test | `npm test` (`jest --coverage --watchman=false`) with a JSON test report and a JSON coverage summary | Unit, screen and property tests; `coverageThreshold.global` of 70 % in `jest.config.js` fails the step below it |
| | Summary (`if: always()`) | Writes the test counts and the coverage to the job summary | Numbers on the run page, not only in the log |
| | Upload coverage (`if: always()`) | Uploads `coverage/` as `coverage` | Report survives a failed run |
| `bundle` (Bundle), needs `test` | Build JavaScript bundle | `npm run build` (`expo export --platform ios --output-dir dist`) | The app compiles to a JavaScript bundle |
| | Upload JavaScript bundle | Uploads `dist/` as `ios-js-bundle` | Build artifact |
| `ios` (iOS), needs `bundle`, `macos-latest` | Generate the iOS project | `npx expo prebuild --platform ios --non-interactive` | The `ios/` folder is generated, not stored in git |
| | Compile the iOS app | `xcodebuild` workspace `ios/NVCCapture.xcworkspace`, scheme `NVCCapture`, Release, iOS Simulator, `CODE_SIGNING_ALLOWED=NO` | The native code and modules compile |
| | Upload the iOS app | Uploads `NVCCapture.app` as `ios-simulator-app` | Build artifact |
| `publish` (Publish), needs `ios` | Download the JavaScript bundle, Download the iOS app | `actions/download-artifact@v4` | Collects what the earlier jobs produced |
| | Check both artifacts | `find` for `metadata.json` and `Info.plist`, `grep -q` on both | Fails if an artifact is empty. Nothing is uploaded anywhere: the job only checks the artifacts and prints their files |

#### Deploy script (`deploy/azure/server.sh`)

| Command | What it does | Why |
| --- | --- | --- |
| `deploy` | `committed` (refuses a repository with uncommitted changes), `ci_passed` (`gh run list --commit <sha> --workflow ci.yml`; the latest run must be `completed success`), `start`, `ship` for both repositories, `host_setup` (journald retention, `sshd-hardening.conf`, the `nvc-block-metadata.service` unit, re-activated when it is not enabled or not active), `sync_grafana_password`, `env_from_vault` (the VM writes `.env` from Key Vault), `backup` (pg_dump to Blob Storage), `rebuild` | A commit that is not pushed, still running or red cannot reach production |
| `start` | `az vm start` if the VM is not running, renews the SSH firewall rule for the current address, waits for SSH | The VM is off between deploys |
| `ship` | `git archive HEAD` of the repository over SSH into `<name>.new`, writes `REVISION`, moves the current release to `<name>.prev`, moves `<name>.new` to `<name>` | Only committed code is shipped, the previous release stays for rollback |
| `rebuild` | `docker compose -f compose.yaml -f deploy/azure/compose.azure.yaml --env-file /opt/nvc-maps/.env up -d --build --remove-orphans`, then `docker image prune -f`; then up to 60 tries, 5 s apart, of `curl https://<host>/api/health` | `migrate` runs first (the API depends on `service_completed_successfully`); the script reports success only after the site answers over HTTPS. If it does not, the script exits with an error and points to `server.sh logs` |
| `rollback` | Swaps `<name>` and `<name>.prev` for both repositories, then `rebuild` | Back to the release before the last deploy; the last one becomes the one to return to. Refuses if there is no previous release |
| `stop` | `az vm deallocate` | Compute is no longer billed |
| `tunnel`, `logs`, `ssh`, `status` | Access to Grafana, Prometheus, Alertmanager and the RabbitMQ console on localhost; service logs; a shell | The monitoring consoles are not open to the internet |

### Artifacts

| Artifact | Contents | Produced by | Retention |
| --- | --- | --- | --- |
| `service-<sha>` | `reports/junit.xml`, `reports/coverage.xml`, `reports/htmlcov/` (the HTML coverage report), `dist/*.whl` (the wheel of the package) | `neuralVideoCartography`, job `test` (also on failure) | 30 days (`retention-days: 30`) |
| `api-reference-<sha>` | `docs/api/reference/` (the OpenAPI document and the generated reference) | `neuralVideoCartography`, job `api` | Not set in the YAML: the repository default of GitHub |
| `nvc-service:<12 characters of sha>` | Docker image of the API and worker, labelled with the commit | `neuralVideoCartography`, job `image` | Stays on the runner only, deleted when the job ends. Not pushed to a registry |
| `web-<sha>` | `dist/`, the built site | `nvc-walk`, job `build` | 30 days |
| `web-coverage-<sha>` | `coverage/` of vitest | `nvc-walk`, job `check` (also on failure) | 30 days |
| `nvc-walk:<12 characters of sha>` | Docker image of the web client (nginx plus the site) | `nvc-walk`, job `image` | Runner only, not pushed |
| `coverage` | `coverage/` of jest (HTML and report files) | `nvc-capture`, job `test` (also on failure) | Not set in the YAML: the repository default |
| `ios-js-bundle` | `dist/` of `expo export` (with `metadata.json`) | `nvc-capture`, job `bundle` | Not set in the YAML: the repository default |
| `ios-simulator-app` | `NVCCapture.app`, an unsigned Release build for the iOS Simulator | `nvc-capture`, job `ios` | Not set in the YAML: the repository default |
| Release folders on the server | `/opt/nvc-maps/neuralVideoCartography`, `/opt/nvc-maps/nvc-walk`, each with `REVISION`, and `.prev` of both | `server.sh deploy` | The current and the previous release |

All uploads are done by the workflows. Nothing is uploaded by hand. The GitHub default retention
is 90 days unless the repository setting says otherwise; this was not checked.

### Environments

| Environment | Where | How it is created | What runs there |
| --- | --- | --- | --- |
| Dev | The developer's computer | `docker compose up --build` with `compose.yaml` and a local `.env` (secrets are required: the compose file stops with "set ... in .env" if one is missing). The web client is on http://localhost:8000, Grafana on http://localhost:3000, consoles on localhost only | db, rabbitmq, redis, migrate, api, worker, web, prometheus, alertmanager, grafana. API and worker run as `linux/amd64` |
| Test | GitHub Actions runners | Service containers in `ci.yml`: `postgres:17` (trust authentication), `redis:8.8-alpine`, `rabbitmq:4.4-alpine` (user `test`). Locally the same disposable services are in the `test` profile of `compose.yaml`: `db-test`, `redis-test`, `rabbitmq-test` (tmpfs storage, ports 55432, 56379, 55672 on localhost) | The tests of the job service. The tests of the web client and the phone app need no services |
| Production | One Azure VM `nvc-maps` in resource group `rg-nvc-maps`, https://nvc-maps.polandcentral.cloudapp.azure.com | `server.sh deploy`: `compose.yaml` plus `deploy/azure/compose.azure.yaml` with `/opt/nvc-maps/.env`. Caddy listens on 80 and 443 and gets a Let's Encrypt certificate; all services restart by themselves when the VM is switched on | The Dev stack plus Caddy. Only 80 and 443 are open to the internet. SSH is open to the owner's address only. Monitoring consoles are reached by `server.sh tunnel` |

The phone app has no server environment: a Test build is the CI simulator build, a Production
build is made on a developer device.

### Caching

| Repository | What is cached | How |
| --- | --- | --- |
| neuralVideoCartography, job `test` | pip downloads (Open3D, OpenCV and others) | `actions/cache@v4`, path `/github/home/.cache/pip`, key `pip-<os>-py312-<hash of pyproject.toml>`, with a `restore-keys` fallback |
| neuralVideoCartography, `Dockerfile` | Dependency layer built from `pyproject.toml` and `constraints.txt`, installed with `-c constraints.txt`; pip cache mount | `RUN --mount=type=cache,target=/root/.cache/pip`. A code change does not download the dependencies again |
| nvc-walk, jobs `check` and `build` | npm packages | `actions/setup-node@v4` with `cache: npm` |
| nvc-capture, all jobs | npm packages | `actions/setup-node@v4` with `cache: npm` |

The `lint` job installs only ruff and has no cache. The `api` job uses `npx --yes` and has no
cache. The Docker image jobs have no layer cache in CI: each run builds from scratch.

### Triggers and Concurrency

| Repository | `push` | `pull_request` | `workflow_dispatch` | `concurrency` |
| --- | --- | --- | --- | --- |
| neuralVideoCartography | `main` only | into `main` | yes | group `ci-${{ github.ref }}`, `cancel-in-progress: true` |
| nvc-walk | all branches | all | yes | same |
| nvc-capture | all branches | all | yes | same |

A newer push to the same branch cancels the older run. `server.sh deploy` reads the result of the
latest run of `ci.yml` for the commit, and `workflow_dispatch` lets a run be started by hand
before a deploy.

### Quality and Error Handling

- **The pipeline fails on:** a ruff finding or format difference; a type error; an ESLint
  finding (`--max-warnings 0` in the phone app); a Prettier difference; a failing test; coverage
  below the threshold; a known vulnerability found by `pip-audit` or `npm audit --omit=dev`; an
  OpenAPI lint error; an invalid Prometheus or Alertmanager config, a failed alert rule test or
  invalid dashboard JSON; a Docker build error; an import failure in the container; an invalid
  nginx config; an empty artifact in the phone app's `Publish` job.
- **Order.** Later jobs `needs:` earlier ones, so a red lint or test stops the build and image
  jobs. In `nvc-capture`, a failed lint stops the expensive macOS job.
- **Readable results.** `neuralVideoCartography` writes a table of tests (total, passed, failed,
  errors, skipped) and line coverage to the job summary, the image size, and a Ruff line. Ruff
  also writes GitHub annotations on the lines of a pull request. `junit.xml` and `coverage.xml`
  are artifacts. `nvc-walk` and `nvc-capture` write the same kind of summary from the JSON
  reports of vitest and jest.
- **Coverage thresholds.** `neuralVideoCartography`: 70 % (`fail_under` in `pyproject.toml`);
  292 tests, about 88 %. `nvc-walk`: 100 % statements, branches, functions and lines
  (`vite.config.ts`); 197 tests and 3 browser end-to-end tests, 100 %. `nvc-capture`: 70 %
  statements, branches, functions and lines (`jest.config.js`); 276 tests, 98.3 % of lines
  (figures as in `docs/testing.md`).
- **Deploy errors.** `deploy` stops before anything is shipped if a tree is not committed or CI
  is not green. `set -euo pipefail` stops the script on any failing command. A failed
  `docker compose` build or a failed `migrate` (the API waits for it) stops the update. After
  the rebuild the script waits up to 5 minutes for `https://<host>/api/health` and exits with
  an error if it does not answer. It does not roll back by itself; `server.sh rollback` is the
  next step.

### Security

- **No secrets in YAML or code.** The three workflows contain no secret and use none from
  GitHub Secrets. The only token is the automatic `GITHUB_TOKEN`, with
  `permissions: contents: read` set at the top of every workflow.
- **Test credentials are throwaway.** `POSTGRES_HOST_AUTH_METHOD: trust`, RabbitMQ `test`/`test`
  and `TELEGRAM_BOT_TOKEN=123456:test` exist only in containers that live for one CI job and
  are not reachable from outside.
- **Production secrets live in Azure Key Vault.** `server.sh vault-init` puts them there once
  (random values for a new environment; the old server `.env` was moved in on 2026-11-20). At
  each deploy the VM reads them with its managed identity and writes `/opt/nvc-maps/.env`
  (mode 600) for compose (`deploy/azure/azure_rest.py env`). They are never in git, in CI or in
  an image. `compose.yaml` refuses to start if one is missing (`${VAR:?set VAR in .env}`). The
  Grafana password goes from the local `.env` to the vault through a file of mode 600, never on
  a command line. The Telegram bot token and chat id are empty (alerts are seen in the consoles).
- **Where secrets live.** The rubric names GitHub Secrets or a similar store. This project has
  no secret in CI, so GitHub Secrets is not used. The secure store is Azure Key Vault; the
  developer's local `.env` (not in git) holds only the local stack's passwords.
- **Static security analysis.** `pip-audit --skip-editable` in the backend `test` job, on the
  exact versions of `constraints.txt` that the image installs too; `npm audit --omit=dev` in
  `nvc-walk` `check`. The phone app has no audit step.
- **Deploy access.** SSH key on the developer's computer only; the VM's firewall rule for SSH is
  restricted to the current address of the owner; only ports 80 and 443 are public.
- **Pinned tool versions.** ruff 0.16.1, pyright 1.1.414, Redocly 2.73.0, Bicep v0.49.2, Prometheus 3.16.0,
  Alertmanager 0.35.0 are fixed in the workflow.

### Continuous Delivery

Deploy is started by hand: `deploy/azure/server.sh deploy` on the developer's computer.

Why by hand:

1. The server is switched off most of the time. A deploy on every merge would start the VM, and
   a failed deploy would leave it running and billed.
2. To deploy from CI, GitHub would have to hold an Azure login and the SSH key. They stay on one
   computer instead.
3. The CI gate is still automatic: the script reads the CI result for the exact commit through
   `gh` and refuses to go on if it is not green.

The steps of `deploy`:

1. `committed` for `neuralVideoCartography` and `nvc-walk`: refuse uncommitted changes.
2. `ci_passed` for both: the latest `ci.yml` run of that commit must be `completed success`.
3. `start`: switch the VM on, renew the SSH rule, wait for SSH.
4. `ship`: `git archive HEAD` over SSH into `<name>.new`, write `REVISION`, keep the old release
   as `<name>.prev`, switch to the new one.
5. `host_setup`: journald retention, the `sshd` hardening file and the metadata-blocking unit
   (`nvc-block-metadata.service`, switched on again when it is not enabled or not active).
6. `sync_grafana_password`, then `env_from_vault`: the VM writes `.env` from Key Vault with its managed identity; `backup`: the database is dumped to Blob Storage before the rebuild.
7. `rebuild`: `docker compose ... up -d --build --remove-orphans`. The `migrate` service runs
   `nvc-service migrate` as the schema owner `nvc_admin`; the `api` service starts only after it
   has completed successfully, and the worker after the API is healthy. Then `docker image prune -f`.
7. Wait for `https://<host>/api/health` (60 tries, 5 s apart).

`rollback`: swaps `<name>` and `<name>.prev` for both repositories and runs `rebuild`. It
refuses when there is no previous release. Migrations are forward-only: they are not undone, and
the older code runs on the newer schema because migrations only add. This holds as long as a
migration does not remove or rename something that older code reads; this is a rule of the
project, not something the script checks.

### Example Runs

The repositories are private; a reviewer with read access opens these runs. Each run page shows
the job graph, the log of every step, the job summary (tests, coverage, linter) and the
artifacts. The checklist below refers to the runs by their labels.

| Run | Repository, commit | Result | What it shows |
| --- | --- | --- | --- |
| [G1](https://github.com/KalashnikovKV/neuralVideoCartography/actions/runs/46655678752) | `neuralVideoCartography`, `12571aa` | ✅ | All 6 jobs. Summary: table of tests (275 passed at that run), line coverage 88.1 % at that run, the Ruff line, the image size. Artifacts `service-<sha>` (`junit.xml`, `coverage.xml`, HTML coverage, wheel) and `api-reference-<sha>` |
| [G2](https://github.com/KalashnikovKV/nvc-walk/actions/runs/46655686593) | `nvc-walk`, `0f5df35` | ✅ | All 4 jobs. Summary of vitest (197 tests, 100 % coverage); 3 browser end-to-end tests. Artifacts `web-<sha>`, `web-coverage-<sha>`, `e2e-report-<sha>` |
| [G3](https://github.com/KalashnikovKV/nvc-capture/actions/runs/45846814118) | `nvc-capture`, `21efe30` | ✅ | All 5 jobs, the iOS build on macOS. Summary of jest. Artifacts `coverage`, `ios-js-bundle`, `ios-simulator-app` |
| [R1](https://github.com/KalashnikovKV/neuralVideoCartography/actions/runs/45365865694) | `neuralVideoCartography`, `30c8dac` | ❌ | Job Test fails at _Type check_: pyright cannot resolve the optional `torch` and `transformers` imports. Job Docker image is skipped |
| [R2](https://github.com/KalashnikovKV/neuralVideoCartography/actions/runs/44758743385) | `neuralVideoCartography`, `9a1d723` | ❌ | Job Test fails at _Pytest with coverage_: `1 failed, 233 passed`. The summary and the test reports are still kept (`if: always()`); Docker image is skipped |
| [R3](https://github.com/KalashnikovKV/neuralVideoCartography/actions/runs/44541163636) | `neuralVideoCartography`, `e948add` | ❌ | Job Test fails at _Audit dependencies_: `pip-audit` found 12 known vulnerabilities in `pip` 25.0.1 |
| [R4](https://github.com/KalashnikovKV/nvc-walk/actions/runs/46642977372) | `nvc-walk`, `0e68569` (branch) | ❌ | Job Browser e2e fails: the phone stick test (`expect(locator).toHaveCSS`). The `e2e-report-<sha>` artifact is still kept |

Each red run was fixed by the next commit; the fix is in the history of the repository.

## Requirements Checklist

Legend: ✅ fully implemented, ⚠️ partially, ❌ not implemented.

### Minimum (5 points)

| # | Requirement | Status | Evidence/Notes | How to check |
| --- | --- | --- | --- | --- |
| 1 | Doc: pipeline diagram (build, tests, artifacts, deploy) | ✅ | Pipeline Diagram above (Mermaid) | _Pipeline Diagram_ renders on GitHub |
| 2 | Doc: description of the tool | ✅ | Section Tool: GitHub Actions | _Tool_ |
| 3 | Doc: what is automated and why, each stage | ✅ | Section What Each Stage Automates and Why, one table per repository and for `server.sh` | _What Each Stage Automates and Why_: each row names the job and the step as they appear in G1–G3 |
| 4 | Doc: list of artifacts | ✅ | Section Artifacts | The artifacts block at the bottom of G1, G2 and G3 |
| 5 | Doc: description of environments (Dev, Test, Production) | ✅ | Section Environments | _Environments_; `compose.yaml` (Dev and its `test` profile), `deploy/azure/` (Production) |
| 6 | CI has at least 3 stages | ✅ | Backend: Lint, Test, API document, Monitoring config, Azure template, Docker image. Web: Check, Build, Docker image, Browser e2e. Phone: Lint, Test, Bundle, iOS, Publish | Job graph of G1 (6 jobs), G2 (4) and G3 (5) |
| 7 | Code checks: lint | ✅ | `ruff check` (`neuralVideoCartography/.github/workflows/ci.yml`, job `lint`); `npm run lint` in `nvc-walk` job `check` and `nvc-capture` job `lint` | Steps _Ruff check_ (G1, job Lint), _Lint_ (G2, job Check; G3, job Lint) |
| 8 | Code checks: format check | ✅ | `ruff format --check` (backend), `prettier --check` (`nvc-walk` and `nvc-capture`) | Steps _Ruff format_ (G1), _Format_ (G2), _Formatting_ (G3) |
| 9 | Build | ✅ | `pip wheel` and `docker build` (backend), `npm run build` and `docker build` (web), `expo export` and `xcodebuild` (phone) | Step _Build the package_ and job Docker image (G1); jobs Build and Docker image (G2); jobs Bundle and iOS (G3) |
| 10 | Testing: unit tests | ✅ | `pytest` (backend), `vitest` (web), `jest` (phone) | Steps _Pytest with coverage_ (G1), _Test (fails below 100 % coverage)_ (G2), _Test_ (G3) |
| 11 | Testing: e2e or integration, if available | ✅ | Backend tests run against real PostgreSQL, Redis and RabbitMQ service containers; `nvc-walk` job `Browser e2e` runs three Playwright tests on the built site | `services:` (`postgres`, `redis`, `rabbitmq`) of job `test` in `ci.yml`; job Browser e2e in G2; R4 |
| 12 | CD, at least one type: server, Docker, cloud | ✅ | `deploy/azure/server.sh deploy`: SSH to an Azure VM and Docker Compose | `deploy/azure/server.sh` (`deploy`); the live site https://nvc-maps.polandcentral.cloudapp.azure.com/api/health |
| 13 | CD may be manual | ✅ | Manual by design, with an automatic CI gate (Continuous Delivery section) | _Continuous Delivery_ |
| 14 | Starts automatically on push | ✅ | `on: push` in all three workflows (backend: `main` only) | The `on:` block of each `ci.yml`; every commit on GitHub carries the CI mark |
| 15 | Starts automatically on pull request | ✅ | `on: pull_request` in all three | `on: pull_request` in each `ci.yml` |
| 16 | Starts manually if needed | ✅ | `workflow_dispatch` in all three | Button _Run workflow_ on the Actions page of each repository |
| 17 | Caching of dependencies | ✅ | `actions/cache@v4` for pip, `setup-node` `cache: npm`, BuildKit cache mount in `Dockerfile`. Gaps are listed under Caching | Log of step _Cache downloaded packages_ in G1: `Cache restored successfully`; `cache: npm` in the `setup-node` steps |
| 18 | Produces artifacts | ✅ | Section Artifacts: wheel and reports, API reference, built site, coverage, JS bundle, simulator app | Artifacts of G1–G3 (see _Example Runs_) |
| 19 | At least one form of deployment | ✅ | Docker Compose on a self-hosted (own) Azure VM | `server.sh deploy`; the live site (row 12) |
| 20 | Pipeline fails on build or test errors | ✅ | Default behaviour of every step; plus coverage and audit gates | R1–R4 are red; in R1 and R2 the job Docker image was skipped |
| 21 | Stage logs clear and readable | ✅ | Named jobs and steps; comments in the YAML; `server.sh` prints one line per stage | Any job of G1–G3: named steps; R1–R4 show the failing line in the step log |
| 22 | CI reports show number of tests | ✅ | All three repositories write a table of tests (total, passed, failed) and the coverage to the job summary of the run | Summary of G1 (275 passed at that run), G2 and G3; summary of R2 shows the failed test |
| 23 | CI reports show linter results | ✅ | Backend: ruff annotations on pull request lines and a summary line. Web and phone: ESLint findings in the step log; a finding fails the step (`--max-warnings 0` in the phone app) | Summary line _Ruff — lint and format of src and tests — passed_ in G1; step _Lint_ in G2 and G3 |
| 24 | Cancel deployment on a failed build | ✅ | `ci_passed` in `server.sh` stops `deploy` if CI of either commit is not `completed success` | `ci_passed()` in `deploy/azure/server.sh`: `deploy` stops when the CI of either commit is not `completed success` |
| 25 | Check that the container or server started | ✅ | `rebuild` waits for `https://<host>/api/health`; compose healthchecks and `depends_on: condition: service_healthy`; the image jobs run a smoke command | `rebuild` in `server.sh` waits for `/api/health`; steps _Check the geometry and service imports_ (G1), _Check the nginx config_ (G2) |
| 26 | Secrets in GitHub Secrets or similar | ✅ | No secret is needed in CI, so GitHub Secrets is not used. Server secrets are in Azure Key Vault; the VM reads them with its managed identity at deploy (`deploy/azure/server.sh`, `azure_rest.py`) | `grep -n 'secrets\.' .github/workflows/ci.yml` prints nothing in all three repositories; `docs/cloud.md`, _Configuration and Secrets_ |
| 27 | No secrets in code or YAML | ✅ | `compose.yaml` takes every secret from `.env`; the only values in YAML are throwaway test credentials of CI containers | `git ls-files .env` prints nothing; `.env.example` has names only |
| 28 | At least one static security analysis | ✅ | `pip-audit` (backend `test`), `npm audit --omit=dev` (web `check`) | Step _Audit dependencies_ in G1 and G2; R3 is red because of it |
| 29 | Not allowed: manual upload of artifacts | ✅ | Artifacts are uploaded by `actions/upload-artifact`; the code reaches the server through the script | Steps _Keep …_ and _Upload …_ use `actions/upload-artifact` |
| 30 | Not allowed: secrets in the repository | ✅ | `.env` is not committed; secrets are created on the server | As row 27 |
| 31 | Not allowed: config as one command in one job | ✅ | 6, 4 and 5 jobs with several named steps each | Job graphs of G1–G3 |
| 32 | Not allowed: no tests | ✅ | Tests run in all three pipelines | As row 10 |
| 33 | Not allowed: no pipeline documentation | ✅ | This document, comments in the YAML and `deploy/monitoring/README.md` | This document; comments in each `ci.yml` |
| 34 | Not allowed: fully manual deployment without automation | ✅ | The deploy is one script with checks, shipping, migrations and a health check | `server.sh deploy` is one command; _Continuous Delivery_ |

### Maximum (10 points): at least two directions

Directions 2 and 4 are covered, directions 1 and 3 partly.

| # | Requirement | Status | Evidence/Notes |
| --- | --- | --- | --- |
| **Direction 1: Advanced CD** | | | |
| 1.1 | Blue/green deployment | ❌ | One stack; `compose up` replaces containers |
| 1.2 | Canary releases | ❌ | One server, no traffic split |
| 1.3 | Zero downtime deploy | ❌ | Containers are recreated, so there is a short gap |
| 1.4 | Rollback mechanisms | ✅ | `server.sh rollback` and the `.prev` release folders. Rollback rebuilds the previous source; it does not start an old image |
| 1.5 | Automatic database migration in CD | ✅ | `migrate` service in `compose.yaml`, run on every `up`; `api` depends on `service_completed_successfully`. Forward-only |
| **Direction 2: Containerization and orchestration** | | | |
| 2.1 | Docker multi-stage build | ⚠️ | `nvc-walk/Dockerfile` is multi-stage (`node:22-bookworm-slim AS build`, then `nginxinc/nginx-unprivileged:1.30-alpine`). `neuralVideoCartography/Dockerfile` is single-stage (one `FROM`): it uses a cached dependency layer and a non-root user instead |
| 2.2 | Docker Compose with multiple services | ✅ | `compose.yaml`: db, rabbitmq, redis, migrate, api, worker, web, prometheus, alertmanager, grafana, plus `db-test`, `redis-test`, `rabbitmq-test` in the `test` profile; `deploy/azure/compose.azure.yaml` adds Caddy |
| 2.3 | Kubernetes: Deployments, Services, Ingress | ❌ | Not used, by choice (see Alternatives) |
| 2.4 | Automatic deployment to Kubernetes through CI | ❌ | Not used |
| **Direction 3: Observability** | | | |
| 3.1 | Integration with monitoring: Grafana, Prometheus | ✅ | Prometheus, Alertmanager, Grafana in `compose.yaml`; configs in `deploy/monitoring/`; rules tested with `promtool` in the `monitoring` CI job. This monitors the running service; the pipeline itself is not monitored |
| 3.2 | Elastic Stack | ❌ | Not used |
| 3.3 | CI/CD logs in a separate storage | ❌ | Logs stay in GitHub Actions; artifacts keep the reports |
| 3.4 | Auto-tagging containers with versions | ⚠️ | In CI the images are tagged `nvc-service:<sha12>` and `nvc-walk:<sha12>` and labelled with the revision and source URL. These images are not pushed or deployed. On the server the images are tagged `:local`; the commit is in the `REVISION` file of each release folder |
| 3.5 | Slack, Teams or Discord notifications about pipeline status | ❌ | None. GitHub e-mails the owner about failed runs; Alertmanager handles service alerts, not pipeline status |
| **Direction 4: Quality gates** | | | |
| 4.1 | SonarQube or SonarCloud analysis | ❌ | Not done, by choice |
| 4.2 | Test coverage > 70 % | ✅ | Enforced in CI: backend `fail_under = 70` (`pyproject.toml`; about 88 %), web 100 % (`vite.config.ts`; measured 100 %), phone 70 % (`jest.config.js`; measured 98.3 % of lines). Note: 70 % is "at least 70", not strictly above, for backend and phone |
| 4.3 | Code smells, bugs, vulnerabilities | ⚠️ | ruff and ESLint for code problems, `pip-audit` and `npm audit` for vulnerabilities; no Sonar-style report. The phone app has no audit step |
| 4.4 | PR rule: successful pipeline required | ❌ | No branch protection. `gh api repos/KalashnikovKV/<repo>/branches/main/protection` answers HTTP 403 "Upgrade to GitHub Pro or make this repository public" for all three repositories, so the feature is not available on this plan. The deploy script is the gate instead: it requires green CI |
| 4.5 | PR rule: code review required | ❌ | Same reason. The project has one developer |
| **Direction 5: Infrastructure as code** | | | |
| 5.1 | Terraform or Pulumi | ✅ | Bicep, the Azure equivalent of Terraform: `deploy/azure/main.bicep` describes the VM, network, firewall, Key Vault, storage account and role assignments. Checked with `what-if`, deployed with `az deployment group create` (`server.sh plan` and `provision`), and linted and built in the CI job `Azure template`. Terraform and Pulumi themselves are not used |
| 5.2 | Ansible | ❌ | Not used. The first-boot setup of the VM is `deploy/azure/cloud-init.yaml`, passed by the Bicep template |
| 5.3 | Automated environment creation | ✅ | `server.sh provision` creates the resource group and everything in `main.bicep`; cloud-init installs Docker; `vault-init` fills the Key Vault; `deploy` builds the stack. Details in `docs/cloud.md` |
| 5.4 | Versioned environments | ✅ | `main.bicep`, `cloud-init.yaml`, compose files, `Caddyfile` and monitoring configs are in git; each release has a `REVISION`. `plan` shows the difference between git and Azure before a change |

## Known Limitations

| Limitation | Impact | Potential Solution |
| --- | --- | --- |
| Deploy is manual and runs only from the developer's computer | No deploy on merge; one person and one machine can deploy | Keep it: the server is off and no cloud credentials belong in GitHub. A scheduled start plus a deploy with OIDC login to Azure could replace it |
| No branch protection or required review (HTTP 403 on the free plan for private repositories) | Nothing stops a push of red code to `main`; only the deploy script checks CI | Make the repositories public or move to a paid plan, then require the `CI` checks |
| Images are built in CI, but not pushed or reused | The server builds again; the tested image and the running image are two builds of the same commit; no image to roll back to | Push `nvc-service:<sha>` and `nvc-walk:<sha>` to GHCR and have the server pull them |
| Deploy has a short downtime and does not roll back by itself | Between container replacement and the health check the site can be unavailable; a failed health check leaves the new release running until `rollback` is run | Blue/green with two compose projects behind Caddy, and an automatic `rollback` when the health check fails |
| Rollback rebuilds source and does not undo migrations | A rollback takes minutes; a migration that removes or renames a column would break older code (not checked by the script) | Keep to additive migrations, add a CI check for them, keep old images |
| `neuralVideoCartography/Dockerfile` is single-stage | The image contains the build tooling of pip; larger than it needs to be (the size is printed in the CI summary, not limited) | Split into a build stage that makes wheels and a runtime stage |
| Docker image builds have no layer cache in CI | The image job rebuilds the dependency layer on each run | `docker/build-push-action` with `cache-from`/`cache-to` type `gha` |
| No static analysis platform (SonarQube/SonarCloud), no secret scanning, no image scanning, no dependency update bot | Smells and some vulnerability classes are not reported; the phone app has no `npm audit` | Add `npm audit` to `nvc-capture`, a container scan such as Trivy, and Dependabot |
| Artifact retention is not set for some artifacts (`api-reference`, `coverage`, `ios-js-bundle`, `ios-simulator-app`) | They live for the GitHub default | Add `retention-days` |
| The phone app is not distributed by CI | The `Publish` job only checks the artifacts; installing on a device is manual (free signing profile valid 7 days) | Needs a paid Apple developer account for TestFlight and signing secrets in GitHub |
| No Kubernetes, no Terraform/Pulumi/Ansible, no pipeline notifications | The environment is in Bicep only; CI does not deploy it or run `what-if` (no Azure login in GitHub) | A Discord or Slack webhook step on failure; `what-if` in CI with OIDC login if cloud credentials are ever allowed in GitHub |
| The Azure VM is a single point of failure | When it is off or broken the product is down | Out of scope for a diploma project with a student credit |

## References

- Pipelines: [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) (this repository),
  `nvc-walk/.github/workflows/ci.yml`, `nvc-capture/.github/workflows/ci.yml`
- Build and run: [`Dockerfile`](../Dockerfile), [`compose.yaml`](../compose.yaml),
  [`deploy/azure/compose.azure.yaml`](../deploy/azure/compose.azure.yaml),
  [`deploy/azure/Caddyfile`](../deploy/azure/Caddyfile), `nvc-walk/Dockerfile`
- Deploy and rollback: [`deploy/azure/server.sh`](../deploy/azure/server.sh)
- Monitoring: [`deploy/monitoring/README.md`](../deploy/monitoring/README.md)
- Quality gates: [`pyproject.toml`](../pyproject.toml) (`[tool.coverage.report]`),
  `nvc-walk/vite.config.ts` (`coverage.thresholds`), `nvc-capture/jest.config.js`
  (`coverageThreshold`), [`redocly.yaml`](../redocly.yaml)
- Related criterion documents: [`backend.md`](backend.md), `nvc-walk/docs/frontend.md`
- GitHub Actions documentation: https://docs.github.com/en/actions
  - Workflow syntax: https://docs.github.com/en/actions/using-workflows/workflow-syntax-for-github-actions
  - Dependency caching: https://docs.github.com/en/actions/using-workflows/caching-dependencies-to-speed-up-workflows
  - Workflow artifacts: https://docs.github.com/en/actions/using-workflows/storing-workflow-data-as-artifacts
  - Job summaries: https://docs.github.com/en/actions/using-workflows/workflow-commands-for-github-actions#adding-a-job-summary
  - Concurrency: https://docs.github.com/en/actions/using-jobs/using-concurrency
  - Permissions of `GITHUB_TOKEN`: https://docs.github.com/en/actions/security-guides/automatic-token-authentication
- Tools: https://github.com/astral-sh/ruff, https://github.com/pypa/pip-audit,
  https://redocly.com/docs/cli/, https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/,
  https://docs.docker.com/build/building/multi-stage/
