terraform {
  required_version = ">= 1.10, < 2.0"
  backend "s3" {}
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}
provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = { Project = var.name, ManagedBy = "terraform", Environment = "campaign", Owner = "Luzugamer/FinalAppsNube" }
  }
}
data "aws_partition" "current" {}
data "aws_caller_identity" "execution" {
  lifecycle {
    postcondition {
      condition     = startswith(self.arn, "arn:aws:sts::${var.account_id}:assumed-role/sistec-campaign-terraform/")
      error_message = "Use AWS_PROFILE=sistec-terraform. The application infrastructure must not be applied using root or an unrelated identity."
    }
  }
}
data "aws_availability_zones" "available" { state = "available" }
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}
