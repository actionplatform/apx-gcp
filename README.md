# apx-gcp

Google Cloud for [Action Platform](https://github.com/actionplatform/action-platform), without a stored key: every call is made with a short-lived token the platform signs and Google's Workload Identity Federation trusts.

| Plugin | Provides | Entry point |
|--------|----------|-------------|
| `gcp-secret-manager` | the `gcp-secret-manager` secrets backend (Secret Manager, one secret per value) | `apx_gcp.secret_manager:SecretManagerBackend` |

## Install

```bash
pip install apx-gcp
```

Next to the CLI. Requires Python 3.11+ and `action-platform>=0.112.0`. No Google SDK is needed: the package calls Google's REST APIs over HTTPS.

## Connect a Google Cloud project

Each service connects with one command, which the connection's form shows and Cloud Shell runs. It downloads [`connect.sh`](apx_gcp/shared/connect/connect.sh) of the installed release and prints one value, `<project id>/<project number>`, which is all the connection takes. Whoever runs it needs to be allowed to enable APIs, create service accounts and custom roles, and set IAM policies in the project.

Point Cloud Shell at the project first (`gcloud config set project <project id>`). The command stops at the first step that fails, and running it again changes only what differs. IAM can take a few minutes to apply a new binding: press **Test** again if the first test is refused.

### Who may do what

Permissions follow platform, organization, service, type. Nothing is shared between two of them:

| Level | In Google Cloud | Name |
|-------|-----------------|------|
| Platform | a workload identity pool | `action-platform-<platform>` |
| Organization | a provider in that pool, which refuses the token of any other organization | `org-<organization>` |
| Service | a service account, which trusts only that organization's token for that service | `ap-<platform>-<organization>-<service>` |
| Type | a custom role with the permissions of one kind of access | `ap.<platform>.<organization>.<service>.<type>` |

`<platform>` and `<organization>` are the first 8 hexadecimal characters of the SHA-256 of the platform's host and of the organization's slug, since Google Cloud takes 30 characters for a service account. The full names are in the description of each resource. One project may be connected to several platforms and organizations.

### How a call is authorized

1. The platform signs a five-minute token about the organization and the service, such as `org:acme:platform:secrets`.
2. Google STS checks its signature against the platform's public keys and its organization against the provider, and answers a federated token.
3. The federated token impersonates the one service account that trusts this subject, for an hour.

To disconnect a service, delete its service account. To disconnect an organization, delete its provider.

## Secrets on gcp-secret-manager

Each value is a secret named `ap-<platform>-<organization>-<app>-<scope>-<hash>-<NAME>`, replicated automatically, labelled `managed-by`, `ap-app` and `ap-scope`. A value holds up to 64 KiB, and a name letters, digits, `-` and `_`.

Writing a value adds a version and destroys the ones before it, so a replaced value can no longer be read and only one version is billed. If Google refuses to destroy one, the new value stays written and the refusal is logged.

| Role | Permissions | Limit |
|------|-------------|-------|
| `secrets.index` | `secretmanager.secrets.create`, `list` | the project: Google checks both on the project, so the service account sees the names of its other secrets, never a value |
| `secrets.values` | `secretmanager.secrets.get`, `delete`; `secretmanager.versions.add`, `access`, `get`, `list`, `destroy` | secrets whose name starts with `ap-<platform>-<organization>-` |

**Test** writes, reads and deletes a throw-away secret.

## Layout

```
apx_gcp/
  shared/          account/ (project, federation, API calls, connect command), connect/ (the script), naming/
  secret_manager/  gcp-secret-manager backend, store, names, check
```

`import-linter` enforces that `shared` knows no service and that services do not know each other.

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
lint-imports
pytest -q
```

The tests answer as Google's APIs and `gcloud` do, in memory; nothing reaches Google.
