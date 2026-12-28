# Setup verification

Fresh-account onboarding is **unverified** until a walkthrough is recorded for a specific cloud and revision. Automated tests validate generation and configuration; they do not prove a live cloud deployment.

## Automated verification — September 16, 2026

Tested on macOS against shared revision `ead7331`, with cloud snapshots `fdabec8` (GCP), `efda600` (AWS), and `b123ee8` (Azure).

- Setup tests: 36 passed. The separate real-snapshot suite passed all 12 tests, including minimal deployment sequencing, deployment failure propagation, and health-check timeouts using stubbed cloud operations.
- Exported each cloud into a fresh repository and ran the full configure-project apply, including dependency installation and API-client generation. A second preview reported zero changes for all three.
- Local doctor, agent guidance parity, and frontend/backend checks passed in all three generated projects after repository formatting.
- Terraform initialized with backends disabled and validated all five configurations on each cloud, for 15 successful validations.
- Authentication configuration tests: 4 passed.

Generated projects used the default web-only profile with monitoring disabled; Terraform validation covered every surface. No cloud resources were provisioned. Cloud permissions, DNS, CI credentials, sign-in, summarization, persistence, and live cleanup still need a fresh-account walkthrough.

## Language-and-cloud leaves — October 10, 2026

Products and release snapshots are now generated from the leaf branches `python/gcp`, `python/aws`,
and `python/azure` rather than from `cloud/*`. `project.json` records `language` beside `cloud`, and
each is verified against the installed backend and provider manifests. Verified locally on macOS at
main revision `8735520`:

- Launcher tests: 65 passed (9 installed-distribution cases skipped until artifacts exist).
- Setup tests: 96 passed; the real-snapshot suite passed all 12 tests against the three leaves.
- `m build-template-release` produced the wheel, the source distribution, and the three leaf archives
  `python-aws.tar.gz`, `python-gcp.tar.gz`, `python-azure.tar.gz`. The installed-distribution suite
  passed all 9 tests, covering every agent, language, and cloud combination (six cases) plus the
  manifest and distribution checks.
- A product generated from `python/gcp` completed `m configure-project -- --apply`, including
  dependency installation, API-client generation, and agent guidance parity; its next preview reported
  zero changes. Local doctor passed; cloud doctor stopped at the unset cloud identifiers, as expected
  without an account.

No cloud resources were provisioned. Live sign-in, summarization, persistence, and cleanup remain as
previously recorded.

## The whole app on one machine — December 27, 2026

Tried on macOS with placeholder Clerk and Gemini keys, on a scratch merge of `python/gcp` `6e92131`,
`claude/issue-15-local` `f7c644b` and `claude/issue-15-python` `f671846`. With `m run-local`, every process
started; the notes health route answered directly and through port 3000; a request without a token got
401; a stored note went through the trigger, listener and executor pools as far as the call to Gemini,
which failed because outbound network was denied; Ctrl-C, SIGTERM and a failed process each left nothing running.

With placeholder keys the page is served but stays blank, because the app waits for Clerk.

**Unverified**, for want of development Clerk and Gemini keys and walk users: signing in, a real
summary, `W-001` and `W-002` against it, and any run in a cloud session.

## Recording a live walkthrough

After testing, record the source revision, cloud, date, local platform, which surfaces were enabled, whether the published instructions alone were sufficient, and the results of sign-in, organization creation, note creation, summarization, persistence, and cleanup. Record blockers and manual workarounds explicitly. Never record credentials here.

## Standalone launcher beta — September 17, 2026 (UTC)

Launcher implementation `823949f`, package `0.1.0b1`, tested on macOS:

- All 25 launcher tests passed on Python 3.11 and 3.13. Terminal tests cover both agent adapters, exit codes, interruption, and resume with unchanged configuration.
- All 36 setup tests and 12 real-cloud-snapshot tests passed after moving the engine into the package.
- Built the wheel, source distribution, and three pinned cloud archives with `m build-template-release`. All 8 installed-distribution tests passed outside the checkout, covering all six agent/cloud combinations. Download responses and agent executables are substituted in these tests; archive checksums and actual project initialization still run.
- Full repository checks and agent parity passed. An AWS-generated project completed real dependency installation and API generation through configure-project; its next preview reported zero changes and local doctor passed.
- The installed wheel opened Claude Code `2.1.274` and Codex CLI `0.154.0` in their respective generated projects and displayed their native trust prompts. Both sessions were exited at those prompts. This verifies interactive handoff, not authenticated agent conversation or live onboarding.

At the time of these local checks, the package and snapshots were unpublished and the
macOS/Linux CI matrices had not run on GitHub. The publication checks below supersede
that status. Authenticated guided conversations, fresh-account cloud walkthroughs, and
live cleanup remain unverified.

## Public beta publication — September 17, 2026

Published `mention-template==0.1.0b1` through GitHub Actions run `35167363080`, from shared
revision `44d629f`. Release build and installed-distribution checks passed on both Linux
and macOS. The three snapshot archives are public in GitHub release `template-v0.1.0b1`.

An uncached `uvx mention-template --version` resolved the package from PyPI and returned
`0.1.0b1`. A separate invocation of exactly `uvx mention-template` from an empty temporary
directory completed the interactive choices, downloaded the public AWS snapshot, created
an independent project, and opened Claude Code at its native trust prompt. No local wheel,
template checkout, mocked download, or GitHub authentication was needed. The session was
exited at the trust prompt; authenticated onboarding and live cloud deployment remain unverified.

## GCP onboarding corrections and next beta candidate — September 17, 2026

The Racetrac GCP walkthrough exposed inverted feature/production project-number placeholders.
A signed-in user created a note; after correcting routing and deploying that fix, normal command
redispatch generated and persisted its summary. Browser reload confirmation and actual Sentry/Logfire
delivery remain unverified. This evidence applies to GCP; it does not establish live AWS/Azure onboarding.

The corrected source is covered by distinct-number export/regeneration tests and task URL checks.
Onboarding now includes resumable foundation provisioning, semantic identity checks, Clerk/Vercel
verification, pinned cache-image preparation, and metadata-only summary diagnosis and recovery.
Merge-triggered demo deployment remains enabled by default, with an explicit pause and manual
environment selection. New forks receive a compact verification checkpoint instead of this release log.

The `0.1.0b2` candidate was validated locally before the publication recorded below. Validation uses isolated generated repositories and
stubbed external services; it does not provision or deploy resources. Run the setup, export, GCP
onboarding/provider, launcher, and installed-release suites before publishing. The provider suite
uses `GOOGLE_CLOUD_PROJECT=example-feature` to avoid querying runtime metadata during collection.


## Published 0.1.0b2 — September 17, 2026

Published the approved candidate from main revision `cff5ac004dc051e55c55a4c5e6d5a4e339baf550`.
The manifest pins GCP `72f29d9`, AWS `543931d`, and Azure `4100143`.
Validation workflow run `35281917405` passed Linux and macOS checks. Publication workflow run
`35282090500` repeated those checks and published GitHub prerelease `template-v0.1.0b2` and
PyPI `mention-template==0.1.0b2` through the configured release environment.

The publication manifest and cloud archive digests matched the successful validation run.
All six downloaded GitHub release files matched the approved build byte-for-byte; PyPI wheel
and source-distribution hashes matched too. Installation from the public PyPI index outside
this checkout returned `mention-template 0.1.0b2`. The first immediate default-index resolution
had not found the new version; a refreshed request to the public index succeeded.

This publication did not deploy Racetrac or change cloud infrastructure. Prior live-walkthrough
limitations, including browser reload confirmation and monitoring delivery, remain unchanged.

## Live walkthroughs on all three clouds — December 9–10, 2026

One product per cloud was generated by the contributor route (`m new-project`) on macOS and taken
through `docs/getting-started.md` and `docs/bootstrap.md` in a real account: foundation, operations
Terraform, DNS delegation, a development Clerk instance, secrets, the `demo` feature environment with
the web surface, a signed-in browser walkthrough, a merge that deploys demo through GitHub Actions,
and teardown. Monitoring was off. Production deployment was not exercised on any cloud.

The published instructions alone were not sufficient on any cloud. Each walkthrough ran on the
revision below and patched its own product to continue; every fault was then fixed in the template.
The fixed revisions pass the automated suites, and have **not** been walked again in a live account.

| Cloud | Walked revision | Result after the product's own patches | Faults fixed in the template |
| --- | --- | --- | --- |
| GCP | `python/gcp` `b3b5d2b` | Sign-in, organization, note, summary in about 15 seconds, persisted after reload; pull-request checks and a merge-triggered demo deploy passed | 10 |
| AWS | `python/aws` `b56feb2` | The same path passed, summary in about 20 seconds; four merges deployed demo | 9 AWS-specific, plus the shared ones |
| Azure | `python/azure` `196a5bb` | The same path passed, summary in about 30 seconds; demo deployed and destroyed through GitHub Actions as the resource-group-scoped CI identity; operations Terraform applied through the `operations` environment; admin deployed and a backfill ran as `demoadmin-backfill` | 31 |

What blocked a new team before the fixes:

- Every cloud: the signed-in web app crashed in production builds because two copies of React Query
  were bundled; a product's pull-request checks ran the template launcher's tests; a local
  `destroy-feature-environment` had no Clerk secret; operations had no teardown target.
- GCP: `bootstrap-cloud-foundation` failed on IAM eventual consistency, and the CI identity values had
  no output. Operations teardown waited about 70 minutes for Cloud Run's reserved addresses and then
  stopped on the projects' deletion policy.
- AWS: no note was ever summarized in a feature environment (the topic lookup, raw SNS delivery, a
  JSON-valued message attribute that SNS filtering rejects, and pools polling queues of another kind),
  and GitHub's immutable OIDC subjects failed the CI trust.
- Azure: `create-feature-environment` applied Terraform before any image existed; triggers never fired
  (document type and Redis TLS variable); admin needed its image ordering, auth configuration,
  certificate ordering, job start call and deploy script fixed; destroy failed on lease containers and
  a certificate still bound.

Cleanup removed every environment and the DNS delegations. Left behind by design or by provider
rules: Google Cloud projects pending their 30-day purge with billing unlinked, an AWS KMS key pending
deletion, and two purge-protected Azure key vaults that stay soft-deleted for 90 days.

An independent review of the concurrency-sensitive changes followed the walkthroughs; its findings in
the Azure change-feed pump and lease, Cosmos expiry patches, and the AWS queue pool are fixed and
covered by emulator tests, not by a live account.

## 0.1.0b3 candidate — December 10, 2026

Launcher `0.1.0b3` pins the leaves that hold those fixes. Before publication, on macOS: checks and
every backend suite passed on all three leaves (control plane 424; providers GCP 266 on the Firestore
emulator, AWS 324 on moto, Azure 445 on the Cosmos emulator and Azurite with 26 skipped for Service
Bus, Key Vault and blob signing); project setup 265; real exports 12; a product generated from each
leaf applied its configuration, reported zero changes on the next preview, and passed its own checks.

## Published 0.1.0b3 — December 10, 2026

Published from main revision `6048494b07c0a8ac71f8d773a96c444a9e22299d`. The manifest pins GCP
`6fecdbf`, AWS `f71fe0f`, and Azure `856f1d9`. Validation workflow run `48508533009` passed Linux and
macOS checks. Publication workflow run `48508903045` repeated those checks and published GitHub
prerelease `template-v0.1.0b3` and PyPI `mention-template==0.1.0b3` through the release environment.

The wheel and source distribution on the GitHub release have the same hashes as the files on PyPI,
and each cloud archive matches the hash in the release manifest. Installation from the public PyPI
index outside this checkout returned `mention-template 0.1.0b3`. The published launcher was not run
through to a generated product, because it starts an agent session; that path is covered by the
installed-release suite before publication.

## 0.1.0b4 candidate — December 10, 2026

Launcher `0.1.0b4` pins leaves that add, after `0.1.0b3`: field updates of an absent document are
not found on every provider; the backfill and seed jobs audit their own runs, so an operator's laptop
needs no Clerk secret or data role; on Azure a change-feed item its trigger keeps refusing is parked
after five consecutive failures, and a failed Service Bus delivery waits a growing delay before it is
retried; no workflow takes `GEMINI_API_KEY` from a repository secret.

Before publication, on macOS: checks and every backend suite passed on all three leaves; the provider
suites ran against emulators (GCP 278 on the Firestore emulator, none skipped; AWS 345 on moto, 12
skipped for jobs; Azure 479 on the Cosmos emulator and Azurite, 26 skipped for Service Bus, Key Vault
and blob signing); project setup 265; real exports 12; a product generated from each leaf applied its
configuration, reported zero changes on the next preview, and passed its own checks. None of these
changes has run in a live account: whether an Azure job execution names who started it, the Service
Bus hold under a real lock, and parked change-feed records under admin's role are unverified.

## Published 0.1.0b4 — December 10, 2026

Published from main revision `9d4a604746b8690062f4133830547a127ac63d6b`. The manifest pins GCP
`8100889`, AWS `fcefbca`, and Azure `3ff622a`. Validation workflow run `48659498280` passed Linux and
macOS checks. Publication workflow run `48659891922` repeated those checks and published GitHub
prerelease `template-v0.1.0b4` and PyPI `mention-template==0.1.0b4` through the release environment.

The wheel and source distribution on the GitHub release have the same hashes as the files on PyPI,
and each cloud archive matches the hash in the release manifest. Installation from the public PyPI
index outside this checkout returned `mention-template 0.1.0b4`; the first request, seconds after
publication, did not yet find the version. The published launcher was not run through to a generated
product, because it starts an agent session.

## 0.1.0b5 candidate — December 14, 2026

Launcher `0.1.0b5` pins leaves that add, after `0.1.0b4`: a root `.vercelignore`, so the web
deployment uploads only `apps/web`, `packages/*` and the root pnpm, npm and TypeScript files instead
of the whole checkout, which had sent gitignored local credentials (`.adc.json`, `.env.*`) and agent
worktrees to Vercel; and a `.gitignore` that ignores `.env.*` while keeping `.env.example`. No
application, provider or infrastructure code changed.

Before publication, on macOS: launcher 74 passed (9 skipped); project setup 264 passed (13 skipped);
real exports 12 passed. The backend and provider suites were not rerun, because no code they cover
changed. The release build and the installed-release suite run in the `publish=false` validation
workflow from the synchronized main. On GCP the ignore file was verified live in a generated
product: `m terraform-plan-web` listed only the web app's sources, `m deploy-web` shipped them, and
the signed-in notes walkthrough passed against that deployment. The same upload on AWS and Azure
is unverified in a live account.

## Published 0.1.0b5 — December 14, 2026

Published from main revision `a7f47e3474a2543a9014d23642cd7c387153170e`. The manifest pins GCP
`2409cfa`, AWS `a754d70`, and Azure `d62815a`. Validation workflow run `49437982453` passed Linux and
macOS checks. Publication workflow run `49445554908` repeated those checks and published GitHub
prerelease `template-v0.1.0b5` and PyPI `mention-template==0.1.0b5` through the release environment.

The wheel and source distribution on the GitHub release have the same hashes as the files on PyPI,
and each cloud archive matches the hash in the release manifest. Installation from the public PyPI
index into a clean virtual environment outside this checkout returned `mention-template 0.1.0b5`.
The published launcher was not run through to a generated product, because it starts an agent
session.
