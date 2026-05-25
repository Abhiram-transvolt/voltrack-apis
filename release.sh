#!/bin/bash
set -euo pipefail

########################################
# INPUT VALIDATION
########################################
if [ -z "${1:-}" ] || [ -z "${2:-}" ]; then
  echo "Usage: ./release.sh <dev|uat|prod> <version>"
  exit 1
fi

ENV=$1
VERSION=$2

########################################
# CONFIG
########################################
ECR_REGION="ap-south-1"
ECR_ACCOUNT="654654496534"
ECR_REPO="voltrack-dashboard"

CHART_PATH="./helm"

SECRET_NAME="voltrack-env"
TLS_SECRET_NAME="voltrack-tls"

########################################
# ENVIRONMENT CONFIG
########################################
if [ "$ENV" == "dev" ]; then

  NAMESPACE="dev-voltrack"
  RELEASE_NAME="dev-voltrack"
  VALUES_FILE="helm/values-dev.yaml"
  DOMAIN="dev-voltrack.transvolt.org"
  ROLLOUT_TIMEOUT="300s"

elif [ "$ENV" == "uat" ]; then

  NAMESPACE="uat-voltrack"
  RELEASE_NAME="uat-voltrack"
  VALUES_FILE="helm/values-uat.yaml"
  DOMAIN="uat-voltrack.transvolt.org"
  ROLLOUT_TIMEOUT="600s"

elif [ "$ENV" == "prod" ]; then

  NAMESPACE="prod-voltrack"
  RELEASE_NAME="prod-voltrack"
  VALUES_FILE="helm/values-prod.yaml"
  DOMAIN="voltrack.transvolt.org"
  ROLLOUT_TIMEOUT="900s"

else

  echo "❌ Invalid environment: $ENV"
  exit 1

fi

########################################
# PATHS
########################################
IMAGE_URI="$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com/$ECR_REPO:$VERSION"

ENV_FILE="./helm/env/.env.$ENV"

TLS_CERT="/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
TLS_KEY="/etc/letsencrypt/live/$DOMAIN/privkey.pem"

########################################
# INFO
########################################
echo "======================================================"
echo "🚀 Starting Deployment"
echo "======================================================"
echo "Environment : $ENV"
echo "Namespace   : $NAMESPACE"
echo "Release     : $RELEASE_NAME"
echo "Version     : $VERSION"
echo "Image URI   : $IMAGE_URI"
echo "ENV File    : $ENV_FILE"
echo "Domain      : $DOMAIN"
echo "======================================================"

########################################
# CREATE NAMESPACE
########################################
if ! kubectl get namespace "$NAMESPACE" >/dev/null 2>&1; then

  echo "📦 Creating namespace..."
  kubectl create namespace "$NAMESPACE"

fi

########################################
# VALIDATE ENV FILE
########################################
if [ ! -f "$ENV_FILE" ]; then

  echo "❌ ENV file missing: $ENV_FILE"
  exit 1

fi

########################################
# VALIDATE TLS FILES
########################################
if [ ! -f "$TLS_CERT" ]; then

  echo "❌ TLS cert missing: $TLS_CERT"
  exit 1

fi

if [ ! -f "$TLS_KEY" ]; then

  echo "❌ TLS key missing: $TLS_KEY"
  exit 1

fi

########################################
# LOGIN TO AWS ECR
########################################
echo "🔑 Logging into AWS ECR..."

aws ecr get-login-password --region "$ECR_REGION" | \
docker login \
  --username AWS \
  --password-stdin \
  "$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com"

########################################
# CHECK IMAGE
########################################
echo "🔍 Checking if image exists..."

EXISTS=$(aws ecr describe-images \
  --repository-name "$ECR_REPO" \
  --image-ids imageTag="$VERSION" \
  --region "$ECR_REGION" 2>/dev/null || echo "notfound")

if [[ "$EXISTS" == *"imageDigest"* ]]; then

  echo "✅ Image already exists"

else

  echo "🏗️ Building image..."

  docker build -t "$ECR_REPO:$VERSION" .

  docker tag \
    "$ECR_REPO:$VERSION" \
    "$IMAGE_URI"

  echo "📤 Pushing image..."

  docker push "$IMAGE_URI"

fi

########################################
# UPDATE ECR SECRET
########################################
echo "🔄 Updating ECR secret..."

kubectl create secret docker-registry ecr-secret \
  --docker-server="$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com" \
  --docker-username=AWS \
  --docker-password="$(aws ecr get-login-password --region "$ECR_REGION")" \
  -n "$NAMESPACE" \
  --dry-run=client -o yaml | kubectl apply -f -

########################################
# DELETE OLD ENV SECRET
########################################
echo "🧹 Removing old application secret..."

kubectl delete secret "$SECRET_NAME" \
  -n "$NAMESPACE" \
  --ignore-not-found=true || true

sleep 3

########################################
# CREATE NEW ENV SECRET
########################################
echo "🔐 Creating application secret..."

kubectl create secret generic "$SECRET_NAME" \
  --from-env-file="$ENV_FILE" \
  -n "$NAMESPACE"

########################################
# VERIFY ENV SECRET
########################################
echo "🔍 Verifying application secret..."

kubectl get secret "$SECRET_NAME" -n "$NAMESPACE"

echo "⏳ Waiting for Kubernetes secret propagation..."
sleep 15

########################################
# DELETE FAILED/OLD DASHBOARD PODS
########################################
echo "🧹 Cleaning old dashboard pods..."

kubectl delete pod \
  -n "$NAMESPACE" \
  -l app="$RELEASE_NAME-dashboard" \
  --ignore-not-found=true || true

sleep 10

########################################
# UPDATE TLS SECRET
########################################
echo "🔐 Updating TLS secret..."

kubectl create secret tls "$TLS_SECRET_NAME" \
  --cert="$TLS_CERT" \
  --key="$TLS_KEY" \
  -n "$NAMESPACE" \
  --dry-run=client -o yaml | kubectl apply -f -

########################################
# VERIFY TLS SECRET
########################################
echo "🔍 Verifying TLS secret..."

kubectl get secret "$TLS_SECRET_NAME" -n "$NAMESPACE"

echo "⏳ Waiting for TLS secret propagation..."
sleep 10

########################################
# HELM LINT
########################################
echo "🧪 Running Helm lint..."

helm lint "$CHART_PATH" \
  -f helm/values.yaml \
  -f "$VALUES_FILE"

########################################
# DEPLOY
########################################
echo "🚢 Deploying Helm release..."

helm upgrade --install "$RELEASE_NAME" "$CHART_PATH" \
  --namespace "$NAMESPACE" \
  --create-namespace \
  -f helm/values.yaml \
  -f "$VALUES_FILE" \
  --set-string image.tag="$VERSION" \
  --wait \
  --timeout "$ROLLOUT_TIMEOUT"

########################################
# DETECT DEPLOYMENT NAME
########################################
echo "🔍 Detecting deployment name..."

DEPLOYMENT_NAME=$(kubectl get deployments -n "$NAMESPACE" \
  --no-headers \
  -o custom-columns=":metadata.name" | \
  grep -v "^redis$" | \
  grep -v "^static-server$" | \
  head -n 1)

if [ -z "$DEPLOYMENT_NAME" ]; then

  echo "❌ Deployment not found"
  kubectl get deployments -n "$NAMESPACE"
  exit 1

fi

echo "✅ Deployment detected: $DEPLOYMENT_NAME"

########################################
# RESTART DEPLOYMENT
########################################
echo "🔄 Restarting deployment..."

kubectl rollout restart deployment/"$DEPLOYMENT_NAME" \
  -n "$NAMESPACE"

sleep 10

########################################
# WAIT FOR ROLLOUT
########################################
echo "⏳ Waiting for rollout..."

kubectl rollout status deployment/"$DEPLOYMENT_NAME" \
  -n "$NAMESPACE" \
  --timeout="$ROLLOUT_TIMEOUT"

########################################
# CLEAN FAILED PODS
########################################
echo "🧹 Cleaning failed pods..."

kubectl delete pod \
  --field-selector=status.phase=Failed \
  -n "$NAMESPACE" \
  --ignore-not-found=true || true

########################################
# STATUS
########################################
echo ""
echo "📦 Pods"
kubectl get pods -n "$NAMESPACE" -o wide

echo ""
echo "🌐 Services"
kubectl get svc -n "$NAMESPACE"

echo ""
echo "🚪 Ingress"
kubectl get ingress -n "$NAMESPACE"

########################################
# SUCCESS
########################################
echo ""
echo "======================================================"
echo "✅ Deployment Successful"
echo "======================================================"

echo ""
echo "🌍 Application URL"
echo "https://$DOMAIN"

echo "======================================================"