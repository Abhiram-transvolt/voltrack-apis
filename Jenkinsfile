pipeline {
  agent any

  options {
    timestamps()
    disableConcurrentBuilds()
  }

  parameters {
    booleanParam(name: 'CLEAN', defaultValue: false, description: 'If true, runs release.sh with --clean')
    choice(name: 'ENV_OVERRIDE', choices: ['', 'dev', 'uat', 'prod'], description: 'Optional: override env instead of branch mapping')
    string(name: 'VERSION_OVERRIDE', defaultValue: '', description: 'Optional: image tag/version (e.g. v1.2.3). Defaults to TAG_NAME or sha-<commit>.')
  }

  environment {
    // Existing Jenkins credential IDs you already have
    AWS_REGION_CRED_ID = 'aws_region'
    AWS_ACCESS_KEY_CRED_ID = 'aws_access_key'
    AWS_SECRET_KEY_CRED_ID = 'aws_secret_key'
    AWS_ACCOUNT_ID_CRED_ID = 'aws_id'

    KUBECONFIG_CREDS_ID = 'kubeconfig-voltrack-apis'

    // Env file credentials you already have
    ENVFILE_DEV_CREDS_ID = 'voltrack-apis-env-dev'
    ENVFILE_UAT_CREDS_ID = 'voltrack-apis-env-uat'
    ENVFILE_PROD_CREDS_ID = 'voltrack-apis-env-prod'

    // Optional notifications
    SLACK_WEBHOOK_CRED_ID = 'slack-webhook'
  }

  stages {
    stage('Checkout') {
      steps {
        checkout scm
      }
    }

    stage('Resolve deploy target') {
      steps {
        script {
          def branch = (env.BRANCH_NAME ?: '').trim()
          def overrideEnv = (params.ENV_OVERRIDE ?: '').trim()

          def deployEnv = ''
          if (overrideEnv) {
            deployEnv = overrideEnv
          } else if (branch == 'development') {
            deployEnv = 'dev'
          } else if (branch == 'uat') {
            deployEnv = 'uat'
          } else if (branch == 'production') {
            deployEnv = 'prod'
          }

          env.DEPLOY_ENV = deployEnv

          def version = (params.VERSION_OVERRIDE ?: '').trim()
          if (!version) {
            version = (env.TAG_NAME ?: '').trim()
          }
          if (!version) {
            def sha = (env.GIT_COMMIT ?: '').trim()
            version = sha ? "sha-${sha.take(12)}" : "sha-unknown"
          }
          env.RELEASE_VERSION = version

          if (!env.DEPLOY_ENV) {
            currentBuild.description = "No deploy (branch=${branch})"
            echo "Branch '${branch}' is not mapped to a deploy environment. Skipping deploy."
          } else {
            currentBuild.description = "${env.DEPLOY_ENV} ${env.RELEASE_VERSION}"
            echo "Deploy env: ${env.DEPLOY_ENV}"
            echo "Version: ${env.RELEASE_VERSION}"
          }
        }
      }
    }

    stage('Test') {
      // Runs on every branch/build. A non-zero pytest exit code fails this
      // stage and aborts the pipeline, so the Deploy stage below is never
      // reached unless the full unit-test suite passes. This gate applies to
      // dev, uat and prod alike.
      steps {
        sh '''#!/usr/bin/env bash
set -euo pipefail

# Prefer python3; fall back to python.
PYTHON_BIN="$(command -v python3 || command -v python)"
echo "Using Python: $PYTHON_BIN ($($PYTHON_BIN --version 2>&1))"

# Isolated virtualenv so we never touch the agent's system site-packages.
"$PYTHON_BIN" -m venv .ci-venv
# shellcheck disable=SC1091
. .ci-venv/bin/activate

pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt
pip install --quiet pytest pytest-cov httpx

# The app validates a handful of DB URLs at import time (they build lazy
# SQLAlchemy engines that never actually connect during unit tests, since the
# test suite overrides the DB dependencies and mocks Athena). Provide dummy,
# parseable values so `import main` succeeds in CI without real credentials.
export AUTH_DB_URL="postgresql+psycopg2://ci:ci@localhost:5432/ci"
export VOLTRACK_JOB_DB="postgresql+psycopg2://ci:ci@localhost:5432/ci"
export VOLTRACK_RAW_DB_URL="postgresql+psycopg2://ci:ci@localhost:5432/ci"
export VOLTRACK_JOBS_CLONE_URL="postgresql+psycopg2://ci:ci@localhost:5432/ci"

# Unit + endpoint tests only. Integration tests (tests/integration) require a
# live Postgres/Athena and are excluded from the deploy gate.
python -m pytest tests/ --ignore=tests/integration \
  -q --maxfail=1 --junitxml=test-results.xml
'''
      }
      post {
        always {
          junit allowEmptyResults: true, testResults: 'test-results.xml'
        }
      }
    }

    stage('Deploy') {
      when {
        expression { return env.DEPLOY_ENV?.trim() }
      }
      steps {
        script {
          def envCredsId = ''
          if (env.DEPLOY_ENV == 'dev') {
            envCredsId = env.ENVFILE_DEV_CREDS_ID
          } else if (env.DEPLOY_ENV == 'uat') {
            envCredsId = env.ENVFILE_UAT_CREDS_ID
          } else if (env.DEPLOY_ENV == 'prod') {
            envCredsId = env.ENVFILE_PROD_CREDS_ID
          } else {
            error("Unknown DEPLOY_ENV '${env.DEPLOY_ENV}'")
          }

          withCredentials([
            string(credentialsId: env.AWS_REGION_CRED_ID, variable: 'AWS_REGION'),
            string(credentialsId: env.AWS_ACCESS_KEY_CRED_ID, variable: 'AWS_ACCESS_KEY_ID'),
            string(credentialsId: env.AWS_SECRET_KEY_CRED_ID, variable: 'AWS_SECRET_ACCESS_KEY'),
            string(credentialsId: env.AWS_ACCOUNT_ID_CRED_ID, variable: 'AWS_ACCOUNT_ID'),
            file(credentialsId: env.KUBECONFIG_CREDS_ID, variable: 'KUBECONFIG_FILE'),
            file(credentialsId: envCredsId, variable: 'ENV_FILE')
          ]) {
            sh '''#!/usr/bin/env bash
set -euo pipefail

export AWS_DEFAULT_REGION="$AWS_REGION"
export AWS_REGION="$AWS_REGION"
export AWS_ACCESS_KEY_ID="$AWS_ACCESS_KEY_ID"
export AWS_SECRET_ACCESS_KEY="$AWS_SECRET_ACCESS_KEY"

export KUBECONFIG="$KUBECONFIG_FILE"

# Use standard kubectl on the Jenkins agent.
export KUBECTL="kubectl"

# CI-friendly defaults.
export SKIP_TLS_SECRET=true
export UPDATE_CHART_APP_VERSION=false

CLEAN_FLAG=""
if [ "${CLEAN}" = "true" ]; then
  CLEAN_FLAG="--clean"
fi

ENV_FILE_PATH="$ENV_FILE" ./release.sh $CLEAN_FLAG "$DEPLOY_ENV" "$RELEASE_VERSION"
'''
          }
        }
      }
    }
  }

  post {
    success {
      script {
        withCredentials([string(credentialsId: env.SLACK_WEBHOOK_CRED_ID, variable: 'SLACK_WEBHOOK_URL')]) {
          sh '''#!/usr/bin/env bash
set -euo pipefail

msg="✅ ${JOB_NAME} #${BUILD_NUMBER} (${BRANCH_NAME:-no-branch}) SUCCESS - ${BUILD_URL}"
payload=$(printf '{"text":"%s"}' "$msg")
curl -fsS -X POST -H 'Content-type: application/json' --data "$payload" "$SLACK_WEBHOOK_URL" >/dev/null
'''
        }
      }
    }

    failure {
      script {
        withCredentials([string(credentialsId: env.SLACK_WEBHOOK_CRED_ID, variable: 'SLACK_WEBHOOK_URL')]) {
          sh '''#!/usr/bin/env bash
set -euo pipefail

msg="❌ ${JOB_NAME} #${BUILD_NUMBER} (${BRANCH_NAME:-no-branch}) FAILED - ${BUILD_URL}"
payload=$(printf '{"text":"%s"}' "$msg")
curl -fsS -X POST -H 'Content-type: application/json' --data "$payload" "$SLACK_WEBHOOK_URL" >/dev/null
'''
        }
      }
    }
  }
}
