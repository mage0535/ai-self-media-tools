# Public distribution guide

**AI Self-Media Tools 1.1.0** ships the Python package and the open Studio source.
MCP clients still identify the Studio engine as `5.3.1`. Public source does not confer access
to accounts, storage, voice profiles, models, imagery, music or a hosted production service.

## Export the reviewed revision

Use a separate clean Git worktree at the approved commit. Keep the virtual environment,
build output, scan reports and all runtime data outside that worktree.
Run from its root after installing the build prerequisites.

```bash
git rev-parse --verify HEAD
git status --porcelain=v1 --untracked-files=all
python scripts/release_bundle.py --target ../ai-self-media-tools-1.1.0-source
```

The status command must print nothing. The target must be a new directory outside the checkout.
The exporter reads a Git archive of the commit, filters unsafe names and runtime files,
audits the exported tree and rechecks the source. Compare the returned commit with the
reviewed revision. If a check fails, resolve it in a new reviewed commit and export again.
Never patch the exported files in place.

## Verify each public artifact

1. Review the committed tree independently of the filtered bundle. A public Git tag also exposes
   files omitted by export filters. Review history and third-party notices before first publication.
2. Build the wheel and source distribution from the same reviewed revision in a separate clean
   environment. Keep any local credentials, caches and untracked overrides out of the build.
3. Scan the commit, extracted source archives and unpacked wheel for secrets and deployment details.
   Include examples, tests, package metadata and generated files. The exporter alone cannot detect
   every private reference. Stop on any unresolved finding. Never paste a secret into a report.
4. In separate fresh environments, test the [light installation and offline demo](INSTALL.en.md)
   from the wheel and the video setup from the source bundle. Check relative links, required assets,
   package data and CLI entry points. An offline fixture cannot establish provider authorization.
5. Record the exact revision, artifact checksums and test results. Publish only the reviewed files
   and release notes. Keep existing tags immutable. Never attach a working directory, a live ledger,
   a private adapter, a session file, an account QR image or licensed media.

## Operator setup

Start with the [README](../README.en.md). Provision fresh workspace and service credentials
under your own control. Verify each provider independently using the
[provider checklist](CONTINUOUS_DEVELOPMENT_STUDIO.en.md#provider-requirements-and-verification).
Keep the authenticated service private. The Studio workflow saves verified drafts or creates
manual handoff packages. Public social posting remains outside this release workflow.
