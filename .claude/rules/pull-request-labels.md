## Label issues and pull requests for the environments and builds they need

Labels start work in GitHub Actions. Add them when you open the issue or pull request, because some act only at one moment.

| Label | Goes on | Add it when | What it does |
| --- | --- | --- | --- |
| `needs-feature-environment` | the **issue** | The work has to be tried against its own backend before it merges. Exists once a cloud provider is installed. | Creates the branch `issue-<number>` and the feature environment `issue<number>` on it. Build the work on that branch. Removing the label, or closing the issue, destroys the environment. |
| `mobile` | the **pull request** into `main` | It changes what the mobile app ships: anything under `apps/mobile/`, or a package the app bundles (`packages/acme-api-client`, `packages/acme-api`, `packages/acme-tools`). | When the pull request merges, Mobile Deployment builds the iOS app with EAS profile `production` and uploads it to TestFlight. It never submits for App Review; a store release is still the owner's step. The pull request must raise `expo.version` in `apps/mobile/app.json` above main's; the **Mobile Version** check fails it otherwise. |

- A `mobile` pull request raises `expo.version` in `apps/mobile/app.json` above main's: the patch for fixes, the minor for new features. App Store Connect refuses a submission whose version was already submitted, and EAS raises only the build number, so every TestFlight build gets a version of its own. Two open `mobile` pull requests at the same version cannot both merge: the second raises its version again once the first is in main.
- `mobile` acts only on merge. Added after the merge, it does nothing: dispatch the Mobile Deployment workflow by hand instead.
- A `mobile` merge builds with the `production` profile, against the production API, but a merge to `main` deploys only the demo environment; production is deployed by dispatching the Deployment workflow. When the app needs an API change, deploy production before the `mobile` pull request merges, or dispatch it as the pull request merges, and say in the pull request which it needs.
- On a pull request `needs-feature-environment` does nothing: pull request checks have no right to change an environment. Put it on the issue, and deploy the branch to its environment with `m deploy-*`.
- Name every label you add, and why, in the issue or pull request description.
