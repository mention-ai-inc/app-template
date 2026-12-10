# Apps image

This directory is a backend language slot. `main` holds only this README; the language branch adds
the `Dockerfile` (and its sibling `Dockerfile.dockerignore`) that builds the image for one backend
app under `apps/`.

An app is a deployable written in the backend language that owns no aggregates, such as a chat bot
or a push deliverer. The template ships none: a product adds its apps at `apps/<name>` after it is
generated, next to the TypeScript surfaces (`apps/web`, `apps/mobile`, `apps/mcp`) that this image
never builds.

The contract the cloud branches build and deploy against, without knowing the language:

- build-arg `APP` names the directory under `apps/` to build;
- build-arg `FEATURE_ENVIRONMENT` is baked in as the environment variable of the same name;
- the image puts the same executables on `PATH` as the services image, for every component the app
  declares: `run-server-<name>` for each server (`run-server-rest` for a REST server), `run-pool-<type>s` (`executors`, `listeners`,
  `triggers`) for each pool, and `run-job-<name>` for each job; the deploy target supplies the
  command;
- the image installs every provider under `control-plane/providers/*`, as the services image does,
  so the cloud is selected by what is installed, and nothing from `services/*`.

An app, like a service, depends on `control-plane`, so a fresh lock of a new app or service resolves
FastAPI and `sentry-sdk` within the bounds `control-plane/pyproject.toml` sets (FastAPI below 0.166,
`sentry-sdk` below 3), the versions the control plane's servers run on. Widen those bounds there,
never in the app or service.

The build context is the repository root, so `Dockerfile.dockerignore` next to the `Dockerfile`
decides what the context contains.
