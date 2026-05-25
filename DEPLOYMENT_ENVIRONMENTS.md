# Environment deployments

This project supports three Kubernetes environments, each with its own ignored env file, namespace, and NodePort.

| Environment | Env file | Namespace | NodePort | Helm values |
| --- | --- | --- | --- | --- |
| prod | `.env.prod` | `prod-voltrack-apis` | `30017` | `helm/values-prod.yaml` |
| dev | `.env.dev` | `dev-voltrack-apis` | `30018` | `helm/values-dev.yaml` |
| uat | `.env.uat` | `uat-voltrack-apis` | `30019` | `helm/values-uat.yaml` |

Deploy with:

```bash
./release.sh dev vX.Y.Z
./release.sh uat vX.Y.Z
./release.sh prod vX.Y.Z
```

For backward compatibility, `./release.sh vX.Y.Z` deploys to prod.

Before building, the script checks ECR for the requested image tag. If the image already exists, it skips Docker build and push and deploys the existing image. If the image does not exist, it builds and pushes normally.

Clean deploy with:

```bash
./release.sh --clean dev vX.Y.Z
./release.sh --clean uat vX.Y.Z
./release.sh --clean prod vX.Y.Z
```

`--clean` removes the existing Helm release and namespace for that environment, recreates the namespace and secrets, rebuilds the image, and deploys from scratch.

The `.env.*` files are intentionally ignored by git. Update `.env.dev` and `.env.uat` with their own database, Redis, AWS, and service values before deploying those environments.
