# Azure investigation access

Every environment lives in one Azure subscription, so there is no subscription to switch between —
only a resource group to name and a resource-name prefix to get right. Production is
`production-0000`, every feature environment shares `feature-0000`, and the registry, DNS
zone and shared secrets are in `operations-0000`.

## Credentials

Engineers hold the roles `modules/permissions` grants them: Reader, Monitoring Reader, Service Bus
Data Receiver and Sender, Key Vault Secrets User and Storage Blob Data Reader everywhere, plus
Contributor, Key Vault Secrets Officer, Storage Blob Data Contributor, DocumentDB Account Contributor
and Redis Cache Contributor on the feature resource group only. Sign in with the subscription
`infrastructure/cli/provider/envrc` sets:

```bash
az login
az account show
```

There are no client secrets, and you should never create one. CI authenticates through the Entra
federated credentials in `modules/github-federation` instead, which `azure/login@v2` exchanges a
GitHub OIDC token for.

Cosmos DB data access is **not** an Azure RBAC role. It is granted separately as a Cosmos data-plane
role assignment (`azurerm_cosmosdb_sql_role_assignment`), which is why Contributor on the resource
group still cannot read a document.

CI signs in as one of three federated identities. `Acme Pull Request Checks` (`PULL_REQUEST_CLIENT_ID`,
subject `pull_request`) reads the feature environments for `validate-schemas` and changes nothing.
`Acme GitHub Actions CI` (`AZURE_CLIENT_ID`, subject `main`) applies services, admin, MCP and web Terraform and builds and deploys,
with roles on the production and feature resource groups and nothing on the subscription.
`Acme Terraform` (`AZURE_OPERATIONS_CLIENT_ID`) holds Owner on the subscription and is reachable only from
the reviewed `operations` GitHub environment; it applies operations Terraform alone.
`infrastructure/terraform/configurations/operations/README.md` lists both identities' roles. A
backfill job runs as `<env>admin-backfill`, which holds the data role on the environment's database;
an engineer starts it through `backfill_operators`, not with a data role of their own.

## Reading logs

Container Apps logs land in the environment's Log Analytics workspace, and are queried with KQL:

```bash
WORKSPACE=$(az monitor log-analytics workspace show \
  --resource-group feature-0000 --workspace-name feature-0000-logs \
  --query customerId --output tsv)

az monitor log-analytics query --workspace "$WORKSPACE" --analytics-query "
  ContainerAppConsoleLogs_CL
  | where ContainerAppName_s == 'demonotes-p-listeners'
  | where TimeGenerated > ago(1h)
  | project TimeGenerated, Log_s
  | order by TimeGenerated desc
  | take 200"
```

`ContainerAppConsoleLogs_CL` carries what the container wrote to stdout; `ContainerAppSystemLogs_CL`
carries what the platform did to it (image pulls, probe failures, revision activation), which is where
a deploy that never came up explains itself. Structured fields the application logged are inside
`Log_s`, so `extend parsed = parse_json(Log_s) | where parsed.component_name == '...'` is how you
narrow to one handler within a pool.

`az containerapp logs show --name <app> --resource-group <rg> --follow` tails the live stream and is
the fastest way to watch a deploy land, but it reads only the running revision and keeps no history.

## Reading the document store

One database per environment, one container per service:

```bash
az cosmosdb sql container query \
  --account-name feature-0000 --resource-group feature-0000 \
  --database-name "<environment>acme" --name notes \
  --query-text "SELECT * FROM c WHERE c.partitionKey = '<organization id>' AND c.documentType = '<environment>notes_notes'"
```

Always give `partitionKey` in the predicate. A query without one fans out across every physical
partition, costs request units on all of them, and on production is the easiest way to exhaust the
account's autoscale ceiling while learning nothing the partition-bounded query would not have told
you.

## Reaching the cache

Azure Cache for Redis has a public endpoint, TLS on port 6380, authenticated with an access key that
Terraform writes to the environment's Key Vault as `<environment>-REDIS-PASSWORD`. So unlike the other
clouds, `m list-cache-keys` works from a laptop: it reads the host from the cache resource and the key
from Key Vault, then scans over TLS. `m clear-feature-environment` flushes it the same way. Neither
will touch production — both refuse without a feature environment.
