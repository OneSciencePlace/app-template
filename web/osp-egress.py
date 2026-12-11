#!/usr/bin/python3 -I
"""Connections across the edge of an app's private network (osp-netns.py).

    osp-egress.py proxy   --listen-unix PATH
    osp-egress.py relay   --listen 127.0.0.1:PORT --target-unix PATH
    osp-egress.py forward --listen-unix PATH --target 127.0.0.1:PORT

Part of the app kit (web/); osp-netns.py's `run` starts the relay and the
forwarder inside the private network, web/private-net.sh starts the proxy
beside the gate.

The private network has loopback and nothing else, so on its own an app in
it cannot reach an LLM provider, a model hub, PyPI or a dataset a user's code
downloads. Two halves give it a way out without giving anything a way in:

  proxy  runs on the node's network (beside the session's gate) and listens on
         a Unix socket in the session directory ($OSP_APP_SOCK_DIR, 0700, under
         the session's private /tmp), so no other session can reach it. It
         speaks HTTP proxy: CONNECT host:port (https and anything else on TCP)
         and plain http:// requests in absolute form.
  relay  runs inside the private network, on its own loopback, where clients
         expect a proxy at host:port (HTTPS_PROXY=http://127.0.0.1:PORT), and
         passes every connection through to the proxy's socket unchanged.

Neither half is a TCP listener on the node's network.

The way in is the session's gate, which proxies to $OSP_APP_SOCK_DIR/app.sock:

  forward  runs inside the private network, listens on that Unix socket (a
           file in the session directory, which works across network
           namespaces) and passes every connection unchanged to the app's
           TCP port on the private network's own loopback. For an app that
           cannot listen on a Unix socket itself. No limits and no idle
           timeout: this is the session's own traffic, long-lived streams and
           websockets included, and the gate in front of it already decided
           who gets through.

The proxy refuses destinations that would lead back into the node rather than
out of it: loopback, 0.0.0.0/8, link-local (the cloud metadata service at
169.254.169.254 included), multicast, and every address the node itself holds
(read afresh from /proc for each request). If the node's addresses cannot be
read, it refuses everything rather than guess (fail closed), and says so at
startup and on every refusal. A name is resolved here, once; the request is
refused if any of its addresses is refused, and the connection is made to an
address that was checked, so a name cannot be re-pointed at the node between
the check and the connection. Everything else is allowed.

Limits, so a runaway job cannot hold the proxy indefinitely (settable in the
environment; the session's own processes are the only clients, so these
protect the session from itself and keep the proxy within its file limit):

  OSP_EGRESS_MAX_CONNECTIONS     connections at once (default 256); beyond
                                 it, 503
  OSP_EGRESS_IDLE_TIMEOUT        seconds an established connection may pass
                                 no data in either direction (default 3600,
                                 longer than the 30 minutes an LLM call may
                                 take to answer); 0 = no limit
  the request head               must arrive within 30 seconds (408)

Bandwidth is not limited here: that is the scheduler's or the system's job,
as for any other session's traffic.

Python 3.8 or newer, standard library only. Refusals and failures are logged
to stderr, at most 20 lines a minute (the rest counted); successful
connections are not logged, so where users go is not written into the job's
output.
"""
import argparse
import asyncio
import ipaddress
import os
import resource
import socket
import sys
import time
from urllib.parse import urlsplit

HEAD_LIMIT = 64 * 1024
HEAD_TIMEOUT = 30     # seconds for a client to send its request head
CONNECT_TIMEOUT = 20  # seconds per address tried
CHUNK = 64 * 1024
FIB_TRIE = "/proc/net/fib_trie"
IF_INET6 = "/proc/net/if_inet6"

ALWAYS_REFUSED = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8",          # "this network": connecting to 0.x reaches the node itself
    "127.0.0.0/8",        # loopback
    "169.254.0.0/16",     # link-local, incl. the cloud metadata service
    "224.0.0.0/4",        # multicast
    "255.255.255.255/32",
    "::/128",
    "::1/128",
    "fe80::/10",          # link-local
    "ff00::/8",           # multicast
)]
LOOPBACK4 = ipaddress.ip_address("127.0.0.1")


# --------------------------------------------------------------------------
# Logging, rate-limited
# --------------------------------------------------------------------------
class RateLimitedLog:
    """At most `per_window` lines per `window` seconds; the rest are counted."""

    def __init__(self, per_window=20, window=60.0):
        self.per_window, self.window = per_window, window
        self.start, self.count, self.dropped = time.monotonic(), 0, 0

    def __call__(self, msg):
        now = time.monotonic()
        if now - self.start >= self.window:
            if self.dropped:
                self._emit(f"({self.dropped} more messages in the last {int(now - self.start)} s not shown)")
            self.start, self.count, self.dropped = now, 0, 0
        if self.count < self.per_window:
            self.count += 1
            self._emit(msg)
        else:
            self.dropped += 1

    @staticmethod
    def _emit(msg):
        print(msg, file=sys.stderr, flush=True)


log = RateLimitedLog()


def log_always(msg):
    print(msg, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# Which destinations are refused
# --------------------------------------------------------------------------
class NodeAddressesUnknown(Exception):
    """The node's IPv4 addresses could not be read: refuse everything."""


def node_addresses():
    """The node's own addresses, as (addresses, ipv6_known).

    IPv4 comes from /proc/net/fib_trie (the local routing table). Every network
    namespace with loopback up has 127.0.0.1 there, so a read that does not
    find it went wrong: raise NodeAddressesUnknown, and the caller refuses
    everything. IPv6 comes from /proc/net/if_inet6, which is absent when IPv6
    is off (then there are no IPv6 addresses, and ipv6_known is True); if it
    exists but cannot be read, ipv6_known is False and IPv6 destinations are
    refused.
    """
    addrs = set()
    try:
        with open(FIB_TRIE) as f:
            last = None
            for line in f:
                s = line.strip()
                if s.startswith("|--") or s.startswith("+--"):
                    last = s[3:].strip().split()[0] if s[3:].strip() else None
                elif "/32 host LOCAL" in s and last:
                    try:
                        addrs.add(ipaddress.ip_address(last))
                    except ValueError:
                        pass
    except OSError as e:
        raise NodeAddressesUnknown(f"cannot read {FIB_TRIE}: {e.strerror or e}")
    if LOOPBACK4 not in addrs:
        raise NodeAddressesUnknown(f"{FIB_TRIE} does not list 127.0.0.1 as local; cannot tell this node's addresses")

    ipv6_known = True
    if os.path.exists(IF_INET6):
        try:
            with open(IF_INET6) as f:
                for line in f:
                    h = line.split()[0]
                    addrs.add(ipaddress.ip_address(":".join(h[i:i + 4] for i in range(0, 32, 4))))
        except (OSError, ValueError, IndexError):
            ipv6_known = False
    return addrs, ipv6_known


def refusal(addr, local, ipv6_known=True):
    """Why this address is refused, or None if it is allowed."""
    a = ipaddress.ip_address(addr.split("%", 1)[0])
    if a.version == 6 and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    for net in ALWAYS_REFUSED:
        if a.version == net.version and a in net:
            return f"{a} is in {net}"
    if a.version == 6 and not ipv6_known:
        return f"{a} is IPv6 and this node's IPv6 addresses cannot be read ({IF_INET6})"
    if a in local:
        return f"{a} is an address of this node"
    return None


async def resolve(host, port):
    """Checked addresses for host:port. Raises PermissionError or OSError."""
    try:
        local, ipv6_known = node_addresses()
    except NodeAddressesUnknown as e:
        raise PermissionError(f"refusing every destination: {e}")
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    addrs = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        if sockaddr[0] not in addrs:
            addrs.append(sockaddr[0])
    if not addrs:
        raise OSError(f"{host} has no address")
    for a in addrs:
        why = refusal(a, local, ipv6_known)
        if why:
            raise PermissionError(why)
    return addrs


async def open_checked(host, port):
    addrs = await resolve(host, port)
    last = None
    for a in addrs:
        try:
            return await asyncio.wait_for(asyncio.open_connection(a, port), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError) as e:
            last = e
    raise ConnectionError(f"cannot connect to {host}:{port}: {last or 'no address'}")


# --------------------------------------------------------------------------
# Byte pumps
# --------------------------------------------------------------------------
async def _pump(reader, writer, activity):
    """Copy until EOF, then half-close. True on a clean end, False on an error."""
    loop = asyncio.get_running_loop()
    try:
        while True:
            data = await reader.read(CHUNK)
            if not data:
                break
            activity[0] = loop.time()
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
        return True
    except (ConnectionError, OSError, asyncio.IncompleteReadError):
        return False


async def _idle_watch(activity, idle, label):
    """Return once neither direction has moved data for `idle` seconds."""
    loop = asyncio.get_running_loop()
    while True:
        left = activity[0] + idle - loop.time()
        if left <= 0:
            log(f"closed {label}: no data for {idle:g} s")
            return
        await asyncio.sleep(min(left, 60.0))


async def splice(r1, w1, r2, w2, idle=0, label="connection"):
    """Join two connections both ways. Close both when one side fails, or when
    no data has moved for `idle` seconds (0: no limit)."""
    activity = [asyncio.get_running_loop().time()]
    t1 = asyncio.ensure_future(_pump(r1, w2, activity))
    t2 = asyncio.ensure_future(_pump(r2, w1, activity))
    pumps = {t1, t2}
    watch = asyncio.ensure_future(_idle_watch(activity, idle, label)) if idle > 0 else None
    try:
        while pumps:
            waiting = pumps | ({watch} if watch else set())
            done, _ = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
            if watch in done:
                break
            pumps -= done
            if any(not t.result() for t in done):
                break
    finally:
        for t in pumps | ({watch} if watch else set()):
            t.cancel()
        for w in (w1, w2):
            try:
                w.close()
            except Exception:  # noqa: BLE001 - closing a broken connection
                pass


async def reply(writer, status, reason, text):
    body = f"osp-egress: {text}\n".encode()
    writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/plain\r\n"
                 f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
    try:
        await writer.drain()
    except (ConnectionError, OSError):
        pass
    writer.close()


# --------------------------------------------------------------------------
# The proxy (node's network, Unix socket)
# --------------------------------------------------------------------------
def split_hostport(s, default_port=None):
    if s.startswith("["):
        host, _, rest = s[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else default_port
    else:
        host, sep, port = s.rpartition(":")
        if not sep:
            host, port = s, default_port
    port = int(port)
    if not host or not 0 < port < 65536:
        raise ValueError(s)
    return host, port


HOP_HEADERS = {"proxy-connection", "proxy-authorization", "connection", "keep-alive"}


class Proxy:
    def __init__(self, max_connections, idle_timeout):
        self.max_connections = max_connections
        self.idle_timeout = idle_timeout
        self.active = 0

    async def handle(self, reader, writer):
        if self.active >= self.max_connections:
            log(f"refused a connection: {self.active} open, the limit is {self.max_connections} "
                f"(OSP_EGRESS_MAX_CONNECTIONS)")
            await reply(writer, 503, "Service Unavailable",
                        f"too many connections at once (limit {self.max_connections})")
            return
        self.active += 1
        try:
            await self._handle(reader, writer)
        finally:
            self.active -= 1

    async def _handle(self, reader, writer):
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT)
        except asyncio.TimeoutError:
            await reply(writer, 408, "Request Timeout", f"no request within {HEAD_TIMEOUT} s")
            return
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, version = lines[0].split(" ")
        except ValueError:
            await reply(writer, 400, "Bad Request", "not an HTTP request")
            return

        try:
            if method.upper() == "CONNECT":
                host, port = split_hostport(target)
                first = None
            else:
                u = urlsplit(target)
                if u.scheme != "http" or not u.hostname:
                    await reply(writer, 400, "Bad Request",
                                "only CONNECT and http:// URLs (absolute form) are proxied")
                    return
                host, port = u.hostname, u.port or 80
                path = (u.path or "/") + (f"?{u.query}" if u.query else "")
                headers = [h for h in lines[1:] if h and h.split(":", 1)[0].strip().lower() not in HOP_HEADERS]
                if not any(h.lower().startswith("host:") for h in headers):
                    headers.insert(0, f"Host: {u.netloc}")
                first = ("\r\n".join([f"{method} {path} {version}"] + headers +
                                     ["Connection: close", "", ""])).encode("latin-1")
        except ValueError:
            await reply(writer, 400, "Bad Request", f"bad target {target!r}")
            return

        try:
            r2, w2 = await open_checked(host, port)
        except PermissionError as e:
            log(f"refused {host}:{port}: {e}")
            await reply(writer, 403, "Forbidden", f"refused {host}:{port}: {e}")
            return
        except (ConnectionError, OSError) as e:
            log(f"failed {host}:{port}: {e}")
            await reply(writer, 502, "Bad Gateway", str(e))
            return

        if first is None:
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        else:
            w2.write(first)
        await splice(reader, writer, r2, w2, self.idle_timeout, f"{host}:{port}")


def raise_file_limit(needed):
    """Each connection holds two descriptors; make room for the limit if allowed."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != resource.RLIM_INFINITY and soft < needed:
        new = needed if hard == resource.RLIM_INFINITY else min(needed, hard)
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (new, hard))
        except (ValueError, OSError):
            new = soft
        if new < needed:
            log_always(f"warning: open-file limit {new} is below the {needed} the connection limit "
                       f"needs; lower OSP_EGRESS_MAX_CONNECTIONS")


async def run_proxy(path, max_connections, idle_timeout):
    # Fail closed, loudly: say at startup if the node's addresses cannot be read.
    try:
        local, ipv6_known = node_addresses()
        note = "" if ipv6_known else f"; IPv6 destinations refused ({IF_INET6} unreadable)"
        log_always(f"node addresses: {len(local)} known{note}")
    except NodeAddressesUnknown as e:
        log_always(f"ERROR: {e}. Every outbound request will be refused until it can be read.")
    raise_file_limit(2 * max_connections + 64)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    proxy = Proxy(max_connections, idle_timeout)
    old = os.umask(0o077)
    try:
        server = await asyncio.start_unix_server(proxy.handle, path, limit=HEAD_LIMIT)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    idle = f"{idle_timeout:g} s" if idle_timeout > 0 else "none"
    log_always(f"proxy listening on unix:{path} (at most {max_connections} connections, idle limit {idle})")
    async with server:
        await server.serve_forever()


# --------------------------------------------------------------------------
# The relay (private network, its own loopback)
# --------------------------------------------------------------------------
async def run_relay(listen, target):
    host, port = split_hostport(listen)

    async def handle(reader, writer):
        try:
            r2, w2 = await asyncio.open_unix_connection(target)
        except OSError as e:
            log(f"relay: proxy socket {target} unreachable: {e}")
            await reply(writer, 502, "Bad Gateway", "the session's outbound proxy is not running")
            return
        # The proxy enforces the limits; the relay follows it closing.
        await splice(reader, writer, r2, w2)

    server = await asyncio.start_server(handle, host, port)
    log_always(f"relay listening on {host}:{port} -> unix:{target}")
    async with server:
        await server.serve_forever()


# --------------------------------------------------------------------------
# The forwarder (private network: the gate's Unix socket to the app's port)
# --------------------------------------------------------------------------
async def run_forward(path, target):
    host, port = split_hostport(target)
    try:
        loopback = ipaddress.ip_address(host) in (LOOPBACK4, ipaddress.ip_address("::1"))
    except ValueError:
        loopback = False
    if not loopback:
        sys.exit(f"osp-egress: forward targets 127.0.0.1 or ::1 only, got {target!r}")

    async def handle(reader, writer):
        try:
            r2, w2 = await asyncio.open_connection(host, port)
        except OSError:
            # The app is not listening yet (or any more): close, and the gate
            # answers 502, as it would for an app socket nobody serves.
            writer.close()
            return
        await splice(reader, writer, r2, w2)

    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    old = os.umask(0o077)
    try:
        server = await asyncio.start_unix_server(handle, path, limit=HEAD_LIMIT)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    log_always(f"forward listening on unix:{path} -> {host}:{port}")
    async with server:
        await server.serve_forever()


def env_number(name, default, minimum, kind=int):
    raw = os.environ.get(name, "")
    if raw == "":
        return default
    try:
        value = kind(raw)
    except ValueError:
        value = None
    if value is None or value < minimum:
        sys.exit(f"osp-egress: {name} must be a number >= {minimum}, got {raw!r}")
    return value


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    sub = p.add_subparsers(dest="mode", required=True)
    pp = sub.add_parser("proxy")
    pp.add_argument("--listen-unix", required=True)
    pr = sub.add_parser("relay")
    pr.add_argument("--listen", required=True, help="127.0.0.1:PORT")
    pr.add_argument("--target-unix", required=True)
    pf = sub.add_parser("forward")
    pf.add_argument("--listen-unix", required=True)
    pf.add_argument("--target", required=True, help="127.0.0.1:PORT")
    a = p.parse_args()
    try:
        if a.mode == "proxy":
            asyncio.run(run_proxy(
                a.listen_unix,
                env_number("OSP_EGRESS_MAX_CONNECTIONS", 256, 1),
                env_number("OSP_EGRESS_IDLE_TIMEOUT", 3600.0, 0, float)))
        elif a.mode == "relay":
            asyncio.run(run_relay(a.listen, a.target_unix))
        else:
            asyncio.run(run_forward(a.listen_unix, a.target))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
