terraform {
  required_version = ">= 1.11, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.75.0"
    }
  }
}

# Offline prototype. Impossible account allowlist prevents a real plan/apply.
provider "aws" {
  region              = "us-east-2"
  allowed_account_ids = ["000000000000"]
}
