#!/bin/bash

set -euo pipefail

#############################
# CONFIGURATION
#############################

ECR_REGION="ap-south-1"
ECR_ACCOUNT="654654496534"
ECR_REPO="voltrack-dashboard"

NAMESPACE="voltrack"
HELM_RELEASE="voltrack"
CHART_PATH="./helm"

ENV_FILE="./voltrack/.env"
APP_SECRET_NAME="voltrack-env"
ECR_SECRET_NAME="ecr-secret"

SERVICE_PORT="8003"
DEPLOYMENT_NAME="voltrack-dashboard"

#############################
# INPUT VALIDATION
#############################

if [ -z "${1:-}" ]; then
  echo "Usage: ./release.sh <version> [--clean]"
  exit 1
fi

VERSION=$1
CLEAN=${2:-}

IMAGE_URI="$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com/$ECR_REPO:$VERSION"

echo "=============================================="
echo "🚀 Deploying voltrack-dashboard $VERSION"
echo "=============================================="

#############################
# STEP 0: CLEAN (OPTIONAL)
#############################

if [ "$CLEAN" == "--clean" ]; then
  echo "🧨 Cleaning previous deployment..."

  helm uninstall $HELM_RELEASE -n $NAMESPACE || true

  kubectl delete secret $APP_SECRET_NAME -n $NAMESPACE --ignore-not-found
  kubectl delete secret $ECR_SECRET_NAME -n $NAMESPACE --ignore-not-found

  echo "⏳ Waiting for cleanup..."
  sleep 10
fi

#############################
# STEP 1: ENSURE NAMESPACE
#############################

kubectl get ns $NAMESPACE >/dev/null 2>&1 || kubectl create ns $NAMESPACE

#############################
# STEP 2: SAFE APP SECRET (FIXED)
#############################

echo "🔐 Creating / updating app secret (safe mode)..."

kubectl delete secret $APP_SECRET_NAME -n $NAMESPACE --ignore-not-found

kubectl create secret generic $APP_SECRET_NAME \
  --from-env-file=$ENV_FILE \
  -n $NAMESPACE

kubectl patch secret $APP_SECRET_NAME -n $NAMESPACE --type merge -p "
metadata:
  labels:
    app.kubernetes.io/managed-by: Helm
  annotations:
    meta.helm.sh/release-name: $HELM_RELEASE
    meta.helm.sh/release-namespace: $NAMESPACE
"

echo "✅ Secret is Helm-compatible"

#############################
# STEP 3: ECR LOGIN
#############################

echo "🔑 Logging into ECR..."

aws ecr get-login-password --region $ECR_REGION | \
docker login --username AWS --password-stdin \
$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com

#############################
# STEP 4: BUILD IMAGE
#############################

echo "🔨 Building Docker image..."

docker build -t $ECR_REPO:$VERSION .

#############################
# STEP 5: PUSH IMAGE
#############################

echo "📤 Pushing image..."

docker tag $ECR_REPO:$VERSION $IMAGE_URI
docker push $IMAGE_URI

#############################
# STEP 6: REFRESH ECR SECRET
#############################

echo "🔄 Updating ECR secret..."

kubectl create secret docker-registry $ECR_SECRET_NAME \
  --docker-server=$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com \
  --docker-username=AWS \
  --docker-password=$(aws ecr get-login-password --region $ECR_REGION) \
  -n $NAMESPACE \
  --dry-run=client -o yaml | kubectl apply -f -

#############################
# STEP 7: UPDATE CHART VERSION
#############################

echo "📝 Updating Chart version..."

sed -i "s/^appVersion:.*/appVersion: \"$VERSION\"/" \
$CHART_PATH/Chart.yaml

#############################
# STEP 8: HELM DEPLOY
#############################

echo "🚀 Deploying via Helm..."

helm upgrade --install $HELM_RELEASE $CHART_PATH \
  --namespace $NAMESPACE \
  --create-namespace \
  --set image.tag=$VERSION \
  --set image.pullPolicy=Always

#############################
# STEP 9: ROLLOUT CHECK
#############################

echo "⏳ Waiting for rollout..."

kubectl rollout status deployment/$DEPLOYMENT_NAME \
  -n $NAMESPACE --timeout=180s

echo "✅ Rollout successful."

#############################
# STEP 10: POD STATUS
#############################

echo "📦 Pods:"
kubectl get pods -n $NAMESPACE -o wide

#############################
# STEP 11: HEALTH CHECK
#############################

echo "🔍 Running health check..."

POD=$(kubectl get pods -n $NAMESPACE \
  -l app=voltrack-dashboard \
  -o jsonpath="{.items[0].metadata.name}" 2>/dev/null || true)

if [ -z "$POD" ]; then
  echo "⚠️ No dashboard pod found for health check"
else
  kubectl exec -n $NAMESPACE $POD -- \
  curl -s -o /dev/null -w "⏱ Response Time: %{time_total}s\n" \
  http://localhost:$SERVICE_PORT/health || echo "⚠️ Health check failed"
fi

#############################
# DONE
#############################

echo "=============================================="
echo "🎉 voltrack-dashboard deployment completed"
echo "=============================================="