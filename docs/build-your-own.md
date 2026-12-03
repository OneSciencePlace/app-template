# Building an app from app-template

Step by step, from a copy of this template to an app OSP can run. The
template's [README](../README.md) has the short version; the rules behind
each step are in [CONVENTIONS.md](../CONVENTIONS.md). A new app deletes this
file once it is built.

## 1. Choose the kind of app, and an example

| Your program… | Kind | Closest example |
|---|---|---|
| runs, writes its results, and exits | **batch** | [app-object-detection](https://github.com/OneSciencePlace/app-object-detection) |
| is a web page in the browser (JupyterLab, RStudio, a dashboard) | **web** | [app-jupyter](https://github.com/OneSciencePlace/app-jupyter) |
| is a desktop program with windows | **desktop** | [app-novnc](https://github.com/OneSciencePlace/app-novnc) |

Often the quickest start is to copy the example rather than the template:
each example has a `docs/build-your-own.md` of its own. A Jupyter app that
only needs a list of Python packages needs no code at all: copy
[app-jupyter-scipy](https://github.com/OneSciencePlace/app-jupyter-scipy).

## 2. Copy the template

```bash
cp -r app-template app-NAME && cd app-NAME
rm -r CONVENTIONS.md web kit .github/workflows/kit.yml docs/build-your-own.md
```

`web/` and `kit/` belong to the template: an interactive app takes `web/` from
the `app-kit` image instead. Name the app `app-<interface>-<software>`,
lowercase, with the program's own name, for example `app-novnc-paraview`; a
batch app, after its program (OSP's naming conventions, in
[osp-conventions](https://github.com/OneSciencePlace/osp-conventions)).

## 3. Install your program: the `Dockerfile`

1. **Choose a base image** on the `FROM` line. The comments at the top list
   choices: `ubuntu` for compiled or vendor software and desktops,
   `python:3.14-slim` for Python, `r-base` for R, `node` for Node, an
   `nvidia/cuda` image for GPUs.
2. **Install system packages** in the `apt-get install` step.
3. **Install your language's packages** from their usual list, copied in
   before your source so the step is cached:

   ```dockerfile
   COPY requirements.txt .   # Python
   RUN pip install --no-cache-dir -r requirements.txt
   ```

   The `Dockerfile`'s comments show the same for conda, npm, R's `renv` and
   Spack. **Pin every version**, so the image builds the same way next month.
4. **Copy your program in**, to `/app`, after the `COPY entrypoint.sh` line.
5. **Download data and model weights at build time**, to a fixed path under
   `/app`. On a cluster the image is read-only and the machine is often
   offline: nothing can be downloaded when the program first runs.
6. **Point caches away from the read-only image.** Libraries that write into
   `$HOME` or their own folder need an environment variable that sends them
   to `/tmp` (the `ENV` block has `HOME`, `XDG_CACHE_HOME` and
   `MPLCONFIGDIR`); add your stack's.
7. **For a web or desktop app,** uncomment the interactive block: the
   `app-kit` line at the very top of the file (with the kit's version and
   digest), nginx, `check-deps.sh`, the `/etc/passwd` line and the port.
8. **Keep the setuid strip** at the end, after your last install. An image
   with setuid programs fails OSP's validation.

## 4. Run your program: `entrypoint.sh`

### A batch app

Change the last line to run your program, keeping `exec` (so the program
receives signals, and a canceled job stops it) and `"$@"` (so the options the
job gives reach it):

```sh
exec python3 /app/run.py "$@"          # Python
exec Rscript /app/run.R "$@"           # R
exec /app/bin/solver "$@"              # a compiled program
```

Anything that must happen first (activating a conda environment, setting
`LD_LIBRARY_PATH`) goes just above it. Delete the interactive section.

Your program should read its inputs and write its outputs relative to the
current directory (the job directory on OSP), take its settings as
command-line options, put large temporary files in `$TMPDIR`, and exit with
`0` when it worked. On OSP each option becomes an element of the app's form
([osp-app-setup.md](osp-app-setup.md)).

### A web or desktop app

Delete the batch section, uncomment the interactive one, and change the first
line to `#!/bin/bash`. Then start your app so that it listens on the Unix
socket `$OSP_APP_SOCK_DIR/app.sock`, never on a TCP port:

```bash
osp_spawn leader app the_app -- env -u OSP_APP_TOKEN \
    the_app --listen "unix:$OSP_APP_SOCK_DIR/app.sock"
```

- **The gate is the only network port.** It checks the session's token and
  passes the browser through to your app's socket. Turn off any login your
  app has of its own: the gate is the authentication.
- **`env -u OSP_APP_TOKEN`** keeps the token out of your app's environment.
- **`leader`** makes your app's own log-out end the session normally; use
  `critical` for an app without one. The third argument is the program's name
  as the kernel reports it (`ps -o comm`).
- **`OSP_APP_HEALTH_PATH`** is the page the gate asks your app for, to know it
  is ready.

The full contract (the variables, the gate, the supervisor, where the token
must not end up) is in [web/README.md](../web/README.md). A desktop app is
several programs (an X server, a window manager, websockify, your program):
copy [app-novnc](https://github.com/OneSciencePlace/app-novnc) rather than
starting from here.

## 5. Settings

A setting users may change is an environment variable with a default in
`entrypoint.sh`, or a command-line option for a batch program. Document each
in your README. On OSP, environment variables are set in the app form's
**Parameters** -> **Environment variables** box, as `NAME=value`, never as
`--env` in the container launch arguments. Never put a secret in either: the only secret, the session
token, reaches the app through `OSP_APP_TOKEN`, set by the portal.

## 6. The documentation

Fill in, replacing `app-NAME`:

| File | What it says |
|---|---|
| `README.md` | everything below the line `# app-NAME` in the template's README: what it is, how to try it |
| `OVERVIEW.md` | what the app is, for the people who use it, in plain language |
| `docs/local-testing.md` | how to build and run it on your own computer |
| `docs/osp-app-setup.md` | how to set it up in an OSP portal, step by step |
| `docs/osp-portal.md` | how OSP runs it |
| `docs/osp-staff.md` | how OSP staff test and validate it |

Add `docs/how-it-works.md` if the app has a design worth explaining, and
`docs/build-your-own.md` if others will build on it.

## 7. Test, publish, release

1. Build and run it on your own computer, with Docker and then Apptainer under
   OSP's run profile: [local-testing.md](local-testing.md).
2. Put it on GitHub:

   ```bash
   git init -b main && git add -A && git commit -m "initial app-NAME"
   gh repo create OneSciencePlace/app-NAME --public --source=. --push
   gh run watch
   ```

   Every push to `main` builds and publishes `ghcr.io/onescienceplace/app-NAME`
   and `ghcr.io/onescienceplace/app-NAME-sif`. The workflow needs no change.
3. Release it with a git tag: `git tag v1.0.0 && git push --tags`.
4. Ask OSP staff to validate it before it is offered to other users
   ([osp-staff.md](osp-staff.md)).
