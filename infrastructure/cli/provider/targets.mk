export SUBSCRIPTION_ID := 00000000-0000-0000-0000-000000000000
export TENANT_ID := 00000000-0000-0000-0000-000000000000
export OPERATIONS_RESOURCE_GROUP := operations-0000
export PRODUCTION_RESOURCE_GROUP := production-0000
export FEATURE_RESOURCE_GROUP := feature-0000
export CONTAINER_REGISTRY_NAME := operations0000
export AZURE_REGION ?= eastus
PROVIDER_PYTHON_APPS := $(patsubst apps/%/pyproject.toml,%,$(wildcard apps/*/pyproject.toml))

# provider local
build-service-%:
	@infrastructure/cli/provider/deployment/build-service $*
build-app-%:
	@infrastructure/cli/provider/deployment/build-app $*
environment-settings:
	@infrastructure/cli/provider/deployment/environment-settings
build-admin:
	@infrastructure/cli/provider/deployment/build-admin
build-backfills:
	@infrastructure/cli/provider/deployment/build-backfills
list-cache-keys:
	@infrastructure/cli/provider/deployment/list-cache-keys

# deployment
deploy-admin:
	@infrastructure/cli/provider/deployment/deploy-admin
$(addprefix deploy-,$(PROVIDER_PYTHON_APPS)):
	@infrastructure/cli/provider/deployment/deploy $(@:deploy-%=%)
deploy-%:
	@SERVICE=$$(echo $* | awk -F'-' '{print $$1}')
	@NUM_PARTS=$$(echo $* | awk -F'-' '{print NF}')
	@if [ $$NUM_PARTS -ge 3 ]; then
		COMPONENT_TYPE=$$(echo $* | awk -F'-' '{print $$2}')
		COMPONENT_NAME=$$(echo $* | sed 's/^[^-]*-[^-]*-//')
		infrastructure/cli/provider/deployment/deploy $$SERVICE $$COMPONENT_TYPE $$COMPONENT_NAME
	elif [ "$$SERVICE" == "changes" ]; then
		infrastructure/cli/provider/deployment/deploy
	elif [ $$NUM_PARTS -eq 1 ]; then
		infrastructure/cli/provider/deployment/deploy $$SERVICE
	else
		echo "Invalid invocation $*"
		exit 1
	fi
build-missing-images:
	@infrastructure/cli/provider/deployment/build-missing-images
terraform-operations:
	@infrastructure/cli/provider/deployment/run-terraform -f operations -o apply
terraform-services:
	@infrastructure/cli/provider/deployment/run-terraform -f services -o apply
terraform-plan-destroy-operations:
	@infrastructure/cli/provider/deployment/run-terraform -f operations -o plan-destroy
destroy-operations:
	@infrastructure/cli/provider/deployment/destroy-operations
terraform-mcp:
	@infrastructure/cli/provider/deployment/run-terraform -f mcp -o apply
terraform-admin:
	@infrastructure/cli/provider/deployment/run-terraform -f admin -o apply
create-feature-environment:
	@infrastructure/cli/provider/deployment/create-feature-environment
destroy-feature-environment:
	@infrastructure/cli/provider/deployment/destroy-feature-environment
clear-feature-environment:
	@SKIP_CLERK=$(SKIP_CLERK) infrastructure/cli/provider/deployment/run-clear-feature-environment $(ARGS)
list-feature-environments:
	@infrastructure/cli/provider/deployment/list-feature-environments
ensure-feature-environment:
	@infrastructure/cli/provider/deployment/ensure-feature-environment

terraform-plan-%:
	@infrastructure/cli/provider/deployment/run-terraform -f $* -o plan
github-subject-prefix:
	@infrastructure/cli/provider/deployment/github-subject-prefix

format-terraform:
	@infrastructure/cli/provider/check-onboarding format
check-cloud-onboarding:
	@infrastructure/cli/provider/check-onboarding check
