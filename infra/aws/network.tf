# Uses the account's default VPC to keep this cheap tier simple -- no NAT
# gateway, no custom routing. If this account's default VPC is shared with
# other projects, the security group below is the actual isolation boundary
# (only the ports we explicitly open are reachable).

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

resource "aws_security_group" "app" {
  name        = "${var.project_name}-${var.environment}-sg"
  description = "Security group for the DeepTech Outreach single-EC2 deployment"
  vpc_id      = data.aws_vpc.default.id

  # No SSH ingress rule by default. Shell access is via SSM Session
  # Manager (aws ssm start-session), which uses the instance's outbound
  # connection to the SSM service -- no inbound port needs to be open.
  # Only add SSH if you explicitly set ssh_ingress_cidr.
  dynamic "ingress" {
    for_each = var.ssh_ingress_cidr != null ? [1] : []
    content {
      description = "SSH (optional, only if ssh_ingress_cidr is set)"
      from_port   = 22
      to_port     = 22
      protocol    = "tcp"
      cidr_blocks = [var.ssh_ingress_cidr]
    }
  }

  # API access when deployed publicly.
  dynamic "ingress" {
    for_each = var.api_public ? [1] : []
    content {
      description = "API (public)"
      from_port   = var.api_public_port
      to_port     = var.api_public_port
      protocol    = "tcp"
      cidr_blocks = ["0.0.0.0/0"]
    }
  }

  # HTTPS. Port 80 only sends browsers on to 443 and proves the domain is ours.
  dynamic "ingress" {
    for_each = var.https_public ? toset([80, 443]) : toset([])
    content {
      description = "Web"
      from_port   = ingress.value
      to_port     = ingress.value
      protocol    = "tcp"
      cidr_blocks = ["0.0.0.0/0"]
    }
  }

  # When api_public = false, NO inbound rule is created for the API port
  # at all. Reach it via SSM port forwarding instead:
  #   aws ssm start-session --target <instance-id> \
  #     --document-name AWS-StartPortForwardingSession \
  #     --parameters '{"portNumber":["8000"],"localPortNumber":["8000"]}'
  # This keeps the instance fully closed to inbound traffic except
  # whatever you opt into here.

  egress {
    description = "All outbound"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-${var.environment}-sg"
  }
}
