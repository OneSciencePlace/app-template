# Building and testing app-NAME on your own computer

How to build the image from this repository and run it the way OSP does,
without GitHub or the registry. For how OSP runs it, see
[osp-portal.md](osp-portal.md).

You need Docker, and Apptainer for the second half (Linux only; on a Mac or
Windows, use a Linux VM or a cluster login).

## Build

```bash
sh -n entrypoint.sh                   # a syntax check (bash -n for a bash entrypoint)
docker build -t app-NAME:dev .        # add --platform linux/amd64 on Apple Silicon
```

Read the build log: a line starting `[build] WARNING` means a session is
likely to fail, or the image will fail OSP's checks.

## Run with Docker

A batch app:

```bash
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD:/data" app-NAME:dev --input in.dat
```

An interactive (web or desktop) app:

```bash
export OSP_APP_TOKEN=$(openssl rand -hex 32)
docker run --rm --user "$(id -u):$(id -g)" \
  -p 127.0.0.1:8080:8080 -v "$PWD:/data" \
  -e OSP_APP_PORT=8080 -e OSP_APP_BIND=0.0.0.0 -e OSP_APP_TOKEN \
  app-NAME:dev
```

Then open `http://localhost:8080/?token=` followed by the token.

- `-e OSP_APP_TOKEN` with no `=value` copies the token from your environment,
  so it never appears on a command line, where `ps` would show it to every user
  of the machine. Leave it out and the container makes its own token and
  prints the link.
- `-e OSP_APP_BIND=0.0.0.0` because Docker's `-p` cannot reach a container's
  loopback address. `-p 127.0.0.1:…` still publishes the port on your
  computer's loopback only.
- **Use `localhost`, not your computer's IP address.** The gate's cookie is
  marked `Secure`; browsers accept it over plain `http` only on `localhost`.

### Why `--user`

Without `--user`, Docker runs the container as root, and anything it writes
into the bind-mounted folder is owned by `root` on your disk and needs `sudo` to
delete. `--user "$(id -u):$(id -g)"` makes the container write as you, which is
also how Apptainer always runs it.

To reclaim files a run as root left behind:

```bash
sudo chown -R "$(id -u):$(id -g)" .
```

The one side effect: your uid has no entry in the container's `/etc/passwd`, so
`whoami` fails and `ls -l` shows numbers. Nothing breaks (only code that calls
`getpwuid()` notices), and Apptainer makes the entry itself, so this never
happens on OSP. If you want a name locally:

```bash
# 1. Interactive apps only: web/session-env.sh adds an entry when it can.
#    /etc/passwd is group-writable in the image, so group 0 is enough.
#    You become `ospuser` (OSP_APP_USER changes the name).
docker run --rm --user "$(id -u):0" ...

# 2. Any app: show the container your own identity, keeping your own gid.
docker run --rm --user "$(id -u):$(id -g)" \
  -v /etc/passwd:/etc/passwd:ro -v /etc/group:/etc/group:ro ...
```

## Run with Apptainer, as OSP does

Test the `.sif`, not just the Docker image: problems with a read-only file
system never show up under `docker run`. `apptainer build` from a saved image
needs neither root nor fakeroot.

```bash
docker save app-NAME:dev -o app-NAME.tar
apptainer build app-NAME.sif docker-archive://app-NAME.tar
mkdir -p tmp
```

A batch app, under OSP's batch run profile: only the working directory is
visible, `/tmp` and `$HOME` are private and empty, nothing from your
environment comes in, and large temporary files go to `./tmp`:

```bash
apptainer run \
  --contain --cleanenv --no-mount bind-paths,cwd \
  --pwd "$PWD" --bind "$PWD:$PWD" --env TMPDIR="$PWD/tmp" \
  app-NAME.sif --input in.dat
```

An interactive app, under the interactive run profile:

```bash
export OSP_APP_TOKEN=$(openssl rand -hex 32)
export APPTAINERENV_OSP_APP_TOKEN="$OSP_APP_TOKEN"   # SingularityCE: SINGULARITYENV_OSP_APP_TOKEN
apptainer run \
  --contain --pid --ipc --cleanenv --no-mount bind-paths,cwd \
  --pwd "$PWD" --bind "$PWD:$PWD" \
  --env OSP_APP_PORT=8080 --env TMPDIR="$PWD/tmp" \
  app-NAME.sif
```

`APPTAINERENV_<NAME>` reaches the container as `<NAME>`, even with
`--cleanenv`. On a cluster node, forward the port to your computer first
(`ssh -L 8080:127.0.0.1:8080 <node>`), then open the link on `localhost`.

The flags are OSP's run profiles ([osp-portal.md](osp-portal.md#the-run-profile)).
If the app works under them, the read-only image and the small private `/tmp`
(about 64 MB) are not a problem.

## Check that it ended properly

*Fill in for this app.* A batch app: exit status `0`, the expected outputs in
the working directory, nothing left running. An interactive app:

| How the session ended | Exit status |
|---|---|
| the user logged out (the app's own log-out, if it has one) | `0` |
| the app or the gate died | `1` |
| `docker stop`, `kill`, or a canceled job (SIGTERM) | `143` |
| Ctrl+C in the terminal that started it (SIGINT) | `130` |

The session's log names what ended it, in its last `[supervise]` line.

## Two sessions at once (interactive apps)

Start two sessions as the same user on the same machine, with different ports
and tokens, and check that they cannot reach each other: each refuses the
other's token, neither sees the other's processes, files or sockets, and only
the gate's port is listening (`ss -ltn`). OSP staff run the full checks before
a release ([osp-portal.md](osp-staff.md#validation)).
