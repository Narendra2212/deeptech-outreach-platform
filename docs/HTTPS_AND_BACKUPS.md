# Switching on HTTPS and backups

Prepared and rehearsed, **not applied**. Merging does not switch any of it on.
Backups need no domain, so they can go first.

| Piece | What it does |
|---|---|
| `infra/aws/https-and-backups.yaml` | Makes the backup bucket, nightly copies of the server's disk and, if asked, opens ports 80 and 443. Changes nothing that exists |
| `infra/aws/install.sh` | Puts the present deploy files on the server and switches the parts on |
| `backup.sh` on the server | Every night: dump, restore it beside the live database to prove it works, copy it to the bucket |
| `caddy` in `docker-compose.prod.yml` | Gets and renews the certificate, and is the only way in from outside |

## 1. Point the domain at the server

At the company that sells you the domain, add an **A** record, such as `app`, with
the server's Elastic IP address (AWS console › EC2 › Elastic IPs). HTTPS cannot be
switched on before this works; the installer checks it.

## 2. Create the AWS parts

AWS console › CloudFormation › **Create stack** › upload `https-and-backups.yaml`.
Name it `platform-https-and-backups`. Choose the server's security group, and set
**OpenWeb** to `yes` only when the domain is ready; it can be changed later with
**Update**. Note the **BackupBucket** output.

This costs a little: storage for the backups, and for up to seven copies of the disk,
of which only changes are stored.

## 3. Install on the server

Open a shell on the server (EC2 › the instance › Connect › Session Manager). Use the full
id of a commit you have reviewed. Leave `APP_DOMAIN` out to do backups only.

```bash
curl -fsSL https://raw.githubusercontent.com/Narendra2212/deeptech-outreach-platform/COMMIT_ID/infra/aws/install.sh -o /tmp/install.sh
```

```bash
sudo COMMIT=COMMIT_ID BACKUP_BUCKET=BUCKET_NAME APP_DOMAIN=app.example.com bash /tmp/install.sh
```

The platform is away for under a minute. The installer keeps the earlier files, waits for the
certificate, turns HTTPS off again if none comes, and makes a first backup. It ends
with `=== Installed ===`.

## 4. Check, then close the old way in

1. Open `https://app.example.com/ui/` and sign in.
2. Port 8000 now answers only on the server itself. Remove its rule from the security group.
3. If you use Terraform here, set `https_public = true`, or it will close 80 and 443 again.
4. Once everyone has an account, switch the shared key off (`ALLOW_SHARED_API_KEY`).
   The sign-in page can then be reached from anywhere, so use long passwords.

## Afterwards

- A deploy makes a dump on the server before it changes anything, and stops if it cannot.
- Administrators are told in the application, each morning, if the last good backup is
  more than a day old.
- To see the last run: `sudo journalctl -u platform-backup -n 30`. To make one now:
  `sudo /opt/deeptech-outreach/backup.sh`.

## Rehearsed on 2026-12-24

With real containers of the same PostgreSQL and Caddy versions, the platform's full
database structure, and stand-ins for the application, AWS and the domain: a wrong DNS
record is refused; install; HTTPS and the redirect to it; backup, with its proof;
restore; a damaged file and an unreachable bucket fail and leave the live database alone;
no certificate puts everything back; a deploy makes its dump first.

**Not tried:** a real certificate from Let's Encrypt, the CloudFormation stack in AWS, the
installer on the real server, and Terraform with the changed files.
