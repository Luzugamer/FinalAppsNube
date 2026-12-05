output "application_ip" { value = aws_eip.app.public_ip }
output "application_origin" { value = "https://${local.domain}" }
output "application_instance_id" { value = aws_instance.app.id }
output "generator_instance_id" { value = try(aws_instance.generator[0].id, null) }
output "database_endpoint" { value = aws_db_instance.main.address }
output "photo_bucket" { value = aws_s3_bucket.data["photos"].id }
output "runtime_parameter" {
  description = "Contains the generated initial superadmin password; retrieve securely via SSM, never in CI logs."
  value       = "/${var.name}/runtime"
}
output "github_variables" {
  description = "Repository Actions variables. Enable deployment only after DNS and the first infrastructure checks."
  value = {
    AWS_DEPLOY_ENABLED  = "false", AWS_REGION = var.region,
    AWS_DEPLOY_ROLE_ARN = aws_iam_role.github_deploy.arn,
    AWS_ARTIFACT_BUCKET = aws_s3_bucket.data["artifacts"].id,
    AWS_APP_INSTANCE_ID = aws_instance.app.id,
    AWS_DEPLOY_DOCUMENT = aws_ssm_document.deploy.name
    AWS_APP_PUBLIC_IP   = aws_eip.app.public_ip
    DUCKDNS_DOMAIN      = endswith(local.domain, ".duckdns.org") ? local.domain : ""
  }
}
