# app-template

**Start here to make a new OSP app.** This repository is a skeleton, not an
app: copy it, put your program in, and you have a container that runs on your
own computer with Docker, on research clusters with Apptainer, and through
OSP's portal.

Everything except your program is already worked out: how the image is built
and published, how it behaves on a cluster as opposed to a laptop, and, for an
app with a browser interface, how a user reaches it privately.

## Pick the kind of app

| Your program… | Kind | Closest example to read |
|---|---|---|
| runs, writes its results, and exits | **batch** | [app-object-detection](https://github.com/OneSciencePlace/app-object-detection) |
| is a web page in the browser (JupyterLab, RStudio, a dashboard) | **web** | [app-jupyter](https://github.com/OneSciencePlace/app-jupyter) |
| is a desktop program with windows | **desktop** | [app-novnc](https://github.com/OneSciencePlace/app-novnc) |

A Jupyter environment with your own Python packages needs none of this
template: copy
[app-jupyter-scipy](https://github.com/OneSciencePlace/app-jupyter-scipy)
instead, and edit a list of packages.

## Make a new app

1. Copy the template, and remove what belongs to the template itself:

   ```bash
   cp -r app-template app-NAME && cd app-NAME
   rm -r CONVENTIONS.md web kit .github/workflows/kit.yml docs/build-your-own.md
   ```

2. In the `Dockerfile`, install your program and everything it needs.
3. In `entrypoint.sh`, change the last line to start your program. For a web
   or desktop app, use the commented interactive section instead.
4. Fill in the documentation: `README.md` (delete everything above the line
   `# app-NAME`), `OVERVIEW.md`, and the files in `docs/`.
5. Build and test it on your own computer, with Docker and then Apptainer
   ([docs/local-testing.md](docs/local-testing.md)).
6. Put it on GitHub. Every push to `main` builds and publishes the image.
7. When it works, release it: `git tag v1.0.0 && git push --tags`.

Each step in detail, for each kind of app:
[docs/build-your-own.md](docs/build-your-own.md). Before OSP offers an app to
other users, OSP staff validate the image
([docs/osp-staff.md](docs/osp-staff.md)).

## The four rules

Most of what goes wrong with a container on a cluster comes from forgetting
one of these. Each one works fine under `docker run` and fails on the cluster.

1. **Install everything when the image is built.** On a cluster the image is
   read-only and the machine is often offline, so nothing can be downloaded
   when the program first runs: model weights, reference data, packages.
2. **Write only to the working directory and the temporary directories,
   never to `/app`.** Small private files (secrets, sockets, settings made at
   start-up) go in `$OSP_APP_SOCK_DIR` (interactive apps) or `/tmp`; large
   temporary files and caches go in `$TMPDIR`.
3. **Don't trust a path the container inherits.** A `TMPDIR` set on the host
   may not exist inside the container. `entrypoint.sh` already checks it and
   falls back.
4. **Read inputs and write outputs relative to the current directory.** Refer
   to files built into the image by their full path under `/app`.

The reasons, and the other decisions built into the template, are in
[CONVENTIONS.md](CONVENTIONS.md) §2.

## What's in here

| File | What it is | In a new app |
|---|---|---|
| `Dockerfile` | the image: a base, your dependencies, your program | edit |
| `entrypoint.sh` | starts your program; a batch section and an interactive one | edit |
| `.github/workflows/build-and-push.yml` | builds the Docker image and the Apptainer `.sif` and publishes both | keep, unedited |
| `README.md`, `docs/` | the new app's documentation, to fill in | edit |
| `docs/build-your-own.md` | the step-by-step guide to this template | delete |
| `OVERVIEW.md` | the short description users see | rewrite |
| `CONVENTIONS.md` | the rules and decisions behind every OSP app | delete (read it here) |
| `web/` | the shared session files for interactive apps: the gate, the session directory, the supervisor | delete: apps take them from the `app-kit` image |
| `kit/`, `.github/workflows/kit.yml` | build and publish the `app-kit` image | delete |

Your program can be in any language. Only the `Dockerfile` (which installs
it) and `entrypoint.sh` (which runs it) need to know which.

## More documentation

| Document | For |
|---|---|
| [docs/build-your-own.md](docs/build-your-own.md) | building an app from this template, step by step |
| [CONVENTIONS.md](CONVENTIONS.md) | the rules every OSP app follows, and why: naming, scratch space, the security model, the interactive-app contract |
| [web/README.md](web/README.md) | the interactive-app contract in detail: the token, the gate, the session directory, the supervisor, a persistent home |
| [kit/README.md](kit/README.md) | maintaining the template: releasing the kit, testing it, keeping the workflow current |
| [osp-conventions](https://github.com/OneSciencePlace/osp-conventions) | OSP-wide names, terms and version numbers |

The files in `docs/` other than `build-your-own.md` are written for a new app
(`app-NAME`), to fill in; they also describe, in general, how any app is
tested, set up in a portal and run by OSP.

---

# app-NAME

*One or two sentences: what the program does, and who it is for.*

This repository builds the image `ghcr.io/onescienceplace/app-NAME` and its
Apptainer copy, `ghcr.io/onescienceplace/app-NAME-sif`.

## Try it

You need Docker. In a terminal, from a folder with your input in it:

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/data" \
  ghcr.io/onescienceplace/app-NAME:latest --input in.dat
```

*Say what it writes, and where.* `-v "$PWD:/data"` makes the current folder
the container's working directory, so the results land beside your input.

*For a web or desktop app, use the interactive example instead (see
`app-novnc`'s README): `-p 127.0.0.1:8080:8080 -e OSP_APP_BIND=0.0.0.0`, then
the link the container prints.*

## On OSP

*How a user runs it from the portal: which inputs they give, what they get
back.* To set the app up in a portal, follow
[docs/osp-app-setup.md](docs/osp-app-setup.md); how OSP runs the image is in
[docs/osp-portal.md](docs/osp-portal.md).

## Options

| Option | What it does |
|---|---|
| `--input FILE` | *the input file* |

## More documentation

| Document | For |
|---|---|
| [docs/local-testing.md](docs/local-testing.md) | building the image and running it on your own computer, with Docker or Apptainer |
| [docs/osp-app-setup.md](docs/osp-app-setup.md) | setting the app up in an OSP portal, step by step |
| [docs/osp-portal.md](docs/osp-portal.md) | how OSP runs the image: the run options, the token, versions |
| [docs/osp-staff.md](docs/osp-staff.md) | for OSP staff: testing and validation before a release |
| [OVERVIEW.md](OVERVIEW.md) | the short description shown to users |

## Files

| File | What it is |
|---|---|
| `Dockerfile` | the image |
| `entrypoint.sh` | starts the program |
| `.github/workflows/build-and-push.yml` | builds the image and its `.sif` on every commit to `main` and every release; the same file in every `app-*` repository |
| `docs/` | the documentation above |
