# Deploy: Google Cloud Run

Overlay `cloud/gcp/cloud-run`. {% if cookiecutter.ci == "github" %}The CI builds the image on every release and pushes it to Artifact Registry{% else %}Your {{ cookiecutter.ci }} pipeline builds the image on every release and pushes it to Artifact Registry; this overlay adds no pipeline for {{ cookiecutter.ci }}{% endif %}. The platform points the scope's Cloud Run service at that tag.

| | |
|---|---|
| Image | `<images>/<repository name>:<version>`, where `<images>` is the Artifact Registry repository the connect command made |
| Service | one per scope, named by the platform; the container listens on port 8000 |
| Identity | the platform's short-lived token, trusted through Workload Identity Federation; no key |

## Set up once

1. On the platform, open the Google Cloud Run connection and press **Connect Google Cloud**: it copies a command and opens Cloud Shell.
{% if cookiecutter.ci == "github" -%}
2. Paste the command with `GITHUB_OWNER=<your GitHub owner>` in front of its `sh`, so this owner's workflows may push images, and run it. Paste the last line it prints into the connection.
3. Set the two variables the command prints, `GCP_WORKLOAD_IDENTITY_PROVIDER` and `GCP_IMAGES`, on GitHub under Settings > Secrets and variables > Actions > Variables.
{%- else -%}
2. Paste the command and run it. Paste the last line it prints into the connection.
3. Have the pipeline build the `Dockerfile` for `linux/amd64` and push `<images>/<repository name>:<version>` (the tag without its `v`) on every release, with an identity that may write to that repository.
{%- endif %}
4. Set the app's deploy target to `gcp/cloud-run`.

The first deploy of a scope creates its service.

## Every release

1. Publish the release: {% if cookiecutter.ci == "github" %}the workflow{% else %}your pipeline{% endif %} pushes the image.
2. Deploy it to a scope. Readiness checks the token exchange, the permissions, the published image and the state of the service first.

A rollback sends every request back to the revision of an earlier release, without a build. Deleting a scope deletes its service.
