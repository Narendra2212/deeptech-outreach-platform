#!/bin/bash
# Put the current deploy files on the server, and switch on backups and HTTPS.
# Run as root on the server; see docs/HTTPS_AND_BACKUPS.md. Safe to run again.
#
#   COMMIT=<full commit id> BACKUP_BUCKET=<name> [APP_DOMAIN=app.example.com] bash install.sh
#
# The files being replaced are kept in old-<time>/.
set -euo pipefail
DIR="${DIR:-/opt/deeptech-outreach}"
FROM="${FROM:-https://raw.githubusercontent.com/Narendra2212/deeptech-outreach-platform}"
APP_DOMAIN="${APP_DOMAIN:-}"
BACKUP_BUCKET="${BACKUP_BUCKET:-}"
fail() { echo "ERROR: $*" >&2; exit 1; }

[[ "${COMMIT:-}" =~ ^[0-9a-f]{40}$ ]] || fail "COMMIT must be the full 40-character commit id"
[[ -z "$APP_DOMAIN" || "$APP_DOMAIN" =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]] || fail "APP_DOMAIN must be a plain name, such as app.example.com"
[[ -z "$BACKUP_BUCKET" || "$BACKUP_BUCKET" =~ ^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$ ]] || fail "BACKUP_BUCKET is not a bucket name"
cd "$DIR"
[ -f .env ] || fail "no .env here: run a deploy first"

# Said again without a value, a setting stays as it was.
site() { if [ -f site.conf ]; then sed -n "s/^$1=//p" site.conf | tail -1; fi; }
APP_DOMAIN="${APP_DOMAIN:-$(site APP_DOMAIN)}"
BACKUP_BUCKET="${BACKUP_BUCKET:-$(site BACKUP_BUCKET)}"

if [ -n "$APP_DOMAIN" ]; then
  TOKEN=$(curl -fsS -m 5 -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
  MINE=$(curl -fsS -m 5 -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/public-ipv4)
  THERE=$(getent ahostsv4 "$APP_DOMAIN" | awk '{ print $1 }' | sort -u | tr '\n' ' ')
  [ "$THERE" = "$MINE " ] || fail "$APP_DOMAIN leads to '${THERE% }', not to this server ($MINE). Correct the DNS record first."
fi

NEW=$(mktemp -d)
trap 'rm -rf "$NEW"' EXIT
get() { curl -fsSL -m 60 "$FROM/$COMMIT/$1" -o "$NEW/$2"; }
get docker/docker-compose.prod.yml docker-compose.prod.yml
get docker/Caddyfile Caddyfile
get infra/aws/templates/deploy.sh deploy.sh
get infra/aws/templates/backup.sh backup.sh
bash -n "$NEW/deploy.sh"
bash -n "$NEW/backup.sh"
docker compose -f "$NEW/docker-compose.prod.yml" --env-file .env config -q

OLD="old-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -m 700 "$OLD"
for f in docker-compose.prod.yml Caddyfile deploy.sh backup.sh site.conf; do
  if [ -f "$f" ]; then cp -p "$f" "$OLD/"; fi
done
install -m 644 "$NEW/docker-compose.prod.yml" "$NEW/Caddyfile" .
install -m 700 "$NEW/deploy.sh" "$NEW/backup.sh" .
printf 'APP_DOMAIN=%s\nBACKUP_BUCKET=%s\n' "$APP_DOMAIN" "$BACKUP_BUCKET" > site.conf
echo "=== Files of $COMMIT are in place; the earlier ones are in $DIR/$OLD ==="

if [ -n "$BACKUP_BUCKET" ]; then
  cat > /etc/systemd/system/platform-backup.service <<UNIT
[Unit]
Description=Back up the platform database
After=docker.service
[Service]
Type=oneshot
ExecStart=$DIR/backup.sh
Environment=HOME=/root
TimeoutStartSec=2h
UNIT
  cat > /etc/systemd/system/platform-backup.timer <<UNIT
[Unit]
Description=Back up the platform database every night
[Timer]
# 02:30 in India
OnCalendar=*-*-* 21:00:00 UTC
Persistent=true
[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload
  systemctl enable --now platform-backup.timer
fi

echo "=== Applying the settings ==="
./deploy.sh restart

if [ -n "$APP_DOMAIN" ]; then
  echo "=== Waiting for the certificate of $APP_DOMAIN ==="
  OK=
  for _ in $(seq 24); do
    if curl -fsS -m 5 -o /dev/null --resolve "$APP_DOMAIN:443:127.0.0.1" "https://$APP_DOMAIN/health" 2>/dev/null; then OK=1; break; fi
    sleep 5
  done
  if [ -z "$OK" ]; then
    # Without a certificate nobody could get in, so go back to how it was.
    printf 'APP_DOMAIN=\nBACKUP_BUCKET=%s\n' "$BACKUP_BUCKET" > site.conf
    ./deploy.sh restart
    fail "no certificate after two minutes, so HTTPS is off again. Check that ports 80 and 443 are open."
  fi
  echo "=== https://$APP_DOMAIN answers ==="
fi

if [ -n "$BACKUP_BUCKET" ]; then
  echo "=== First backup ==="
  ./backup.sh
fi
echo "=== Installed ==="
