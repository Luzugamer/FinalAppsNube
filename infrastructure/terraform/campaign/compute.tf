resource "aws_eip" "app" {
  domain = "vpc"
  tags   = { Name = "${var.name}-app" }
}
resource "aws_eip_association" "app" {
  allocation_id = aws_eip.app.id
  instance_id   = aws_instance.app.id
}
locals {
  domain = var.domain != "" ? var.domain : "${aws_eip.app.public_ip}.sslip.io"
  runtime_config = {
    region           = var.region, domain = local.domain,
    superadmin_email = var.superadmin_email, monitoring = var.monitoring,
    public_ip        = aws_eip.app.public_ip, db_host = aws_db_instance.main.address, db_name = aws_db_instance.main.db_name,
    db_secret_arn    = aws_db_instance.main.master_user_secret[0].secret_arn,
    photo_bucket     = aws_s3_bucket.data["photos"].id,
    artifact_bucket  = aws_s3_bucket.data["artifacts"].id,
    parameter_name   = "/${var.name}/runtime"
  }
}
resource "aws_instance" "app" {
  ami                    = data.aws_ssm_parameter.ubuntu.value
  instance_type          = var.app_instance_type
  volume_tags            = { Project = var.name }
  subnet_id              = aws_subnet.public[0].id
  vpc_security_group_ids = [aws_security_group.app.id]
  iam_instance_profile   = aws_iam_instance_profile.app.name
  user_data_base64 = base64gzip(templatefile("${path.module}/cloud-init.yml.tftpl", {
    config = base64encode(jsonencode(local.runtime_config)),
    common = base64encode(file("${path.module}/../../../scripts/deployment/common.py")),
    agent  = base64encode(file("${path.module}/../../../scripts/deployment/deploy.py"))
  }))
  # Bootstrap updates may stop/start this host; never replace its local state.
  # The SSM document installs the current agent/configuration before each release.
  user_data_replace_on_change = false
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2 # Instance role credentials must reach the nonroot Docker containers.
  }
  root_block_device {
    volume_type           = "gp3"
    volume_size           = 40
    encrypted             = true
    delete_on_termination = true
  }
  tags       = { Name = "${var.name}-app", Role = "application" }
  depends_on = [aws_route_table_association.public, aws_iam_role_policy.app, aws_iam_role_policy.app_parameter_boundary, aws_iam_role_policy_attachment.ssm_app]
}
resource "aws_instance" "generator" {
  count                  = var.create_generator ? 1 : 0
  ami                    = data.aws_ssm_parameter.ubuntu.value
  instance_type          = var.generator_instance_type
  volume_tags            = { Project = var.name }
  subnet_id              = aws_subnet.public[1].id
  vpc_security_group_ids = [aws_security_group.generator.id]
  iam_instance_profile   = aws_iam_instance_profile.generator.name
  user_data              = <<-SCRIPT
    #!/usr/bin/env bash
    set -euo pipefail
    if ! snap list amazon-ssm-agent >/dev/null 2>&1; then
      snap install amazon-ssm-agent --classic
    fi
    snap start amazon-ssm-agent
  SCRIPT
  metadata_options { http_tokens = "required" }
  root_block_device {
    volume_type           = "gp3"
    volume_size           = 20
    encrypted             = true
    delete_on_termination = true
  }
  tags       = { Name = "${var.name}-k6", Role = "load-generator" }
  depends_on = [aws_route_table_association.public, aws_iam_role_policy.generator_no_secrets, aws_iam_role_policy_attachment.ssm_generator]
}
resource "aws_route53_record" "app" {
  count   = var.route53_zone_id == "" || var.domain == "" ? 0 : 1
  zone_id = var.route53_zone_id
  name    = var.domain
  type    = "A"
  ttl     = 60
  records = [aws_eip.app.public_ip]
}
locals {
  deploy_document = jsonencode({
    schemaVersion = "2.2", description = "Install a verified SisTec release without arbitrary shell input",
    parameters = {
      Commit   = { type = "String", allowedPattern = "^[0-9a-f]{40}$" },
      Checksum = { type = "String", allowedPattern = "^[0-9a-f]{64}$" }
    },
    mainSteps = [{
      action = "aws:runShellScript", name = "deploy", inputs = {
        timeoutSeconds = "3600",
        runCommand = [
          "set -eu",
          "cloud-init status --wait >/dev/null",
          templatefile("${path.module}/update-agent.py.tftpl", {
            payload = base64encode(jsonencode({
              "/etc/sistec/infrastructure.json" = { content = base64encode(jsonencode(local.runtime_config)), mode = 384 },
              "/opt/sistec/agent/common.py"     = { content = base64encode(file("${path.module}/../../../scripts/deployment/common.py")), mode = 384 },
              "/opt/sistec/agent/deploy.py"     = { content = base64encode(file("${path.module}/../../../scripts/deployment/deploy.py")), mode = 448 }
            }))
          }),
          "python3 /opt/sistec/agent/deploy.py --commit '{{Commit}}' --sha256 '{{Checksum}}'"
        ]
      }
    }]
  })
}
resource "aws_ssm_document" "deploy" {
  name            = "${var.name}-deploy"
  document_type   = "Command"
  document_format = "JSON"
  content         = local.deploy_document
  lifecycle {
    precondition {
      condition     = length(local.deploy_document) < 65536
      error_message = "The versioned deployment document must fit the SSM 64 KiB limit."
    }
  }
}
