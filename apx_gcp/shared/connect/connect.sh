#!/bin/sh
set -eu

usage() {
  echo "usage: sh connect.sh <platform url> <organization> <service>" >&2
  echo "services: secrets" >&2
  echo "env: PROJECT_ID (default: the project gcloud points at)" >&2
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

case "$ISSUER" in https://?*) ;; *) fail "the platform url must start with https://" ;; esac
printf '%s' "$ORGANIZATION" | grep -Eq '^[a-z0-9][a-z0-9-]{0,62}$' || fail "not an organization slug: $ORGANIZATION"
case "$SERVICE" in secrets) ;; *) usage ;; esac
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
PROVIDER="org-$OWNER"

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

federation() {
  case "$(pools describe --format='value(state)' 2>/dev/null || true)" in
    '') pools create --display-name "Action Platform" --description "$HOST" ;;
    DELETED) pools undelete ;;
  esac

  verb=update-oidc

  case "$(providers describe --format='value(state)' 2>/dev/null || true)" in
    '') verb=create-oidc ;;
    DELETED) providers undelete ;;
  esac

  retry providers "$verb" --issuer-uri "$ISSUER" --description "$HOST > $ORGANIZATION" \
    --attribute-mapping "google.subject=assertion.sub,attribute.organization=assertion.organization" \
    --attribute-condition "assertion.organization == '$ORGANIZATION'"
}

account() {
  ACCOUNT="$STEM-$1@$PROJECT_ID.iam.gserviceaccount.com"

  gcloud iam service-accounts describe "$ACCOUNT" --project "$PROJECT_ID" >/dev/null 2>&1 \
    || gcloud iam service-accounts create "$STEM-$1" --project "$PROJECT_ID" \
      --display-name "Action Platform $1" --description "$HOST > $ORGANIZATION > $1"
}

trust() {
  retry gcloud iam service-accounts add-iam-policy-binding "$ACCOUNT" --project "$PROJECT_ID" \
    --role roles/iam.workloadIdentityUser --member "principal://iam.googleapis.com/$POOL_NAME/subject/$1"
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

"$SERVICE" >&2

echo "Paste this value on the platform:" >&2
echo "$PROJECT_ID/$NUMBER"
