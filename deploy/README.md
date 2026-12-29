# Deploying cloudinit-nocloud-configurator on Kubernetes

Two ways to deploy (section 8.4 of `docs/requirements.md`):

| | When to use | Datastore |
|---|---|---|
| **Plain manifests** (`deploy/k8s/`) | Quick start with fixed defaults | TinyDB on a PersistentVolumeClaim, 1 replica |
| **Helm chart** (`deploy/helm/cloudinit-nocloud-configurator`) | Everything else | TinyDB, CouchDB installed alongside, or an external CouchDB |

Both install a released version of the app: `ghcr.io/alirionx/cloudinit-nocloud-configurator:<version>`
(DEP-015, DEP-016). The tag `main` is the latest build of the main branch.
The containers run as non-root with a read-only root filesystem and need no special privileges.

The app requires a login (FR-017). The initial user `admin` gets its password from a Secret; it is
only used while no user exists, afterwards users and passwords are managed in the app (DEP-012).

## Plain manifests

Two variants, both in the namespace `cloudinit-nocloud-configurator`:

The manifests contain no passwords. Both variants need the Secret with the initial password:

```sh
kubectl create namespace cloudinit-nocloud-configurator
kubectl -n cloudinit-nocloud-configurator create secret generic cloudinit-nocloud-configurator-auth \
  --from-literal=password='choose-a-long-password'   # 12+ characters
```

**TinyDB** (`deploy/k8s/tinydb/`): a Deployment with one replica (strategy `Recreate`), a Service,
a ConfigMap and a 1 GiB PersistentVolumeClaim for the TinyDB file.

```sh
kubectl apply -f deploy/k8s/tinydb/
```

**CouchDB** (`deploy/k8s/couchdb/`): a single-node CouchDB StatefulSet with its own volume and
two app replicas. Create the CouchDB credentials too:

```sh
kubectl -n cloudinit-nocloud-configurator create secret generic cloudinit-nocloud-configurator-couchdb \
  --from-literal=username=admin \
  --from-literal=password="$(openssl rand -hex 24)" \
  --from-literal=cookieSecret="$(openssl rand -hex 24)"
kubectl apply -f deploy/k8s/couchdb/
```

Then open the app and log in as `admin`:

```sh
kubectl -n cloudinit-nocloud-configurator port-forward svc/cloudinit-nocloud-configurator 8080:80
# http://localhost:8080   (API docs: /docs)
```

The manifests are generated from the Helm chart and labelled `app.kubernetes.io/managed-by: kubectl`;
do not edit them by hand (see below). They cannot be taken over by `helm install` later: to switch
to Helm, delete the namespace (or the resources) and install the chart.

## Helm chart

From ghcr.io (DEP-011), without cloning the repository:

```sh
helm install cnc oci://ghcr.io/alirionx/charts/cloudinit-nocloud-configurator --version 0.3.0 \
  -n cloudinit --create-namespace
```

The same chart is attached to each GitHub release (DEP-009):

```sh
helm install cnc \
  https://github.com/alirionx/cloudinit-nocloud-configurator/releases/download/chart-v0.3.0/cloudinit-nocloud-configurator-0.3.0.tgz \
  -n cloudinit --create-namespace
```

A chart installs the app version in its `appVersion` (DEP-016); to get a newer app, upgrade to a newer
chart version. `--set image.tag=<version>` selects another app version, `image.tag=main` always the
latest build of the main branch.

Charts up to 0.2.1 used the image tag `main` (R-10). When upgrading from them, do not use
`--reuse-values`, which keeps that tag; use `--reset-then-reuse-values` instead.

From the repository:

```sh
helm install cnc deploy/helm/cloudinit-nocloud-configurator -n cloudinit --create-namespace
```

### Datastore variants

**TinyDB (default).** One file on a PersistentVolumeClaim. Only one replica is possible; the chart
rejects `replicaCount > 1` with TinyDB.

**CouchDB installed alongside.** A single-node CouchDB as StatefulSet with its own volume. The
admin password is generated on the first install and kept on every upgrade. Allows several app
replicas.

```sh
helm install cnc deploy/helm/cloudinit-nocloud-configurator -n cloudinit --create-namespace \
  --set couchdb.enabled=true --set replicaCount=2
```

To provide the credentials yourself, create a Secret with the keys `username`, `password` and
`cookieSecret` and set `couchdb.existingSecret=<name>`.

**External CouchDB.** Credentials always come from a Secret (never from values):

```sh
kubectl -n cloudinit create secret generic couchdb-credentials \
  --from-literal=username=cnc --from-literal=password='...'
helm install cnc deploy/helm/cloudinit-nocloud-configurator -n cloudinit \
  --set datastore.backend=couchdb \
  --set datastore.couchdb.url=https://couchdb.example.com:6984 \
  --set datastore.couchdb.existingSecret=couchdb-credentials
```

The app creates its database (`cloudinit` by default) if it does not exist; the user needs the
permission to do so, or create the database beforehand.

### Login

By default, the chart generates a Secret `<release>-cloudinit-nocloud-configurator-auth` with a
random initial password for `admin`; it stays the same on upgrades. `helm install` prints how to
read it:

```sh
kubectl -n cloudinit get secret cnc-cloudinit-nocloud-configurator-auth \
  -o jsonpath='{.data.password}' | base64 -d; echo
```

To set it yourself, create a Secret and pass `--set auth.existingSecret=<name>` (key `password`,
or `auth.passwordKey`). The password is only used while no user exists; later changes to the
Secret have no effect, passwords are changed in the app (**Users**).

The session cookie is sent via HTTPS only (`auth.cookieSecure=true`). That works with an Ingress
with TLS and with `kubectl port-forward` to `localhost`. For plain HTTP on another host name, set
`auth.cookieSecure=false`.

### OpenID Connect

People can also sign in with an OpenID Connect provider (FR-020); the local users stay. Register
the app at the provider as a **confidential client** with the redirect URI
`<publicUrl>/api/auth/oidc/callback` (and `<publicUrl>/login` as post-logout redirect URI), put the
client secret into a Secret and set:

```sh
kubectl -n cloudinit create secret generic cnc-oidc --from-literal=clientSecret='...'
helm upgrade --install cnc deploy/helm/cloudinit-nocloud-configurator -n cloudinit \
  --set publicUrl=https://cloudinit.example.com \
  --set auth.oidc.issuerUrl=https://keycloak.example.com/realms/infra \
  --set auth.oidc.clientId=cloudinit \
  --set auth.oidc.existingSecret=cnc-oidc \
  --set 'auth.oidc.allowedGroups={platform-team}'
```

`helm install` prints the redirect URI to register. Without `allowedGroups`, everyone the provider
lets sign in to this client gets access; all users are equal (no roles). Group membership is
checked at every sign-in; changing `allowedGroups` or removing `issuerUrl` ends the sessions
concerned at once.

- **Keycloak:** issuer `https://<keycloak>/realms/<realm>`; client authentication on. For groups,
  add a *Group Membership* mapper (claim `groups`, *Full group path* off) to the client's dedicated
  scope, or use realm roles with `auth.oidc.groupsClaim=realm_access.roles`.
- **Dex:** issuer as in the Dex configuration; `auth.oidc.scopes="openid profile email groups"`.
- **Okta / Auth0 / Entra ID:** any provider with OpenID Connect Discovery works. If the groups are
  not in the ID token, the app asks the UserInfo endpoint. Entra ID sends group IDs, not names.

The issuer must match the `issuer` of `<issuer>/.well-known/openid-configuration` exactly,
including a final `/`. The backend log names the reason of a failed sign-in.

### Ingress and access control

Use TLS for the Ingress: the app transmits passwords and configurations with credentials (R-03).
If an authenticating proxy already protects the app, the login can be switched off with
`auth.enabled=false` (FR-019). Example with the NGINX ingress controller and Basic Auth:

```yaml
auth:
  enabled: false   # the Ingress authenticates
ingress:
  enabled: true
  className: nginx
  annotations:
    nginx.ingress.kubernetes.io/auth-type: basic
    nginx.ingress.kubernetes.io/auth-secret: cloudinit-basic-auth
    # Seed images are a few MB; allow larger uploads in the file editor.
    nginx.ingress.kubernetes.io/proxy-body-size: 16m
  hosts:
    - host: cloudinit.example.com
      paths:
        - path: /
          pathType: Prefix
  tls:
    - secretName: cloudinit-tls
      hosts: [cloudinit.example.com]
```

### Important values

| Value | Default | Description |
|---|---|---|
| `replicaCount` | `1` | App replicas; > 1 only with CouchDB |
| `image.repository` / `image.tag` | `ghcr.io/alirionx/cloudinit-nocloud-configurator` / – | Empty tag: the app version of the chart (`appVersion`) |
| `datastore.backend` | `tinydb` | `tinydb` or `couchdb` (external) |
| `datastore.tinydb.persistence.*` | enabled, 1Gi | PVC for the TinyDB file (`existingClaim` possible) |
| `datastore.couchdb.url` / `.existingSecret` | – | External CouchDB |
| `couchdb.enabled` | `false` | CouchDB installed alongside |
| `couchdb.persistence.size` | `2Gi` | Volume of the bundled CouchDB |
| `auth.enabled` | `true` | Login required; `false` behind an authenticating proxy |
| `auth.initialUsername` / `.existingSecret` | `admin` / generated | Initial user and the Secret with its password |
| `auth.cookieSecure` | `true` | Session cookie via HTTPS only |
| `auth.sessionIdleHours` / `.sessionMaxHours` | `12` / `168` | Session lifetime |
| `publicUrl` | – | Public URL of the app; required for OpenID Connect |
| `auth.oidc.issuerUrl` / `.clientId` / `.existingSecret` | – | OpenID Connect provider (active when `issuerUrl` is set) |
| `auth.oidc.allowedGroups` | `[]` | Only these groups may sign in; empty: everyone |
| `auth.oidc.scopes`, `.usernameClaim`, `.groupsClaim`, `.buttonLabel` | see `values.yaml` | |
| `ingress.*` | disabled | Ingress with class, annotations, hosts, TLS |
| `resources`, `tmpSizeLimit` | 128Mi–512Mi, 512Mi | Seed images are built in `/tmp` per request |
| `podSecurityContext`, `securityContext` | non-root, read-only root FS | |
| `commonLabels`, `podLabels`, `podAnnotations` | – | |

See `values.yaml` for all options.

## Releasing the app

`.github/workflows/docker-image.yml` builds the image on every push to `main` (tags `main` and
`sha-<commit>`). If the app version has no release yet, it also publishes the image as `<version>`
and creates the GitHub release `v<version>` (DEP-015). To release the app, raise its version
(FR-021, see `CLAUDE.md`). To deliver the release with the chart, set `appVersion` in `Chart.yaml` to
the same version and bump the chart `version`; both can be in the same push.

## Releasing the chart

`.github/workflows/chart-release.yml` runs on every push to `main` that changes the chart. If the
`version` in `Chart.yaml` has no release yet, it lints and packages the chart and creates the
GitHub release `chart-v<version>` with the `.tgz` and its SHA-256 checksum. If the version is not
in the registry yet, it pushes the chart to `oci://ghcr.io/alirionx/charts/cloudinit-nocloud-configurator`
(tag = chart version). Both targets are checked separately. To publish chart changes, bump
`version` in `Chart.yaml` (semantic versioning) in the same commit.

`deploy/check-chart-version.sh` (run by `helm.yml` on every push and pull request, and by the
release workflow) fails if the chart directory differs from the tag `chart-v<version>`, i.e. a
released version was changed without a bump (DEP-014). Run it locally before pushing chart
changes; it needs the tags (`git fetch --tags`).

`deploy/check-image.sh` (same workflows) fails if no image exists for `appVersion` (DEP-016). The
chart release waits up to 20 minutes for the image, because the same push may release the app.

The OCI package starts private: set its visibility to public once in the GitHub package settings
(`charts/cloudinit-nocloud-configurator`), like the container image.

## Maintaining the manifests

The manifests in `deploy/k8s/tinydb/` and `deploy/k8s/couchdb/` are rendered from the chart:

```sh
deploy/generate-manifests.sh          # after every chart change; commit the result
deploy/generate-manifests.sh --check  # CI: fails if they are outdated
```

Use the Helm version of the CI (see `.github/workflows/helm.yml`): Helm 4 renders additional blank
lines, and the check then fails.

## Testing

`scripts/kind-test.sh` installs all variants in a throwaway [kind](https://kind.sigs.k8s.io)
cluster and checks persistence, the stable generated password, the security context and the
TinyDB replica limit.
