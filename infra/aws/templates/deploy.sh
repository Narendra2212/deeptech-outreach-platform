#!/bin/bash
# Deploy script for the DeepTech Outreach single-EC2 stack.
# Run automatically on first boot (via user-data) and re-run on every
# CI/CD deploy via `aws ssm send-command`. Idempotent: safe to re-run.
#
# Required environment variables (passed in by the caller):
#   AWS_REGION           - e.g. us-east-1
#   DB_SECRET_ARN         - Secrets Manager ARN with {username,password,dbname}
#   APP_SECRET_ARN         - Secrets Manager ARN with {secret_key,api_key,openai_api_key,...}
#   ECR_REPOSITORY_URL     - e.g. 123456789012.dkr.ecr.us-east-1.amazonaws.com/deeptech-outreach
#   IMAGE_TAG               - image tag to deploy, e.g. a git SHA (defaults to "latest")
set -euo pipefail
cd "$(dirname "$0")"

IMAGE_TAG="${IMAGE_TAG:-latest}"

echo "=== Fetching secrets from Secrets Manager ==="
DB_SECRET_JSON=$(aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id "$DB_SECRET_ARN" --query SecretString --output text)
APP_SECRET_JSON=$(aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id "$APP_SECRET_ARN" --query SecretString --output text)

POSTGRES_USER=$(echo "$DB_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["username"])')
POSTGRES_PASSWORD=$(echo "$DB_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["password"])')
POSTGRES_DB=$(echo "$DB_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["dbname"])')

SECRET_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["secret_key"])')
API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["api_key"])')
OPENAI_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("openai_api_key",""))')
GOOGLE_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("google_api_key",""))')
GOOGLE_CSE_ID=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("google_cse_id",""))')
BING_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("bing_api_key",""))')
SERPAPI_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("serpapi_key",""))')

# .env is written with 0600 perms, root-owned, and is not part of any git
# repo on this box -- it only ever exists on the instance itself.
umask 077
cat > .env <<EOF
POSTGRES_USER=$POSTGRES_USER
POSTGRES_PASSWORD=$POSTGRES_PASSWORD
POSTGRES_DB=$POSTGRES_DB
SECRET_KEY=$SECRET_KEY
API_KEY=$API_KEY
OPENAI_API_KEY=$OPENAI_API_KEY
GOOGLE_API_KEY=$GOOGLE_API_KEY
GOOGLE_CSE_ID=$GOOGLE_CSE_ID
BING_API_KEY=$BING_API_KEY
SERPAPI_KEY=$SERPAPI_KEY
ECR_IMAGE=$ECR_REPOSITORY_URL:$IMAGE_TAG
EOF

echo "=== Logging in to ECR ==="
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${ECR_REPOSITORY_URL%%/*}"

echo "=== Pulling image $ECR_REPOSITORY_URL:$IMAGE_TAG ==="
docker pull "$ECR_REPOSITORY_URL:$IMAGE_TAG"

echo "=== Starting/updating stack ==="
docker compose -f docker-compose.prod.yml --env-file .env up -d --remove-orphans

echo "=== Pruning old images ==="
docker image prune -af --filter "until=72h"

echo "=== Deploy complete ==="
docker compose -f docker-compose.prod.yml ps
