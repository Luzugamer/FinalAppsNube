mock_provider "aws" {}
run "limited_operator" {
  command = plan
  assert {
    condition     = aws_iam_user.operator.path == "/sistec/" && !aws_iam_user.operator.force_destroy
    error_message = "The operator must be separate and must not silently remove credentials on deletion."
  }
  assert {
    condition     = aws_iam_role.terraform.max_session_duration == 3600
    error_message = "Provisioning sessions must be temporary."
  }
  assert {
    condition     = jsondecode(aws_iam_policy.workload_boundary.policy).Statement[5].Condition.StringEquals["secretsmanager:ResourceTag/aws:rds:primaryDBInstanceArn"] == "arn:aws:rds:us-east-1:238913834779:db:sistec-campaign"
    error_message = "Workload secret access must remain limited to this campaign's RDS database."
  }
}
