variable "region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "us-west-2"
}

variable "cluster_name" {
  description = "Name of the EKS cluster. Also used for the VPC and as a tag prefix."
  type        = string
  default     = "runwise-demo"
}

variable "kubernetes_version" {
  description = "EKS control plane version."
  type        = string
  default     = "1.31"
}

variable "node_instance_types" {
  description = "Instance types for the managed node group. t3.medium fits Runwise, flaky-api and kube-prometheus-stack."
  type        = list(string)
  default     = ["t3.medium"]
}

variable "node_desired_size" {
  description = "Number of worker nodes."
  type        = number
  default     = 2

  validation {
    condition     = var.node_desired_size >= 1 && var.node_desired_size <= 10
    error_message = "node_desired_size must be between 1 and 10."
  }
}

variable "tags" {
  description = "Extra tags added to every AWS resource."
  type        = map(string)
  default     = {}
}

variable "kube_prometheus_stack_version" {
  description = "kube-prometheus-stack chart version. Pin it for repeatable deploys; null installs the latest."
  type        = string
  default     = null
}

variable "runwise_image_repository" {
  description = "Container image repository for Runwise."
  type        = string
  default     = "ghcr.io/saiswaroopkakuru/runwise"
}

variable "runwise_image_tag" {
  description = "Runwise image tag. Empty uses the chart appVersion."
  type        = string
  default     = ""
}

variable "llm_provider" {
  description = "Summarizer backend: \"mock\" (rule-based, no key, no network) or \"anthropic\"."
  type        = string
  default     = "mock"

  validation {
    condition     = contains(["mock", "anthropic"], var.llm_provider)
    error_message = "llm_provider must be \"mock\" or \"anthropic\"."
  }
}

variable "anthropic_api_key" {
  description = "Anthropic API key, required when llm_provider is \"anthropic\". Pass it with TF_VAR_anthropic_api_key, never in a committed file."
  type        = string
  default     = ""
  sensitive   = true
}

variable "slack_webhook_url" {
  description = "Optional Slack incoming-webhook URL that receives every triage report."
  type        = string
  default     = ""
  sensitive   = true
}
