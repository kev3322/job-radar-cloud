terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.region

  # Every resource gets these tags, so the project's resources are easy to find (and to check that
  # nothing was left behind after `terraform destroy`).
  default_tags {
    tags = {
      Project   = "job-radar-cloud"
      ManagedBy = "terraform"
    }
  }
}
