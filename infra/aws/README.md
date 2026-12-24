# AWS Infrastructure (Terraform)

This provisions a **single-EC2, cost-optimized** deployment of the
DeepTech Outreach Platform: one instance running the entire
`docker-compose.prod.yml` stack (API, Celery worker, Celery beat,
Postgres, Redis, Flower).

## Why single-EC2 instead of ECS + RDS + ElastiCache

Two tiers were considered:

| | Single EC2 (this) | ECS Fargate + RDS + ElastiCache |
|---|---|---|
| Cost | ~$35-40/mo (t3.medium + EBS + public IP) | ~$100-150/mo |
| Resilience | Single point of failure. Instance reboot/crash takes down everything until it recovers. No automated failover. | Each tier scales/recovers independently; managed DB backups/failover. |
| Operational overhead | You manage OS patching, Docker, and the compose stack yourself. | AWS manages the DB/cache; ECS handles container placement/health. |
| Good fit for | Side projects, early-stage, cost-sensitive, low/moderate traffic. | Production workloads with real uptime requirements or growth plans. |

This was chosen because cost was prioritized over resilience for this
deployment. If that changes, migrating later means: point `DATABASE_URL`
at an RDS endpoint instead of the local `db` container, point Redis URLs
at an ElastiCache endpoint, and split each compose service into its own
ECS task definition/service (the image and container commands stay the
same — nothing in the app needs to change).

## What gets created

- 1x EC2 instance (Amazon Linux 2023, `t3.medium` by default) with Docker
  + Compose plugin installed via user-data
- 1x Elastic IP attached to it (so the address survives instance replacement)
- 1x ECR repository for the application image (with a lifecycle policy to
  avoid unbounded storage growth)
- 2x Secrets Manager secrets: DB credentials (randomly generated) and app
  secrets (`SECRET_KEY`/`API_KEY` randomly generated; third-party API
  keys created as empty placeholders you fill in after `apply`)
- 1x IAM role for the instance itself (pull from this project's ECR repo,
  read this project's 2 secrets, use SSM Session Manager)
- 1x GitHub OIDC provider + 1x IAM role that only your configured
  `github_repository` can assume, from `main` or from its `production`
  environment (no long-lived AWS keys in GitHub). **Limit that environment to
  `main`**: GitHub > Settings > Environments > production > Deployment branches.
  Otherwise a workflow on any branch that names it could deploy.
- 1x security group with **no open inbound ports by default** (shell
  access and API access both go through SSM, not open SSH/HTTP) unless
  you set `api_public = true`

## Prerequisites

- Terraform >= 1.6 (this was written/tested against v1.16.1)
- AWS credentials for the target account, with permission to create the
  resources listed above (IAM roles, EC2, ECR, Secrets Manager, an OIDC
  provider)
- A GitHub repository already pushed (needed for the `github_repository`
  variable and for the CI/CD workflow to actually run)

## IMPORTANT: which AWS account is this going into?

Run `aws sts get-caller-identity` before doing anything here and confirm
it's the account you actually intend to deploy into. If this account is
shared with other projects, double check:
- Is there already an OIDC provider for `token.actions.githubusercontent.com`?
  (`aws iam list-open-id-connect-providers`) -- an AWS account can only
  have one per URL. If one already exists, `terraform import` it instead
  of letting `aws_iam_openid_connect_provider.github` fail on `apply`.
- Are you comfortable with an `IAMFullAccess`-equivalent principal (if
  that's what you're applying with) creating new roles/policies in this
  account?

## Usage

```bash
cp terraform.tfvars.example terraform.tfvars
# edit terraform.tfvars

terraform init
terraform plan    # review before applying -- this is the important step
terraform apply
```

`terraform plan` makes no changes -- it's safe to run any time. Nothing
in this directory has been applied yet as of writing; review the plan
output carefully (resource names, region, account ID) before running
`apply` for the first time.

### Destroying

```bash
terraform destroy
```
This deletes the EC2 instance, its EBS volume (all Postgres data along
with it), the ECR repo, and both secrets. There is no managed database
backup in this tier -- if you care about the data, snapshot the EBS
volume or `pg_dump` the database before destroying.

## Backups

This tier has no managed database. The Postgres data lives on the
instance's EBS root volume (in a Docker named volume). `https-and-backups.yaml`
and `install.sh` add nightly database backups to S3 and copies of the disk; follow
[the guide](../../docs/HTTPS_AND_BACKUPS.md). They are a CloudFormation stack, not
Terraform, so that adding them cannot restart the server.

Or migrate to RDS (see the tier comparison above) once backups matter
enough to justify the cost increase.

## Files

- `versions.tf` / `variables.tf` / `outputs.tf` -- Terraform boilerplate
- `network.tf` -- default VPC lookup + security group
- `ecr.tf` -- container image repository
- `secrets.tf` -- Secrets Manager secrets (DB creds, app secrets)
- `iam_instance.tf` -- role the EC2 instance runs as
- `iam_github_oidc.tf` -- OIDC provider + role GitHub Actions assumes
- `ec2.tf` -- the instance itself, wiring user-data from `templates/`
- `templates/bootstrap.sh.tpl` -- first-boot script (installs Docker,
  writes `deploy.sh` + the compose file, runs the first deploy)
- `https-and-backups.yaml` -- bucket, nightly disk copies, ports 80 and 443
- `install.sh` -- puts the deploy files on the server; a deploy does not
- `templates/backup.sh` -- nightly backup, and restore
- `templates/deploy.sh` -- re-run on every CI/CD deploy via SSM; fetches
  secrets, pulls the new image, restarts the compose stack
