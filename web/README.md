# web/ — the interactive-app contract

The session files for any `app-*` image that serves a browser UI: JupyterLab,
RStudio, noVNC, ParaView layered on VNC. They live here, in `app-template`, and
reach every app through the kit image `ghcr.io/onescienceplace/app-kit`, built
from this directory (`kit/Dockerfile`) with the template's version:

```dockerfile
FROM ghcr.io/onescienceplace/app-kit:<version>@sha256:<digest> AS kit
FROM ubuntu:26.04
# ...
COPY --from=kit /app/web/ /app/web/
```

They arrive at `/app/web/` with their modes set. Batch apps take none of it.

The files are text, so the kit works with any Linux base image of any
architecture that has what they call:

| Part | Needs |
|---|---|
| `session-env.sh` | POSIX `sh`, `id`, `mkdir`, `chmod`, `mktemp`, `od`, `tr`, `/proc` (BusyBox is enough) |
| `token-gate.sh`, `nginx.conf.template` | nginx built with `http_auth_request_module`; `envsubst`; `sed` (nginx older than 1.19.5 works too, without `-e stderr`) |
| `supervise.sh` | bash ≥ 5.1, `setsid` |
| `private-net.sh`, `osp-netns.py`, `osp-egress.py` (only apps in a private network) | bash ≥ 5.1; Python ≥ 3.8 with a full standard library (`OSP_PYTHON`, default `python3`; Debian's `python3-minimal` lacks `asyncio` and `ctypes`); `/etc/hosts`; on the system, unprivileged user and network namespaces |

By their package versions, Ubuntu 22.04 and later, Debian 11 and later, the
RHEL family from 9 and Alpine (with `bash nginx gettext-envsubst` added) have
all of it (tested: Ubuntu 26.04 and 24.04, and BusyBox for `session-env.sh`);
RHEL 8 and Ubuntu 20.04 have bash older than 5.1. Run `RUN /app/web/check-deps.sh` once the
image's packages are in: it names anything missing as a warning (it does not fail the build).
An app in a private network runs `RUN /app/web/check-deps.sh session gate supervisor private-net`.

| File | Used by | What it is |
|---|---|---|
| `session-env.sh` | every interactive app (sourced) | the variables, their validation, the session's private directory |
| `token-gate.sh` | every interactive app | renders the nginx config and execs nginx |
| `nginx.conf.template` | every interactive app | the token gate |
| `supervise.sh` | every interactive app (sourced, bash) | starts, watches and stops the session's processes: the app and the gate at least |
| `check-deps.sh` | every interactive image, at build | warns, naming anything these files need that the image lacks; never fails the build |
| `private-net.sh` | apps in a private network (sourced, bash) | `osp_spawn_private`: decides whether there is a private network (`OSP_PRIVATE_NET`) and starts the app in it, with the outbound proxy |
| `osp-netns.py` | `private-net.sh` | makes the private network (user, network and mount namespaces) and runs the app and its helpers in it |
| `osp-egress.py` | `private-net.sh`, `osp-netns.py` | the outbound proxy (node side), its relay (inside), and the forwarder from `app.sock` to an app's TCP port (inside) |

Never copy or edit them in an app's repository. A fix made here is released
with the template, and reaches an app when its `Dockerfile` names the new kit
version.

## The constraints

1. **Per-session token auth, passed in the URL.** The user opens
   `https://<session-label>.<sat-id>.sat.<domain>/?<OSP_APP_TOKEN_NAME>=<OSP_APP_TOKEN>`.
   The token authenticates that one session and nothing else.
2. **Exactly one TCP listener, on loopback, authenticated.** Everything the
   browser needs — HTML, static assets, websockets — arrives on
   `$OSP_APP_BIND:$OSP_APP_PORT`, default `127.0.0.1`, where the launcher's
   reverse SSH tunnel connects. Everything else the app runs internally is a
   **Unix socket in `$OSP_APP_SOCK_DIR`** — never a TCP port, not even on
   `127.0.0.1`, and never an abstract socket.
3. **No root, no sudo, no fakeroot at run time.** The container runs as the
   invoking user. `OSP_APP_PORT` must be ≥ 1024, and nothing may write outside
   `/tmp` and the working directory.
4. **TLS is terminated upstream.** The Satellite proxy holds the certificate
   and reaches us as plain HTTP through the reverse SSH tunnel.

The Satellite proxy routes by **per-session subdomain**, not by path prefix, so apps do
*not* need `--base-url` / prefix support. They do need to be told the browser's
scheme is `https`, which is what the `X-Forwarded-Proto` header is for.

## What the gate assumes

The container is run with the OSP interactive run profile
(`--contain --pid --ipc --cleanenv --no-mount bind-paths,cwd`), validated on
that system; or, under Docker, with OSP's Docker run profile (`--user`,
`--cap-drop ALL`, `--security-opt no-new-privileges`, `--ipc private`, limits)
on a network of the job's own, where the gate binds `0.0.0.0` because nothing
else is on that network. Both profiles are in `CONVENTIONS.md` §2a. The session token is present
in the rendered `nginx.conf` and in the environment of the session's
processes. The app behind it is a Unix socket in `$OSP_APP_SOCK_DIR` under
the session's private `/tmp`, never a TCP port. Sessions that share a Unix uid
on a node without these namespaces, or with any directory bound into both, are
a single trust domain; the gate does not protect them from each other. The
gate's own port is on the node's loopback and is protected by the token alone.

Put plainly: OSP uses restricted filesystem mounts and namespace isolation to
prevent an application in one session from reaching another session's
resources. Those controls isolate what is visible from inside a container.
They do not create separate Unix identities, they do not stop host-side
processes running as the same uid, and they are not a complete defense against
deliberately malicious native code.

## The variables

| Variable | Default | Set by | Meaning |
|---|---|---|---|
| `OSP_APP_PORT` | `8080` | caller | the one TCP port; ≥ 1024 |
| `OSP_APP_BIND` | `127.0.0.1` | caller | the address it binds; `0.0.0.0` only inside a Docker job's own network, or for local `docker run -p` |
| `OSP_APP_TOKEN` | generated | caller | the per-session secret, `[A-Za-z0-9._~-]` |
| `OSP_APP_TOKEN_NAME` | `token` | caller | the query parameter it arrives in, `[A-Za-z0-9_]` |
| `OSP_APP_HEALTH_PATH` | empty (`/`) | the app | what `/healthz` asks the app for (`vnc.html` for noVNC, `api` for JupyterLab) |
| `OSP_APP_SOCK_DIR` | — | `session-env.sh` | fresh `0700` directory under `/tmp`; never taken from the caller |
| `OSP_APP_BEARER` | `0` | the app | `1`: programs may send the token as `Authorization: Bearer <token>` (below) |
| `OSP_APP_UPSTREAM_TOKEN_FILE` | empty | the app | a file in `$OSP_APP_SOCK_DIR` holding the app's own internal token, which the gate sends upstream (below) |
| `OSP_APP_TOKEN_STORAGE_KEY` | empty | the app | a key of the browser's local storage where the gate also puts the session token, for an app page that reads it from there (below) |
| `OSP_PRIVATE_NET` | `auto` | caller | `auto`, `1` or `0`: whether an app that uses `private-net.sh` gets a private network (below) |
| `OSP_PYTHON` | `python3` | the image | the Python that runs `osp-netns.py` and `osp-egress.py` |

`OSP_APP_UPSTREAM_PORT` is gone: the upstream is `$OSP_APP_SOCK_DIR/app.sock`.

**The token never goes on a command line.** `ps` shows command lines to every
user on the node.

```bash
# Docker: -e NAME with no "=value" copies it from your environment.
export OSP_APP_TOKEN="$TOKEN"
docker run --rm --user "$(id -u):$(id -g)" \
  -p 127.0.0.1:6080:6080 \
  -e OSP_APP_PORT=6080 -e OSP_APP_BIND=0.0.0.0 -e OSP_APP_TOKEN \
  ghcr.io/onescienceplace/app-NAME:latest     # production pins <version>@sha256:<digest>

# Apptainer: APPTAINERENV_<NAME> arrives as <NAME>, even with --cleanenv.
export APPTAINERENV_OSP_APP_TOKEN="$TOKEN"
apptainer run \
  --contain --pid --ipc --cleanenv --no-mount bind-paths,cwd \
  --pwd "$PWD" --bind "$PWD:$PWD" \
  --env OSP_APP_PORT=6080 --env TMPDIR="$PWD/tmp" \
  app-NAME-sif_latest.sif
```

`session-env.sh` applies the defaults, validates every value that ends up in a
configuration file, generates a token if none was given (so a bare
`docker run` still works), rejects a privileged port, creates
`$OSP_APP_SOCK_DIR`, sets `umask 077`, moves `HOME` and `XDG_CACHE_HOME` off
an image's `/tmp` defaults (below), and prints the port. It prints the
tokenized entry path **only when it generated the token itself**; a token the
launcher supplied is never echoed into the job's output.

## Two kinds of scratch

| What | Where | Why |
|---|---|---|
| secrets, sockets, rendered config, pid files, X cookie, `XDG_RUNTIME_DIR`, kernel connection files | `$OSP_APP_SOCK_DIR` (private `/tmp`) | private to the session under the run profile; small (a ~64 MB tmpfs) |
| caches, large temporary data | `$TMPDIR` (the job directory under the run profile) | room to grow; shared storage, so nothing secret and no sockets |

Images set `HOME=/tmp` and `XDG_CACHE_HOME=/tmp/.cache` so something is
writable under a read-only `.sif`. On a node-shared `/tmp` (a run without the
profile) those paths belong to whichever user came first. Where they are still
in effect, `session-env.sh` gives the session its own: `HOME` becomes
`$OSP_APP_SOCK_DIR/home`, `XDG_CACHE_HOME` becomes
`$TMPDIR/<session directory name>/cache` (`$OSP_APP_SOCK_DIR/cache` when
`TMPDIR` is unset or `/tmp`). Values the job set itself, including the real
`HOME` Apptainer provides, are kept.

## A persistent home

The run profile gives every session an empty home (`--contain`). To give a
user a home that lasts between sessions, such as a folder per student on a
class's machine, pass it to Apptainer as the home, not as a bind:

```bash
export APPTAINERENV_OSP_APP_TOKEN="$TOKEN"
apptainer run \
  --contain --pid --ipc --cleanenv --no-mount bind-paths,cwd \
  --home /srv/students/alice:/home/ospuser --pwd /home/ospuser \
  --env OSP_APP_PORT=6080 \
  --env TMPDIR=/home/ospuser/.osp_tmp \
  --env XDG_CACHE_HOME=/home/ospuser/.osp_tmp/cache \
  app-NAME-sif_latest.sif
```

- **`--home <folder>:<path>`, not `--bind`.** Under `--contain` Apptainer puts
  an empty in-memory directory at the home's path, and its documentation
  warns that a `--bind` there ends up empty. `--home` binds the folder and
  sets `HOME`, and the passwd entry's home, to `<path>`, even with
  `--cleanenv`. `session-env.sh` keeps a `HOME` the run set; it replaces only
  the image's `/tmp` default.
- **One path inside for everyone.** The path inside the container can be the
  same for every user (`/home/ospuser` here); each session binds only its own
  user's folder. Under one shared account, the code that starts the session is
  the only thing that tells users apart, so it must pick the right folder. Keep
  the same path from then on: some files record their absolute path (a Python
  environment, for one).
- **`--pwd` at the home, and no `--bind "$PWD:$PWD"`.** The app opens on its
  working directory, so work is saved in the home, and the directory the
  session was started from stays out of the container (`--no-mount cwd`).
  Keep `--pwd "$PWD" --bind "$PWD:$PWD"` only if you also want a working
  directory per session; the home is then under `~`.
- **`TMPDIR` and `XDG_CACHE_HOME` in the home.** Without the job directory,
  `TMPDIR` would fall back to the private `/tmp` (~64 MB). The entrypoint
  creates `TMPDIR` if it is missing, so the folder need not exist beforehand.
  Set `XDG_CACHE_HOME` too: its default, `$TMPDIR/<session directory
  name>/cache`, is a new folder each session that nothing removes, harmless in
  a job directory but a growing pile in a home. A name starting with a dot
  keeps the folder out of the app's file browser.
- **Docker:** `-v /srv/students/alice:/home/ospuser -e HOME=/home/ospuser
  --workdir /home/ospuser`, with `TMPDIR` and `XDG_CACHE_HOME` as above; the
  folder must be writable by the `--user` uid.
- **Through the portal,** the flags go in the app form's **Parameters** ->
  **Container launch arguments**, and `TMPDIR` and `XDG_CACHE_HOME` in
  **Parameters** -> **Environment variables** (as `NAME=value`, not `--env`).
  A home is an addition to the run profile: each
  system that offers it records it, with its reason, in the pairing's §1
  (`osp-ops`, `runbooks/validate-system.md`, part C).

What lasts besides the user's files depends on the app; app-jupyter's
`docs/how-it-works.md` says what does in a Jupyter session.

## One shape

Every interactive app — noVNC, JupyterLab, RStudio, ParaView — starts the app
listening on `$OSP_APP_SOCK_DIR/app.sock`, waits for the socket, then starts
`token-gate.sh`, which renders `nginx.conf.template` and runs nginx on
`$OSP_APP_BIND:$OSP_APP_PORT`; both run under `supervise.sh`. The app is
started without `OSP_APP_TOKEN` in its environment (`env -u OSP_APP_TOKEN`):
only the gate needs it.

An app with a login of its own turns it off behind the gate. JupyterLab is the
case: `--ServerApp.sock="$OSP_APP_SOCK_DIR/app.sock"`,
`--IdentityProvider.token=`, `allow_remote_access`, `trust_xheaders`; the gate
asks it for `/api` (`OSP_APP_HEALTH_PATH=api`). See `app-jupyter`; a desktop is
`app-novnc`.

## What the gate does

```
browser ──https──▶ Satellite proxy ──ssh tunnel──▶ 127.0.0.1:OSP_APP_PORT   nginx gate
                                                    │
                                                    ▼
                                    $OSP_APP_SOCK_DIR/app.sock          the app
```

- Request carries a valid `?<name>=<token>` → `Set-Cookie` (HttpOnly, Secure,
  SameSite=Lax) and a **relative** 302 back to the same path. The secret stops
  traveling in URLs, browser history and `Referer` headers after one hop.
  The redirect must be relative: an absolute one would be built from *our*
  scheme and port (`http://…:6080/`) and send the browser nowhere.
- Request carries the cookie → proxied through, websocket upgrade included.
- Neither → a bare `403`, with no hint of how to get in and no nginx version.
- `GET /healthz` (ungated) → `ok` with 200 once the app answers 2xx for
  `OSP_APP_HEALTH_PATH`, 503 before. It uses `auth_request`, so nothing of the
  app's own response reaches the caller. Readiness only: it does not say the
  desktop is usable.

Every `proxy_set_header` is in `location /`. nginx inherits `proxy_set_header`
from an enclosing block **only** when the current block defines none, so
splitting them between `server {}` and `location {}` silently drops the outer
ones.

nginx runs unprivileged: no `user` directive, a port ≥ 1024, its error log on
stderr, and pid, access log and every temp path under
`$OSP_APP_SOCK_DIR/nginx`, because the `.sif` is read-only.

`session-env.sh` also adds an `/etc/passwd` entry for the runtime uid when it
can, so `whoami` works — see *Why `--user`* in each app's `docs/local-testing.md` for
when that applies.

### Programs: a bearer token (opt-in)

An app whose clients include programs, not only browsers (an API that a
script or an SDK calls), sets `OSP_APP_BEARER=1` in its entrypoint. The gate
then also lets in a request that carries `Authorization: Bearer <token>` —
the session token — on every request, with no cookie and no redirect, and
drops the client's `Authorization` header before proxying, so the session
token never reaches the app. A wrong or missing token is the same bare `403`.
Browsers are unaffected: `?token=`, then the cookie, as before. Programs use
the session's address through the Satellite proxy, like a browser:

```bash
curl -H "Authorization: Bearer $TOKEN" https://<session-label>.<sat-id>.sat.<domain>/v1/models
```

### An app whose own login cannot be turned off

An app behind the gate turns its own login off (JupyterLab does). Where an
app cannot, the entrypoint gives it an internal token instead, and the gate
sends it:

```bash
OSP_APP_UPSTREAM_TOKEN_FILE=$(osp_secret_file app-token)    # session-env.sh; 0600, never printed
export OSP_APP_UPSTREAM_TOKEN_FILE
# the app gets the same value through its environment, never a command line:
osp_spawn_private app --secret-env APP_TOKEN_VAR="$OSP_APP_UPSTREAM_TOKEN_FILE" -- ...
```

The gate then sends `Authorization: Bearer <internal token>` on every request
it lets through (and on its `/healthz` check), replacing whatever the client
sent. Users and programs never see the internal token; only the gate and the
app hold it.

### An app page that reads the token from the browser's storage

Some apps' pages show ready-made API examples (curl commands, code snippets)
built from a token the page keeps in the browser's local storage. With
`OSP_APP_TOKEN_STORAGE_KEY=<that key>`, the token exchange — the link the user
follows, `?token=` with no cookie yet — is answered by a small fixed page
instead of the redirect: it sets the cookie as the redirect does, stores the
session token under the key, and replaces itself with the same path without
the token (`location.replace`, so the link stays out of the history). The
app's page then finds the session token there, and its examples work as
shown, for programs too (with `OSP_APP_BEARER=1`). Nothing in the app
changes.

The page's text is fixed; only the token and the key, both of restricted
characters, are put into it, nothing from the request. The trade-off: the
session token is then readable by scripts on the session's own pages, where
the cookie alone is `HttpOnly`, and stays in the browser's storage after the
session (useless by then; each session has its own hostname, so its own
storage). Worked example: `app-web-flexserv` (FlexServ's page,
`flexserv_smoke_token`).

The three settings are off by default, and an app that sets none renders a
gate identical in behavior to the one before they existed.

## A private network, for apps that cannot use Unix sockets

The one shape needs the app on a Unix socket. Some apps cannot: several
servers on TCP (some on fixed ports), or one server that cannot even choose its
address. Under Apptainer / Singularity a session has no network namespace, so
those ports would be on the node's network, reachable by every other session
and user of the node. Such an app runs in a **private network** the image
makes itself (osp-ops plan D-14): its own loopback, its own port table, no
route in or out. `private-net.sh` does it in one call:

```bash
. /app/web/session-env.sh
. /app/web/supervise.sh
. /app/web/private-net.sh
osp_spawn_private app --forward 8000 -- /opt/app/bin/server --port 8000
# ...then, as every app: wait for $OSP_APP_SOCK_DIR/app.sock, start the gate, osp_supervise
```

```
node's network (shared)                        the app's private network
  gate  $OSP_APP_BIND:$OSP_APP_PORT ─▶ app.sock ─▶ forward ─▶ 127.0.0.1:8000  the app
  proxy egress.sock ◀───────────────────────────── relay 127.0.0.1:3128 ◀── HTTPS_PROXY
    └─▶ the internet (never loopback, link-local, multicast or the node's own addresses)
```

- **`--forward PORT`**: a forwarder from `$OSP_APP_SOCK_DIR/app.sock` (a file,
  which works across network namespaces) to the app's port on the private
  loopback. Leave it out for an app that listens on `app.sock` itself.
- **Outbound**, by default: the session's proxy on the node's side (a Unix
  socket in the session directory) and a relay inside on `127.0.0.1:3128`
  (`--egress-port`), given to the app as `HTTP_PROXY` / `HTTPS_PROXY`. The proxy
  refuses loopback, `0.0.0.0/8`, link-local (the cloud metadata service),
  multicast and the node's own addresses, and fails closed if it cannot read
  them. `--no-egress`: no way out at all.
- **`--secret-env VAR=FILE`**: the app, and only the app, gets `VAR` from the
  file: an internal token with no command line.
- **Names**: inside, `localhost` and the host's name resolve from the app's
  own `/etc/hosts`; nothing else resolves. Outbound names are resolved by the
  proxy.
- **Lifecycle**: the app and its helpers are children of `osp-netns.py`, which
  the supervisor watches as the service named `app`; any of them ending ends
  the session.

**Whether there is one: `OSP_PRIVATE_NET`**, settable by the caller (an app
definition, a user, `docker run -e`):

| Value | Meaning |
|---|---|
| `auto` (default) | Make one if the system allows it. If it cannot be made: under Apptainer / Singularity, refuse to start, with the reason and the kernel settings in the log; elsewhere (Docker, where each job has a network of its own), start without it and say so. |
| `1` | Make one, or refuse to start. |
| `0` | Never. The app's ports are on the container's network: under Apptainer / Singularity the node's, open to every session and user of the node, and two sessions on one node collide on fixed ports. Honored, with a warning in the log: the user's choice. |

Systems that offer such an app must allow unprivileged user and network
namespaces (`user.max_user_namespaces` and `user.max_net_namespaces` > 0,
`kernel.unprivileged_userns_clone` = 1 where it exists, no AppArmor or
seccomp rule against it). Worked example: `app-web-flexserv`. (`app-texera`,
the first app built this way, still carries its own copies of these files
until it moves to this kit.)

## Multi-process apps: `supervise.sh`

A desktop is an X server, a window manager, websockify and the gate. There is
no single program to `exec`, and `exec`ing one of them throws away the shell
that owns the rest, along with its cleanup trap. So the entrypoint (bash,
≥ 5.1) sources `supervise.sh` and stays:

```bash
. /app/web/session-env.sh
. /app/web/supervise.sh              # installs the cleanup trap first

osp_spawn critical Xvnc       Xvnc       -- Xvnc ...       # first registered = stopped last
osp_spawn leader   fluxbox    fluxbox    -- fluxbox        # clean exit = normal log-out
osp_spawn helper   xterm      xterm      -- xterm
osp_spawn critical websockify websockify -- websockify ...
osp_spawn critical gate       nginx      -- /app/web/token-gate.sh
osp_supervise                                              # never returns
```

The third argument is the program name the kernel reports
(`/proc/<pid>/comm`, at most 15 characters) once the launch has settled.

- Each service runs in **its own process group** (`setsid`), so stopping it
  stops everything it started.
- Each launch is **checked**: the pid must lead its own group and run the
  expected program, not a wrapper that has already handed off.
- **critical** and **leader** services end the session when they exit
  (`wait -n`, no polling), even one that died while the rest of the session
  was still starting: each round first checks that every watched service is
  alive. A **leader** exiting 0 is a normal log-out (status 0), anything else
  is status 1, SIGTERM is 143. **helpers** are only stopped at the end.
- Cleanup sends TERM in reverse start order, the first-registered service
  last, then KILL to whatever ignored it, then removes `$OSP_APP_SOCK_DIR`.
- Output is relayed to stderr with a `[name] ` prefix, so Tapis captures it.

`osp_start` and `osp_register` are the two halves of `osp_spawn`, for a launch
that must be checked before it is registered (the X display walk in
`app-novnc`). `osp_alive PID` tells a running process from a zombie, which
`kill -0` cannot.

## Where the token must not end up

- **A command line.** `/proc/<pid>/cmdline` is world-readable, so a token
  passed as a program argument — to the app, or to `apptainer run --env` — is
  visible to `ps aux`. Use the environment.
- **The job's output.** `session-env.sh` does not echo a supplied token; check
  that the app's own start-up banner does not either.
- **A file anyone else can reach.** `nginx.conf` carries the token in
  plaintext, so it lives in `$OSP_APP_SOCK_DIR` (`0700`, under the private
  `/tmp`), never under `$TMPDIR` or the job directory.
- **The access log.** nginx's default `combined` format logs `$request`, which
  includes the query string — and the first request of every session has the
  token in it. The gate logs `$uri` instead.

## Things that bite

- **Websockets.** `proxy_http_version 1.1` plus the `Upgrade`/`Connection`
  pair is what makes noVNC, Jupyter terminals and RStudio work. Without it the
  page loads and then silently does nothing.
- **Timeouts.** An idle interactive session must not be cut at nginx's default
  60s; the gate sets 86400s and disables buffering.
- **Token name.** nginx maps it to `$arg_<name>` and `$cookie_<name>`, so keep
  it to `[A-Za-z0-9_]`; `session-env.sh` enforces this.
- **Never `ENV OSP_APP_TOKEN_NAME`.** BuildKit's `SecretsUsedInArgOrEnv` check
  matches on the word TOKEN and warns, even though the value is a parameter
  name and not a secret. `session-env.sh` defaults it already.
- **Docker starts you as root; Apptainer does not.** Anything that refuses to
  run as uid 0 (JupyterLab does) needs an escape hatch for local `docker run`,
  or pass `--user "$(id -u):$(id -g)"` to match production more closely.
- **`umask 077` is on.** Anything the session must share with *other* users —
  `/tmp/.X11-unix` on a node-shared `/tmp`, say — needs an explicit mode
  (`mkdir -m 1777`).
