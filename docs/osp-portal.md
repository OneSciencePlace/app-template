# How OSP runs app-NAME

For people who write the Tapis app definition, maintain the launcher, or
release the image. To build and try the image yourself, see
[local-testing.md](local-testing.md). *Delete the parts for the kind of app
this is not (batch or interactive).*

## The path from the portal to the app

**A batch app:** a user starts it on an OSP site, the portal submits a Tapis
job, and the container runs in the job directory with the user's inputs and
writes its outputs there. Tapis archives the outputs when the job ends.

**An interactive app:**

```
browser ──https──▶ Satellite proxy ──reverse SSH tunnel──▶ 127.0.0.1:OSP_APP_PORT on the node
                                                            (the gate, inside the container)
```

The launcher (`tapis_osp_scripts`) starts the container with the session's
token in its environment and opens a reverse SSH tunnel from the node's
`127.0.0.1:OSP_APP_PORT` to a Satellite proxy, which holds the TLS certificate.
The user gets `https://<session-label>.<sat-id>.sat.<domain>/?token=<token>`;
the gate checks the token, swaps it for a cookie, and passes the browser
through to the app. The launcher should hand out the link only once the gate's
`/healthz` answers `200`.

## The run profile

The flags go, unchanged, into the Tapis app definition (the owning module's
`tapis/apps/`, or `site-<osp-site>/tapis/apps/` for an app of one OSP site).
They are never built into the image. `${JobWorkingDir}` is Tapis's macro for the
job directory.

In the portal's app form, the flags go in **Parameters** -> **Container launch
arguments**, with `${PWD}` for the job directory (the launcher starts the
container there), and every environment variable goes in **Parameters** ->
**Environment variables**, as `NAME=value`, never as `--env` in the launch
arguments ([osp-app-setup.md](osp-app-setup.md)).

**Apptainer / Singularity:**

```
interactive: --contain --pid --ipc --cleanenv --no-mount bind-paths,cwd --pwd ${JobWorkingDir} --bind ${JobWorkingDir}:${JobWorkingDir}
batch:       --contain --cleanenv --no-mount bind-paths,cwd --pwd ${JobWorkingDir} --bind ${JobWorkingDir}:${JobWorkingDir}
```

with `TMPDIR=${JobWorkingDir}/tmp` as an environment variable (in the form,
`TMPDIR=${PWD}/tmp` under **Environment variables**). A system where batch
jobs share hosts with interactive sessions may require `--pid --ipc` for
batch apps too.

For an interactive app, also (what the app definition and the launcher must
do; the image relies on it):

| Variable | How | Value |
|---|---|---|
| `OSP_APP_TOKEN` | made by the portal for each job; the app form's **Session token binding** names it `OSP_APP_TOKEN`. On the node, **environment only**: `APPTAINERENV_OSP_APP_TOKEN` and `SINGULARITYENV_OSP_APP_TOKEN` | a new token per session, at most 200 characters of `A-Z a-z 0-9 . _ ~ -` |
| `OSP_APP_PORT` | made by the portal and the launcher for each job; not set in the form | the port the tunnel connects to (≥ 1024) |
| `OSP_APP_TOKEN_NAME` | **Parameters** -> **Environment variables**, optional | the URL parameter the token arrives in; default `token` |
| `OSP_APP_BIND` | not passed | the image defaults to `127.0.0.1`, where the tunnel connects |

The token never goes on a command line: `ps` shows every command line to every
user of the node. The launcher also unsets `APPTAINER_BIND`,
`APPTAINER_BINDPATH`, `SINGULARITY_BIND` and `SINGULARITY_BINDPATH`.

What each flag closes, what a system may add (GPUs, a license path), and the
Docker profile are in
[app-template's `CONVENTIONS.md`](https://github.com/OneSciencePlace/app-template/blob/main/CONVENTIONS.md#2a-security-model-shared-accounts),
§2a. Never add a bind of a scratch parent such as `/scratch`: it shows the
container every other job directory of the same account.

Adding the profile to an existing Tapis app, or changing it, makes a new app
version; so does a new image digest (osp-conventions, "Versions").

## Images and versions

| Image | What it is | Pinned by |
|---|---|---|
| `ghcr.io/onescienceplace/app-NAME` | the Docker (OCI) image | Docker app definitions |
| `ghcr.io/onescienceplace/app-NAME-sif` | the Apptainer `.sif`, an ORAS artifact | Apptainer app definitions, validation records |

The two have different digests. App definitions pin `<version>@sha256:<digest>`,
never `latest`. *Version: semver from `1.0.0` for software OSP writes, or the
packaged software's own version (`4.6.3`, then `4.6.3-osp1` for an OSP-only
change); a release is a git tag `v<version>`.* A rebuild, a release included,
is a new digest, validated again before the portal offers it.
