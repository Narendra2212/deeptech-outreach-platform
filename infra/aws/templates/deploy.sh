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

# Master key for credentials entered through the Settings page. Read with
# .get() rather than [] because a stack provisioned before this key existed
# will not have it: Terraform's app secret carries ignore_changes, so applying
# an updated config does not add new fields to an existing secret. Without it
# the Settings page still renders and explains itself, but refuses writes --
# so fail the deploy loudly here instead of shipping a half-working feature.
SECRET_ENCRYPTION_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("secret_encryption_key",""))')
if [ -z "$SECRET_ENCRYPTION_KEY" ]; then
  echo "ERROR: secret_encryption_key is missing from $APP_SECRET_ARN." >&2
  echo "Credentials cannot be stored without it. Add it once with:" >&2
  echo "  KEY=\$(python3 -c \"import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())\")" >&2
  echo "  aws secretsmanager get-secret-value --secret-id $APP_SECRET_ARN --query SecretString --output text \\" >&2
  echo "    | python3 -c \"import json,sys,os; d=json.load(sys.stdin); d['secret_encryption_key']=os.environ['KEY']; print(json.dumps(d))\" \\" >&2
  echo "    > /tmp/app-secret.json" >&2
  echo "  aws secretsmanager put-secret-value --secret-id $APP_SECRET_ARN --secret-string file:///tmp/app-secret.json && rm /tmp/app-secret.json" >&2
  echo "Re-run the deploy afterwards. Note: changing this key later orphans" >&2
  echo "every stored credential -- they must be re-entered." >&2
  exit 1
fi
OPENAI_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("openai_api_key",""))')
GOOGLE_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("google_api_key",""))')
GOOGLE_CSE_ID=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("google_cse_id",""))')
BING_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("bing_api_key",""))')
SERPAPI_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("serpapi_key",""))')
ALLOW_SHARED_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(str(json.load(sys.stdin).get("allow_shared_api_key",True)).lower())')
PUBLIC_BASE_URL=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("public_base_url",""))')

# .env is written with 0600 perms, root-owned, and is not part of any git
# repo on this box -- it only ever exists on the instance itself.
umask 077
cat > .env <<EOF
POSTGRES_USER=$POSTGRES_USER
POSTGRES_PASSWORD=$POSTGRES_PASSWORD
POSTGRES_DB=$POSTGRES_DB
SECRET_KEY=$SECRET_KEY
API_KEY=$API_KEY
SECRET_ENCRYPTION_KEY=$SECRET_ENCRYPTION_KEY
OPENAI_API_KEY=$OPENAI_API_KEY
GOOGLE_API_KEY=$GOOGLE_API_KEY
GOOGLE_CSE_ID=$GOOGLE_CSE_ID
BING_API_KEY=$BING_API_KEY
SERPAPI_KEY=$SERPAPI_KEY
ALLOW_SHARED_API_KEY=$ALLOW_SHARED_API_KEY
PUBLIC_BASE_URL=$PUBLIC_BASE_URL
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
