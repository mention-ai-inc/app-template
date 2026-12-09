# Mobile app

The Expo app under `apps/mobile` is built and distributed with EAS. It is on when `surfaces.mobile` is `true` in project.json; the mobile workflows skip their work when it is off.

## Releasing to TestFlight

Label a pull request into `main` with `mobile` when it changes what the app ships: anything under `apps/mobile/`, or a package the app bundles (`packages/<slug>-api`, `packages/<slug>-api-client`, and `packages/<slug>-tools`, whose manifest the API client imports and re-exports).

- **Mobile Version** (`.github/workflows/mobile-version.yaml`) fails a `mobile` pull request unless `expo.version` in `apps/mobile/app.json` is higher than main's. Raise the patch for fixes and the minor for new features. App Store Connect refuses a version it has already received, and EAS raises only the build number, so every TestFlight build needs a version of its own. Two open `mobile` pull requests at the same version cannot both merge: the second raises its version again once the first is in main.
- **Mobile Deployment** (`.github/workflows/mobile-deployment.yaml`) runs when a `mobile` pull request merges: it builds the iOS app with EAS profile `production` from the merge commit and uploads that build, by its id, to TestFlight with `eas submit`. It never submits for App Review; a store release is a manual step in App Store Connect. Runs are not queued behind one another: every merge starts its own run, EAS queues the builds, and each run submits only the build it made, so every `mobile` merge's version reaches TestFlight however many merge in a row.
- The label acts only on merge. Added after the merge, it does nothing: dispatch Mobile Deployment by hand, choosing the profile, platform, and whether to submit.
- A `mobile` merge builds with the `production` profile, against the production API, but a merge to `main` deploys only the demo environment; production is deployed by dispatching the Deployment workflow. When the app needs an API change, deploy production before the `mobile` pull request merges, or dispatch it as the pull request merges, and say in the pull request which it needs.

The workflows need the GitHub secret `EXPO_TOKEN`. The EAS project (`expo.extra.eas.projectId` and `expo.owner` in app.json, written by `eas init`), the App Store Connect app, and `eas submit` credentials are set up once with `eas init` and `eas credentials`; bundle identifiers come from the domain in project.json. Non-interactive TestFlight upload also needs either `ascAppId` in `submit.production.ios` in `eas.json` or an App Store Connect API key configured in EAS. Public build-time values such as `EXPO_PUBLIC_CLERK_PUBLISHABLE_KEY` are EAS environment variables of the `production` and `preview` environments.

## Builds

EAS builds iOS on the `macos-tahoe-26.6-xcode-27.2` image. Apps built with the iOS 27 SDK must adopt the UIKit scene life cycle, which `plugins/with-ios-scene-lifecycle` adds, and Xcode 27 rejects pod targets below iOS 15, which `plugins/with-ios-pod-deployment-target-floor` raises to the app's deployment target. The `production-sim` profile builds the production configuration for the iOS simulator.

## Sentry

The app reports crashes and errors to Sentry when `monitoring.sentry` is `true` in project.json and a DSN is configured:

- `lib/sentry.ts` initialises `@sentry/react-native` with `EXPO_PUBLIC_SENTRY_DSN`, tags the environment (`EXPO_PUBLIC_FEATURE_ENVIRONMENT`, or `production`), and records navigation and the signed-in user and organization. Releases are tagged by the SDK from the bundle identifier, version, and build number. Without a DSN, and in development, it sends nothing.
- The root error boundary reports render errors, and the root layout is wrapped by `Sentry.wrap`.
- The `@sentry/react-native` config plugin in app.json uploads source maps and debug symbols during EAS builds. It reads `SENTRY_ORG`, `SENTRY_PROJECT`, and `SENTRY_AUTH_TOKEN` from EAS environment variables; set `EXPO_PUBLIC_SENTRY_DSN` there too. The `preview` and `production` profiles set `SENTRY_ALLOW_FAILURE`, so a missing token does not fail the build; `development` skips the upload. For a local Release archive, export `SENTRY_AUTH_TOKEN` or set `SENTRY_DISABLE_AUTO_UPLOAD=true`.

With `monitoring.sentry` off, `m configure-project` leaves the Sentry plugin out of app.json, so builds upload nothing; leave `EXPO_PUBLIC_SENTRY_DSN` unset and the SDK stays inert.
