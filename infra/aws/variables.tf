variable "aws_region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Environment name, used in resource names/tags."
  type        = string
  default     = "production"
}

variable "project_name" {
  description = "Short name used as a prefix for resource names."
  type        = string
  default     = "deeptech-outreach"
}

variable "instance_type" {
  description = "EC2 instance type for the single-host deployment. t3.medium (2 vCPU / 4 GiB) is the practical minimum -- the Celery worker loads torch/sentence-transformers, and t3.small (2 GiB) does not have enough headroom alongside Postgres + Redis + API on the same box."
  type        = string
  default     = "t3.medium"
}

variable "root_volume_size_gb" {
  description = "Root EBS volume size in GB. Holds the Docker images, Postgres data, and app data/ exports."
  type        = number
  default     = 30
}

variable "ssh_ingress_cidr" {
  description = "CIDR block allowed to SSH into the instance (port 22), e.g. your own IP/32. Leave null (default) to not open SSH at all -- shell access is available via SSM Session Manager regardless (aws ssm start-session), which needs no inbound port."
  type        = string
  default     = null
}

variable "api_public" {
  description = "If true, the API port is open to the internet (0.0.0.0/0) on api_public_port. If false, the API is only reachable from ssh_ingress_cidr (e.g. via SSH tunnel) -- use this for an internal-only deployment."
  type        = bool
  default     = false
}

variable "https_public" {
  description = "Open ports 80 and 443 for the domain set in site.conf on the server. Set it to true once https-and-backups.yaml has opened them, so that Terraform does not close them again."
  type        = bool
  default     = false
}

variable "api_public_port" {
  description = "Public-facing port for the API when api_public = true. Use 80 to serve the FastAPI app directly without a separate reverse proxy/TLS layer. Not needed with HTTPS: see https_public."
  type        = number
  default     = 8000
}

variable "key_pair_name" {
  description = "Name of an existing EC2 key pair for SSH access. Optional -- leave null (default) if you're relying on SSM Session Manager instead (recommended, no open port needed). Only required if ssh_ingress_cidr is also set."
  type        = string
  default     = null
}

variable "github_repository" {
  description = "GitHub repo allowed to assume the deploy role via OIDC, with GitHub's numeric ids: 'owner@owner_id/repo@repo_id'. GitHub sends the ids for every repository created after 15 July 2026, and a name without them is refused. Find them with: gh api repos/OWNER/REPO --jq '.owner.id, .id'"
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9-]+@[0-9]+/[A-Za-z0-9._-]+@[0-9]+$", var.github_repository))
    error_message = "Write github_repository as owner@owner_id/repo@repo_id, for example octo-org@123456/octo-repo@456789."
  }
}

variable "ecr_repository_name" {
  description = "Name of the ECR repository holding the built application image."
  type        = string
  default     = "deeptech-outreach"
}

variable "db_name" {
  description = "PostgreSQL database name."
  type        = string
  default     = "deeptech_outreach"
}

variable "db_user" {
  description = "PostgreSQL username."
  type        = string
  default     = "deeptech_app"
}
