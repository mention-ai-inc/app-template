# Operations

Everything in this configuration is shared by every environment, so it is always applied in the
`default` workspace and never in a feature workspace: the account's VPC, the ECS cluster, the hosted
zone, the shared ECR repositories, the state bucket's siblings, and the roles CI assumes.

## Before the first apply

Terraform cannot create the account it runs in, the bucket it keeps its state in, or the role it
assumes to do either. `docs/bootstrap.md` section 1 lists them and section 6 the secrets the other
configurations read; this configuration creates `REDIS_PASSWORD` itself and adopts the hand-made
`terraform` role on its first apply. Destroy it only with `m destroy-operations` (section 11).

## Service quotas worth raising first

The defaults that bite a fresh account are the Fargate on-demand vCPU quota, the number of rules per
application load balancer listener, and the number of VPCs per region. Raise the first before the
first real deploy.
