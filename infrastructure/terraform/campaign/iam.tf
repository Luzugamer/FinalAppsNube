locals {
  # Actions originate from IAM Policy Autopilot. Scope them to the actual call
  # parameters; optional ACL/tag/KMS/PassRole features are not used by our SDK calls.
  actions        = jsondecode(file("${path.module}/../policies/actions.json"))
  github_subject = "repo:${split("/", var.github_repository)[0]}@${var.github_owner_id}/${split("/", var.github_repository)[1]}@${var.github_repository_id}:ref:refs/heads/main"
  ec2_trust = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole"
  }] })
}
resource "aws_iam_role" "app" {
  name                 = "${var.name}-app"
  assume_role_policy   = local.ec2_trust
  permissions_boundary = "arn:aws:iam::${var.account_id}:policy/sistec-campaign-workload-boundary"
}
resource "aws_iam_role_policy_attachment" "ssm_app" {
  role       = aws_iam_role.app.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}
resource "aws_iam_instance_profile" "app" {
  name = "${var.name}-app"
  role = aws_iam_role.app.name
}
resource "aws_iam_role_policy" "app" {
  role = aws_iam_role.app.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = local.actions.photo, Resource = "${aws_s3_bucket.data["photos"].arn}/photographs/*" },
    { Effect = "Allow", Action = local.actions.download, Resource = "${aws_s3_bucket.data["artifacts"].arn}/releases/*" },
    { Effect = "Allow", Action = local.actions.upload, Resource = "${aws_s3_bucket.data["artifacts"].arn}/backups/*" },
    { Effect = "Allow", Action = local.actions.runtime_parameter, Resource = "arn:aws:ssm:${var.region}:${var.account_id}:parameter/${var.name}/runtime" },
    { Effect = "Allow", Action = local.actions.master_secret, Resource = aws_db_instance.main.master_user_secret[0].secret_arn }
  ] })
}
resource "aws_iam_role_policy" "app_parameter_boundary" {
  role = aws_iam_role.app.id
  # Constrain the broad parameter reads in the managed SSM agent policy.
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect      = "Deny", Action = "ssm:GetParameter*",
    NotResource = "arn:aws:ssm:${var.region}:${var.account_id}:parameter/${var.name}/runtime"
  }] })
}
resource "aws_iam_role" "generator" {
  name                 = "${var.name}-generator"
  assume_role_policy   = local.ec2_trust
  permissions_boundary = "arn:aws:iam::${var.account_id}:policy/sistec-campaign-workload-boundary"
}
resource "aws_iam_role_policy_attachment" "ssm_generator" {
  role       = aws_iam_role.generator.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}
resource "aws_iam_instance_profile" "generator" {
  name = "${var.name}-generator"
  role = aws_iam_role.generator.name
}
resource "aws_iam_role_policy" "generator_no_secrets" {
  role = aws_iam_role.generator.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Deny", Action = "ssm:GetParameter*", Resource = "*"
  }] })
}
resource "aws_iam_role" "github_deploy" {
  name                 = "${var.name}-github-deploy"
  max_session_duration = 7200
  permissions_boundary = "arn:aws:iam::${var.account_id}:policy/sistec-campaign-workload-boundary"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Allow", Action = "sts:AssumeRoleWithWebIdentity",
    Principal = { Federated = "arn:aws:iam::${var.account_id}:oidc-provider/token.actions.githubusercontent.com" },
    Condition = { StringEquals = {
      "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com",
      "token.actions.githubusercontent.com:sub" = local.github_subject
    } }
  }] })
}
resource "aws_iam_role_policy" "github_deploy" {
  role = aws_iam_role.github_deploy.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = concat(local.actions.upload, local.actions.download), Resource = "${aws_s3_bucket.data["artifacts"].arn}/releases/*" },
    { Effect = "Allow", Action = local.actions.command, Resource = [aws_ssm_document.deploy.arn, aws_instance.app.arn] },
    { Effect = "Allow", Action = local.actions.command_status, Resource = "*" }
  ] })
}
