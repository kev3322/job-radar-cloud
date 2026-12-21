variable "region" {
  description = "AWS region for every resource."
  type        = string
  default     = "us-east-2"
}

variable "allowed_cidr" {
  description = "The only address range allowed to call the API, e.g. \"203.0.113.10/32\" (one IP)."
  type        = string

  validation {
    condition     = can(cidrhost(var.allowed_cidr, 0)) && var.allowed_cidr != "0.0.0.0/0"
    error_message = "allowed_cidr must be a valid CIDR and must not open the API to the whole internet."
  }
}

variable "instance_type" {
  description = "EC2 instance type. Limited to small Graviton (arm64) types covered by the free plan."
  type        = string
  default     = "t4g.micro"

  validation {
    condition     = contains(["t4g.micro", "t4g.small"], var.instance_type)
    error_message = "Use t4g.micro or t4g.small: arm64 (the AMI is arm64) and covered by the free plan."
  }
}

variable "github_repository" {
  description = <<-EOT
    The repository whose main branch may deploy, as GitHub writes it in the OIDC token's "sub" claim:
    owner@owner_id/name@repository_id. The numeric ids never change, so a deleted and re-created
    repository (or account) with the same name gets no access.
  EOT
  type        = string
  default     = "kev3322@139300181/job-radar-cloud@1492889695"
}

variable "root_volume_gib" {
  description = "Size of the encrypted root disk, in GiB."
  type        = number
  default     = 8
}
