#!/bin/bash
# EC2 user-data bootstrap script. Runs once on first boot as root.
# Installs Docker + Compose plugin + AWS CLI, then hands off to
# deploy.sh (the same script CI/CD re-invokes on every deploy via SSM).
set -euo pipefail
exec > >(tee /var/log/deeptech-bootstrap.log) 2>&1

echo "=== Installing Docker ==="
dnf update -y
dnf install -y docker
systemctl enable --now docker
usermod -aG docker ec2-user || true

echo "=== Installing Docker Compose plugin ==="
mkdir -p /usr/local/lib/docker/cli-plugins
curl -SL "https://github.com/docker/compose/releases/download/v2.29.7/docker-compose-linux-x86_64" \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose

echo "=== Installing AWS CLI v2 ==="
if ! command -v aws >/dev/null 2>&1; then
  curl -sSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscliv2.zip
  cd /tmp && unzip -q awscliv2.zip && ./aws/install
fi

echo "=== Preparing app directory ==="
mkdir -p /opt/${project_name}
cd /opt/${project_name}

cat > deploy.sh <<'DEPLOY_SCRIPT'
${deploy_script}
DEPLOY_SCRIPT
chmod +x deploy.sh

cat > backup.sh <<'BACKUP_SCRIPT'
${backup_script}
BACKUP_SCRIPT
chmod +x backup.sh

cat > Caddyfile <<'CADDYFILE'
${caddyfile}
CADDYFILE

cat > docker-compose.prod.yml <<'COMPOSE_FILE'
${compose_file}
COMPOSE_FILE

echo "=== Running first deploy ==="
AWS_REGION="${aws_region}" \
DB_SECRET_ARN="${db_secret_arn}" \
APP_SECRET_ARN="${app_secret_arn}" \
ECR_REPOSITORY_URL="${ecr_repository_url}" \
IMAGE_TAG="latest" \
./deploy.sh || echo "First deploy failed -- no image has been pushed to ECR yet. This is expected before the first CI/CD run; re-run deploy.sh via SSM once an image exists."

echo "=== Bootstrap complete ==="
