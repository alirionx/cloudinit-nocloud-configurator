# cloudinit-nocloud-configurator

[![Docker image](https://github.com/alirionx/cloudinit-nocloud-configurator/actions/workflows/docker-image.yml/badge.svg)](https://github.com/alirionx/cloudinit-nocloud-configurator/actions/workflows/docker-image.yml)
[![Helm chart](https://github.com/alirionx/cloudinit-nocloud-configurator/actions/workflows/helm.yml/badge.svg)](https://github.com/alirionx/cloudinit-nocloud-configurator/actions/workflows/helm.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A web app to build **cloud-init NoCloud seed drives** (ISO, RAW or QCOW2) from a guided form
with a live YAML preview. Fill in hostname, network, users, packages, files and disks, check the
generated `user-data`, `meta-data` and `network-config`, download the image and attach it to a VM.

![Configuration editor](docs/images/editor.png)

## Why

cloud-init configures Linux VMs on their first boot. With the **NoCloud** datasource, the
configuration comes from a small drive labelled `cidata` that you attach to the VM. Writing that
configuration by hand is tedious and error-prone:

- many modules (`users`, `write_files`, `disk_setup`, `runcmd`, …), each with its own keys and
  pitfalls (password hashes, `defer` for files owned by new users, `bootcmd` running on every boot);
- separate files in different formats (cloud-config, Netplan v2);
- mistakes only show up when a VM boots, and unknown keys are often silently ignored;
- building the seed image needs tools like `xorriso`, `mtools` or `qemu-img`.

This app turns that into a form with validation at every field, shows the resulting YAML while
you type and builds the seed image for you. It is meant for anyone who provisions VMs on Proxmox,
KVM/libvirt, VMware or bare metal.

### Guest operating systems

The app **focuses on Debian**: defaults, hints and the end-to-end boot test (Debian 13
`genericcloud`) are aligned with it. Most settings use distribution-independent cloud-init
modules, so the generated seeds also work with other cloud images that ship cloud-init, such as
Ubuntu, Rocky Linux or AlmaLinux. Three things are Debian-specific:

| Setting | On Debian/Ubuntu | On RHEL-like systems (Rocky, Alma, …) |
|---|---|---|
| "Administrator" checkbox | Adds the user to the group `sudo` | `sudo` grants nothing there: add the group `wheel` instead, or use the sudo rule field, which works everywhere |
| Package names | Debian repository names (e.g. `docker.io`) | Use the names of the distribution's repositories; `package_update`/`package_upgrade` work with dnf as well |
| Warning "group does not exist" | Knows the Debian standard groups | May warn about groups that exist on the guest anyway; the warning does not block saving |

Network settings are written as Netplan v2, which cloud-init translates for the guest
(e.g. NetworkManager on Rocky Linux). Only Debian is tested regularly.

## Features

- **Guided form** for basics (hostname, FQDN, instance ID, timezone, locale), network (NICs by
  name or MAC, static/DHCP, bridges), packages, files (code editor, upload, permissions), boot
  commands (`bootcmd`/`runcmd` with drag & drop), users and groups (passwords hashed with
  SHA-512-crypt, SSH keys), SSH settings with secure defaults, and disks (partition, format, mount).
- **Live preview** of `user-data`, `meta-data`, `network-config` and `vendor-data`, with errors and
  warnings that link to the affected field, and masked password hashes.
- **Edit as YAML** with a round trip back into the form. Settings the form does not cover (e.g.
  `ntp`, bonds, VLANs) are kept as additional settings and never lost.
- **Validation** against the official cloud-init JSON schemas, with line numbers.
- **Seed images** as ISO 9660 (`cidata`), VFAT RAW or QCOW2, built per download without root
  privileges or loop mounts. Nothing is stored.
- **Configurations** are saved, listed, searched, duplicated and protected against concurrent
  overwrites.
- **REST API** for automation, documented with OpenAPI/Swagger at `/docs`.
- **Login** with username and password; users are managed in the app (no roles). Optionally
  also sign-in with an OpenID Connect provider (Keycloak, Dex, Okta, Entra ID, …), restricted
  to groups if wanted. Can be switched off when a proxy in front of the app authenticates.
- Light and dark theme, keyboard operable, WCAG 2.1 AA contrast.

## Quick start

### Standalone with Docker

```sh
docker run -d --name cloudinit -p 8000:8000 -v cloudinit-data:/app/data \
  -e AUTH_INITIAL_PASSWORD='choose-a-long-password' \
  ghcr.io/alirionx/cloudinit-nocloud-configurator:main
```

Open <http://localhost:8000> and log in as `admin` with that password; the API documentation is
at <http://localhost:8000/docs>. Configurations and users are stored with TinyDB in the volume
`cloudinit-data`. The initial password is only used while no user exists: add users and change
passwords under **Users** in the app. See [Login](#login) for all settings.

`main` is the latest build; for a fixed version use a tag from the
[releases](https://github.com/alirionx/cloudinit-nocloud-configurator/releases), e.g. `:0.2.0`.

### Stack with CouchDB (Docker Compose)

```sh
git clone https://github.com/alirionx/cloudinit-nocloud-configurator.git
cd cloudinit-nocloud-configurator
cp .env.example .env        # optional: set the passwords and ports
docker compose up --build
```

The app runs on <http://localhost:8080> (login `admin` / `change-me-please` unless set in
`.env`) with CouchDB as datastore; CouchDB's web UI (Fauxton)
is available on <http://localhost:5984/_utils> from the local machine only.
`docker compose down -v` removes everything including the data.

### Kubernetes

Plain manifests, variant TinyDB (one replica, PersistentVolumeClaim):

```sh
kubectl create namespace cloudinit-nocloud-configurator
kubectl -n cloudinit-nocloud-configurator create secret generic cloudinit-nocloud-configurator-auth \
  --from-literal=password='choose-a-long-password'   # initial password of the user admin
kubectl apply -f https://raw.githubusercontent.com/alirionx/cloudinit-nocloud-configurator/main/deploy/k8s/tinydb/cloudinit-nocloud-configurator.yaml
kubectl -n cloudinit-nocloud-configurator port-forward svc/cloudinit-nocloud-configurator 8080:80
```

A second variant with CouchDB and two replicas is in `deploy/k8s/couchdb/`; it needs a Secret
with the CouchDB credentials too (see [deploy/README.md](deploy/README.md#plain-manifests)).

Helm chart from ghcr.io (also attached to each
[release](https://github.com/alirionx/cloudinit-nocloud-configurator/releases)), here with CouchDB
installed alongside and two app replicas:

```sh
helm install cnc oci://ghcr.io/alirionx/charts/cloudinit-nocloud-configurator --version 0.3.0 \
  -n cloudinit --create-namespace \
  --set couchdb.enabled=true --set replicaCount=2
```

The chart generates the initial password of `admin`; `helm install` prints how to read it. The
chart also supports an external CouchDB, Ingress (with annotations for an authenticating
proxy), resources and security contexts. See [deploy/README.md](deploy/README.md).

### Login

The login is on by default. All logged-in users are equal: everyone sees all configurations and
can add or delete users and set passwords (nobody can delete themselves). Sessions are stored in
the datastore, so they work with several replicas.

| Variable | Default | |
|---|---|---|
| `AUTH_ENABLED` | `true` | `false` only behind a proxy that authenticates (e.g. OAuth2 Proxy) |
| `AUTH_INITIAL_USERNAME` | `admin` | First user, created on the first login while no user exists |
| `AUTH_INITIAL_PASSWORD` | – | Its password (12+ characters); later changes have no effect |
| `AUTH_SESSION_IDLE_HOURS` / `AUTH_SESSION_MAX_HOURS` | `12` / `168` | Session lifetime |
| `AUTH_COOKIE_SECURE` | `true` | Cookie via HTTPS only; `false` for plain HTTP on hosts other than `localhost` |

**OpenID Connect** (optional, in addition to the local users): set the issuer, the client and
the public URL of the app, and register `<PUBLIC_URL>/api/auth/oidc/callback` as redirect URI
(confidential client) at the provider. The login page then shows a button below the local form.
People from the provider need no account in the app; `OIDC_ALLOWED_GROUPS` restricts access to
groups. The local users stay as a fallback.

| Variable | Default | |
|---|---|---|
| `PUBLIC_URL` | – | e.g. `https://cloudinit.example.com`; required for OpenID Connect |
| `OIDC_ISSUER_URL` | – | Exactly the `issuer` of the provider's discovery document; enables OpenID Connect |
| `OIDC_CLIENT_ID` / `OIDC_CLIENT_SECRET` | – | Client credentials |
| `OIDC_SCOPES` | `openid profile email` | Dex needs `groups` in addition |
| `OIDC_USERNAME_CLAIM` / `OIDC_GROUPS_CLAIM` | `preferred_username` / `groups` | Dotted paths such as `realm_access.roles` work |
| `OIDC_ALLOWED_GROUPS` | – | Comma-separated; empty: everyone the provider lets in |
| `OIDC_BUTTON_LABEL` | `Sign in with OIDC` | |

See [deploy/README.md](deploy/README.md#openid-connect) for provider examples.

> [!IMPORTANT]
> Configurations can contain password hashes and SSH keys. Serve the app via HTTPS when it is
> reachable from other machines. After 5 failed logins, a username is locked for 5 minutes.

## Using the app

1. **New configuration** → fill in the sections. Errors appear at the field once you leave it;
   warnings (e.g. "the VM will not be reachable via SSH") appear in the preview.
2. Check the files in the **preview**. Use **Edit as YAML** for anything the form does not offer.
3. **Save**, then **Download** the seed image as ISO, RAW or QCOW2.
4. Attach the image to the VM as an additional drive and boot a cloud image (e.g. Debian
   `genericcloud`):

   ```sh
   # QEMU/KVM
   qemu-system-x86_64 ... -drive file=web-01-cidata.iso,media=cdrom
   # libvirt
   virt-install ... --disk path=web-01-cidata.iso,device=cdrom
   # Proxmox (after uploading the ISO to the "local" storage)
   qm set <vmid> --ide2 local:iso/web-01-cidata.iso,media=cdrom
   ```

cloud-init only runs once per instance ID. To apply a changed configuration to an existing VM,
change the instance ID (Basics) or run `cloud-init clean` in the VM.

### Automation via the REST API

```sh
# Create a configuration
curl -s -X POST http://localhost:8000/api/configurations \
  -H 'Content-Type: application/json' \
  -d '{"name": "web-01", "basics": {"hostname": "web-01", "timezone": "UTC"},
       "packages": {"update": true, "packages": ["nginx"]}}'

# Download the seed image
curl -o web-01-cidata.iso "http://localhost:8000/api/configurations/<id>/image?format=iso"
```

All endpoints, models and validation rules are documented at `/docs` (Swagger UI) and
`/openapi.json`.

![Live preview](docs/images/preview.png)

## Technology

| Area | Technology | Why |
|---|---|---|
| Backend | Python 3.14, [FastAPI](https://fastapi.tiangolo.com) | Typed REST API with OpenAPI docs for free; Python is the language of cloud-init itself |
| Model and validation | [Pydantic](https://docs.pydantic.dev) | One model is the single source of truth for form, API and YAML; field-level errors |
| YAML | PyYAML | Rendering and parsing happen only in the backend, so form, API and download always produce the same files |
| Schema checks | [jsonschema](https://python-jsonschema.readthedocs.io) with the official cloud-init schemas | Catches what cloud-init would reject or ignore |
| Seed images | `xorriso`, `mkfs.vfat` + `mtools`, `qemu-img` | Build ISO/VFAT/QCOW2 images without root or loop mounts, so the container runs unprivileged |
| Password hashing | `openssl passwd -6` | SHA-512-crypt without implementing cryptography; the plain text is never stored |
| Datastore | [TinyDB](https://tinydb.readthedocs.io) or [CouchDB](https://couchdb.apache.org) behind a repository interface | TinyDB needs nothing for single instances; CouchDB allows several replicas; the same contract tests run against both |
| Frontend | [Vue 3](https://vuejs.org), [Vite](https://vite.dev), TypeScript | Lightweight, fast builds; served as static files by FastAPI (one container) |
| UI | [Vuetify](https://vuetifyjs.com), [CodeMirror 6](https://codemirror.net), [Lucide](https://lucide.dev) icons, Inter font | Accessible components with light/dark themes; code editor with syntax highlighting; everything bundled, no CDN |
| Container | Multi-stage Docker build on `python:3.14-alpine` | Small image, non-root user, read-only root filesystem |
| Kubernetes | Helm chart, generated manifests | One chart for all variants; the plain manifests are rendered from it, so both stay in sync |
| Tests | pytest, Vitest, Playwright, axe-core, kind, QEMU | From unit tests to real browser tests and booting a Debian VM with the generated seed |

All dependencies are open source and actively maintained; see
[docs/dependencies.md](docs/dependencies.md) for the list with licenses.

## Development

### Prerequisites

- Python 3.14 and [uv](https://docs.astral.sh/uv/) (`uv` can install Python 3.14 for you)
- Node.js 26 (e.g. `nvm install 26`)
- For seed images and password hashing:
  `sudo apt install xorriso mtools dosfstools qemu-utils openssl` (Debian/Ubuntu)
- Docker (optional): container build, CouchDB tests, Compose stack

### Run the components separately

**Backend** with auto-reload on <http://localhost:8000>:

```sh
cd backend
uv sync
AUTH_INITIAL_PASSWORD=dev-password-123 uv run uvicorn app.main:create_app --factory --reload --port 8000
```

Configuration comes only from environment variables. By default TinyDB writes to
`backend/data/db.json`. Log in as `admin` with `AUTH_INITIAL_PASSWORD` (only needed until the
first user exists), or run with `AUTH_ENABLED=false`. To develop against CouchDB, start just the database from the
Compose file and point the backend to it:

```sh
docker compose up -d couchdb
DATASTORE_BACKEND=couchdb COUCHDB_URL=http://127.0.0.1:5984 COUCHDB_USER=admin COUCHDB_PASSWORD=change-me \
  uv run uvicorn app.main:create_app --factory --reload --port 8000
```

| Variable | Default | Description |
|---|---|---|
| `DATASTORE_BACKEND` | `tinydb` | `tinydb` or `couchdb` |
| `TINYDB_PATH` | `./data/db.json` | TinyDB file |
| `COUCHDB_URL`, `COUCHDB_USER`, `COUCHDB_PASSWORD` | – | Required for CouchDB |
| `COUCHDB_DATABASE` | `cloudinit` | Created if missing |
| `LOG_LEVEL` | `info` | `debug` … `critical` |
| `STATIC_DIR` | – | Serve the built frontend from this directory |
| `HOST`, `PORT` | `0.0.0.0`, `8000` | Used by `python -m app` |
| `AUTH_*` | see [Login](#login) | Login, initial user, sessions |

**Frontend** with hot module replacement on <http://localhost:5173>; API, health and docs
requests are proxied to the backend on port 8000:

```sh
cd frontend
npm ci
npm run dev
```

**Everything in one process**, as in the container:

```sh
cd frontend && npm run build && cd ../backend
STATIC_DIR=../frontend/dist AUTH_INITIAL_PASSWORD=dev-password-123 uv run python -m app
```

**Container image:**

```sh
docker build -t cloudinit-nocloud-configurator .
docker run --rm -p 8000:8000 -e AUTH_INITIAL_PASSWORD=dev-password-123 cloudinit-nocloud-configurator
```

### Tests and checks

| What | Command |
|---|---|
| Backend tests (incl. CouchDB contract tests via Docker) | `cd backend && uv run pytest` |
| Backend lint and format | `cd backend && uv run ruff check . && uv run ruff format --check .` |
| Frontend type check and build | `cd frontend && npm run build` |
| Frontend unit tests | `cd frontend && npm test` |
| End-to-end tests in Chromium (incl. WCAG contrast, login) | `cd frontend && npx playwright install chromium && npm run test:e2e` |
| Container smoke test (non-root, read-only, TinyDB + CouchDB) | `scripts/smoke-test.sh` |
| Helm chart lint / manifests up to date | `helm lint deploy/helm/cloudinit-nocloud-configurator --strict` / `deploy/generate-manifests.sh --check` |
| Deployment test in a throwaway kind cluster | `scripts/kind-test.sh` |
| Boot a Debian VM with the generated seeds (QEMU/KVM) | `APP_URL=http://127.0.0.1:8000 APP_PASSWORD=... scripts/boot-test.sh` |

### Repository layout

```
backend/        FastAPI app: model, rendering, parsing, image builder, repositories, tests
frontend/       Vue 3 app, unit tests (src/**/*.test.ts) and end-to-end tests (e2e/)
deploy/helm/    Helm chart
deploy/k8s/     Plain manifests, generated from the chart
docs/           Requirements specification, dependency list, screenshots
scripts/        Smoke, deployment (kind) and VM boot tests
compose.yaml    Local stack with CouchDB
```

## Contributing

Contributions are welcome. The project is driven by a requirements specification:

- [docs/requirements.md](docs/requirements.md) is the binding specification. Every requirement has
  a stable ID (`FR-…`, `NFR-…`, `DS-…`, `DEP-…`). New features or changed behavior are added
  there first, with a new ID and a change history entry.
- Reference the requirement IDs in commit messages and tests, e.g.
  `FR-007: tag input for packages`. Every acceptance criterion has at least one automated test.
- New dependencies must be open source with a license compatible with MIT, actively maintained
  and established (section 8.5), and are listed in [docs/dependencies.md](docs/dependencies.md).
- English everywhere: UI, API messages, logs, documentation and code comments.
- Chart changes: run `deploy/generate-manifests.sh` and commit the result; bump `version` in
  `Chart.yaml` to publish a new chart release.
- App changes: raise the app version (FR-021); the push to `main` then releases it. See
  [deploy/README.md](deploy/README.md#releasing-the-app).

Before opening a pull request, run the backend tests and lint, the frontend build and tests, and,
for UI changes, the end-to-end tests.

## License

[MIT](LICENSE)
