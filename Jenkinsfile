pipeline {

    agent any

    environment {

        VERSION = "build-${BUILD_NUMBER}"
        AWS_DEFAULT_REGION = "ap-south-1"

    }

    stages {

        stage('Checkout') {
            steps {
                checkout([
                    $class: 'GitSCM',
                    branches: scm.branches,
                    userRemoteConfigs: scm.userRemoteConfigs,
                    extensions: [
                        [$class: 'CloneOption', shallow: true, depth: 1, noTags: true]
                    ]
                ])
            }
        }

        stage('Determine Environment') {

            steps {

                script {

                    if (env.BRANCH_NAME == "development") {

                        env.DEPLOY_ENV = "dev"
                        env.ENV_CRED = "voltrack-env-dev"

                    }

                    else if (env.BRANCH_NAME == "uat") {

                        env.DEPLOY_ENV = "uat"
                        env.ENV_CRED = "voltrack-env-uat"

                    }

                    else if (env.BRANCH_NAME == "production") {

                        env.DEPLOY_ENV = "prod"
                        env.ENV_CRED = "voltrack-env-prod"

                    }

                    else {

                        error("Unsupported branch: ${env.BRANCH_NAME}")

                    }

                    echo "======================================"
                    echo "Branch Name       : ${env.BRANCH_NAME}"
                    echo "Deploy Environment: ${env.DEPLOY_ENV}"
                    echo "Version           : ${VERSION}"
                    echo "======================================"

                }
            }
        }

        stage('Deploy') {

            steps {

                withCredentials([

                    file(
                        credentialsId: "${ENV_CRED}",
                        variable: 'ENV_FILE'
                    ),

                    string(
                        credentialsId: 'aws_access_key',
                        variable: 'AWS_ACCESS_KEY_ID'
                    ),

                    string(
                        credentialsId: 'aws_secret_key',
                        variable: 'AWS_SECRET_ACCESS_KEY'
                    ),

                    string(
                        credentialsId: 'aws_region',
                        variable: 'AWS_REGION'
                    ),

                    string(
                        credentialsId: 'aws_id',
                        variable: 'AWS_ID'
                    )

                ]) {

                    sh '''

                    set -e

                    echo "======================================"
                    echo "Preparing Environment File"
                    echo "======================================"

                    mkdir -p helm/env

                    cp "$ENV_FILE" helm/env/.env.${DEPLOY_ENV}

                    chmod 600 helm/env/.env.${DEPLOY_ENV}

                    ls -la helm/env/

                    echo "======================================"
                    echo "Verifying AWS Access"
                    echo "======================================"

                    aws sts get-caller-identity

                    echo "======================================"
                    echo "Starting Deployment"
                    echo "======================================"

                    chmod +x release.sh

                    ./release.sh \
                      ${DEPLOY_ENV} \
                      ${VERSION}

                    '''
                }
            }
        }
    }

    post {

        success {

            echo '======================================'
            echo 'Deployment completed successfully.'
            echo '======================================'

        }

        failure {

            echo '======================================'
            echo 'Deployment failed.'
            echo '======================================'

        }

        always {

            cleanWs()

        }
    }
}