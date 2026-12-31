#!/bin/bash
# Deploy script for the DeepTech Outreach single-EC2 stack.
# Run automatically on first boot (via user-data) and re-run on every
# CI/CD deploy via `aws ssm send-command`. Idempotent: safe to re-run.
# Exits non-zero unless the new version is up and answering.
#
# `./deploy.sh rollback` starts the last healthy version again. It needs no
# variables and does not touch the database.
# `./deploy.sh restart` applies site.conf to the running version. Also no variables.
#
# site.conf holds what is particular to this server and not secret:
#   APP_DOMAIN     - serve https://APP_DOMAIN; port 8000 then answers only on this server
#   BACKUP_BUCKET  - where backup.sh copies the nightly backup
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
PREVIOUS="deeptech-outreach:previous"
COMPOSE="docker compose -f docker-compose.prod.yml --env-file .env"

healthy() { curl -fsS -m 5 -o /dev/null http://localhost:8000/health; }

# Container logs are not printed: this output ends up in public CI logs.
start() {
  if $COMPOSE up -d --remove-orphans --wait --wait-timeout 300 && healthy \
    && [ -z "$($COMPOSE ps -q --status restarting)" ]; then
    return 0
  fi
  $COMPOSE ps -a || true
  echo "ERROR: the stack did not become healthy. Read the logs on the server." >&2
  return 1
}

site() { if [ -f site.conf ]; then sed -n "s/^$1=//p" site.conf | tail -1; fi; }
site_env() { # rewrite the lines of .env that follow from site.conf
  local domain url was
  domain=$(site APP_DOMAIN)
  url=$(sed -n 's/^PUBLIC_BASE_URL=//p' .env)
  was=$(sed -n 's/^APP_DOMAIN=//p' .env)
  # An address that came from here goes with its domain; one set in the secret stays.
  if [ -n "$was" ] && [ "$url" = "https://$was" ]; then
    url=
    sed -i 's/^PUBLIC_BASE_URL=.*/PUBLIC_BASE_URL=/' .env
  fi
  sed -i -E '/^(COMPOSE_PROFILES|APP_DOMAIN|API_BIND|FORWARDED_ALLOW_IPS)=/d' .env
  if [ -z "$domain" ]; then return 0; fi
  printf 'COMPOSE_PROFILES=https\nAPP_DOMAIN=%s\nAPI_BIND=127.0.0.1\nFORWARDED_ALLOW_IPS=*\n' "$domain" >> .env
  if [ -z "$url" ]; then
    sed -i '/^PUBLIC_BASE_URL=/d' .env
    echo "PUBLIC_BASE_URL=https://$domain" >> .env
  fi
}

if [ "${1:-}" = "restart" ]; then
  # Off means gone: compose leaves a service of an unused profile running.
  if [ -z "$(site APP_DOMAIN)" ]; then $COMPOSE --profile https rm -sf caddy; fi
  site_env
  start
  echo "=== Restarted ==="
  exit 0
fi

if [ "${1:-}" = "rollback" ]; then
  docker image inspect "$PREVIOUS" >/dev/null || { echo "ERROR: no previous version is kept here." >&2; exit 1; }
  sed -i "s|^ECR_IMAGE=.*|ECR_IMAGE=$PREVIOUS|" .env
  start
  echo "=== Rolled back ==="
  exit 0
fi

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
GEMINI_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("gemini_api_key",""))')
GROQ_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("groq_api_key",""))')
XAI_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("xai_api_key",""))')
LLM_PROVIDER=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("llm_provider","auto"))')
TAVILY_API_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("tavily_api_key",""))')
SERPAPI_KEY=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("serpapi_key",""))')
SMTP_HOST=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("smtp_host",""))')
SMTP_PORT=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("smtp_port","465"))')
SMTP_USER=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("smtp_user",""))')
SMTP_PASSWORD=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("smtp_password",""))')
SMTP_FROM=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("smtp_from",""))')
IMAP_HOST=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("imap_host",""))')
IMAP_PORT=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("imap_port","993"))')
DEFAULT_MAIL_CHANNEL=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("default_mail_channel",""))')
AGENT_SERVICE_TOKEN=$(echo "$APP_SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("agent_service_token",""))')
if [ -z "$AGENT_SERVICE_TOKEN" ]; then
  AGENT_SERVICE_TOKEN=$(SECRET_KEY="$SECRET_KEY" python3 -c 'import hashlib,hmac,os; print(hmac.new(os.environ["SECRET_KEY"].encode(), b"aerora-agent-service-token", hashlib.sha256).hexdigest())')
fi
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
AGENT_SERVICE_URL=http://agent-service:8100
AGENT_SERVICE_TOKEN=$AGENT_SERVICE_TOKEN
LLM_PROVIDER=$LLM_PROVIDER
GEMINI_API_KEY=$GEMINI_API_KEY
GROQ_API_KEY=$GROQ_API_KEY
XAI_API_KEY=$XAI_API_KEY
OPENAI_API_KEY=$OPENAI_API_KEY
TAVILY_API_KEY=$TAVILY_API_KEY
SERPAPI_KEY=$SERPAPI_KEY
SMTP_HOST=$SMTP_HOST
SMTP_PORT=$SMTP_PORT
SMTP_USER=$SMTP_USER
SMTP_PASSWORD=$SMTP_PASSWORD
SMTP_FROM=$SMTP_FROM
IMAP_HOST=$IMAP_HOST
IMAP_PORT=$IMAP_PORT
DEFAULT_MAIL_CHANNEL=$DEFAULT_MAIL_CHANNEL
ALLOW_SHARED_API_KEY=$ALLOW_SHARED_API_KEY
PUBLIC_BASE_URL=$PUBLIC_BASE_URL
ECR_IMAGE=$ECR_REPOSITORY_URL:$IMAGE_TAG
EOF
site_env

echo "=== Logging in to ECR ==="
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${ECR_REPOSITORY_URL%%/*}"

NEW="$ECR_REPOSITORY_URL:$IMAGE_TAG"
echo "=== Pulling image $NEW ==="
docker pull -q "$NEW"
NEW_ID=$(docker image inspect -f '{{.Id}}' "$NEW")

# Keep the running version for a rollback, but only if it works: after a failed
# deploy, the last good one must stay.
RUNNING=$($COMPOSE ps -q api || true)
if [ -n "$RUNNING" ] && healthy; then
  RUNNING_ID=$(docker inspect -f '{{.Image}}' "$RUNNING")
  if [ "$RUNNING_ID" != "$NEW_ID" ]; then docker tag "$RUNNING_ID" "$PREVIOUS"; fi
fi

# A new version may change the database, so keep a copy from just before.
if [ -x backup.sh ] && [ -n "$($COMPOSE ps -q --status running db)" ]; then
  echo "=== Backing up before the change ==="
  ./backup.sh local
fi

echo "=== Starting/updating stack ==="
start

echo "=== Removing versions older than the previous one ==="
KEEP=$(docker image inspect -f '{{.Id}}' "$PREVIOUS" 2>/dev/null || true)
for id in $(docker images -q --no-trunc "$ECR_REPOSITORY_URL" | sort -u); do
  if [ "$id" != "$NEW_ID" ] && [ "$id" != "$KEEP" ]; then docker rmi "$id" || true; fi
done

echo "=== Deploy complete ==="
$COMPOSE ps
