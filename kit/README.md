# Maintaining app-template

For OSP staff who change the template, the shared session files (`web/`) or
the shared workflow. A new app deletes this folder.

## The kit

`web/` reaches every interactive app through a files-only image,
`ghcr.io/onescienceplace/app-kit`, built by `kit/Dockerfile` and
`.github/workflows/kit.yml`. Apps copy from it with `COPY --from=kit`, pinned
by tag and digest, and keep no copy of `web/` (CONVENTIONS.md §4a, "The kit").

- **Version.** The kit takes the template's version: the git tag `v1.2.0`
  publishes `app-kit:1.2.0` (and `latest`). A manual run on a branch
  (`gh workflow run kit.yml --ref <branch>`) publishes `app-kit:sha-<short>`.
  The run's summary shows the digest to pin.
- **Build it locally**, from the repository root:
  `docker build -f kit/Dockerfile -t app-kit:dev .`
- **What it holds:** `web/`'s five files and `web/README.md`, at `/app/web/`,
  with their modes set. A change to `web/README.md` is a change to the kit.
- **How a fix reaches an app:** each app's `Dockerfile` names the new kit
  version and digest, the app is rebuilt, and its image is validated again
  (part B). Nothing reaches an app until then.

## Testing before a release

The kit has no automated test. Before tagging a release, run
`sh web/check-deps.sh` on a host or image that has the tools, and on one
without nginx: it prints warnings and exits `0` either way. After the release,
each app that moves to the new kit runs its own tests and part B
(`osp-ops`, `runbooks/validate-system.md`, "What to run, per repository").

## Keeping the workflow current

- `build-and-push.yml` is the same file, byte for byte, in every `app-*`
  repository: change it in all of them at once. Its only setting is
  `APPTAINER_VERSION`.
- GitHub actions are pinned to major tags (`@v6`, `@v4`, `@v7`), so minor and
  patch releases arrive by themselves; a major bump is a deliberate edit
  across every repository.
- Apptainer is pinned exactly and installed from the upstream release `.deb`,
  which also supplies the AppArmor profile Ubuntu 24.04 and later need for
  unprivileged user namespaces (CONVENTIONS.md §5).
- The base images suggested at the top of the template's `Dockerfile` were
  current in August 2026. Check them when you start a new app, and update
  CONVENTIONS.md §8 when you do.
