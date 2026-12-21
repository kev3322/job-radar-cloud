# One small EC2 instance that runs PostgreSQL and the read-only API (see deploy/aws/user-data.sh).
#
#   terraform init
#   terraform apply -var 'allowed_cidr=203.0.113.10/32'
#   terraform destroy -var 'allowed_cidr=203.0.113.10/32'   # removes every resource below

# Latest Amazon Linux 2023 for arm64, published by AWS in a public SSM parameter
data "aws_ssm_parameter" "al2023_arm64" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

# The account's default network: no NAT gateway or extra network pieces to pay for
data "aws_vpc" "default" {
  default = true
}

# ---------- Access without SSH: Session Manager ----------

data "aws_iam_policy_document" "ec2_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "instance" {
  name               = "jobradar-ec2-ssm"
  description        = "Lets the job-radar-cloud instance register with Session Manager. Nothing else."
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

# The only permission the instance gets (least privilege): talk to Session Manager
resource "aws_iam_role_policy_attachment" "ssm_core" {
  role       = aws_iam_role.instance.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "instance" {
  name = "jobradar-ec2-ssm"
  role = aws_iam_role.instance.name
}

# ---------- Firewall: only the API port, only from one address ----------

resource "aws_security_group" "api" {
  name        = "jobradar-api-sg"
  description = "Only the API port, only from one IP"
  vpc_id      = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "api" {
  security_group_id = aws_security_group.api.id
  description       = "API"
  ip_protocol       = "tcp"
  from_port         = 8010
  to_port           = 8010
  cidr_ipv4         = var.allowed_cidr
}

# Outbound: HTTPS only. The instance downloads packages, the repository and container images, and talks to
# Session Manager. Those services (Amazon Linux mirrors, GitHub, Docker Hub, AWS endpoints) have no fixed
# address list, so the destination stays open; the port does not. DNS and the time service go to
# Amazon's own resolver, which security groups do not filter.
#trivy:ignore:AWS-0104
resource "aws_vpc_security_group_egress_rule" "https" {
  security_group_id = aws_security_group.api.id
  description       = "HTTPS: packages, GitHub, container images, Session Manager"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

# ---------- The instance ----------

resource "aws_instance" "api" {
  ami                         = data.aws_ssm_parameter.al2023_arm64.insecure_value
  instance_type               = var.instance_type
  iam_instance_profile        = aws_iam_instance_profile.instance.name
  vpc_security_group_ids      = [aws_security_group.api.id]
  associate_public_ip_address = true
  user_data                   = file("${path.module}/../../deploy/aws/user-data.sh")

  # No key pair: there is no SSH at all (port 22 is never opened)

  # IMDSv2 only, one hop: tokens defeat SSRF-style metadata theft, and containers (one hop further)
  # cannot reach the instance's credentials at all
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_gib
    encrypted             = true
    delete_on_termination = true
  }

  tags = {
    Name = "job-radar-cloud"
  }

  lifecycle {
    # A newer AMI is published every few weeks, and user data only runs on the first boot: neither
    # should replace the running instance (and its database) by itself. Code changes arrive via CD.
    ignore_changes = [ami, user_data]
  }
}

# ---------- CD: GitHub Actions deploys without stored AWS keys ----------
# GitHub proves which repository and branch a workflow runs for with a short-lived OIDC token; AWS
# trades it for credentials of the role below, valid for one job. Nothing secret is stored in GitHub.

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "github_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    # Only pushes to main of this one repository: forks, pull requests and other branches get nothing
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${var.github_repository}:ref:refs/heads/main"]
    }
  }
}

resource "aws_iam_role" "deploy" {
  name                 = "jobradar-github-deploy"
  description          = "Assumed by GitHub Actions (main branch) to deploy the API through Session Manager."
  assume_role_policy   = data.aws_iam_policy_document.github_assume.json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "deploy" {
  # Run a shell command on this one instance, and only with the standard shell document
  statement {
    actions = ["ssm:SendCommand"]
    resources = [
      aws_instance.api.arn,
      "arn:aws:ssm:${var.region}::document/AWS-RunShellScript",
    ]
  }
  # Read the result, and find out whether the instance is running (these do not support resource ARNs)
  statement {
    actions   = ["ssm:GetCommandInvocation", "ec2:DescribeInstances"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy-api"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy.json
}
