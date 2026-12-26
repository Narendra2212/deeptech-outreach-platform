# Amazon Linux 2023 -- lightweight, dnf-based, well supported by AWS.
data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name = "name"
    # "al2023-ami-*" also matches the ECS edition, whose agent restarted for ever
    # on the first server because there is no ECS cluster for it to join.
    values = ["al2023-ami-2023.*-kernel-6.1-x86_64"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_eip" "app" {
  domain = "vpc"
  tags = {
    Name = "${var.project_name}-${var.environment}-eip"
  }
}

resource "aws_instance" "app" {
  ami                    = data.aws_ami.al2023.id
  instance_type          = var.instance_type
  key_name               = var.key_pair_name
  subnet_id              = data.aws_subnets.default.ids[0]
  vpc_security_group_ids = [aws_security_group.app.id]
  iam_instance_profile   = aws_iam_instance_profile.app.name

  # The database is on this server's own disk.
  disable_api_termination = true

  # One hop: only the server itself can ask for its AWS access, no container can.
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_size           = var.root_volume_size_gb
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  # bootstrap.sh.tpl needs real Terraform substitution (project_name,
  # secret ARNs, ECR URL, etc). deploy.sh is embedded verbatim as a heredoc
  # inside it and does NOT go through templatefile() -- it only uses
  # runtime shell variables (populated by SSM/user-data at execution time,
  # not by Terraform), so passing it through templatefile() would wrongly
  # try to resolve its bash ${VAR} syntax as Terraform interpolation.
  # Compressed, because AWS refuses more than 16 KB. cloud-init unpacks it.
  user_data_base64 = base64gzip(templatefile("${path.module}/templates/bootstrap.sh.tpl", {
    project_name       = var.project_name
    aws_region         = var.aws_region
    db_secret_arn      = aws_secretsmanager_secret.db.arn
    app_secret_arn     = aws_secretsmanager_secret.app.arn
    ecr_repository_url = aws_ecr_repository.app.repository_url
    deploy_script      = file("${path.module}/templates/deploy.sh")
    backup_script      = file("${path.module}/templates/backup.sh")
    caddyfile          = file("${path.module}/../../docker/Caddyfile")
    compose_file       = file("${path.module}/../../docker/docker-compose.prod.yml")
  }))

  # user_data changes (e.g. editing deploy.sh/compose file) won't
  # re-trigger a replace by default in newer AWS provider versions since
  # user_data_replace_on_change defaults false, but we want deploys to
  # happen via SSM + the CI/CD pipeline, not by replacing the instance.
  # Explicitly disable replacement on user_data drift.
  user_data_replace_on_change = false

  tags = {
    Name = "${var.project_name}-${var.environment}"
  }

  lifecycle {
    ignore_changes = [ami] # avoid surprise replacement when a newer AL2023 AMI is published
  }
}

resource "aws_eip_association" "app" {
  instance_id   = aws_instance.app.id
  allocation_id = aws_eip.app.id
}
