// Jenkinsfile - voltrack Dashboard (Django, ECS Fargate)
//
// Rewritten for the AWS migration: this app no longer runs on microk8s, it's
// 5 containers (dashboard/celery-worker/celery-beat/sqs-poller/redis) on the
// shared ECS cluster, deployed via CloudFormation
// (cloudformation/voltrack-dashboard-service.yaml). Config comes from
// Secrets Manager directly (app code fetches it at boot, see settings.py) -
// no S3, no helm, no kubeconfig. Old helm/*.yaml + release.sh are dead,
// left in place for reference only.
//
// Branch -> env: development -> dev, uat -> uat, production -> prod.

pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        // Build retention: keep builds for at most 7 days and at most 5 builds
        // (applied per branch job in the Multibranch Pipeline).
        buildDiscarder(logRotator(
            daysToKeepStr: '7',
            numToKeepStr: '5'
        ))
    }

    environment {
        AWS_REGION_NAME = 'ap-south-1'
        ECR_REPO        = '654654496534.dkr.ecr.ap-south-1.amazonaws.com/voltrack-dashboard'
        STACK_PREFIX    = 'voltrack-dashboard'
        CLUSTER         = 'bfi-shared-cluster'
        TEMPLATE        = 'cloudformation/voltrack-dashboard-service.yaml'
    }

    stages {

        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.GIT_SHA = sh(script: 'git rev-parse --short HEAD', returnStdout: true).trim()
                }
            }
        }

        stage('Resolve Environment') {
            steps {
                script {
                    if (env.BRANCH_NAME == 'development') {
                        env.DEPLOY_ENV = 'dev'
                    } else if (env.BRANCH_NAME == 'uat') {
                        env.DEPLOY_ENV = 'uat'
                    } else if (env.BRANCH_NAME == 'production') {
                        env.DEPLOY_ENV = 'prod'
                    } else {
                        error("Unsupported branch: ${env.BRANCH_NAME}")
                    }
                    env.STACK_NAME = "${STACK_PREFIX}-${env.DEPLOY_ENV}"
                    env.SERVICE_NAME = "${STACK_PREFIX}-${env.DEPLOY_ENV}-service"
                    env.IMAGE_TAG = "build-${env.BUILD_NUMBER}-${env.GIT_SHA}"

                    echo "Branch: ${env.BRANCH_NAME} -> env: ${env.DEPLOY_ENV}"
                    echo "Stack: ${env.STACK_NAME}"
                    echo "Image tag: ${env.IMAGE_TAG}"
                }
            }
        }

        stage('Build & Push Image') {
            steps {
                withCredentials([
                    [$class: 'AmazonWebServicesCredentialsBinding', credentialsId: 'service_datateam', accessKeyVariable: 'AWS_ACCESS_KEY_ID', secretKeyVariable: 'AWS_SECRET_ACCESS_KEY']
                ]) {
                    sh '''
                        set -euo pipefail
                        export AWS_DEFAULT_REGION="$AWS_REGION_NAME"

                        aws ecr get-login-password --region "$AWS_REGION_NAME" \
                          | docker login --username AWS --password-stdin "${ECR_REPO%/*}"

                        docker build -t "${ECR_REPO}:${IMAGE_TAG}" .
                        docker push "${ECR_REPO}:${IMAGE_TAG}"
                    '''
                }
            }
        }

        stage('Deploy (CloudFormation)') {
            steps {
                withCredentials([
                    [$class: 'AmazonWebServicesCredentialsBinding', credentialsId: 'service_datateam', accessKeyVariable: 'AWS_ACCESS_KEY_ID', secretKeyVariable: 'AWS_SECRET_ACCESS_KEY']
                ]) {
                    sh '''
                        set -euo pipefail
                        export AWS_DEFAULT_REGION="$AWS_REGION_NAME"

                        echo "Reading current stack parameters for $STACK_NAME ..."
                        PARAMS_JSON=$(aws cloudformation describe-stacks \
                          --region "$AWS_REGION_NAME" \
                          --stack-name "$STACK_NAME" \
                          --query 'Stacks[0].Parameters' --output json)

                        # Reuse every current parameter as-is, override only ImageTag.
                        # Piped via stdin (not embedded as a literal) - avoids any
                        # quote-nesting issues with this being inside a Groovy triple-quoted block.
                        OVERRIDES=$(echo "$PARAMS_JSON" | python3 -c "
import json, sys
params = json.load(sys.stdin)
kv = {p['ParameterKey']: p['ParameterValue'] for p in params}
kv['ImageTag'] = '${IMAGE_TAG}'
print(' '.join(f'{k}={v}' for k, v in kv.items()))
")

                        echo "Deploying with overrides: $OVERRIDES"
                        aws cloudformation deploy \
                          --region "$AWS_REGION_NAME" \
                          --stack-name "$STACK_NAME" \
                          --template-file "$TEMPLATE" \
                          --parameter-overrides $OVERRIDES \
                          --capabilities CAPABILITY_NAMED_IAM \
                          --tags team=bfi app=voltrack-dashboard env="$DEPLOY_ENV"
                    '''
                }
            }
        }

        // Runs manage.py migrate as a one-off Fargate task before the rolling
        // deploy finishes, so new containers never come up against a schema
        // their code expects but the DB doesn't have yet. Added after
        // 2026-09-02's incident: migrations 0019-0022 (tear sheet / live
        // fleet alerts pages) shipped to dev/uat/prod with no step anywhere
        // in this pipeline to actually run them, so the sidebar links and
        // their RBAC page grants silently never appeared on any environment
        // until someone noticed and ran `migrate` by hand.
        //
        // Migrates every app, not just `dashboard`: `migrate dashboard` only
        // applies dashboard's migrations and their dependencies, so new
        // migrations in battery/email_service/reports/vehicle were skipped.
        //
        // The CloudFormation deploy above already points the ECS service at
        // this build's task definition revision, so `--task-definition
        // "$STACK_NAME"` (bare family name, no revision) resolves to exactly
        // that revision here - this task runs the new image's migrations
        // before "Wait for ECS Stable" lets any request reach it.
        //
        // launch-type FARGATE (not the service's FARGATE_SPOT): a one-shot
        // migration should not be interrupted by a spot reclaim mid-run.
        stage('Run Migrations') {
            steps {
                withCredentials([
                    [$class: 'AmazonWebServicesCredentialsBinding', credentialsId: 'service_datateam', accessKeyVariable: 'AWS_ACCESS_KEY_ID', secretKeyVariable: 'AWS_SECRET_ACCESS_KEY']
                ]) {
                    sh '''
                        set -euo pipefail
                        export AWS_DEFAULT_REGION="$AWS_REGION_NAME"

                        echo "Reading network config for $SERVICE_NAME ..."
                        NET_CONF=$(aws ecs describe-services \
                          --cluster "$CLUSTER" --services "$SERVICE_NAME" \
                          --query 'services[0].networkConfiguration.awsvpcConfiguration' --output json)
                        SUBNETS=$(echo "$NET_CONF" | python3 -c "import json,sys; print(','.join(json.load(sys.stdin)['subnets']))")
                        SGS=$(echo "$NET_CONF" | python3 -c "import json,sys; print(','.join(json.load(sys.stdin)['securityGroups']))")

                        echo "Running 'manage.py migrate' on $STACK_NAME ($IMAGE_TAG) ..."
                        TASK_ARN=$(aws ecs run-task \
                          --cluster "$CLUSTER" \
                          --launch-type FARGATE \
                          --task-definition "$STACK_NAME" \
                          --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SGS],assignPublicIp=ENABLED}" \
                          --overrides '{"containerOverrides":[{"name":"dashboard","command":["python","manage.py","migrate"]}]}' \
                          --query 'tasks[0].taskArn' --output text)

                        echo "Migration task: $TASK_ARN"
                        aws ecs wait tasks-stopped --cluster "$CLUSTER" --tasks "$TASK_ARN"

                        EXIT_CODE=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$TASK_ARN" \
                          --query 'tasks[0].containers[?name==`dashboard`].exitCode | [0]' --output text)

                        echo "Migration task exit code: $EXIT_CODE"
                        if [ "$EXIT_CODE" != "0" ]; then
                            echo "Migration FAILED - see CloudWatch Logs group /ecs/${STACK_NAME} for the task's log stream."
                            echo "Deploy is NOT rolled back automatically; the previous task definition revision is still what was running before this build."
                            exit 1
                        fi
                        echo "Migrations applied."
                    '''
                }
            }
        }

        stage('Wait for ECS Stable') {
            steps {
                withCredentials([
                    [$class: 'AmazonWebServicesCredentialsBinding', credentialsId: 'service_datateam', accessKeyVariable: 'AWS_ACCESS_KEY_ID', secretKeyVariable: 'AWS_SECRET_ACCESS_KEY']
                ]) {
                    sh '''
                        set -euo pipefail
                        export AWS_DEFAULT_REGION="$AWS_REGION_NAME"

                        echo "Waiting for $SERVICE_NAME to stabilize on $CLUSTER ..."
                        aws ecs wait services-stable \
                          --region "$AWS_REGION_NAME" \
                          --cluster "$CLUSTER" \
                          --services "$SERVICE_NAME"
                    '''
                }
            }
        }

        stage('Health Check') {
            steps {
                script {
                    def hostMap = [dev: 'dev-voltrack.transvolt.org', uat: 'uat-voltrack.transvolt.org', prod: 'voltrack.transvolt.org']
                    env.HEALTH_HOST = hostMap[env.DEPLOY_ENV]
                }
                sh '''
                    set -euo pipefail
                    echo "Checking https://${HEALTH_HOST}/ ..."
                    code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 15 "https://${HEALTH_HOST}/")
                    echo "HTTP $code"
                    if [ "$code" -ge 500 ]; then
                        echo "Health check failed with $code"
                        exit 1
                    fi
                '''
            }
        }
    }

    post {
        success {
            script {
                // slack-webhook cred doesn't exist yet on this fresh Jenkins -
                // notify best-effort, never fail the build over it.
                try {
                    withCredentials([string(credentialsId: 'slack-webhook', variable: 'SLACK_WEBHOOK_URL')]) {
                        sh '''
                            msg="voltrack-dashboard ${DEPLOY_ENV} #${BUILD_NUMBER} (${IMAGE_TAG}) - SUCCESS - ${BUILD_URL}"
                            curl -fsS -X POST -H 'Content-type: application/json' \
                              --data "$(printf '{"text":"%s"}' "$msg")" "$SLACK_WEBHOOK_URL" >/dev/null || true
                        '''
                    }
                } catch (Exception e) {
                    echo "Slack notify skipped: ${e.message}"
                }
            }
        }
        failure {
            script {
                try {
                    withCredentials([string(credentialsId: 'slack-webhook', variable: 'SLACK_WEBHOOK_URL')]) {
                        sh '''
                            msg="voltrack-dashboard ${DEPLOY_ENV:-unknown} #${BUILD_NUMBER} - FAILED - ${BUILD_URL}"
                            curl -fsS -X POST -H 'Content-type: application/json' \
                              --data "$(printf '{"text":"%s"}' "$msg")" "$SLACK_WEBHOOK_URL" >/dev/null || true
                        '''
                    }
                } catch (Exception e) {
                    echo "Slack notify skipped: ${e.message}"
                }
            }
        }
        always {
            cleanWs()
        }
    }
}
