# Criterion: Cloud

NVC Maps runs in Microsoft Azure: one virtual machine that runs the whole compose stack (API,
worker, queue, database, cache, web client, monitoring), plus three managed Azure services around
it: Key Vault for secrets, Blob Storage for database backups and Microsoft Entra ID managed
identity for access between them. The environment is described in Bicep
(`deploy/azure/main.bicep`) and operated with one script (`deploy/azure/server.sh`). This
document describes it as it is on disk and as it was deployed on 2026-11-20.

## Architecture Decision Record

### Status

**Status:** Accepted

**Date:** 2026-11-20

### Context

- **A heavy build pipeline.** A map build decodes a video, runs Open3D and OpenCV, and can use up
  to 6 GB of memory and several CPU cores for minutes (see `docs/backend.md`). The stack also
  needs a real PostgreSQL, RabbitMQ and Redis.
- **A student credit and no company account.** The subscription is "Azure for Students": about
  $90 of credit that expires on 2027-06-12. It allows only the regions `polandcentral`,
  `swedencentral`, `germanywestcentral`, `norwayeast` and `spaincentral`. The size
  `Standard_B2s` is not offered to it, and DevTest auto-shutdown is not available in Poland
  Central.
- **Reviewers need a public URL.** The product has a phone app and a web client; the web client
  must open from any browser over HTTPS, on a name that does not change.
- **No secret may sit in git, in CI or in an image.** The system holds personal data (see
  `docs/database.md`), and the repositories are shared with reviewers.
- **The server is not needed all the time.** The credit is spent only while the VM runs.

### Decision

- **One VM runs the compose stack.** Ubuntu 24.04 LTS, `Standard_B2als_v2` (2 vCPU, 4 GiB) with
  a 2 GB swap file, in `polandcentral`. The same `compose.yaml` runs on a laptop and on the VM;
  `deploy/azure/compose.azure.yaml` adds HTTPS (Caddy) and restart policies.
- **Managed services for what should not live on the VM:** Azure Key Vault for the secrets,
  Azure Blob Storage for database backups, and Microsoft Entra ID managed identity so the VM
  authenticates to both without any stored key.
- **Bicep for the environment.** `deploy/azure/main.bicep` is the Azure equivalent of Terraform.
  `server.sh plan` runs `what-if`, `server.sh provision` deploys it.
- **The VM is on only when needed.** `server.sh start` and `server.sh stop` (deallocate); the
  script does what an auto-shutdown service would do, because there is none in the region.

### Alternatives Considered

Prices are the order of magnitude seen when choosing, not quotes. The comparison is against the
credit of about $90 for about seven months.

| Alternative | Pros | Cons | Why Not Chosen |
| --- | --- | --- | --- |
| Azure Container Apps or App Service | No OS to patch; built-in HTTPS and scaling | Several services to run (API, worker, RabbitMQ, Redis, monitoring) and each is billed while it runs; a build needs up to 6 GB and long CPU time; the file system is not a normal disk | One VM with the existing `compose.yaml` is cheaper and runs the same stack as on a laptop. A deallocated VM bills only the disk and the address |
| AKS (Kubernetes) | Self-healing, rolling updates, standard tooling | The cluster control plane and at least one node are billed; much to learn and operate | One host and one compose file cover the need. The CI/CD criterion also says Kubernetes is not required |
| Azure Database for PostgreSQL Flexible Server | Managed backups, patches and failover | A running server is billed per month, not per use; the student credit would be spent on one component; there is no "stop" that costs nothing | PostgreSQL runs in the compose stack; backups go to Blob Storage with `pg_dump`, and `restore-check` proves they can be read |
| Azure Service Bus instead of RabbitMQ | Managed, no broker to run | A different API; the worker, the metrics and the alert rules are written for RabbitMQ (prefetch 1, ack after outcome); the local stack would need an emulator | RabbitMQ in compose gives the same behaviour locally and in the cloud |
| Azure Monitor and Log Analytics | Cloud-native metrics, logs and alerts; no own monitoring to run | Ingestion and retention are billed per GB; a VM that is off most of the time gives little to watch | Prometheus, Alertmanager and Grafana run in the same stack at no extra cost. This is listed as a limitation |
| Terraform instead of Bicep | One tool for many clouds; large community | A second language and a state file to keep; Azure only here | Bicep needs no state file (Azure Resource Manager is the state) and `what-if` shows the change. The idea is the same |
| Another provider (Render, Fly.io, Supabase) | Free or cheap tiers; simple deploy | A build needing 6 GB does not fit a small free tier; a stable DNS name, a private network and a firewall are limited; Supabase covers only the database | The student credit is already available on Azure, and a VM can run the whole stack unchanged |

### Consequences

**Positive:**

- The stack that is tested locally and in CI is the stack that runs in the cloud.
- No secret in git, in CI or in the image; the VM holds no Azure key.
- The whole environment can be recreated from an empty subscription with five commands.
- A stopped VM costs about $8 a month, so the credit lasts until it expires.

**Negative:**

- One VM is a single point of failure, and a deploy has a short downtime.
- The site is off between reviews. It works whenever the VM is on.
- The OS, Docker and the images are patched by us (unattended security upgrades cover the OS
  only).
- No Azure-native monitoring: metrics and alerts live in the stack on the same VM.

**Neutral:**

- The project uses managed services where they cost cents (Key Vault, Blob Storage) and runs
  the rest itself.

## Implementation Details

### Project Structure

```
deploy/azure/
├── main.bicep          # all Azure resources of the environment
├── server.sh           # provision, vault-init, deploy, start/stop, backup, restore-check, logs, tunnel
├── azure_rest.py       # runs on the VM: secrets from Key Vault to .env, backups to and from Blob
├── cloud-init.yaml     # first boot of the VM: Docker, Compose, swap, security updates
├── compose.azure.yaml  # on top of compose.yaml: Caddy on 80/443, restart policies, fixed subnet
├── Caddyfile           # HTTPS with a Let's Encrypt certificate, proxy to the web client
├── journald-retention.conf  # the journal keeps container logs 30 days (installed by deploy)
├── sshd-hardening.conf      # SSH keys only, no root login, no X11 (installed by deploy)
└── block-metadata.service   # containers cannot reach the instance metadata service (deploy)
compose.yaml            # the whole stack (shared with the local setup)
deploy/monitoring/      # Prometheus, Alertmanager, Grafana
.github/workflows/ci.yml  # job "Azure template" lints and builds main.bicep
```

### Architecture Diagram

```mermaid
flowchart LR
  user(["Browser or phone"]) -->|"HTTPS 443, HTTP 80"| nsg["NSG nvc-mapsNSG<br/>22 from owner only, 80 and 443 from Internet"]
  nsg --> caddy["Caddy<br/>Let's Encrypt certificate"]
  subgraph vm["VM nvc-maps (Ubuntu 24.04, Docker Compose)"]
    caddy --> nginx["nginx (web client)"]
    nginx --> api["API"]
    api --> db[("PostgreSQL")]
    api --> mq["RabbitMQ"]
    mq --> worker["Worker"]
    worker --> db
    api --> redis[("Redis")]
    prom["Prometheus, Alertmanager, Grafana<br/>(localhost only)"] -.-> api
    prom -.-> worker
  end
  vm ---|"managed identity (token from the instance metadata service)"| entra["Microsoft Entra ID"]
  entra -.-> kv["Key Vault kv-nvcmaps-4ou66brv<br/>7 secrets"]
  entra -.-> blob["Blob Storage stnvcmaps4ou66brv7u<br/>container db-backups"]
  vm -->|"secrets at deploy"| kv
  vm -->|"pg_dump before each rebuild"| blob
  owner(["Owner's computer"]) -->|"SSH (tunnel for Grafana)"| nsg
  owner -->|"az CLI: provision, start, stop"| arm["Azure Resource Manager"]
  arm --> vm
```

### Resource Inventory

Resource group `rg-nvc-maps`, region `polandcentral`, subscription "Azure for Students". The
resources were first created with `az vm create` on 2026-11-18. On 2026-11-20 `main.bicep`
described them: `what-if` showed no change to the existing resources except the new managed
identity, and `az deployment group create` succeeded.

| Name | Type | Settings | Why |
| --- | --- | --- | --- |
| `nvc-maps` | Virtual machine | `Standard_B2als_v2` (2 vCPU, 4 GiB), Ubuntu 24.04 LTS, SSH key only (no password), system-assigned managed identity, cloud-init | Runs the compose stack. This size is offered to the subscription; `Standard_B2s` is not |
| OS disk | Managed disk | 32 GB, `StandardSSD_LRS` | The only disk: images, database volume, certificate. It is the cost that remains when the VM is off |
| `nvc-mapsVMNic` | Network interface | Attached to the NSG, the subnet and the public IP | Connects the VM |
| `nvc-mapsVNET` | Virtual network | `10.0.0.0/16`, subnet `nvc-mapsSubnet` `10.0.0.0/24` | Private network of the VM |
| `nvc-mapsNSG` | Network security group | Rule `ssh-from-owner` (TCP 22 from the owner's current address /32, priority 100), rule `web` (TCP 80 and 443 from Internet, priority 110); all else denied by default | The firewall |
| `nvc-mapsPublicIP` | Public IP address | Standard, static, DNS label `nvc-maps` | A fixed name, `https://nvc-maps.polandcentral.cloudapp.azure.com`, that survives stop and start |
| `kv-nvcmaps-4ou66brv` | Key Vault | Azure RBAC, soft delete 7 days with purge protection, standard SKU | Holds the 7 compose secrets |
| `stnvcmaps4ou66brv7u` | Storage account | StorageV2, `Standard_LRS`, Hot, TLS 1.2 minimum, no public blob access, account keys disabled (Entra ID only); soft delete of blobs and containers for 14 days, no permanent delete | Database backups |
| `db-backups` | Blob container | Private; lifecycle rule `delete-old-backups` deletes blobs older than 30 days | Backups with automatic clean-up |
| Role assignments | Azure RBAC | VM identity: Key Vault Secrets User on the vault; VM identity: Storage Blob Data Contributor on the `db-backups` container only; owner: Key Vault Secrets Officer on the vault | Least privilege; each role on one resource |

The seven secrets are `postgres-password`, `nvc-admin-password`, `nvc-app-password`,
`nvc-support-password`, `rabbitmq-password`, `redis-password` and `grafana-admin-password`.

Managed cloud services in use: Azure Key Vault, Azure Blob Storage, Microsoft Entra ID managed
identity. Managed disks and the Azure DNS name of the public IP are used as well.

### Deployment From an Empty Subscription

Needs the Azure CLI signed in, the GitHub CLI (`gh`), the SSH key `~/.ssh/nvc_maps_azure` (with
`.pub`), and the repositories `neuralVideoCartography` and `nvc-walk` side by side.

| Step | Command | What happens |
| --- | --- | --- |
| 1 | `az login` | Sign in to the subscription |
| 2 | `deploy/azure/server.sh provision` | Creates `rg-nvc-maps` in `polandcentral` and deploys `main.bicep`. Parameters are filled by the script: the public SSH key, the owner's current address, the owner's object id, the OS disk name. Prints the outputs `fqdn`, `vaultName`, `storageName`, `backupContainer`. (`server.sh plan` runs `what-if` first and changes nothing) |
| 3 | `deploy/azure/server.sh vault-init` | Switches the VM on and creates each missing secret in the vault: moved from the server's old `.env` if there is one, otherwise a new random value (`openssl rand -hex 24`). Values pass only through files of mode 600 |
| 4 | `GRAFANA_ADMIN_PASSWORD=...` in the local `.env` | The only secret on the developer machine. `deploy` pushes it to the vault |
| 5 | `deploy/azure/server.sh deploy` | See below |
| 6 | `deploy/azure/server.sh status`, then `stop` | Check the address, then switch off |

`deploy` refuses uncommitted changes and a commit whose CI run is not green; then it starts the
VM, ships the committed code of both repositories (`git archive`), sets up the host
(`host_setup`: journald retention, the `sshd` hardening file, and the `nvc-block-metadata` unit,
which is switched on again when it is not enabled or not active), syncs the Grafana password,
writes `.env` from the vault, dumps the database to Blob Storage, runs `docker compose up -d --build`, and waits for
`https://nvc-maps.polandcentral.cloudapp.azure.com/api/health`. `rollback` returns to the
previous release. The pipeline side is described in `docs/ci-cd.md`.

Other commands: `start`, `stop`, `status`, `ssh`, `tunnel`, `logs [service]`, `backup`,
`restore-check`.

### Configuration and Secrets

| Kind | Where it lives | How it reaches the application |
| --- | --- | --- |
| Compose secrets (7) | Key Vault `kv-nvcmaps-4ou66brv` | At deploy the VM gets a token of its managed identity from the instance metadata service, reads the secrets and writes `/opt/nvc-maps/.env` (mode 600) with `azure_rest.py env`. Compose reads that file. Values are never printed |
| Plain settings | `server.sh` (`NVC_DOMAIN`, `NVC_PUBLIC_URL`, empty Telegram values) | Appended to the same `.env` |
| `GRAFANA_ADMIN_PASSWORD` | Local `.env` of the developer machine (ignored by git) | `deploy` writes it to the vault through a file of mode 600, never on a command line |
| Azure access of the VM | Managed identity | A token that lives for minutes; no key or password on the VM |
| Azure access of the owner | `az login` | Role Key Vault Secrets Officer on the vault |

No secret is in git, in CI or in a container image. `.env` is in `.gitignore`. All paths and
addresses are variables (`REMOTE`, `HOST`, `NVC_DOMAIN`, `NVC_PUBLIC_URL`); `compose.azure.yaml`
refuses to start without `NVC_DOMAIN`.

### Network and Firewall

| Port | Source | Reaches | Rule |
| --- | --- | --- | --- |
| 443, 80 | Internet | Caddy (HTTPS; 80 is for the certificate and the redirect) | `web` |
| 22 | The owner's current address /32 | SSH | `ssh-from-owner`; `server.sh` renews it on every `start`, `ssh` and `tunnel` because a home address changes |
| 3000, 9090, 9093, 15672 | Nobody from outside | Grafana, Prometheus, Alertmanager, RabbitMQ console, bound to the server's `127.0.0.1` | Reached with `server.sh tunnel` over SSH |
| Everything else | - | - | Denied by default |
| 169.254.169.254 (instance metadata) | The containers | Nothing: dropped | `nvc-block-metadata.service` puts a DROP rule into Docker's `DOCKER-USER` chain; the host itself still reaches the service (`azure_rest.py` runs on the host) |

`compose.azure.yaml` removes the published port of the web client: Caddy is the only service
open to the internet. The containers share one fixed subnet `172.31.250.0/24`, so nginx trusts
the client address that Caddy forwards and the rate limits see real clients.

### IAM and Least Privilege

| Principal | Role | Scope | Can | Cannot |
| --- | --- | --- | --- | --- |
| VM managed identity | Key Vault Secrets User | The vault | Read secret values | Write or delete secrets, touch other vaults |
| VM managed identity | Storage Blob Data Contributor | The container `db-backups` | Read, write and delete blobs in the container | Touch other containers or the account settings |
| Owner | Key Vault Secrets Officer | The vault | Write secrets | Roles are not given at the subscription level by the template |

The storage account has account keys disabled, so there is no key to leak: only Entra ID
identities with a role can use it.

### Cost Control

| Item | Cost |
| --- | --- |
| VM running | about $1.1 a day |
| VM deallocated | only the disk and the static IP: about $8 a month |
| Key Vault, backups | cents a month |
| Backups | Deleted after 30 days by the lifecycle rule |

The VM is switched on only to deploy, to check something and for review windows
(`server.sh start`, `server.sh stop`). This is the owner's rule. There is no auto-shutdown
service in the region, so the script does it: `stop` runs `az vm deallocate`, which ends compute
billing. The size `Standard_B2als_v2` is the smallest one that fits the build and is offered to
the subscription. No other billed resources exist in the group.

### Monitoring and Logging

| What | How |
| --- | --- |
| Metrics | Prometheus scrapes the API, the worker, RabbitMQ and itself every 15 s |
| Dashboard | Grafana, `NVC Maps service` |
| Alerts | Alertmanager with 9 rules (API, worker or broker down, 5xx share, slow API, failing builds, backlog, memory), each with a `promtool` unit test run in CI. A Telegram receiver is optional and not configured |
| Access | Only through an SSH tunnel: `server.sh tunnel` |
| Logs | JSON logs of every container go to the server's journal (`logging: journald` in `deploy/azure/compose.azure.yaml`), which keeps 30 days and at most 1 GB (`deploy/azure/journald-retention.conf`, installed by `server.sh deploy`): IP addresses are not kept longer than the privacy notice says. Read with `server.sh logs [service]` (last 100 lines) |

Azure Monitor and Log Analytics are not used, for cost. Details: `deploy/monitoring/README.md`
and `docs/backend.md`.

### Reliability

| Mechanism | How |
| --- | --- |
| Automatic restarts | Every long-running service has `restart: unless-stopped` and a health check. After `server.sh start` the VM boots Docker and the stack comes up by itself |
| Job redelivery | The worker acknowledges a job only after its outcome is stored. If the worker is killed, RabbitMQ gives the job to the next worker. Redelivery is tested in `tests/unit`; on 2026-11-18 the worker was stopped on the local stack and the `NvcWorkerDown` alert fired and resolved |
| Backups | `deploy` dumps the database (`pg_dump -Fc`) to the container `db-backups` before every rebuild. `server.sh backup` does it on demand. Names: `nvc-<UTC time>-<commit>.dump` |
| Restore check | `server.sh restore-check` downloads the newest backup, restores it into a scratch database `nvc_restore_check`, counts `jobs` and `owners`, and drops the scratch database |
| Rollback | `server.sh rollback` returns to the previous release; migrations only add |

Result of the restore check on 2026-11-20: the deploy of `18ebe0b` uploaded `db-backups/nvc-20261120T135513Z-18ebe0b.dump` (89 896 bytes); `server.sh restore-check` downloaded it, restored it into the scratch database `nvc_restore_check` and counted `restored: 2 jobs, 1 owners` (the reference workspace with the samples S1 and N1), then dropped the scratch database. The same deploy wrote `.env` from the vault: `7 secrets from kv-nvcmaps-4ou66brv, 4 settings`.

### Security Measures

| Measure | Where |
| --- | --- |
| No secret in git, CI or images | Key Vault; `.env` ignored by git |
| Managed identity instead of stored keys | `azure_rest.py` |
| Least-privilege roles on single resources | `main.bicep` |
| Storage: no public access, no account keys, TLS 1.2, HTTPS only | `main.bicep` |
| Key Vault: Azure RBAC, soft delete 7 days, purge protection | `main.bicep` |
| Backups: soft delete 14 days, so the VM identity, which may delete in the container, cannot erase them for good | `main.bicep` (`blobService`) |
| OS disk: no export link (SAS) can be issued, from any network | `server.sh` (`harden_disk`, run by `provision`) |
| SSH: key only, from one address; no root login, no X11 forwarding | `main.bicep`, `server.sh`, `sshd-hardening.conf` |
| Code in a container cannot use the VM's managed identity: the instance metadata service is blocked for containers | `block-metadata.service`, installed by `server.sh` (`host_setup`) |
| Only 80 and 443 are public; admin consoles on localhost | NSG, `compose.yaml`, `compose.azure.yaml` |
| HTTPS with an automatic certificate | `Caddyfile` |
| Security updates of the OS | `unattended-upgrades` in `cloud-init.yaml` |
| Deploy only of committed code with green CI | `server.sh` (`committed`, `ci_passed`) |
| Application security (rate limits, roles, erasure) | `docs/backend.md`, `docs/database.md` |

### Reproducing the Environment

Follow "Deployment From an Empty Subscription". The pieces that make it reproducible:
`main.bicep` (resources), `cloud-init.yaml` (the OS), `compose.yaml` and `compose.azure.yaml`
(the stack), `server.sh` (the steps), `azure_rest.py` (secrets and backups). CI lints and builds
the template on every push (job `Azure template`, `az bicep lint` and `az bicep build`, and
`py_compile` of `azure_rest.py`).

## Requirements Checklist

Legend: ✅ fully implemented, ⚠️ partially, ❌ not implemented.

### Minimum (5 points)

In _How to check_, `$SITE` is https://nvc-maps.polandcentral.cloudapp.azure.com and the
commands run in the repository root.

| # | Requirement | Status | Evidence/Notes | How to check |
| --- | --- | --- | --- | --- |
| 1 | Deploy at least one component to a cloud platform; reachable through a public URL | ✅ | Full stack on VM `nvc-maps`; `https://nvc-maps.polandcentral.cloudapp.azure.com`. The site works whenever the VM is on (see Known Limitations) | Open `$SITE`; `curl $SITE/api/health` returns `{"status":"ok"}`; `curl -I http://nvc-maps.polandcentral.cloudapp.azure.com` answers 308 to `https://` |
| 2 | Documentation of deployment steps, configuration and reproduction | ✅ | This document: "Deployment From an Empty Subscription", "Configuration and Secrets", header of `deploy/azure/server.sh` | Follow _Deployment From an Empty Subscription_; the commands are also listed at the top of `deploy/azure/server.sh` |
| 3 | At least one managed cloud service | ✅ | Azure Key Vault, Azure Blob Storage, Entra ID managed identity | Resources `vault` and `storage` in `main.bicep`. From any computer: `curl "https://kv-nvcmaps-4ou66brv.vault.azure.net/secrets?api-version=7.4"` answers 401 (the vault exists and refuses anonymous calls); `curl "https://stnvcmaps4ou66brv7u.blob.core.windows.net/db-backups?restype=container&comp=list"` answers 409 `PublicAccessNotPermitted` |
| 4 | Sensitive values stored with cloud-native mechanisms, not in the repository | ✅ | 7 secrets in Key Vault `kv-nvcmaps-4ou66brv`; `.env` in `.gitignore`; `azure_rest.py env` | `git ls-files .env` prints nothing; `.env.example` has names only; `deploy/azure/azure_rest.py` (`env`) reads the vault with the VM identity |
| 5 | Git repository with visible history; documentation of the cloud architecture and all resources | ✅ | Git history of the repository; "Architecture Diagram" and "Resource Inventory" above | Commit history on GitHub; the two sections above |
| 6 | Application consistently reachable during evaluation; firewall, security groups, ports | ✅ | NSG `nvc-mapsNSG`: 80 and 443 open, 22 from the owner only; static IP and DNS name. Reachable whenever the VM is on; for this review it stays on without a break until 23 December 2026; between reviews it is off to save the credit | `nc -vz nvc-maps.polandcentral.cloudapp.azure.com 443` connects; 3000, 5432, 9090 and 15672 do not; 22 answers only from the owner's address. Rules `ssh-from-owner` and `web` in `main.bicep` |
| 7 | No unnecessary paid resources running during or after evaluation | ✅ | `server.sh stop` deallocates the VM; only the disk and static IP (about $8 a month), Key Vault and backups (cents) remain; no other billed resources | _Resource Inventory_ lists every resource of `main.bicep`; _Cost Control_; after the review `server.sh stop` deallocates the VM |

### Maximum (10 points)

| # | Requirement | Status | Evidence/Notes |
| --- | --- | --- | --- |
| 1 | Full stack in containers or orchestration, with CI/CD for reliable delivery | ✅ | `compose.yaml` plus `compose.azure.yaml`; CI on every push; `server.sh deploy` refuses a commit without green CI (`docs/ci-cd.md`). Deploy is started by hand, not by CI |
| 2 | At least two different managed cloud services | ✅ | Key Vault, Blob Storage (and Entra ID managed identity) |
| 3 | Infrastructure as Code | ✅ | `deploy/azure/main.bicep` (Azure equivalent of Terraform) plus `cloud-init.yaml`; `what-if`, deployed on 2026-11-20, linted and built in CI job `Azure template`. Terraform, CloudFormation and Ansible are not used |
| 4a | Cloud-native monitoring and logging | ⚠️ | Prometheus, Alertmanager, Grafana and JSON logs run in the stack, reachable through an SSH tunnel. Azure Monitor and Log Analytics are not used (cost) |
| 4b | Automated restarts or auto-scaling | ✅ | `restart: unless-stopped` and health checks on all long-running services; the stack comes up by itself after `start`. No auto-scaling (one VM) |
| 4c | Basic fault-tolerance testing | ✅ | Worker stopped live on 2026-11-18 (local stack): `NvcWorkerDown` fired and resolved; redelivery of a job after a worker dies is covered by unit tests; `restore-check` restores the newest backup |
| 5 | IAM roles, least privilege, cost minimised, security measures documented | ✅ | "IAM and Least Privilege", "Cost Control", "Security Measures" |
| 6 | Evidence by screenshots with secrets hidden | ❌ | Not taken yet. The owner must add them to `docs/cloud/` (see Known Limitations) |
| 7 | Scripts or configurations for full reproducibility | ✅ | `main.bicep`, `cloud-init.yaml`, `server.sh`, `azure_rest.py`, compose files |

### Major Errors and Shortcomings

| Category | Issue | Penalty | Status |
| --- | --- | --- | --- |
| Deployment | Application not reachable via cloud URL | -2 | Avoided while the VM is on, which is the review window. Between reviews the URL does not answer on purpose (cost) |
| Cloud integration | No use of any managed cloud service | -1 | Avoided: Key Vault, Blob Storage, managed identity |
| Documentation | Missing cloud setup description | -1 | Avoided: this document |
| Security | Credentials exposed in repository | -2 | Avoided: secrets in Key Vault, `.env` ignored by git, no key on the VM |
| Technology | Legacy or unsupported cloud services | -1 | Avoided: Ubuntu 24.04 LTS, Standard public IP, Key Vault with Azure RBAC, current API versions |
| Reliability | Application fails after restart or deployment | -1 | Avoided: restart policies, health checks, the stack starts by itself, deploy waits for `/api/health` |
| Architecture | Hardcoded local paths, no environment variables | -1 | Avoided: settings in `.env` written from the vault; host and paths are variables. Names of the resource group, VM and host are constants at the top of `server.sh` |
| Cost control | Running unnecessary resources leading to waste | -1 | Avoided: VM deallocated when not needed; lifecycle rule deletes old backups |

## Known Limitations

| Limitation | Impact | Potential Solution |
| --- | --- | --- |
| No screenshots yet | Maximum item 6 is not met | The owner adds to `docs/cloud/`, with access keys and IP addresses hidden: the resource group overview, the VM overview (size, status), the Key Vault access control (role assignments), the Key Vault secrets list (names only), the storage container `db-backups` with backups, the NSG inbound rules, and the site in a browser |
| The site is off between reviews | A reviewer who opens the URL while the VM is off gets no answer | The owner switches the VM on for the review window (`server.sh start`). A scheduled start could be added |
| No Azure Monitor or Log Analytics | Monitoring runs on the same VM and is seen only through an SSH tunnel; if the VM is down, so is the monitoring; no alert reaches the owner (Telegram is not configured) | Azure Monitor agent and alert rules (billed per GB); a Telegram bot token in `.env` |
| One VM, no auto-scaling | A VM failure means downtime; a deploy has a short downtime | A second VM behind a load balancer, or Container Apps, at a higher cost |
| Database runs on the VM, not as a managed service | Data is lost with the disk unless a backup exists; backups are made only at deploy or by hand | PostgreSQL Flexible Server; a scheduled `server.sh backup` |
| Restore check is a count of rows | It proves a backup can be read, not that the data is complete | Compare checksums or run the test suite against the restored copy |
| CI does not run `what-if` or deploy the template | Only lint and build are checked in CI; a wrong parameter is found at `plan` time | OIDC login from GitHub, which would put cloud access in GitHub (a choice recorded in `docs/ci-cd.md`) |
| Key Vault and storage accept connections from any address | Access still needs an Entra ID identity with a role; there is no private endpoint | Private endpoints or a service endpoint to the subnet (billed) |
| Region and size fixed by the student subscription | The VM cannot move to a cheaper or larger offer | Another subscription |
| Credit ends on 2027-06-12 | The environment stops after that date unless moved | Another provider or subscription; `main.bicep` and compose files make the move short |

## References

- Template and scripts: [`deploy/azure/main.bicep`](../deploy/azure/main.bicep),
  [`deploy/azure/server.sh`](../deploy/azure/server.sh),
  [`deploy/azure/azure_rest.py`](../deploy/azure/azure_rest.py),
  [`deploy/azure/cloud-init.yaml`](../deploy/azure/cloud-init.yaml),
  [`deploy/azure/compose.azure.yaml`](../deploy/azure/compose.azure.yaml),
  [`deploy/azure/Caddyfile`](../deploy/azure/Caddyfile)
- Stack: [`compose.yaml`](../compose.yaml)
- Monitoring: [`deploy/monitoring/README.md`](../deploy/monitoring/README.md)
- CI job `Azure template`: [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)
- Related criterion documents: [`ci-cd.md`](ci-cd.md), [`backend.md`](backend.md),
  [`database.md`](database.md)
- Azure documentation: https://learn.microsoft.com/azure/azure-resource-manager/bicep/overview,
  https://learn.microsoft.com/azure/key-vault/general/rbac-guide,
  https://learn.microsoft.com/azure/active-directory/managed-identities-azure-resources/overview,
  https://learn.microsoft.com/azure/storage/blobs/lifecycle-management-overview,
  https://learn.microsoft.com/azure/azure-resource-manager/templates/deploy-what-if
