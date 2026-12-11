terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 2.13"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.30"
    }
  }

  # Local state is fine for a throwaway demo. For anything shared or long-lived, keep state
  # in S3 with DynamoDB locking so two applies can never run at once. Create the bucket and
  # table first (once, outside this stack), then uncomment and run `terraform init -migrate-state`.
  #
  # backend "s3" {
  #   bucket         = "my-terraform-state-bucket"
  #   key            = "runwise/eks/terraform.tfstate"
  #   region         = "us-west-2"
  #   dynamodb_table = "terraform-locks"
  #   encrypt        = true
  # }
}
