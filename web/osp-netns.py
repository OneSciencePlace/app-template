#!/usr/bin/python3 -I
"""Run an app in a private network of its own: loopback only.

    osp-netns.py --check
    osp-netns.py run [--shared-net] [--forward PATH=PORT] [--relay PORT=PATH]
                     [--secret-env NAME=FILE]... -- COMMAND [ARGS...]

Part of the app kit (web/). An app's entrypoint does not call this directly:
it calls osp_spawn_private (web/private-net.sh), which decides whether a
private network is wanted and possible (OSP_PRIVATE_NET) and calls this.

Why. Some apps are several servers on TCP that cannot use Unix sockets (some
on fixed ports), or one server that cannot choose its own address. Under
Apptainer / Singularity a session has no network namespace, so on the node's
network every one of those ports would be reachable by every other session,
and by every other user, of the node. This puts the app in a new network
namespace instead: its own loopback, its own port table, no route to or from
anything else. The session's gate stays on the node's network and reaches
the app through a Unix socket in the session directory
($OSP_APP_SOCK_DIR/app.sock), which works across network namespaces; an app
that cannot listen on that socket itself gets a forwarder to its port.

How. A plain user may create a network namespace only inside a user
namespace of its own, so this creates both at once (unshare(2) with
CLONE_NEWUSER | CLONE_NEWNET). The new user namespace maps the caller's own
uid and gid to themselves, so files are owned as before and programs that
refuse to run as root are content; uid 0 is not mapped at all. Loopback
starts down in a new namespace, and only a process with CAP_NET_ADMIN there
can bring it up: the caller holds every capability in the namespace it just
created, until it execs a program as a non-root uid. So loopback goes up
here, before anything is started.

Names. The private network has no DNS server, and under the OSP profile
(`--no-mount bind-paths`) the container does not get the host's /etc/hosts
either: it has the image's, which Docker-built images leave empty. On the
node's network a DNS server answers for "localhost"; in here nothing would.
So the app also gets a mount namespace of its own (CLONE_NEWNS, in the same
unshare), in which its own /etc/hosts (localhost and this host's name, both
127.0.0.1) and /etc/resolv.conf (no reachable server: a lookup of any other
name fails at once instead of timing out) are bound over the image's. The
files live in the session directory; nothing outside the app sees them.
Outbound names are resolved by the session's proxy (osp-egress.py), never in
here.

run. Makes the namespace (not with --shared-net), then starts inside it, as
its children:
  --forward PATH=PORT    osp-egress.py forward: the Unix socket PATH (the
                         gate's app.sock) to 127.0.0.1:PORT, the app's port.
  --relay PORT=PATH      osp-egress.py relay: 127.0.0.1:PORT to the session's
                         outbound proxy at the Unix socket PATH. COMMAND then
                         gets HTTP_PROXY, HTTPS_PROXY, http_proxy and
                         https_proxy = http://127.0.0.1:PORT, and NO_PROXY,
                         no_proxy = localhost,127.0.0.1,::1. Ignored with
                         --shared-net, where the network is the container's.
  --secret-env NAME=FILE COMMAND, and only COMMAND, gets NAME set to the first
                         line of FILE: a secret reaches the app with no
                         command line and without passing through the
                         helpers. Repeatable.
and COMMAND. It stays as their parent. When any of them ends it stops the
others and exits: with COMMAND's status if COMMAND ended (128 + the signal if
a signal ended it), 1 if a helper did. TERM, INT and HUP are passed on to all
of them and end it with 128 + the signal.
--shared-net: no namespace (OSP_PRIVATE_NET=0, or a container with a network
of its own, Docker): the forwarder and COMMAND on the container's network.

Needs: the kernel to allow unprivileged user and network namespaces
(user.max_user_namespaces and user.max_net_namespaces > 0;
kernel.unprivileged_userns_clone = 1 where it exists; no AppArmor or seccomp
rule against it); Python 3.8 or newer, standard library only (ctypes, not
os.unshare, which is Python 3.12+).
"""
import ctypes
import fcntl
import os
import re
import shutil
import signal
import socket
import struct
import sys
import tempfile
import time

CLONE_NEWUSER = 0x10000000
CLONE_NEWNET = 0x40000000
CLONE_NEWNS = 0x00020000
MS_BIND = 0x1000
MS_REC = 0x4000
MS_PRIVATE = 1 << 18
SIOCGIFFLAGS = 0x8913
SIOCSIFFLAGS = 0x8914
SIOCSIFADDR = 0x8916
IFF_UP = 0x1
IFREQ = "16sH14x"  # struct ifreq: the name, then ifr_flags, padded to 32 bytes

SETTINGS = (
    "user.max_user_namespaces",
    "user.max_net_namespaces",
    "kernel.unprivileged_userns_clone",
    "kernel.apparmor_restrict_unprivileged_userns",
)


def log(msg):
    print(f"[netns] {msg}", file=sys.stderr, flush=True)


def kernel_settings():
    """The settings that decide whether this can work, for an error message."""
    out = []
    for name in SETTINGS:
        path = "/proc/sys/" + name.replace(".", "/")
        try:
            with open(path) as f:
                out.append(f"{name}={f.read().strip()}")
        except OSError:
            pass
    return ", ".join(out) or "none readable"


def net_ns_id():
    try:
        return os.readlink("/proc/self/ns/net")
    except OSError:
        return None


def interfaces():
    with open("/proc/net/dev") as f:
        return [line.split(":", 1)[0].strip() for line in f.readlines()[2:]]


def name_files():
    """Write the app's /etc/hosts and /etc/resolv.conf; return their directory.

    In the session directory when there is one (private to the session), else
    a fresh directory under /tmp.
    """
    base = os.environ.get("OSP_APP_SOCK_DIR") or None
    d = tempfile.mkdtemp(prefix="netns-etc-", dir=base)
    host = socket.gethostname()
    names = "localhost" + (f" {host}" if host and host != "localhost" else "")
    with open(os.path.join(d, "hosts"), "w") as f:
        # localhost is 127.0.0.1 only: the app's services listen there, and a
        # client that tried ::1 first might not fall back.
        f.write(f"127.0.0.1 {names}\n::1 ip6-localhost ip6-loopback\n")
    with open(os.path.join(d, "resolv.conf"), "w") as f:
        f.write("# The app's private network has no DNS; outbound names are resolved by\n"
                "# the session's proxy. Nothing answers here, so a lookup fails at once.\n"
                "nameserver 127.0.0.1\noptions timeout:1 attempts:1\n")
    for name in ("hosts", "resolv.conf"):
        os.chmod(os.path.join(d, name), 0o644)
    return d


def bind_name_files(libc, d):
    """Bind the app's name files over the image's, in its own mount namespace."""
    libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                           ctypes.c_ulong, ctypes.c_void_p]
    # Nothing mounted here may reach the namespace the app came from.
    if libc.mount(None, b"/", None, MS_REC | MS_PRIVATE, None) != 0:
        err = ctypes.get_errno()
        raise OSError(err, f"making the app's mounts private failed: {os.strerror(err)}")
    for name in ("hosts", "resolv.conf"):
        target = f"/etc/{name}"
        if not os.path.isfile(target):
            if name == "hosts":
                raise OSError(0, "the image has no /etc/hosts to bind the app's own over")
            continue  # no resolv.conf: lookups of other names fail anyway
        if libc.mount(os.path.join(d, name).encode(), target.encode(), None, MS_BIND, None) != 0:
            err = ctypes.get_errno()
            raise OSError(err, f"binding the app's {target} failed: {os.strerror(err)}")
    try:
        got = socket.getaddrinfo("localhost", None, socket.AF_INET)[0][4][0]
    except socket.gaierror as e:
        raise OSError(0, f"localhost still does not resolve in the private network: {e}")
    if got != "127.0.0.1":
        raise OSError(0, f"localhost resolves to {got} in the private network, not 127.0.0.1")


def enter(etc=None):
    """Move this process into a new user + network + mount namespace, with
    loopback up and its own /etc/hosts and /etc/resolv.conf (written into
    `etc`, or a new directory).

    Raises OSError with a readable message if any step fails.
    """
    uid, gid = os.getuid(), os.getgid()
    before = net_ns_id()
    etc = etc or name_files()

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.unshare(CLONE_NEWUSER | CLONE_NEWNET | CLONE_NEWNS) != 0:
        err = ctypes.get_errno()
        raise OSError(err, f"unshare(user, net, mount) failed: {os.strerror(err)} "
                           f"(kernel settings: {kernel_settings()})")

    # An unprivileged process may map exactly its own ids, and must give up
    # setgroups(2) before it may write a gid map.
    try:
        with open("/proc/self/setgroups", "w") as f:
            f.write("deny")
    except FileNotFoundError:
        pass  # kernels before 3.19 have no such file and need no such step
    with open("/proc/self/uid_map", "w") as f:
        f.write(f"{uid} {uid} 1\n")
    with open("/proc/self/gid_map", "w") as f:
        f.write(f"{gid} {gid} 1\n")

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        req = struct.pack(IFREQ, b"lo", 0)
        flags = struct.unpack(IFREQ, fcntl.ioctl(s, SIOCGIFFLAGS, req))[1]
        fcntl.ioctl(s, SIOCSIFFLAGS, struct.pack(IFREQ, b"lo", flags | IFF_UP))
        # A second loopback address, 127.0.1.1 (on lo, as the alias lo:1).
        # glibc's getaddrinfo with AI_ADDRCONFIG, which many clients pass,
        # returns IPv4 answers only when an IPv4 address other than 127.0.0.1
        # is configured; with loopback alone, "localhost" would not resolve for
        # them. Still loopback: nothing leaves the namespace.
        sin = struct.pack("HH4s8x", socket.AF_INET, 0, socket.inet_aton("127.0.1.1"))
        try:
            fcntl.ioctl(s, SIOCSIFADDR, struct.pack("16s16s", b"lo:1", sin))
        except OSError as e:
            log(f"note: could not add 127.0.1.1 to loopback ({e.strerror}); "
                "clients that pass AI_ADDRCONFIG may not resolve localhost")
    finally:
        s.close()

    # Check what we got rather than assume it: a namespace of our own, holding
    # nothing but loopback, where 127.0.0.1 can be bound.
    if net_ns_id() == before:
        raise OSError(0, "still in the node's network namespace after unshare")
    others = [i for i in interfaces() if i != "lo"]
    if others:
        raise OSError(0, f"the new network namespace has interfaces besides lo: {others}")
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 0))
    finally:
        probe.close()

    bind_name_files(libc, etc)


def check():
    """Try it in a child process, so this one stays where it is."""
    etc = name_files()
    try:
        pid = os.fork()
        if pid == 0:
            try:
                enter(etc)
            except OSError as e:
                print(e.strerror or str(e), file=sys.stderr, flush=True)
                os._exit(1)
            os._exit(0)
        _, status = os.waitpid(pid, 0)
    finally:
        shutil.rmtree(etc, ignore_errors=True)
    return exit_code(status)


def exit_code(status):
    """A wait status as a shell would report it: the exit code, or 128 + signal."""
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return os.WEXITSTATUS(status)


# --------------------------------------------------------------------------
# run: the app and its helpers, in the private network
# --------------------------------------------------------------------------
USAGE = ("usage: osp-netns.py --check\n"
         "       osp-netns.py run [--shared-net] [--forward PATH=PORT] [--relay PORT=PATH]\n"
         "                        [--secret-env NAME=FILE]... -- COMMAND [ARGS...]")
# Seconds the children get after TERM before KILL: inside the supervisor's
# own window (web/supervise.sh gives a session's first service 5 s), so this
# process has stopped them itself before the supervisor resorts to KILL.
STOP_WAIT = 4.0


def port_number(text):
    if not text.isdigit() or not 0 < int(text) < 65536:
        raise ValueError(f"not a port: {text!r}")
    return int(text)


def parse_run(argv):
    """The options of `run`, or raise ValueError."""
    opts = {"shared": False, "forward": [], "relay": None, "secrets": []}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            cmd = argv[i + 1:]
            if not cmd:
                raise ValueError("no COMMAND after --")
            return opts, cmd
        if a == "--shared-net":
            opts["shared"] = True
            i += 1
            continue
        if a not in ("--forward", "--relay", "--secret-env") or i + 1 >= len(argv):
            raise ValueError(f"unknown option or missing value: {a}")
        value = argv[i + 1]
        i += 2
        if a == "--forward":
            path, sep, port = value.rpartition("=")
            if not sep or not path.startswith("/"):
                raise ValueError(f"--forward wants /PATH=PORT, got {value!r}")
            opts["forward"].append((path, port_number(port)))
        elif a == "--relay":
            port, sep, path = value.partition("=")
            if not sep or not path.startswith("/"):
                raise ValueError(f"--relay wants PORT=/PATH, got {value!r}")
            opts["relay"] = (port_number(port), path)
        else:
            name, sep, path = value.partition("=")
            if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or not path:
                raise ValueError(f"--secret-env wants NAME=FILE, got {value!r}")
            opts["secrets"].append((name, path))
    raise ValueError("no -- COMMAND")


class Stopped(Exception):
    """A signal asked us to stop; args[0] is its number."""


def run(opts, cmd):
    if opts["shared"]:
        log("no private network (--shared-net): the app's ports are on this container's network")
    else:
        try:
            enter()
        except OSError as e:
            log(f"cannot make a private network: {e.strerror or e} "
                f"(kernel settings: {kernel_settings()})")
            return 1
        log("private network: loopback only; every internal port is this session's own; "
            "localhost resolves from the app's own /etc/hosts")

    env = dict(os.environ)
    for name, path in opts["secrets"]:
        try:
            with open(path) as f:
                value = f.readline().rstrip("\n")
        except OSError as e:
            log(f"cannot read the secret for {name}: {e.strerror}")
            return 1
        if not value:
            log(f"the secret for {name} is empty")
            return 1
        env[name] = value

    egress = os.path.join(os.path.dirname(os.path.abspath(__file__)), "osp-egress.py")
    names = {}                      # pid -> what it is, while it runs
    app_pid = None

    # os.posix_spawnp, not subprocess: this process reaps its children itself
    # (os.wait), and subprocess's own bookkeeping would reap some of them
    # behind its back. stdin from /dev/null; stdout and stderr inherited, so
    # the supervisor relays them with this service's prefix.
    def start(argv, label, child_env=None):
        pid = os.posix_spawnp(argv[0], argv, os.environ if child_env is None else child_env,
                              file_actions=[(os.POSIX_SPAWN_OPEN, 0, "/dev/null", os.O_RDONLY, 0)])
        names[pid] = label
        return pid

    def gone(pid):
        """Exited, whether or not reaped yet (a zombie counts as gone)."""
        try:
            with open(f"/proc/{pid}/stat") as f:
                return f.read().rsplit(")", 1)[1].split()[0] == "Z"
        except (OSError, IndexError):
            return True

    def reap():
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if not pid:
                return

    def stop_all():
        for pid in list(names):
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + STOP_WAIT
        while names and time.monotonic() < deadline:
            reap()
            for pid in [p for p in names if gone(p)]:
                names.pop(pid)
            if names:
                time.sleep(0.05)
        for pid, label in list(names.items()):
            log(f"{label} ignored TERM; killing it")
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        names.clear()
        time.sleep(0.05)
        reap()

    def on_signal(signum, _frame):
        raise Stopped(signum)

    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, on_signal)

    rc = 1
    try:
        for path, port in opts["forward"]:
            start([sys.executable, "-I", egress, "forward", "--listen-unix", path,
                   "--target", f"127.0.0.1:{port}"], f"forward to port {port}")
        if opts["relay"] and not opts["shared"]:
            port, path = opts["relay"]
            start([sys.executable, "-I", egress, "relay", "--listen", f"127.0.0.1:{port}",
                   "--target-unix", path], "outbound relay")
            url = f"http://127.0.0.1:{port}"
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                env[k] = url
            for k in ("NO_PROXY", "no_proxy"):
                env[k] = "localhost,127.0.0.1,::1"
        try:
            app_pid = start(cmd, cmd[0], env)
        except OSError as e:
            log(f"cannot run {cmd[0]}: {e.strerror}")
            rc = 127
            return rc
        while True:
            pid, status = os.wait()
            label = names.pop(pid, None)
            if label is None:
                continue
            if pid == app_pid:
                rc = exit_code(status)
                break
            log(f"{label} ended (status {exit_code(status)}); stopping the app")
            rc = 1
            break
    except Stopped as e:
        rc = 128 + e.args[0]
    except ChildProcessError:
        pass
    finally:
        for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(s, signal.SIG_DFL)
        stop_all()
    return rc


def main(argv):
    if argv == ["--check"]:
        return check()
    if argv and argv[0] == "run":
        try:
            opts, cmd = parse_run(argv[1:])
        except ValueError as e:
            log(str(e))
            print(USAGE, file=sys.stderr)
            return 2
        return run(opts, cmd)
    print(__doc__.split("\n\n", 1)[0], file=sys.stderr)
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
