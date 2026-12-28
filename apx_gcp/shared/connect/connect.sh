#!/bin/sh
set -eu

usage() {
  echo "usage: sh connect.sh <platform url> <organization> <service>" >&2
  echo "services: secrets, run, dns, sql" >&2
  echo "env: PROJECT_ID (default: the project gcloud points at)" >&2
  echo "     for run, REGION of the image repository (default: us-central1)" >&2
  echo "     and GITHUB_OWNER, whose GitHub Actions may push images to it" >&2
  echo "     for dns, ZONES it may write to, comma separated names (default: all)" >&2
  exit 2
}

fail() {
  echo "$1" >&2
  exit 2
}

[ "$#" -eq 3 ] || usage

ISSUER="${1%/}"
ORGANIZATION="$2"
SERVICE="$3"
PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
GITHUB_OWNER="${GITHUB_OWNER:-}"
ZONES="${ZONES:-}"

case "$ISSUER" in https://?*) ;; *) fail "the platform url must start with https://" ;; esac
printf '%s' "$ORGANIZATION" | grep -Eq '^[a-z0-9][a-z0-9-]{0,62}$' || fail "not an organization slug: $ORGANIZATION"
case "$SERVICE" in secrets | run | dns | sql) ;; *) usage ;; esac
printf '%s' "${GITHUB_OWNER:-none}" | grep -Eq '^[A-Za-z0-9-]+$' || fail "not a GitHub owner: $GITHUB_OWNER"
printf '%s' "${ZONES:-none}" | grep -Eq '^[a-z0-9-]+(,[a-z0-9-]+){0,7}$' || fail "not up to 8 zone names: $ZONES"
[ -n "$PROJECT_ID" ] || fail "no project: run gcloud config set project <project id>, then this command again"

digest() {
  printf '%s' "$1" | { sha256sum 2>/dev/null || shasum -a 256; } | cut -c1-8
}

HOST="$(printf '%s' "${ISSUER#https://}" | tr 'A-Z' 'a-z')"
PLATFORM="$(digest "$HOST")"
OWNER="$(digest "$ORGANIZATION")"
STEM="ap-$PLATFORM-$OWNER"
NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
POOL="action-platform-$PLATFORM"
POOL_NAME="projects/$NUMBER/locations/global/workloadIdentityPools/$POOL"

retry() {
  attempt=1

  until "$@" >/dev/null; do
    [ "$attempt" -lt 10 ] || return 1
    attempt=$((attempt + 1))
    sleep "${PAUSE:-5}"
  done
}

apis() {
  gcloud services enable --project "$PROJECT_ID" iam.googleapis.com iamcredentials.googleapis.com \
    sts.googleapis.com cloudresourcemanager.googleapis.com "$@"
}

pools() {
  verb="$1"
  shift
  gcloud iam workload-identity-pools "$verb" "$POOL" --project "$PROJECT_ID" --location global "$@"
}

providers() {
  verb="$1"
  shift
  gcloud iam workload-identity-pools providers "$verb" "$PROVIDER" --project "$PROJECT_ID" --location global \
    --workload-identity-pool "$POOL" "$@"
}

provider() {
  PROVIDER="$1"
  verb=update-oidc

  case "$(providers describe --format='value(state)' 2>/dev/null || true)" in
    '') verb=create-oidc ;;
    DELETED) providers undelete ;;
  esac

  retry providers "$verb" --issuer-uri "$2" --description "$3" --attribute-mapping "$4" --attribute-condition "$5"
}

federation() {
  case "$(pools describe --format='value(state)' 2>/dev/null || true)" in
    '') pools create --display-name "Action Platform" --description "$HOST" ;;
    DELETED) pools undelete ;;
  esac

  provider "org-$OWNER" "$ISSUER" "$HOST > $ORGANIZATION" \
    "google.subject=assertion.sub,attribute.deploy=assertion.sub.startsWith('org:$ORGANIZATION:project:') ? '$ORGANIZATION' : '-'" \
    "assertion.organization == '$ORGANIZATION' && !has(assertion.actor)"
}

account() {
  ACCOUNT="$STEM-$1@$PROJECT_ID.iam.gserviceaccount.com"

  gcloud iam service-accounts describe "$ACCOUNT" --project "$PROJECT_ID" >/dev/null 2>&1 \
    || gcloud iam service-accounts create "$STEM-$1" --project "$PROJECT_ID" \
      --display-name "Action Platform $1" --description "$HOST > $ORGANIZATION > $1"
}

allow() {
  retry gcloud iam service-accounts add-iam-policy-binding "$1" --project "$PROJECT_ID" --role "$2" --member "$3"
}

trust() {
  allow "$ACCOUNT" roles/iam.workloadIdentityUser "principal://iam.googleapis.com/$POOL_NAME/subject/$1"
}

grant() {
  id="ap.$PLATFORM.$OWNER.$1"
  permissions="$2"
  condition="$3"

  case "$(gcloud iam roles describe "$id" --project "$PROJECT_ID" --format='value[separator=","](name,deleted)' 2>/dev/null || true)" in
    '') verb=create ;;
    *,True)
      gcloud iam roles undelete "$id" --project "$PROJECT_ID" >/dev/null
      verb=update
      ;;
    *) verb=update ;;
  esac

  gcloud iam roles "$verb" "$id" --project "$PROJECT_ID" --title "Action Platform $1" \
    --description "$HOST > $ORGANIZATION > $1" --permissions "$permissions" --stage GA --quiet >/dev/null

  retry gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$ACCOUNT" \
    --role "projects/$PROJECT_ID/roles/$id" --condition "$condition"
}

revoke() {
  said="$(gcloud projects remove-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$ACCOUNT" \
    --role "projects/$PROJECT_ID/roles/ap.$PLATFORM.$OWNER.$1" --all --quiet 2>&1)" && return 0

  case "$said" in
    *"role not found"*) ;;
    *) fail "$said" ;;
  esac
}

secrets() {
  apis secretmanager.googleapis.com
  federation
  account secrets
  trust "org:$ORGANIZATION:platform:secrets"
  grant secrets.index secretmanager.secrets.create,secretmanager.secrets.list None
  grant secrets.values \
    secretmanager.secrets.get,secretmanager.secrets.delete,secretmanager.versions.access,secretmanager.versions.add,secretmanager.versions.destroy,secretmanager.versions.get,secretmanager.versions.list \
    "title=$STEM,expression=resource.name.startsWith(\"projects/$NUMBER/secrets/$STEM-\")"
}

images() {
  gcloud artifacts repositories describe "$STEM" --project "$PROJECT_ID" --location "$REGION" >/dev/null 2>&1 \
    || gcloud artifacts repositories create "$STEM" --project "$PROJECT_ID" --location "$REGION" \
      --repository-format docker --immutable-tags --description "$HOST > $ORGANIZATION > run"

  retry gcloud artifacts repositories add-iam-policy-binding "$STEM" --project "$PROJECT_ID" --location "$REGION" \
    --role roles/artifactregistry.reader --member "serviceAccount:$ACCOUNT"

  [ -n "$GITHUB_OWNER" ] || return 0

  provider "github-$OWNER" https://token.actions.githubusercontent.com "$HOST > $ORGANIZATION > run > images" \
    "google.subject='github:' + assertion.repository,attribute.images='$ORGANIZATION'" \
    "assertion.repository_owner == '$GITHUB_OWNER' && assertion.ref_type == 'tag'"
  retry gcloud artifacts repositories add-iam-policy-binding "$STEM" --project "$PROJECT_ID" --location "$REGION" \
    --role roles/artifactregistry.writer \
    --member "principalSet://iam.googleapis.com/$POOL_NAME/attribute.images/$ORGANIZATION"

  echo
  echo "Variables for GitHub Actions, on the organization or on each repository:"
  echo "  GCP_WORKLOAD_IDENTITY_PROVIDER  $POOL_NAME/providers/github-$OWNER"
  echo "  GCP_IMAGES                      $REGION-docker.pkg.dev/$PROJECT_ID/$STEM"
  echo
}

run() {
  apis run.googleapis.com artifactregistry.googleapis.com
  federation
  account run-app
  runtime="$ACCOUNT"
  account run
  allow "$ACCOUNT" roles/iam.workloadIdentityUser \
    "principalSet://iam.googleapis.com/$POOL_NAME/attribute.deploy/$ORGANIZATION"
  allow "$runtime" roles/iam.serviceAccountUser "serviceAccount:$ACCOUNT"
  grant run.deploy \
    run.operations.get,run.revisions.get,run.revisions.list,run.services.create,run.services.delete,run.services.get,run.services.setIamPolicy,run.services.update \
    None
  images
}

dns() {
  apis dns.googleapis.com
  written="resource.type == 'dns.googleapis.com/ResourceRecordSet' && (resource.name.endsWith('/A') || resource.name.endsWith('/AAAA') || resource.name.endsWith('/CNAME') || resource.name.endsWith('/TXT'))"
  held=""

  [ -n "$ZONES" ] || echo "ZONES is empty: $ORGANIZATION may write to every zone of $PROJECT_ID"

  for zone in $(printf '%s' "$ZONES" | tr ',' ' '); do
    id="$(gcloud dns managed-zones describe "$zone" --project "$PROJECT_ID" --format='value(id)')"
    held="$held${held:+ || }resource.name.extract('/managedZones/{zone}/') == '$id'"
  done

  federation
  account dns
  trust "org:$ORGANIZATION:platform:domains"
  grant dns.zones dns.changes.create,dns.managedZones.list,dns.resourceRecordSets.list None
  revoke dns.records
  grant dns.records \
    dns.resourceRecordSets.create,dns.resourceRecordSets.delete,dns.resourceRecordSets.get,dns.resourceRecordSets.update \
    "title=$STEM,expression=$written${held:+ && ($held)}"
}

sql() {
  apis sqladmin.googleapis.com
  federation
  account sql
  trust "org:$ORGANIZATION:platform:databases"
  grant sql.instances \
    cloudsql.backupRuns.create,cloudsql.instances.create,cloudsql.instances.delete,cloudsql.instances.get,cloudsql.instances.update \
    "title=$STEM,expression=resource.name.startsWith('projects/$PROJECT_ID/instances/$STEM-')"
}

"$SERVICE" >&2

echo "Paste this value on the platform:" >&2
echo "$PROJECT_ID/$NUMBER"
