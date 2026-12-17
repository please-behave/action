# Publishing from GitHub Actions

Publishing, registration and release or deployment recording use GitHub OIDC
exclusively and require Please Behave CLI `v2.2.0` or later. When upgrading,
remove `auth` and `key_env` from `[publish]` in `.please/config.toml`. The
Action treats a CLI rejection of these fields as a configuration error and
fails the step even when `publish-required` is false.

Set the GitHub Actions secret `PLEASE_GATEWAY_URL` to the gateway origin. The
origin must be an HTTP or HTTPS URL with no credentials, query, fragment or path
other than `/`. The CLI requests an ID token whose audience is the lowercase
gateway scheme and authority, including any explicit port and with no trailing
slash, for example `https://gateway.example.org`. The gateway must allow the
workflow repository and configure that exact audience.

Grant the delivery job `id-token: write` so GitHub provides the token request
environment variables. The Action passes them through to the CLI. The checkout's
network Git remote named `origin` supplies the repository identity unless the
project sets `publish.repository`. The identity must match the repository
running the workflow.

```yaml
name: Verify and publish
on:
  push:
    branches: [main]
permissions:
  contents: read
  id-token: write

jobs:
  verify:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: please-behave/action@<action-tag>
        with:
          version: v2.2.0
          checks-only: 'true'
          gateway-url: ${{ secrets.PLEASE_GATEWAY_URL }}
```

Replace `<action-tag>` with a release that includes the publishing inputs.
For a CLI already on PATH, set `install: 'false'` and use a compatible version.

An empty or omitted `gateway-url` skips delivery. With a URL, the Action invokes
`please publish` after a run saves a report, including when the verdict is
`FAIL` or `ERROR`. The CLI checks that the report describes the current
committed checkout. If the invocation produces no new report, the Action
reports a delivery failure.

Delivery failures produce a warning and a Job Summary entry, even with
`summary: 'false'`. Set `publish-required: 'true'` to make a delivery failure
fail a step whose run succeeded. A nonzero governance exit code takes
precedence, and publishing preserves the saved verdict.

## Reporting the context of a run

Set `context` when one workflow runs the same governance several times, for
example in a matrix, so the delivered attestation says which run it describes:

```yaml
      - uses: please-behave/action@<action-tag>
        with:
          version: v2.5.0
          gateway-url: ${{ secrets.PLEASE_GATEWAY_URL }}
          context: ${{ matrix.os }}
```

The Action exports the value as `PLEASE_CONTEXT` for the run, the summary and
`please publish`; the CLI validates it. An empty or omitted `context` leaves
`PLEASE_CONTEXT` unset and the attestation unchanged. Use a CLI release that
supports `PLEASE_CONTEXT` and an Action release with the `context` input.

## Registering rules and Rule Sets

Set `register: 'true'` in a workflow that runs in the repository that owns the
rules and Rule Sets. Use the same gateway origin and OIDC permissions as for
publishing and an Action release with the `register` input.

```yaml
name: Verify and register rules and Rule Sets
on:
  push:
    branches: [main]
permissions:
  contents: read
  id-token: write

jobs:
  verify:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: please-behave/action@<action-tag>
        with:
          version: v2.2.0
          checks-only: 'true'
          gateway-url: ${{ secrets.PLEASE_GATEWAY_URL }}
          register: 'true'
```

Replace `<action-tag>` with a release that includes the registration input,
and use your default branch in the push trigger. After governance succeeds, the
Action runs `please register` once. The CLI registers committed local rules
first, then the Rule Sets defined in the same repository. Each rule needs a
version and a `rule.yaml`. Each Rule Set needs a version and a `ruleset.yaml`
alongside its definition.

The Job Summary lists created, unchanged, and conflicting registrations even
when `summary: 'false'`. If you changed a rule or Rule Set and get a conflict,
raise the version of the conflicting definition before retrying. Any registration
failure fails the step, and attestation delivery follows its own policy.

The CLI also registers the deployment targets configured in the repository
after the Rule Sets. Register targets before recording deployments to them.

## Registering policies without a run

Set `register: 'true'` and `run: 'false'` to register committed `policy.toml` files
from a repository without `.please/`. Use an Action release with register-only
support and a CLI release with policy registration support. Without
`.please/config.toml`, the CLI registers only policies and derives the repository
identity from the checkout's network Git remote named `origin`.

```yaml
name: Register policies
on:
  push:
    branches: [main]
permissions:
  contents: read
  id-token: write

jobs:
  register:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: please-behave/action@<action-tag>
        with:
          version: <cli-tag>
          run: 'false'
          register: 'true'
          gateway-url: ${{ secrets.PLEASE_GATEWAY_URL }}
```

The Action prepares the CLI and calls `please register` without executing
governance or publishing an attestation. Leave `sync` at its default of
`'false'` in a repository without governance configuration. The Job Summary lists
created, unchanged and conflicting policies even with `summary: 'false'`.
A conflict fails the step. Raise the version of the conflicting policy before
retrying.

## Recording a release

Set `release-version` to report a release to the gateway, for example from a
release workflow. Use the same gateway origin and authentication as for
publishing and an Action release with the `release-version` input. The step
runs `please record release` even with `run: 'false'`. The version is an opaque
string and need not be a Git tag. The commit defaults to `HEAD`; set
`release-commit` to a full Git object ID to record another commit.

```yaml
      - uses: please-behave/action@<action-tag>
        with:
          version: v2.2.0
          run: 'false'
          gateway-url: ${{ secrets.PLEASE_GATEWAY_URL }}
          release-version: ${{ github.ref_name }}
```

Without a gateway URL the step does nothing and says so in a notice and the Job
Summary. The Job Summary shows whether the release was recorded, was already
known (unchanged) or conflicts with a commit recorded for the same version,
even with `summary: 'false'`. Any other failure, including a conflict, produces
a warning and a Job Summary entry. Set `publish-required: 'true'` to make it
fail the step.

## Recording a deployment

Set `deployment-target` to report that software was deployed, for example from
a deployment workflow. Use the same gateway origin and authentication as for
publishing and an Action release with the deployment inputs. The step runs
`please record deployment` even with `run: 'false'`. The target must be
registered for the authenticated sender. `deployment-repository` identifies the deployed
software, not the workflow repository, and has no default. Set exactly one of
`deployment-version` and `deployment-commit`; the commit must be a full Git
object ID. The Action derives neither the target nor the version.

```yaml
      - uses: please-behave/action@<action-tag>
        with:
          version: v2.2.0
          run: 'false'
          gateway-url: ${{ secrets.PLEASE_GATEWAY_URL }}
          deployment-target: production
          deployment-repository: github.com/example/app
          deployment-version: ${{ github.ref_name }}
```

Without a gateway URL the step does nothing and says so in a notice and the Job
Summary. The Job Summary shows whether the deployment was recorded, was
unchanged or went to an unknown target, even with `summary: 'false'`. Any other
failure, including an unknown target, produces a warning and a Job Summary
entry. Set `publish-required: 'true'` to make it fail the step. Missing or
ambiguous inputs fail the step.

## Linking the Job Summary to the cockpit

With `cockpit-links: 'true'` the Job Summary links to the Please Behave cockpit.
The default `'false'` leaves the summary unchanged and reads no cockpit address.

> **Warning:** Every link contains the cockpit address. The Job Summary of a
> public repository is readable by anyone, so enabling the links there discloses
> the address even when the cockpit itself is private. Enable them only when
> that is acceptable.

Set the origin in `PLEASE_COCKPIT_URL`, for example from an organization or
repository variable. It must be an absolute `https` or `http` origin without
credentials, path, query or fragment.

```yaml
      - uses: please-behave/action@<action-tag>
        env:
          PLEASE_COCKPIT_URL: ${{ vars.PLEASE_COCKPIT_URL }}
        with:
          version: v2.2.0
          gateway-url: ${{ secrets.PLEASE_GATEWAY_URL }}
          cockpit-links: 'true'
```

The summary then contains:

- each rule name linked to `/rules/detail`, when the report's rule metadata
  supplies a source, path, ID and version. Other rules stay plain text.
- one line linking to `/commits/detail` for the commit of the report's snapshot,
  only when this invocation delivered its attestation successfully. The
  repository in the link is lowercase, as the gateway records it.

With an invalid or missing address the summary says so in one line and shows no
links; the step outcome does not change. The address appears nowhere else:
not in the log, in annotations or in other summary text.
