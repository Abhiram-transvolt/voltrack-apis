#!/bin/bash

set -e

# =====================================
# CONFIG
# =====================================

APP_NAME="voltrack-apis"              # Chart name
RELEASE_NAME="voltrack-api"          # MUST match existing Helm release
NAMESPACE="voltrack"
REGION="ap-south-1"
ACCOUNT_ID="654654496534"
ECR_REPO="$ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com/$APP_NAME"

# =====================================
# VERSION INPUT
# =====================================

read -p "Enter image version (e.g. v1.2.0): " VERSION

if [ -z "$VERSION" ]; then
  echo "❌ Version cannot be empty"
  exit 1
fi

IMAGE="$ECR_REPO:$VERSION"

echo "======================================"
echo "🚀 Releasing $APP_NAME"
echo "📦 Image: $IMAGE"
echo "🎯 Helm Release: $RELEASE_NAME"
echo "======================================"

# =====================================
# 1️⃣ Build Docker Image
# =====================================

echo "🔨 Building Docker image..."
docker build --no-cache -t $APP_NAME:$VERSION .

# =====================================
# 2️⃣ ECR Login
# =====================================

echo "🔐 Logging into AWS ECR..."
aws ecr get-login-password --region $REGION \
  | docker login --username AWS --password-stdin \
    $ACCOUNT_ID.dkr.ecr.$REGION.amazonaws.com

# =====================================
# 3️⃣ Tag Image
# =====================================

echo "🏷 Tagging image..."
docker tag $APP_NAME:$VERSION $IMAGE

# =====================================
# 4️⃣ Push Image
# =====================================

echo "📤 Pushing to ECR..."
docker push $IMAGE

# =====================================
# 5️⃣ Show Current Helm Releases
# =====================================

echo "📋 Existing Helm Releases:"
helm list -n $NAMESPACE


echo "🔐 Refreshing ECR Secret..."
PASSWORD=$(aws ecr get-login-password --region ap-south-1)

kubectl create secret docker-registry ecr-secret \
  --docker-server=654654496534.dkr.ecr.ap-south-1.amazonaws.com \
  --docker-username=AWS \
  --docker-password="$PASSWORD" \
  -n voltrack \
  --dry-run=client -o yaml | kubectl apply -f -

# =====================================
# 6️⃣ Helm Upgrade (Safe)
# =====================================

echo "⛵ Deploying with Helm..."

helm upgrade --install $RELEASE_NAME ./voltrack-apis \
  --namespace $NAMESPACE \
  --set image.tag=$VERSION \
  --wait \
  --timeout 120s

# =====================================
# 7️⃣ Rollout Check
# =====================================

echo "🔄 Checking rollout..."

kubectl rollout status deployment/$APP_NAME -n $NAMESPACE

# =====================================
# 8️⃣ Final Status
# =====================================

echo "======================================"
echo "✅ Deployment Successful!"
echo "======================================"

kubectl get pods -n $NAMESPACE
kubectl get svc -n $NAMESPACE | grep voltrack

