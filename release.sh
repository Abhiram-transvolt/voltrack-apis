#!/bin/bash

set -euo pipefail

#############################
# CONFIGURATION
#############################

APP_NAME="voltrack-apis"
BASE_HELM_RELEASE="voltrack-api"

ECR_REGION="ap-south-1"
ECR_ACCOUNT="654654496534"
ECR_REPO="voltrack-apis"

CHART_PATH="./helm"

APP_SECRET_NAME="voltrack-api-env"
ECR_SECRET_NAME="ecr-secret"

# Override in CI with e.g. `KUBECTL=kubectl` (expects KUBECONFIG set).
KUBECTL="${KUBECTL:-microk8s kubectl}"

# Set to "true" to skip TLS secret creation (recommended if cert-manager manages TLS).
SKIP_TLS_SECRET="${SKIP_TLS_SECRET:-false}"

# Set to "false" to avoid mutating helm/Chart.yaml in CI.
UPDATE_CHART_APP_VERSION="${UPDATE_CHART_APP_VERSION:-true}"

#############################
# HELPERS
#############################

usage() {
  echo "Usage:"
  echo "./release.sh [--clean] <dev|uat|prod> vX.Y.Z"
  echo "./release.sh [--clean] vX.Y.Z"
  echo ""
  echo "Optional env vars:"
  echo "  KUBECTL=kubectl"
  echo "  ENV_FILE_PATH=/path/to/.env"
  echo "  SKIP_TLS_SECRET=true"
  echo "  UPDATE_CHART_APP_VERSION=false"
}

image_exists_in_ecr() {
  aws ecr describe-images \
    --region "$ECR_REGION" \
    --repository-name "$ECR_REPO" \
    --image-ids "imageTag=$VERSION" \
    >/dev/null 2>&1
}

#############################
# ARGUMENTS
#############################

CLEAN=false
ARGS=()

for arg in "$@"; do
  case "$arg" in
    --clean)
      CLEAN=true
      ;;
    *)
      ARGS+=("$arg")
      ;;
  esac
done

if [ "${#ARGS[@]}" -eq 1 ]; then
  ENVIRONMENT="prod"
  VERSION="${ARGS[0]}"
elif [ "${#ARGS[@]}" -eq 2 ]; then
  ENVIRONMENT="${ARGS[0]}"
  VERSION="${ARGS[1]}"
else
  usage
  exit 1
fi

#############################
# ENVIRONMENT CONFIG
#############################

case "$ENVIRONMENT" in

  dev)
    NAMESPACE="dev-voltrack-apis"
    VALUES_FILE="$CHART_PATH/values-dev.yaml"

    TLS_SECRET_NAME="voltrack-dev-tls"

    TLS_CERT_PATH="/etc/letsencrypt/live/dev-voltrack-apis.transvolt.org/fullchain.pem"

    TLS_KEY_PATH="/etc/letsencrypt/live/dev-voltrack-apis.transvolt.org/privkey.pem"
    ;;

  uat)
    NAMESPACE="uat-voltrack-apis"
    VALUES_FILE="$CHART_PATH/values-uat.yaml"

    TLS_SECRET_NAME="voltrack-uat-tls"

    TLS_CERT_PATH="/etc/letsencrypt/live/uat-voltrack-apis.transvolt.org/fullchain.pem"

    TLS_KEY_PATH="/etc/letsencrypt/live/uat-voltrack-apis.transvolt.org/privkey.pem"
    ;;

  prod)
    NAMESPACE="prod-voltrack-apis"
    VALUES_FILE="$CHART_PATH/values-prod.yaml"

    TLS_SECRET_NAME="voltrack-prod-tls"

    TLS_CERT_PATH="/etc/letsencrypt/live/voltrack-apis.transvolt.org/fullchain.pem"

    TLS_KEY_PATH="/etc/letsencrypt/live/voltrack-apis.transvolt.org/privkey.pem"
    ;;

  *)
    echo "Invalid environment"
    exit 1
    ;;

esac

ENV_FILE="./.env.$ENVIRONMENT"
if [ -n "${ENV_FILE_PATH:-}" ]; then
  ENV_FILE="$ENV_FILE_PATH"
fi

HELM_RELEASE="$ENVIRONMENT-$BASE_HELM_RELEASE"

IMAGE_URI="$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com/$ECR_REPO:$VERSION"

BUILD_IMAGE=false

#############################
# VALIDATIONS
#############################

if [ ! -f "$ENV_FILE" ]; then
  echo "Missing env file: $ENV_FILE"
  exit 1
fi

if [ ! -f "$VALUES_FILE" ]; then
  echo "Missing values file: $VALUES_FILE"
  exit 1
fi

#############################
# INFO
#############################

echo "=============================================="
echo "Application : $APP_NAME"
echo "Environment : $ENVIRONMENT"
echo "Namespace   : $NAMESPACE"
echo "Version     : $VERSION"
echo "Image URI   : $IMAGE_URI"
echo "Helm Chart  : $CHART_PATH"
echo "Values File : $VALUES_FILE"
echo "Env File    : $ENV_FILE"
echo "KUBECTL     : $KUBECTL"
echo "Clean       : $CLEAN"
echo "=============================================="

#############################
# CHECK IMAGE
#############################

echo "Checking ECR image..."

if image_exists_in_ecr; then
  if [ "$CLEAN" = true ]; then
    BUILD_IMAGE=true
  else
    echo "Image exists. Skipping build."
  fi
else
  BUILD_IMAGE=true
fi

#############################
# CLEAN
#############################

if [ "$CLEAN" = true ]; then

  echo "Cleaning previous deployment..."

  helm uninstall "$HELM_RELEASE" -n "$NAMESPACE" || true

  $KUBECTL delete namespace "$NAMESPACE" --ignore-not-found

  sleep 10
fi

#############################
# CREATE NAMESPACE
#############################

echo "Ensuring namespace exists..."

$KUBECTL create namespace "$NAMESPACE" \
  --dry-run=client -o yaml | $KUBECTL apply -f -

#############################
# APP SECRET
#############################

echo "Refreshing app secret..."

$KUBECTL delete secret "$APP_SECRET_NAME" \
  -n "$NAMESPACE" \
  --ignore-not-found

$KUBECTL create secret generic "$APP_SECRET_NAME" \
  --from-env-file="$ENV_FILE" \
  -n "$NAMESPACE"

#############################
# BUILD IMAGE
#############################

if [ "$BUILD_IMAGE" = true ]; then

  echo "Logging into ECR..."

  aws ecr get-login-password --region "$ECR_REGION" | \
  docker login \
    --username AWS \
    --password-stdin \
    "$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com"

  echo "Building Docker image..."

  docker build -t "$ECR_REPO:$VERSION" . --no-cache

  docker tag "$ECR_REPO:$VERSION" "$IMAGE_URI"

  echo "Pushing image..."

  docker push "$IMAGE_URI"

else
  echo "Using existing image."
fi

#############################
# ECR SECRET
#############################

echo "Refreshing ECR secret..."

$KUBECTL delete secret "$ECR_SECRET_NAME" \
  -n "$NAMESPACE" \
  --ignore-not-found

$KUBECTL create secret docker-registry "$ECR_SECRET_NAME" \
  --docker-server="$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com" \
  --docker-username=AWS \
  --docker-password="$(aws ecr get-login-password --region "$ECR_REGION")" \
  -n "$NAMESPACE"

#############################
# TLS SECRET
#############################

if [ "$SKIP_TLS_SECRET" = true ]; then
  echo "Skipping TLS secret refresh (SKIP_TLS_SECRET=true)."
else
  echo "Refreshing TLS secret..."

  $KUBECTL delete secret "$TLS_SECRET_NAME" \
    -n "$NAMESPACE" \
    --ignore-not-found

  # NOTE: some hosts restrict default letsencrypt paths to root, requiring
  # sudo to read them; on this host they're world-readable so we read them
  # directly (the CI user has no passwordless sudo).
  $KUBECTL create secret tls "$TLS_SECRET_NAME" \
    --cert="$TLS_CERT_PATH" \
    --key="$TLS_KEY_PATH" \
    -n "$NAMESPACE"

  echo "TLS secret refreshed."
fi

#############################
# UPDATE CHART VERSION
#############################

if [ "$UPDATE_CHART_APP_VERSION" = true ]; then
  sed -i "s/^appVersion:.*/appVersion: \"$VERSION\"/" \
    "$CHART_PATH/Chart.yaml"
else
  echo "Skipping Chart.yaml appVersion update (UPDATE_CHART_APP_VERSION=false)."
fi

#############################
# HELM DEPLOY
#############################

echo "Deploying Helm release..."

helm upgrade --install "$HELM_RELEASE" "$CHART_PATH" \
  --namespace "$NAMESPACE" \
  --create-namespace \
  -f "$CHART_PATH/values.yaml" \
  -f "$VALUES_FILE" \
  --set image.tag="$VERSION"

#############################
# RESTART
#############################

echo "Restarting deployment..."

$KUBECTL rollout restart deployment/"$APP_NAME" \
  -n "$NAMESPACE"

#############################
# WAIT
#############################

echo "Waiting for rollout..."

$KUBECTL rollout status deployment/"$APP_NAME" \
  -n "$NAMESPACE"

#############################
# VERIFY
#############################

echo "=============================================="
echo "Deployment completed"
echo "=============================================="

$KUBECTL get all -n "$NAMESPACE"

echo ""
echo "Ingress:"
$KUBECTL get ingress -n "$NAMESPACE"

echo ""
echo "TLS Secret:"
$KUBECTL get secret "$TLS_SECRET_NAME" -n "$NAMESPACE" || echo "TLS secret '$TLS_SECRET_NAME' not found in $NAMESPACE."
