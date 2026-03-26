#!/bin/bash

set -e

#############################
# CONFIGURATION
#############################

APP_NAME="voltrack-apis"
HELM_RELEASE="voltrack-api"

ECR_REGION="ap-south-1"
ECR_ACCOUNT="654654496534"
ECR_REPO="voltrack-apis"

NAMESPACE="voltrack"

CHART_PATH="./helm"

ENV_FILE="./.env"
APP_SECRET_NAME="voltrack-api-env"
ECR_SECRET_NAME="ecr-secret"

#############################
# VALIDATE INPUT
#############################

if [ -z "$1" ]; then
  echo "Usage: ./release.sh vX.Y.Z"
  exit 1
fi

VERSION=$1
IMAGE_URI="$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com/$ECR_REPO:$VERSION"

echo "=============================================="
echo "🚀 Releasing $APP_NAME $VERSION"
echo "📦 Image: $IMAGE_URI"
echo "🎯 Helm Release: $HELM_RELEASE"
echo "=============================================="

#############################
# STEP 1: Recreate App Secret
#############################

echo "🔐 Recreating application secret..."

kubectl delete secret $APP_SECRET_NAME -n $NAMESPACE --ignore-not-found

kubectl create secret generic $APP_SECRET_NAME \
  --from-env-file=$ENV_FILE \
  -n $NAMESPACE

echo "✅ Application secret recreated."

#############################
# STEP 2: Login to ECR
#############################

echo "🔐 Logging into AWS ECR..."

aws ecr get-login-password --region $ECR_REGION | \
docker login --username AWS --password-stdin \
$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com

#############################
# STEP 3: Build Docker Image
#############################

echo "🔨 Building Docker image..."

docker build -t $ECR_REPO:$VERSION . --no-cache

#############################
# STEP 4: Tag and Push Image
#############################

echo "📤 Tagging and pushing image..."

docker tag $ECR_REPO:$VERSION $IMAGE_URI
docker push $IMAGE_URI

#############################
# STEP 5: Refresh Kubernetes ECR Secret
#############################

echo "🔑 Refreshing Kubernetes ECR secret..."

kubectl delete secret $ECR_SECRET_NAME -n $NAMESPACE --ignore-not-found

kubectl create secret docker-registry $ECR_SECRET_NAME \
  --docker-server=$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com \
  --docker-username=AWS \
  --docker-password=$(aws ecr get-login-password --region $ECR_REGION) \
  -n $NAMESPACE

echo "✅ ECR secret refreshed."

#############################
# STEP 6: Update Chart.yaml
#############################

echo "📝 Updating Chart.yaml appVersion..."

sed -i "s/^appVersion:.*/appVersion: \"$VERSION\"/" \
$CHART_PATH/Chart.yaml

#############################
# STEP 7: Deploy with Helm
#############################

echo "⛵ Deploying with Helm..."

helm upgrade --install $HELM_RELEASE $CHART_PATH \
  --namespace $NAMESPACE \
  --create-namespace \
  --set image.tag=$VERSION

#############################
# STEP 8: Restart Deployment
#############################

echo "🔄 Restarting deployment to refresh env..."

kubectl rollout restart deployment/$APP_NAME -n $NAMESPACE

#############################
# STEP 9: Wait for Rollout
#############################

echo "⏳ Waiting for rollout..."

kubectl rollout status deployment/$APP_NAME -n $NAMESPACE

echo "=============================================="
echo "✅ Deployment completed successfully."
echo "=============================================="

kubectl get pods -n $NAMESPACE