terraform {
  required_version = ">= 1.11, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.75.0"
    }
  }
}

# A mock-only default. The reviewed live adapter binds a single account
# before the plan, including the first bootstrap operation.
variable "expected_account" {
  type    = string
  default = "000000000000"
  validation {
    condition     = can(regex("^[0-9]{12}$", var.expected_account))
    error_message = "Expected one account identifier."
  }
}
provider "aws" {
  region              = "us-east-2"
  allowed_account_ids = [var.expected_account]
}
