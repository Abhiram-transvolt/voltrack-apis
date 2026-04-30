#!/bin/bash
set -euo pipefail

########################################
# INPUT VALIDATION
########################################
if [ -z "${1:-}" ] || [ -z "${2:-}" ]; then
  echo "Usage: ./release.sh <env> vX.Y.Z"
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
RELEASE_NAME="voltrack-$ENV"
SECRET_NAME="voltrack-env"

########################################
# ENV CONFIG
########################################
if [ "$ENV" == "dev" ]; then
  NAMESPACE="voltrack-dev"
  VALUES_FILE="helm/values-dev.yaml"
elif [ "$ENV" == "uat" ]; then
  NAMESPACE="voltrack-uat"
  VALUES_FILE="helm/values-uat.yaml"
elif [ "$ENV" == "prod" ]; then
  NAMESPACE="voltrack-prod"
  VALUES_FILE="helm/values-prod.yaml"
else
  echo "❌ Invalid env: $ENV"
  exit 1
fi

IMAGE_URI="$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com/$ECR_REPO:$VERSION"
ENV_FILE="./voltrack/.env.$ENV"

echo "=============================================="
echo "🚀 Deploying $ENV → $VERSION"
echo "Namespace: $NAMESPACE"
echo "Release: $RELEASE_NAME"
echo "Image: $IMAGE_URI"
echo "=============================================="

########################################
# CREATE NAMESPACE (if not exists)
########################################
kubectl get namespace "$NAMESPACE" >/dev/null 2>&1 || \
kubectl create namespace "$NAMESPACE"

########################################
# VALIDATE ENV FILE
########################################
if [ ! -f "$ENV_FILE" ]; then
  echo "❌ ENV file not found: $ENV_FILE"
  exit 1
fi

if ! grep -q "CAPTCHA_SECRET_KEY" "$ENV_FILE"; then
  echo "❌ Missing CAPTCHA_SECRET_KEY in $ENV_FILE"
  exit 1
fi

########################################
# HANDLE SECRET OWNERSHIP (CRITICAL FIX)
########################################
echo "🔍 Checking existing secret ownership..."

if kubectl get secret "$SECRET_NAME" -n "$NAMESPACE" >/dev/null 2>&1; then
  echo "⚠️ Secret exists. Checking ownership..."

  MANAGED_BY=$(kubectl get secret "$SECRET_NAME" -n "$NAMESPACE" -o jsonpath='{.metadata.labels.app\.kubernetes\.io/managed-by}' 2>/dev/null || echo "")

  if [ "$MANAGED_BY" != "Helm" ]; then
    echo "⚠️ Secret is NOT managed by Helm. Deleting to avoid conflict..."
    kubectl delete secret "$SECRET_NAME" -n "$NAMESPACE"
  else
    echo "✅ Secret already managed by Helm. All good."
  fi
else
  echo "✅ No existing secret. Helm will create it."
fi

########################################
# LOGIN TO ECR
########################################
echo "🔑 Logging into ECR..."

aws ecr get-login-password --region "$ECR_REGION" | \
docker login --username AWS --password-stdin \
"$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com"

########################################
# CHECK IF IMAGE EXISTS
########################################
echo "📦 Checking if image exists in ECR..."

EXISTS=$(aws ecr describe-images \
  --repository-name "$ECR_REPO" \
  --image-ids imageTag="$VERSION" \
  --region "$ECR_REGION" 2>/dev/null || echo "notfound")

if [[ "$EXISTS" == *"imageDigest"* ]]; then
  echo "✅ Image $VERSION already exists. Skipping build."
else
  echo "🏗️ Building image..."

  docker build -t "$ECR_REPO:$VERSION" .

  docker tag "$ECR_REPO:$VERSION" "$IMAGE_URI"
  docker push "$IMAGE_URI"
fi

########################################
# UPDATE K8S ECR SECRET
########################################
echo "🔄 Updating Kubernetes ECR secret..."

kubectl create secret docker-registry ecr-secret \
  --docker-server="$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com" \
  --docker-username=AWS \
  --docker-password="$(aws ecr get-login-password --region "$ECR_REGION")" \
  -n "$NAMESPACE" \
  --dry-run=client -o yaml | kubectl apply -f -

########################################
# DEPLOY WITH HELM
########################################
echo "🚢 Deploying via Helm..."

helm upgrade --install "$RELEASE_NAME" "$CHART_PATH" \
  --namespace "$NAMESPACE" \
  -f "$VALUES_FILE" \
  --set image.tag="$VERSION"

########################################
# ROLLOUT STATUS
########################################
echo "⏳ Waiting for rollout..."

kubectl rollout status deployment/voltrack-dashboard \
  -n "$NAMESPACE" \
  --timeout=300s

########################################
# DONE
########################################
echo "=============================================="
echo "✅ Deployment successful: $ENV → $VERSION"
echo "=============================================="

kubectl get pods -n "$NAMESPACE"