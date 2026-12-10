# Services

This directory is a backend language slot. On `main` it holds only this file; the language branch
adds one directory per service, `notes` being the sample that ships with the template.

A service is a directory under `services/` that holds at least one file git tracks or would track (not ignored). Every place that lists services uses that rule: `m doctor`, `m deployment-settings` (`tools/mention-template/src/mention_template/setup.py` `services()`) and the change set from `infrastructure/cli/_helpers/get_changed.py`; ignored leftovers such as `.venv` do not make one.

Whatever the language, a service is one deployable unit with its own tests, its own dependency
manifest and lockfile, and the components the cloud branches deploy without reading its code:

| Component | Executable on `PATH` in the services image | Deploy target |
| --- | --- | --- |
| REST server | `run-server-rest` | `m deploy-<service>-server-rest` |
| Pool | `run-pool-<type>s` | `m deploy-<service>-pool-<name>` |
| Job | `run-job-<name>` | `m deploy-<service>-job-<name>` |

`infrastructure/docker/services/Dockerfile` (also from the language branch) builds that image from
build-arg `SERVICE`, and `infrastructure/cli/language/service-components` lists the components each
service declares. Services talk to each other only through commands and events over the outbox; see
`.agents/rules/service-boundaries.md`.

`docs/add-service.md` lists every place a new service is registered and `docs/remove-sample.md`
retires `notes`.
