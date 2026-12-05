terraform {
  required_version = ">= 1.10, < 2.0"
  backend "local" {}
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}
provider "aws" {
  region              = "us-east-1"
  allowed_account_ids = ["238913834779"]
  default_tags { tags = { Project = "sistec-campaign", ManagedBy = "terraform", Environment = "operator" } }
}
locals {
  account         = "238913834779"
  region          = "us-east-1"
  name            = "sistec-campaign"
  runtime_actions = jsondecode(file("${path.module}/../policies/actions.json"))
  agent_actions = [
    "ssm:DescribeAssociation", "ssm:GetDeployablePatchSnapshotForInstance", "ssm:GetDocument", "ssm:DescribeDocument",
    "ssm:GetManifest", "ssm:ListAssociations", "ssm:ListInstanceAssociations", "ssm:PutInventory", "ssm:PutComplianceItems",
    "ssm:PutConfigurePackageResult", "ssm:UpdateAssociationStatus", "ssm:UpdateInstanceAssociationStatus", "ssm:UpdateInstanceInformation",
    "ssmmessages:CreateControlChannel", "ssmmessages:CreateDataChannel", "ssmmessages:OpenControlChannel", "ssmmessages:OpenDataChannel",
    "ec2messages:AcknowledgeMessage", "ec2messages:DeleteMessage", "ec2messages:FailMessage", "ec2messages:GetEndpoint", "ec2messages:GetMessages", "ec2messages:SendReply"
  ]
}
resource "aws_iam_user" "operator" {
  name          = "sistec-operator"
  path          = "/sistec/"
  force_destroy = false
}
resource "aws_iam_user_policy_attachment" "signin" {
  user       = aws_iam_user.operator.name
  policy_arn = "arn:aws:iam::aws:policy/SignInLocalDevelopmentAccess"
}
resource "aws_iam_user_policy" "operator" {
  name = "sistec-operator-access"
  user = aws_iam_user.operator.name
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Sid = "AssumeProjectRole", Effect = "Allow", Action = "sts:AssumeRole", Resource = aws_iam_role.terraform.arn },
    { Sid = "ReadOwnIdentity", Effect = "Allow", Action = ["iam:GetUser", "iam:ChangePassword", "iam:ListMFADevices", "iam:EnableMFADevice", "iam:ResyncMFADevice", "iam:GetMFADevice"], Resource = aws_iam_user.operator.arn },
    { Sid = "OwnVirtualMfa", Effect = "Allow", Action = ["iam:CreateVirtualMFADevice", "iam:DeleteVirtualMFADevice"], Resource = "arn:aws:iam::${local.account}:mfa/sistec-operator*" },
    { Sid = "ViewPasswordAndMfaRequirements", Effect = "Allow", Action = ["iam:GetAccountPasswordPolicy", "iam:ListVirtualMFADevices"], Resource = "*" },
    { Sid = "NoPermanentKeys", Effect = "Deny", Action = ["iam:CreateAccessKey", "iam:CreateServiceSpecificCredential"], Resource = "*" }
  ] })
}
resource "aws_iam_role" "terraform" {
  name                 = "sistec-campaign-terraform"
  max_session_duration = 3600
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Action = "sts:AssumeRole", Principal = { AWS = aws_iam_user.operator.arn }
  }] })
}
resource "aws_iam_policy" "provisioning" {
  for_each = fileset("${path.module}/policies", "*.json")
  name     = "sistec-campaign-terraform-${trimsuffix(each.key, ".json")}"
  policy   = file("${path.module}/policies/${each.key}")
}
resource "aws_iam_role_policy_attachment" "provisioning" {
  for_each   = aws_iam_policy.provisioning
  role       = aws_iam_role.terraform.name
  policy_arn = each.value.arn
}
resource "aws_iam_policy" "workload_boundary" {
  name = "sistec-campaign-workload-boundary"
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Sid = "SessionManagerAgent", Effect = "Allow", Action = local.agent_actions, Resource = "*" },
    { Sid = "ProjectPhotos", Effect = "Allow", Action = local.runtime_actions.photo, Resource = "arn:aws:s3:::${local.name}-photos-${local.account}-${local.region}/photographs/*" },
    { Sid = "ProjectReleaseObjects", Effect = "Allow", Action = concat(local.runtime_actions.download, local.runtime_actions.upload), Resource = "arn:aws:s3:::${local.name}-artifacts-${local.account}-${local.region}/releases/*" },
    { Sid = "ProjectBackupObjects", Effect = "Allow", Action = local.runtime_actions.upload, Resource = "arn:aws:s3:::${local.name}-artifacts-${local.account}-${local.region}/backups/*" },
    { Sid = "ProjectRuntimeParameter", Effect = "Allow", Action = local.runtime_actions.runtime_parameter, Resource = "arn:aws:ssm:${local.region}:${local.account}:parameter/${local.name}/runtime" },
    { Sid = "ProjectRdsSecret", Effect = "Allow", Action = local.runtime_actions.master_secret, Resource = "arn:aws:secretsmanager:${local.region}:${local.account}:secret:rds!db-*", Condition = { StringEquals = { "secretsmanager:ResourceTag/aws:rds:primaryDBInstanceArn" = "arn:aws:rds:${local.region}:${local.account}:db:${local.name}" } } },
    { Sid = "DeployDocument", Effect = "Allow", Action = local.runtime_actions.command, Resource = "arn:aws:ssm:${local.region}:${local.account}:document/${local.name}-deploy" },
    { Sid = "DeployProjectInstance", Effect = "Allow", Action = local.runtime_actions.command, Resource = "arn:aws:ec2:${local.region}:${local.account}:instance/*", Condition = { StringEquals = { "ssm:resourceTag/Project" = local.name } } },
    { Sid = "CommandStatus", Effect = "Allow", Action = local.runtime_actions.command_status, Resource = "*" },
    { Sid = "ManagedSecretEncryption", Effect = "Allow", Action = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"], Resource = "arn:aws:kms:${local.region}:${local.account}:key/*", Condition = { StringEquals = { "kms:CallerAccount" = local.account, "kms:ViaService" = ["ssm.${local.region}.amazonaws.com", "secretsmanager.${local.region}.amazonaws.com"] } } }
  ] })
}
output "operator_user" { value = aws_iam_user.operator.name }
output "operator_role_arn" { value = aws_iam_role.terraform.arn }
output "signin_url" { value = "https://${local.account}.signin.aws.amazon.com/console" }
output "workload_boundary_arn" { value = aws_iam_policy.workload_boundary.arn }
