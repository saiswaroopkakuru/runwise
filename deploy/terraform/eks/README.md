# Runwise on EKS (optional)

Terraform that stands up the full Runwise demo on AWS:

- a VPC across 3 availability zones (private subnets for nodes, public subnets for the NAT
  gateway and load balancers, one shared NAT gateway)
- an EKS cluster with one managed node group (2 x `t3.medium` by default)
- `kube-prometheus-stack` (Prometheus Operator, Prometheus, Alertmanager, Grafana), using the
  same values as the local kind demo (`deploy/kind/values-kube-prometheus-stack.yaml`)
- Runwise, from the Helm chart in this repo (`deploy/helm/runwise`), with its ServiceMonitor
  and PrometheusRule enabled

The local kind setup (`deploy/kind`) is the free way to try Runwise. Use this only when you
want to see it on a real managed cluster.

## Cost warning

**This creates resources that bill by the hour, whether or not you use them.** At us-west-2
on-demand prices, roughly:

| Resource                        | Approx. cost                     |
| ------------------------------- | -------------------------------- |
| EKS control plane               | ~$0.10 / hour                    |
| NAT gateway                     | ~$0.045 / hour + per GB processed |
| 2 x t3.medium nodes             | ~$0.08 / hour                    |
| EBS volumes, public IPv4, logs  | a few cents / hour               |

That is about $0.25 to $0.30 an hour, or $6 to $7 a day, if you forget it. Check current
pricing for your region, set a billing alarm, and **run `terraform destroy` when you are done.**

## Prerequisites

- Terraform >= 1.6
- AWS CLI v2, logged in to the account you want to use (`aws sts get-caller-identity`)
- `kubectl` and `helm` (only for poking at the cluster afterwards)
- IAM permissions to create VPC, EKS, EC2, IAM roles and KMS keys

The Kubernetes and Helm providers authenticate with `aws eks get-token`, so the `aws` CLI must
be on your `PATH` when you run Terraform.

## Apply

```bash
cd deploy/terraform/eks
cp terraform.tfvars.example terraform.tfvars   # edit region, tags, image...

# Secrets go in environment variables, never in a committed file.
export TF_VAR_anthropic_api_key=sk-ant-...      # only if llm_provider = "anthropic"
export TF_VAR_slack_webhook_url=https://hooks.slack.com/services/...   # optional

terraform init
terraform plan -out tfplan
terraform apply tfplan
```

A fresh apply takes about 15 to 20 minutes, most of it the EKS control plane.

Then point `kubectl` at the cluster (the exact command is in the `kubeconfig_command` output):

```bash
$(terraform output -raw kubeconfig_command)
kubectl -n runwise get pods
kubectl -n monitoring get pods
```

Send a test alert through the port-forwarded service:

```bash
kubectl -n runwise port-forward svc/runwise 8080:8080 &
../../../scripts/send-alert.sh ../../../examples/alert-error-rate.json
```

Open Grafana with `kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80`
and import `deploy/grafana/runwise-dashboard.json`.

## Destroy

```bash
terraform destroy
```

If you created any `Service` of type `LoadBalancer` or a PVC by hand, delete those first
(`kubectl delete svc,pvc --all -A` on a throwaway cluster), otherwise the load balancers and
EBS volumes they created are not tracked by Terraform and can block the VPC deletion or keep
billing.

## Remote state

This stack uses local state (`terraform.tfstate` in this directory), which is fine for a
one-person throwaway demo. For real use, store state in S3 with a DynamoDB table for locking,
so the state survives your laptop and two people can never apply at once. Create the bucket
(versioned, encrypted, public access blocked) and the table (partition key `LockID`, type
string) once, outside this stack, then uncomment the backend block in `versions.tf`:

```hcl
terraform {
  backend "s3" {
    bucket         = "my-terraform-state-bucket"
    key            = "runwise/eks/terraform.tfstate"
    region         = "us-west-2"
    dynamodb_table = "terraform-locks"
    encrypt        = true
  }
}
```

and run `terraform init -migrate-state`.

## Hardening notes

This is a demo, not a production baseline. Before using it for anything real:

- Restrict the public API endpoint (`cluster_endpoint_public_access_cidrs`) or make it private.
- Use one NAT gateway per AZ (`single_nat_gateway = false`) if you need AZ redundancy.
- Keep the Anthropic key and Slack URL in AWS Secrets Manager with External Secrets, and set
  `secrets.existingSecret` in the chart instead of passing values through Terraform state.
  Values passed with `set_sensitive` are hidden in plan output but still stored in state.
- Pin `kube_prometheus_stack_version` so applies are repeatable.

## Inputs

| Name                            | Default                            | Description                                     |
| ------------------------------- | ---------------------------------- | ----------------------------------------------- |
| `region`                        | `us-west-2`                        | AWS region                                      |
| `cluster_name`                  | `runwise-demo`                     | EKS cluster and VPC name                        |
| `kubernetes_version`            | `1.31`                             | EKS version                                     |
| `node_instance_types`           | `["t3.medium"]`                    | Node instance types                             |
| `node_desired_size`             | `2`                                | Number of nodes                                 |
| `tags`                          | `{}`                               | Extra tags for every resource                   |
| `kube_prometheus_stack_version` | `null` (latest)                    | Chart version to install                        |
| `runwise_image_repository`      | `ghcr.io/saiswaroopkakuru/runwise` | Runwise image                                   |
| `runwise_image_tag`             | `""` (chart appVersion)            | Runwise image tag                               |
| `llm_provider`                  | `mock`                             | `mock` or `anthropic`                           |
| `anthropic_api_key`             | `""` (sensitive)                   | Required when `llm_provider = "anthropic"`      |
| `slack_webhook_url`             | `""` (sensitive)                   | Optional Slack incoming webhook for reports     |

## Outputs

`cluster_name`, `cluster_endpoint`, `region`, `kubeconfig_command`.
