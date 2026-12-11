# Optional cloud deploy of the Runwise demo on AWS:
#   VPC (3 AZs, one NAT gateway) -> EKS (one managed node group)
#   -> kube-prometheus-stack (Prometheus, Alertmanager, Grafana) -> Runwise (local Helm chart)
#
# This costs real money while it runs. See README.md, and `terraform destroy` when done.

provider "aws" {
  region = var.region
}

data "aws_availability_zones" "available" {
  state = "available"

  filter {
    name   = "opt-in-status"
    values = ["opt-in-not-required"]
  }
}

locals {
  vpc_cidr = "10.0.0.0/16"
  azs      = slice(data.aws_availability_zones.available.names, 0, 3)

  tags = merge(
    {
      Project   = "runwise"
      Cluster   = var.cluster_name
      ManagedBy = "terraform"
    },
    var.tags,
  )

  # Chart keys -> secret values. Only non-empty ones are passed to Helm, so an unset key
  # never overwrites a Secret managed some other way.
  runwise_secret_values = {
    "secrets.anthropicApiKey" = var.anthropic_api_key
    "secrets.slackWebhookUrl" = var.slack_webhook_url
  }
  # nonsensitive() here only reveals whether a value is empty, never the value itself.
  runwise_secret_keys = toset([
    for key, value in local.runwise_secret_values : key if nonsensitive(value != "")
  ])
}

################################################################################
# Network
################################################################################

module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 5.0"

  name = var.cluster_name
  cidr = local.vpc_cidr
  azs  = local.azs

  # Nodes live in private subnets; public subnets hold the NAT gateway and load balancers.
  private_subnets = [for i, az in local.azs : cidrsubnet(local.vpc_cidr, 4, i)]
  public_subnets  = [for i, az in local.azs : cidrsubnet(local.vpc_cidr, 8, i + 48)]

  enable_nat_gateway   = true
  single_nat_gateway   = true # one NAT for all AZs: cheaper, but not AZ-redundant
  enable_dns_hostnames = true
  enable_dns_support   = true

  # Let the AWS load balancer integrations find the right subnets.
  public_subnet_tags = {
    "kubernetes.io/role/elb" = 1
  }
  private_subnet_tags = {
    "kubernetes.io/role/internal-elb" = 1
  }

  tags = local.tags
}

################################################################################
# EKS
################################################################################

module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 20.0"

  cluster_name    = var.cluster_name
  cluster_version = var.kubernetes_version

  # The API endpoint is reachable from the internet (still authenticated with IAM) so
  # `kubectl` and the Helm provider work from a laptop. For real use, restrict it with
  # cluster_endpoint_public_access_cidrs = ["<your office/VPN CIDR>"], or turn public
  # access off and reach the API through a VPN or bastion.
  cluster_endpoint_public_access = true

  # Grants the identity running `terraform apply` cluster-admin through an EKS access entry.
  enable_cluster_creator_admin_permissions = true

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  cluster_addons = {
    coredns    = {}
    kube-proxy = {}
    vpc-cni    = {
      before_compute = true
    }
    eks-pod-identity-agent = {}
  }

  eks_managed_node_groups = {
    default = {
      ami_type       = "AL2023_x86_64_STANDARD"
      instance_types = var.node_instance_types

      min_size     = 1
      max_size     = var.node_desired_size + 1
      desired_size = var.node_desired_size

      labels = {
        workload = "runwise-demo"
      }
    }
  }

  tags = local.tags
}

################################################################################
# Kubernetes and Helm providers, authenticated with short-lived tokens from
# `aws eks get-token` so no static kubeconfig or credentials end up in state.
################################################################################

provider "kubernetes" {
  host                   = module.eks.cluster_endpoint
  cluster_ca_certificate = base64decode(module.eks.cluster_certificate_authority_data)

  exec {
    api_version = "client.authentication.k8s.io/v1beta1"
    command     = "aws"
    args        = ["eks", "get-token", "--cluster-name", module.eks.cluster_name, "--region", var.region]
  }
}

provider "helm" {
  kubernetes {
    host                   = module.eks.cluster_endpoint
    cluster_ca_certificate = base64decode(module.eks.cluster_certificate_authority_data)

    exec {
      api_version = "client.authentication.k8s.io/v1beta1"
      command     = "aws"
      args        = ["eks", "get-token", "--cluster-name", module.eks.cluster_name, "--region", var.region]
    }
  }
}

resource "kubernetes_namespace_v1" "monitoring" {
  metadata {
    name = "monitoring"
  }

  depends_on = [module.eks]
}

resource "kubernetes_namespace_v1" "runwise" {
  metadata {
    name   = "runwise"
    labels = {
      "app.kubernetes.io/part-of" = "runwise"
    }
  }

  depends_on = [module.eks]
}

################################################################################
# Monitoring stack: Prometheus Operator, Prometheus, Alertmanager, Grafana.
# Reuses the kind values so the cloud and local demos behave the same; the
# Alertmanager config there routes alerts to Runwise.
################################################################################

resource "helm_release" "kube_prometheus_stack" {
  name       = "kube-prometheus-stack"
  repository = "https://prometheus-community.github.io/helm-charts"
  chart      = "kube-prometheus-stack"
  version    = var.kube_prometheus_stack_version
  namespace  = kubernetes_namespace_v1.monitoring.metadata[0].name

  values = [
    file("${path.module}/../../kind/values-kube-prometheus-stack.yaml"),
  ]

  # CRDs and several components: give it time on a fresh cluster.
  timeout = 900
  wait    = true

  depends_on = [module.eks]
}

################################################################################
# Runwise, from the chart in this repo.
################################################################################

resource "helm_release" "runwise" {
  name      = "runwise"
  chart     = "${path.module}/../../helm/runwise"
  namespace = kubernetes_namespace_v1.runwise.metadata[0].name

  set {
    name  = "image.repository"
    value = var.runwise_image_repository
  }

  set {
    name  = "image.tag"
    value = var.runwise_image_tag
  }

  set {
    name  = "config.llmProvider"
    value = var.llm_provider
  }

  set {
    name  = "config.contextProvider"
    value = "kubernetes"
  }

  # Scrape Runwise and load its own SLO alerts into the kube-prometheus-stack Prometheus.
  set {
    name  = "serviceMonitor.enabled"
    value = "true"
  }

  set {
    name  = "serviceMonitor.labels.release"
    value = helm_release.kube_prometheus_stack.name
  }

  set {
    name  = "prometheusRule.enabled"
    value = "true"
  }

  set {
    name  = "prometheusRule.labels.release"
    value = helm_release.kube_prometheus_stack.name
  }

  dynamic "set_sensitive" {
    for_each = local.runwise_secret_keys

    content {
      name  = set_sensitive.value
      value = local.runwise_secret_values[set_sensitive.value]
    }
  }

  wait    = true
  timeout = 300

  lifecycle {
    precondition {
      condition     = var.llm_provider != "anthropic" || nonsensitive(var.anthropic_api_key != "")
      error_message = "llm_provider is \"anthropic\" but anthropic_api_key is empty. Set TF_VAR_anthropic_api_key or use llm_provider = \"mock\"."
    }
  }

  # The ServiceMonitor and PrometheusRule CRDs come from kube-prometheus-stack.
  depends_on = [helm_release.kube_prometheus_stack]
}
