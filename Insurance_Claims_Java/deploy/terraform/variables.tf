variable "run_id" {
  type = string
  validation {
    condition     = can(regex("^[a-f0-9]{16}$", var.run_id))
    error_message = "Use a fresh 16-character lowercase hex run identifier."
  }
}

variable "revision" {
  type        = string
  description = "Full commit used to build both immutable Java images."
  validation {
    condition     = can(regex("^[a-f0-9]{40}$", var.revision))
    error_message = "Expected a full git SHA."
  }
}

variable "stage" {
  type    = string
  default = "foundation"
  validation {
    condition     = contains(["foundation", "runtime", "portals", "login"], var.stage)
    error_message = "Unknown deployment stage."
  }
}

variable "subnets" {
  type    = set(string)
  default = []
  validation {
    condition     = !contains(["portals", "login"], var.stage) || (length(var.subnets) == 2 && alltrue([for s in var.subnets : can(regex("^subnet-([a-f0-9]{8}|[a-f0-9]{17})$", s))]))
    error_message = "The portals need two distinct subnet IDs."
  }
}

variable "origins" {
  type    = map(string)
  default = {}
  validation {
    condition     = var.stage == "login" ? (toset(keys(var.origins)) == toset(["customer", "adjuster"]) && length(distinct(values(var.origins))) == 2 && alltrue([for url in values(var.origins) : can(regex("^https://[a-z0-9-]+[.]ecs[.]us-east-2[.]on[.]aws$", url))])) : length(var.origins) == 0
    error_message = "Only login accepts origins. Use two distinct Ohio ECS HTTPS origins."
  }
}

data "aws_caller_identity" "current" {}

locals {
  account = data.aws_caller_identity.current.account_id
  prefix  = "claims-demo-${var.run_id}"
  users   = { customer = "taylor-demo", adjuster = "adjuster-demo" }
  portals = contains(["portals", "login"], var.stage) ? local.users : {}
  runtime = var.stage != "foundation"
  login   = var.stage == "login"
}

variable "evidence_key_arn" {
  type        = string
  description = "Existing workload key in the target account and region."
  validation {
    condition     = can(regex("^arn:aws:kms:us-east-2:${local.account}:key/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|mrk-[0-9a-f]{32})$", var.evidence_key_arn))
    error_message = "Use an Ohio KMS key belonging to this account."
  }
}

variable "disposable" {
  type        = bool
  default     = false
  description = "Allow deletion of versions and images in this run's dedicated demo bucket and repositories only."
}
