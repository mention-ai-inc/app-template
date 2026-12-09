module "service-docker-images" {
  source = "../../modules/ecr-repository"

  repository_name = "${local.feature_environment}services"
  readers         = concat([for role in module.service-task-role : role.arn], [module.task-execution-role.arn])
}

output "service_repository_url" {
  description = "Repository every service image is pushed to."
  value       = module.service-docker-images.repository_url
}

module "app-docker-images" {
  source = "../../modules/ecr-repository"
  count  = length(var.apps) > 0 ? 1 : 0

  repository_name = "${local.feature_environment}apps"
  readers         = concat([for name, role in module.service-task-role : role.arn if contains(keys(var.apps), name)], [module.task-execution-role.arn])
}
