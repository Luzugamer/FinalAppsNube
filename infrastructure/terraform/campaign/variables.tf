variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Use the verified AWS account ID."
  }
}
variable "region" {
  type    = string
  default = "us-east-1"
  validation {
    condition     = var.region == "us-east-1"
    error_message = "This first campaign is prepared for us-east-1."
  }
}
variable "name" {
  type    = string
  default = "sistec-campaign"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,25}$", var.name))
    error_message = "Use 3-26 lowercase letters, digits or hyphens."
  }
}
variable "domain" {
  type        = string
  default     = ""
  description = "Optional free or owned DNS hostname. Empty uses <application EIP>.sslip.io with Caddy HTTPS."
  validation {
    condition     = var.domain == "" || (can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.domain)) && !endswith(var.domain, ".example.com"))
    error_message = "Provide a real lowercase DNS hostname or leave empty for free sslip.io DNS."
  }
}
variable "superadmin_email" {
  type = string
  validation {
    condition     = can(regex("^[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}$", var.superadmin_email))
    error_message = "Provide the initial superadministrator email. Its password is generated outside Terraform."
  }
}
variable "route53_zone_id" {
  type        = string
  default     = ""
  description = "Optional existing public hosted zone ID. Empty means DNS is managed externally."
}
variable "app_instance_type" { default = "m7i-flex.large" }
variable "generator_instance_type" { default = "c7i-flex.large" }
variable "db_instance_class" { default = "db.t4g.micro" }
variable "create_generator" { default = true }
variable "protect_database" { default = true }
variable "skip_final_snapshot" {
  type        = bool
  default     = false
  description = "Only set true during an explicitly approved disposable-data teardown."
}
variable "monitoring" { default = true }
variable "backup_retention_days" {
  type        = number
  default     = 1
  description = "Keep automated backups enabled; one day supports the current AWS Free plan."
  validation {
    condition     = var.backup_retention_days >= 1 && var.backup_retention_days <= 35 && floor(var.backup_retention_days) == var.backup_retention_days
    error_message = "Automated backups must retain 1-35 complete days."
  }
}
variable "github_repository" {
  type    = string
  default = "Luzugamer/FinalAppsNube"
  validation {
    condition     = var.github_repository == "Luzugamer/FinalAppsNube"
    error_message = "Changing the trusted repository requires an explicit trust review."
  }
}
variable "github_owner_id" {
  type    = string
  default = "178255475"
  validation {
    condition     = var.github_owner_id == "178255475"
    error_message = "The immutable GitHub owner ID must match the verified owner."
  }
}
variable "github_repository_id" {
  type    = string
  default = "1481354913"
  validation {
    condition     = var.github_repository_id == "1481354913"
    error_message = "The immutable repository ID must match FinalAppsNube."
  }
}
