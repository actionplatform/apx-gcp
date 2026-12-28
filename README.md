# apx-gcp

Google Cloud for [Action Platform](https://github.com/actionplatform/action-platform), without a stored key: every call is made with a short-lived token the platform signs and Google's Workload Identity Federation trusts.

| Plugin | Provides | Entry point |
|--------|----------|-------------|
| `gcp-cloud-run` | the `gcp/cloud-run` deploy target (one Cloud Run service per scope) and its overlay | `apx_gcp.cloud_run:CloudRunPlugin` |
| `gcp-cloud-sql` | the `gcp-cloud-sql` database provider (one PostgreSQL instance per app and scope) | `apx_gcp.cloud_sql:CloudSqlProvider` |
| `gcp-dns` | the `gcp-dns` domain provider (the project's public Cloud DNS zones) | `apx_gcp.cloud_dns:CloudDnsProvider` |
| `gcp-secret-manager` | the `gcp-secret-manager` secrets backend (Secret Manager, one secret per value) | `apx_gcp.secret_manager:SecretManagerBackend` |

## Install

```bash
pip install apx-gcp
```

Next to the CLI. Requires Python 3.11+ and `action-platform>=0.116.0`. No Google SDK is needed: the package calls Google's REST APIs over HTTPS.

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

Deploys of any app of the organization share one service account, `run`. The provider marks a token whose subject starts with `org:<organization>:project:` as a deploy, and the account trusts only that mark for that organization.

A token someone asked the platform for by hand names that person, and the provider refuses it: only the platform's own calls and deploys reach Google Cloud.

The names come from the organization's slug. After a rename, run each command again and move the resources over: the ones made under the old slug stay in the project, and the new service accounts do not reach them.

To disconnect a service, delete its service account. To disconnect an organization, delete its provider.

## Deploys on gcp/cloud-run

The CI pushes `<image>:<version>` to Artifact Registry on every release. A deploy points the scope's service, `ap-<platform>-<organization>-<app>-<scope>-<hash>`, at that tag, waits for the new revision and asks its health route to answer. When it does not, the requests go back to the revision that served before, and the deploy fails. A rollback or a traffic split moves requests between revisions, without a build.

| Setting of the target | Default | |
|---|---|---|
| `region` | the connection's, `us-central1` | where the services run |
| `image` | `<region>-docker.pkg.dev/<project>/ap-<platform>-<organization>/<repository name>` | the image without its tag |
| `port` | `8000` | what the container listens on |
| `health` | `/health` | asked after a deploy; empty skips it |
| `public` | `true` | anyone may call the service; `false` leaves access to IAM and skips the health request |
| `env` | | variables of every revision; what the platform hands the app wins |

The connect command takes two variables in front of `sh`: `REGION`, for the image repository, and `GITHUB_OWNER`, whose GitHub Actions may then push images without a key. With the second it prints the two variables the overlay's workflow reads.

| Binding | Grants | Limit |
|---------|--------|-------|
| `run.deploy` | `run.services.create`, `get`, `update`, `delete`, `setIamPolicy`; `run.revisions.get`, `list`; `run.operations.get` | the project, see below |
| Artifact Registry Reader | pull and read tags | the organization's repository |
| Service Account User | run a service as `ap-<platform>-<organization>-run-app` | that service account, which holds no role |
| Artifact Registry Writer, for GitHub | push images | the organization's repository |

Google does not evaluate IAM conditions on the name of a Cloud Run service, so `run.deploy` reaches every service of the project. Two organizations that must not touch each other's services need a project each. `setIamPolicy` is what Google asks to make a service public. Whoever may read Cloud Run services in the project reads the variables of their revisions.

The image repository refuses to move a tag that exists, so a published release keeps its image. GitHub Actions push only from a tag, and every repository of `GITHUB_OWNER` is trusted alike: any of them may publish a new tag of any image of the organization. If that owner is renamed or deleted on GitHub, run the command again with the new name, since someone else may register the old one.

Hostnames of the domains service are not bound: a service answers on its `run.app` url.

## Databases on gcp-cloud-sql

Each database is one Cloud SQL for PostgreSQL instance of the Enterprise edition, `ap-<platform>-<organization>-<app>-<scope>-<hash>`, in one zone, with 10 GB that grow on their own, daily backups and deletion protection. **Google bills it from the moment it is created.** Creation takes some minutes, during which the database reads as pending.

| Asked per database | Default | |
|---|---|---|
| access | public | public: an address on the internet, open to any source unless the platform names some; private: an address of a VPC network and no public one |
| `region` | `us-central1` | where it runs |
| `tier` | `db-f1-micro` | `db-f1-micro`, `db-g1-small` or `db-custom-<vCPUs>-<memory in MB>` |
| `network` | `default` | private only: a network whose private services access is already set up; the platform does not set it up |

A public database opened to any source before its app had a fixed address is closed to the app's addresses after the next deploy that ships every target of the scope. Networks added by hand in Google Cloud stay. A later change of fixed addresses does not change it.

Both kinds refuse a connection without TLS. A public one is guarded by TLS and its 40-character password alone, and a private one is reached only by what runs in the network, which a `gcp/cloud-run` service does not.

`DATABASE_URL` names the user and the database `postgres`, which every instance is born with. Making others takes permissions Google cannot limit to the organization's instances.

Deleting a database turns its protection off and deletes the instance after a final backup, which Google keeps for 30 days. An instance that failed cannot be backed up, so it is left for you to delete.

| Role | Permissions | Limit |
|------|-------------|-------|
| `sql.instances` | `cloudsql.instances.create`, `get`, `update`, `delete`; `cloudsql.backupRuns.create` for the final backup | instances whose name starts with `ap-<platform>-<organization>-` |

**Test** acts as the service account and reads an instance that does not exist; it creates nothing.

## Domains on gcp-dns

The platform lists the project's public zones, reads their records, and creates, replaces and deletes `A`, `AAAA`, `CNAME` and `TXT` records. Writing a record replaces every value of that name and type. Zones private to a network are not shown, a record answered by a routing policy is not changed, and no domain is sold: buy it at a registrar and point it at the zone's name servers.

| Role | Permissions | Limit |
|------|-------------|-------|
| `dns.zones` | `dns.managedZones.list`; `dns.resourceRecordSets.list`; `dns.changes.create` | the project: it reads every zone, and changes nothing without the role below |
| `dns.records` | `dns.resourceRecordSets.create`, `get`, `update`, `delete` | `A`, `AAAA`, `CNAME` and `TXT` records of the zones in `ZONES` |

Put `ZONES=<zone name>,<zone name>` in front of the command's `sh` to name the zones the organization may write to, up to 8, by their Cloud DNS names. Without it the organization writes to every zone of the project. Running the command again replaces the list, so repeat `ZONES` every time.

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
  cloud_run/       gcp/cloud-run target, services, traffic, checks, plugin, overlays/
  cloud_sql/       gcp-cloud-sql provider, instances, settings, state, naming
  cloud_dns/       gcp-dns provider, zones, names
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
