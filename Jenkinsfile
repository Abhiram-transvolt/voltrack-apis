// Jenkinsfile - voltrack-apis (FastAPI, ECS Fargate)
//
// Rewritten for the AWS migration: single container on the shared ECS
// cluster, deployed via CloudFormation (cloudformation/voltrack-apis-service.yaml).
// Config comes from Secrets Manager via native ECS `secrets:` injection at
// the task-definition level (SecretArn param) - no S3, no helm, no
// kubeconfig, no env-file credentials. Old helm/*.yaml + release.sh are
// dead, left in place for reference only.
//
// Branch -> env: development -> dev, uat -> uat, production -> prod.

pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
    }

    environment {
        AWS_REGION_NAME = 'ap-south-1'
        ECR_REPO        = '654654496534.dkr.ecr.ap-south-1.amazonaws.com/voltrack-apis'
        STACK_PREFIX    = 'voltrack-apis'
        CLUSTER         = 'bfi-shared-cluster'
        TEMPLATE        = 'cloudformation/voltrack-apis-service.yaml'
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

                    // Task sizing lives here, not on the stack - every deploy
                    // enforces these values instead of drifting from whatever
                    // was last set by hand.
                    def cpuMap = [dev: '1024', uat: '1024', prod: '4096']
                    def memMap = [dev: '2048', uat: '2048', prod: '8192']
                    env.TASK_CPU = cpuMap[env.DEPLOY_ENV]
                    env.TASK_MEMORY = memMap[env.DEPLOY_ENV]

                    env.STACK_NAME = "${STACK_PREFIX}-${env.DEPLOY_ENV}-service"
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

        stage('DB Migrations') {
            steps {
                withCredentials([
                    [$class: 'AmazonWebServicesCredentialsBinding', credentialsId: 'service_datateam', accessKeyVariable: 'AWS_ACCESS_KEY_ID', secretKeyVariable: 'AWS_SECRET_ACCESS_KEY']
                ]) {
                    sh '''
                        set -euo pipefail
                        export AWS_DEFAULT_REGION="$AWS_REGION_NAME"

                        set +x
                        SECRET=$(aws secretsmanager get-secret-value \
                          --secret-id "voltrack-apis-${DEPLOY_ENV}-config" \
                          --query SecretString --output text)

                        export VOLTRACK_PROD_DB_URL=$(echo "$SECRET" | python3 -c \
                          "import sys,json; print(json.load(sys.stdin)['VOLTRACK_PROD_DB_URL'])")
                        export DJANGO_SECRET_KEY="migrations-only"
                        unset SECRET
                        set -x

                        python3 -m venv /tmp/voltrack-admin-venv
                        /tmp/voltrack-admin-venv/bin/pip install -q --upgrade pip
                        /tmp/voltrack-admin-venv/bin/pip install -q -r admin_panel/requirements.txt

                        /tmp/voltrack-admin-venv/bin/python admin_panel/manage.py migrate \
                          --database=voltrack --no-input

                        rm -rf /tmp/voltrack-admin-venv
                    '''
                }
            }
        }

        stage('Tester Sign-off') {
            when { anyOf { branch 'uat'; branch 'production' } }
            steps {
                slackSend(channel: 'D0BGGPYMDH6', color: 'warning',
                    message: "Tester sign-off needed: voltrack-apis #${env.BUILD_NUMBER} deploying to ${env.DEPLOY_ENV} (${env.GIT_SHA}). Review: ${env.BUILD_URL}console")
                slackSend(channel: 'C0AQ2V8NY85', color: 'warning',
                    message: "Tester sign-off needed: voltrack-apis #${env.BUILD_NUMBER} deploying to ${env.DEPLOY_ENV} (${env.GIT_SHA}). Review: ${env.BUILD_URL}console")
                script {
                    def approved
                    try {
                        timeout(time: 24, unit: 'HOURS') {
                            approved = input(
                                id: 'TesterSignoff',
                                message: "Confirm all test cases pass and quality OK for ${env.DEPLOY_ENV} deploy?",
                                submitter: 'shresth',
                                parameters: [booleanParam(defaultValue: false, name: 'Approved')]
                            )
                        }
                    } catch (err) {
                        slackSend(channel: 'D0BGGPYMDH6', color: 'danger',
                            message: "Tester sign-off timed out (24h) or was aborted for ${env.JOB_NAME} #${env.BUILD_NUMBER} - deploy cancelled.")
                        slackSend(channel: 'C0AQ2V8NY85', color: 'danger',
                            message: "Tester sign-off timed out (24h) or was aborted for ${env.JOB_NAME} #${env.BUILD_NUMBER} - deploy cancelled.")
                        error("Tester sign-off timed out or aborted - deploy cancelled.")
                    }
                    if (!approved) {
                        error("Tester sign-off rejected - aborting deploy.")
                    }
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
kv['TaskCpu'] = '${TASK_CPU}'
kv['TaskMemory'] = '${TASK_MEMORY}'
print(' '.join(f'{k}={v}' for k, v in kv.items()))
")

                        echo "Deploying with overrides: $OVERRIDES"
                        aws cloudformation deploy \
                          --region "$AWS_REGION_NAME" \
                          --stack-name "$STACK_NAME" \
                          --template-file "$TEMPLATE" \
                          --parameter-overrides $OVERRIDES \
                          --capabilities CAPABILITY_NAMED_IAM \
                          --tags team=bfi app=voltrack-apis env="$DEPLOY_ENV"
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
                    def hostMap = [dev: 'dev-voltrack-apis.transvolt.org', uat: 'uat-voltrack-apis.transvolt.org', prod: 'voltrack-apis.transvolt.org']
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
                slackSend(channel: 'C0C2L8WHDC1', color: 'good',
                    message: "voltrack-apis ${env.DEPLOY_ENV} #${env.BUILD_NUMBER} (${env.IMAGE_TAG}) - SUCCESS - ${env.BUILD_URL}")
                try {
                    withCredentials([string(credentialsId: 'slack-webhook', variable: 'SLACK_WEBHOOK_URL')]) {
                        sh '''
                            msg="voltrack-apis ${DEPLOY_ENV} #${BUILD_NUMBER} (${IMAGE_TAG}) - SUCCESS - ${BUILD_URL}"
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
                slackSend(channel: 'C0C2L8WHDC1', color: 'danger',
                    message: "voltrack-apis ${env.DEPLOY_ENV ?: 'unknown'} #${env.BUILD_NUMBER} - FAILED - ${env.BUILD_URL}")
                try {
                    withCredentials([string(credentialsId: 'slack-webhook', variable: 'SLACK_WEBHOOK_URL')]) {
                        sh '''
                            msg="voltrack-apis ${DEPLOY_ENV:-unknown} #${BUILD_NUMBER} - FAILED - ${BUILD_URL}"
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
