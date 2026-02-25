#!/bin/bash

set -e

#############################
# CONFIGURATION
#############################

ECR_REGION="ap-south-1"
ECR_ACCOUNT="654654496534"
ECR_REPO="voltrack-dashboard"

NAMESPACE="voltrack"
HELM_RELEASE="voltrack"
CHART_PATH="./voltrack-chart"

ENV_FILE="./voltrack/.env"
APP_SECRET_NAME="voltrack-env"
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
echo "Releasing Voltrack Dashboard $VERSION"
echo "Image: $IMAGE_URI"
echo "=============================================="

#############################
# STEP 1: Update App Environment Secret
#############################

echo "Updating application secret..."

kubectl create secret generic $APP_SECRET_NAME \
  --from-env-file=$ENV_FILE \
  -n $NAMESPACE \
  --dry-run=client -o yaml | kubectl apply -f -

echo "Application secret updated."

#############################
# STEP 2: Login to ECR (for Docker push)
#############################

echo "Logging into ECR for Docker..."

aws ecr get-login-password --region $ECR_REGION | \
docker login --username AWS --password-stdin \
$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com

#############################
# STEP 3: Build Docker Image
#############################

echo "Building Docker image..."

docker build -t $ECR_REPO:$VERSION . --no-cache

#############################
# STEP 4: Tag and Push Image
#############################

echo "Tagging and pushing image..."

docker tag $ECR_REPO:$VERSION $IMAGE_URI
docker push $IMAGE_URI

#############################
# STEP 5: Refresh Kubernetes ECR Secret (for image pull)
#############################

echo "Refreshing Kubernetes ECR secret..."

kubectl create secret docker-registry $ECR_SECRET_NAME \
  --docker-server=$ECR_ACCOUNT.dkr.ecr.$ECR_REGION.amazonaws.com \
  --docker-username=AWS \
  --docker-password=$(aws ecr get-login-password --region $ECR_REGION) \
  -n $NAMESPACE \
  --dry-run=client -o yaml | kubectl apply -f -

echo "ECR secret refreshed."

#############################
# STEP 6: Update Chart.yaml appVersion
#############################

echo "Updating Chart.yaml appVersion..."

sed -i "s/^appVersion:.*/appVersion: \"$VERSION\"/" \
$CHART_PATH/Chart.yaml

#############################
# STEP 7: Deploy with Helm
#############################

echo "Deploying with Helm..."

helm upgrade --install $HELM_RELEASE $CHART_PATH \
  --namespace $NAMESPACE \
  --create-namespace \
  --set image.tag=$VERSION

#############################
# STEP 8: Wait for Rollout
#############################

echo "Waiting for rollout..."

kubectl rollout status deployment/voltrack-dashboard -n $NAMESPACE
kubectl rollout status deployment/voltrack-worker -n $NAMESPACE
kubectl rollout status deployment/voltrack-beat -n $NAMESPACE

echo "=============================================="
echo "Deployment completed successfully."
echo "=============================================="

kubectl get pods -n $NAMESPACE