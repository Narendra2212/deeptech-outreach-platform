output "instance_id" {
  description = "EC2 instance ID -- used as the SSM target for deploys."
  value       = aws_instance.app.id
}

output "public_ip" {
  description = "Elastic IP address of the instance."
  value       = aws_eip.app.public_ip
}

output "api_url" {
  description = "URL to reach the API (only resolves if api_public = true; otherwise tunnel via SSH to this host on port 8000)."
  value       = var.api_public ? "http://${aws_eip.app.public_ip}:${var.api_public_port}" : "http://${aws_eip.app.public_ip}:8000 (restricted -- use an SSH tunnel)"
}

output "ecr_repository_url" {
  description = "ECR repository URL to push images to from CI/CD."
  value       = aws_ecr_repository.app.repository_url
}

output "github_deploy_role_arn" {
  description = "IAM role ARN for GitHub Actions to assume via OIDC. Set this as the AWS_DEPLOY_ROLE_ARN repository variable/secret in GitHub."
  value       = aws_iam_role.github_deploy.arn
}

output "db_secret_arn" {
  description = "Secrets Manager ARN holding Postgres credentials."
  value       = aws_secretsmanager_secret.db.arn
}

output "app_secret_arn" {
  description = "Secrets Manager ARN holding app secrets (SECRET_KEY, API_KEY, third-party API keys). Fill in the third-party keys after apply -- they are created as empty placeholders."
  value       = aws_secretsmanager_secret.app.arn
}

output "ssh_command" {
  description = "SSM Session Manager command to get a shell on the instance (no open SSH port required if you rely on this instead)."
  value       = "aws ssm start-session --target ${aws_instance.app.id} --region ${var.aws_region}"
}
