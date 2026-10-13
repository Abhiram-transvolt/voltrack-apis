# Jenkins CI/CD

> **Outdated.** The current `Jenkinsfile` deploys to AWS ECS Fargate through CloudFormation (ECR image, Secrets Manager config) and no longer uses `release.sh`, Helm or kubeconfig. This page describes the previous Kubernetes pipeline. See the Deployment section of README.md for the current flow.

This repo includes a `Jenkinsfile` that deploys using the existing `release.sh` + Helm chart.

## Branch → environment mapping

- `development` branch → `dev`
- `uat` branch → `uat`
- `production` branch → `prod`

`main` (and any other branch) does not deploy unless you set the `ENV_OVERRIDE` parameter.

## Jenkins requirements

### Tools on the Jenkins agent

The agent that runs the pipeline must have:

- `bash`
- `docker`
- `aws` CLI (with ECR access)
- `helm`
- `kubectl`

### Jenkins credentials

Create these credentials in Jenkins (IDs must match the `Jenkinsfile`):

- `github-creds` (type: **Username with password** or **Personal access token**) used by the multibranch job to clone the repo
- `aws_region` (type: **Secret text**) e.g. `ap-south-1`
- `aws_access_key` (type: **Secret text**)
- `aws_secret_key` (type: **Secret text**)
- `aws_id` (type: **Secret text**) AWS account ID, e.g. `654654496534`
- `kubeconfig-voltrack-apis` (type: **Secret file**) kubeconfig used for `kubectl`/`helm` access to the cluster
- `voltrack-apis-env-dev` (type: **Secret file**) containing the `dev` `.env` (key=value lines)
- `voltrack-apis-env-uat` (type: **Secret file**) containing the `uat` `.env`
- `voltrack-apis-env-prod` (type: **Secret file**) containing the `prod` `.env`
- `slack-webhook` (type: **Secret text**) Slack incoming webhook URL (optional, used for success/failure notifications)

## How deploy works

The pipeline:

1. Resolves `DEPLOY_ENV` from the branch name (or `ENV_OVERRIDE`).
2. Resolves `RELEASE_VERSION` from `VERSION_OVERRIDE`, otherwise `TAG_NAME`, otherwise `sha-<commit>`.
3. Runs `release.sh` with:
   - `KUBECTL=kubectl` (uses the provided kubeconfig)
   - `ENV_FILE_PATH` pointing at the Jenkins secret-file credential
   - `SKIP_TLS_SECRET=true` (TLS should be managed externally, e.g. cert-manager)
   - `UPDATE_CHART_APP_VERSION=false` (avoids mutating `helm/Chart.yaml` in CI)

## Notes

- If you want the pipeline to manage TLS secrets, remove `SKIP_TLS_SECRET=true` and ensure the agent can read the cert/key paths used in `release.sh` (or modify `release.sh` to source certs from Jenkins credentials).
- If your cluster requires a specific kube context/namespace policy, embed it in the kubeconfig credential or add a `kubectl config use-context ...` step.
