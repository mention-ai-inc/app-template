# Configure a product

Start with `docs/getting-started.md`. Generate a new repository from the chosen language and cloud before renaming anything; the template checkout is not the destination.

`project.json` is the nonsecret configuration input. Use `m configure-project` to preview changes and `m configure-project -- --apply` to apply them. Apply writes the product's name, domain, repository and cloud identifiers into these places, and nowhere else:

| What | Where |
| --- | --- |
| The slug (`slug`) | The package directories `packages/<slug>-api`, `packages/<slug>-api-client` and `packages/<slug>-tools` (whichever the product holds; the old directories are removed), their npm names `@packages/<slug>-*`, the app package names `@<slug>/web` and `@<slug>/mcp`, the provider entry-point group `<slug>.cloud_provider`, and every other whole-word use of the slug in the root `AGENTS.md`, `README.md`, `package.json`, `pyproject.toml`, `eslint.config.mjs` and `.gcloudignore`, and in the files under `apps/`, `packages/`, `services/`, `internal/`, `library/`, `backfills/`, `control-plane/`, `infrastructure/`, `.github/`, `.agents/` and `docs/`. |
| The display name (`display_name`) | The same files, wherever the name is written as a proper noun, plus the web page title and the mobile app name. |
| The domain (`domain`) | Every host and address under the template's example domain (the web, API and admin hosts, test sign-in addresses) in the same files, and the mobile bundle identifier, which is the domain reversed (`<slug>.example.com` reversed while `domain` is empty). |
| The GitHub repository (`github_repository`) | The workflows' and Terraform's repository trust references. |
| Cloud identifiers (`cloud_values`) | The placeholders each field of `infrastructure/cli/provider/project.json` maps, in the paths it names. |
| Clerk (`clerk`) | The feature and production publishable keys and JWKS URLs in `infrastructure/terraform/modules/environment/`. |

The template's own launcher, `tools/mention-template`, its tests and `.project-template.json` keep the template's placeholder: they are the machinery that does the renaming. Apply then regenerates dependencies, API clients, and agent mirrors using repository commands, and formats the Python files it rewrote, since a renamed value can push a line past the formatter's length.

Provider fields and their validation patterns live in `infrastructure/cli/provider/project.json`; `docs/bootstrap.md` explains when each value becomes available. There is no global replacement of all-zero identifiers: some are protocol constants, such as Azure's registry token-login username.

Clerk's feature and production publishable keys and JWKS URLs are distinct fields. Secret keys stay in the provider secret store or an ignored local environment file. The runtime selects the JWKS URL from `CLERK_JWKS_URL`, not from an account/subscription identifier shared by multiple environments.

Review the generated diff before committing. Repeat configure-project when setup inputs change. Conflicting manual edits require reconciliation; the CLI will not overwrite them. If dependency installation or client generation fails, correct the error and repeat apply to finish regeneration.

After configuration, run formatting, checks, and tests through `m`; then continue with the selected cloud's bootstrap guide. The folder name is no longer an identity check for the CLI.
