mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { arn = "arn:aws:sts::123456789012:assumed-role/sistec-campaign-terraform/test", account_id = "123456789012" }
  }
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
  mock_data "aws_ssm_parameter" {
    defaults = { value = "ami-0123456789abcdef0" }
  }
  mock_resource "aws_db_instance" {
    defaults = {
      address            = "sistec.abcdefghijkl.us-east-1.rds.amazonaws.com"
      master_user_secret = [{ secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:rds-test-abcdef", secret_status = "active", kms_key_id = "test" }]
    }
  }
}
variables {
  account_id       = "123456789012"
  domain           = "sistec.test-domain.org"
  superadmin_email = "admin@test-domain.org"
}
run "safe_campaign_defaults" {
  command = plan
  assert {
    condition     = aws_instance.app.user_data_replace_on_change == false
    error_message = "Agent updates must not replace the application host."
  }
  assert {
    condition     = aws_db_instance.main.publicly_accessible == false && aws_db_instance.main.storage_encrypted && !aws_db_instance.main.multi_az
    error_message = "RDS must be private, encrypted and Single-AZ for this campaign."
  }
  assert {
    condition     = aws_db_instance.main.deletion_protection && !aws_db_instance.main.skip_final_snapshot
    error_message = "Deletion needs an explicit decision and a final snapshot."
  }
  assert {
    condition     = aws_db_instance.main.backup_retention_period >= 1
    error_message = "Automated backups must remain enabled on the Free plan."
  }
  assert {
    condition     = one(aws_db_parameter_group.main.parameter).value == "1" && one(aws_db_parameter_group.main.parameter).apply_method == "pending-reboot"
    error_message = "TLS must be required from first boot without perpetual RDS default-parameter drift."
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.postgres.from_port == 5432 && aws_vpc_security_group_ingress_rule.postgres.cidr_ipv4 == null
    error_message = "Only the application SG may reach PostgreSQL."
  }
  assert {
    condition     = length(aws_instance.generator) == 1 && aws_instance.app.metadata_options[0].http_tokens == "required" && aws_instance.app.metadata_options[0].http_put_response_hop_limit == 2
    error_message = "Separate generator and IMDSv2-compatible containers are required."
  }
  assert {
    condition     = aws_instance.generator[0].instance_type == "c7i-flex.large" && aws_db_instance.main.instance_class == "db.t4g.micro"
    error_message = "The default campaign must use the verified Free plan alternatives."
  }
  assert {
    condition     = alltrue([for bucket in aws_s3_bucket_public_access_block.data : bucket.block_public_acls && bucket.block_public_policy])
    error_message = "S3 data must remain private."
  }
  assert {
    condition     = jsondecode(aws_iam_role.github_deploy.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:Luzugamer@178255475/FinalAppsNube@1481354913:ref:refs/heads/main"
    error_message = "Only the trusted main branch may request the deployment role."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.generator_no_secrets.policy).Statement[0].Effect == "Deny" && jsondecode(aws_iam_role_policy.app_parameter_boundary.policy).Statement[0].NotResource == "arn:aws:ssm:us-east-1:123456789012:parameter/sistec-campaign/runtime"
    error_message = "The SSM managed policy must not give either instance access to unrelated private parameters."
  }
}
run "optional_generator" {
  command = plan
  variables { create_generator = false }
  assert {
    condition     = length(aws_instance.generator) == 0
    error_message = "The performance generator must be independently optional."
  }
}
run "reject_untrusted_repository" {
  command = plan
  variables { github_repository = "someone/another-repo" }
  expect_failures = [var.github_repository]
}
run "reject_other_repository_id" {
  command = plan
  variables { github_repository_id = "12345" }
  expect_failures = [var.github_repository_id]
}
run "reject_root_credentials" {
  command = plan
  override_data {
    target = data.aws_caller_identity.execution
    values = { arn = "arn:aws:iam::123456789012:root", account_id = "123456789012" }
  }
  expect_failures = [data.aws_caller_identity.execution]
}
run "reject_disabled_backups" {
  command = plan
  variables { backup_retention_days = 0 }
  expect_failures = [var.backup_retention_days]
}
