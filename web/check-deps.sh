#!/bin/sh
# check-deps.sh - does this image have what the web/ files need? Run it once,
# at image build, after the packages are installed and web/ is in place:
#
#     RUN /app/web/check-deps.sh                 # session, gate and supervisor
#     RUN /app/web/check-deps.sh session         # only what session-env.sh needs
#     RUN /app/web/check-deps.sh session gate supervisor private-net
#
# Parts: session (session-env.sh, every interactive app), gate (token-gate.sh
# and nginx.conf.template), supervisor (supervise.sh), private-net
# (private-net.sh, osp-netns.py, osp-egress.py: only apps that run in a
# private network). With no argument, the first three: every interactive app
# uses those; an app that uses private-net.sh names all four. Prints one line per check and
# a WARNING naming anything missing, then exits 0: it never fails a build
# (osp-ops plan D-13: image authors are not stopped at build time). An image
# that lacks something builds, and its sessions fail at start-up instead, on
# a compute node: read the warnings.
#
# POSIX sh only, so it runs on any base image with a shell; it needs nothing
# it is checking for.

parts=${*:-session gate supervisor}
fail=0
ok()   { printf 'ok    %s\n' "$*"; }
bad()  { printf 'WARNING missing: %s\n' "$*" >&2; fail=1; }
have() { command -v "$1" >/dev/null 2>&1; }

for part in $parts; do
    case "$part" in
    session)
        for c in id mkdir chmod mktemp od tr; do
            have "$c" && ok "session: $c" || bad "session: $c (coreutils or BusyBox)"
        done
        if have od && [ "$(od -An -tx1 -N4 /dev/urandom 2>/dev/null | tr -d ' \n' | wc -c)" -eq 8 ]; then
            ok "session: od -An -tx1 -N reads /dev/urandom"
        else
            bad "session: od -An -tx1 -N4 /dev/urandom (a token is made this way when none is passed)"
        fi
        if d=$(mktemp -d /tmp/osp-check-XXXXXXXX 2>/dev/null) && [ -d "$d" ]; then
            rmdir "$d"; ok "session: mktemp -d with a template"
        else
            bad "session: mktemp -d /tmp/osp-check-XXXXXXXX"
        fi
        [ -r /proc/self/stat ] && ok "session: /proc" || bad "session: /proc (Linux only)"
        ;;
    gate)
        if have nginx; then
            ok "gate: nginx ($(nginx -v 2>&1 | sed -n 's|.*nginx/\([0-9.]*\).*|\1|p'))"
            nginx -V 2>&1 | grep -q http_auth_request_module \
                && ok "gate: nginx has http_auth_request_module" \
                || bad "gate: nginx built without http_auth_request_module (the gate's /healthz needs it)"
        else
            bad "gate: nginx (Ubuntu: nginx-light; Debian, RHEL family, Alpine: nginx)"
        fi
        # The restricted form: substitutes only the names given.
        # shellcheck disable=SC2016  # literal ${...} on purpose
        if have envsubst && [ "$(printf '%s' '${A} $b' | A=x envsubst '${A}' 2>/dev/null)" = 'x $b' ]; then
            ok "gate: envsubst"
        else
            bad "gate: envsubst with a variable list (Debian/Ubuntu: gettext-base; RHEL family: gettext; Alpine: gettext-envsubst)"
        fi
        have sed && ok "gate: sed" || bad "gate: sed"
        ;;
    supervisor)
        if have bash && bash -c '(( BASH_VERSINFO[0] > 5 || (BASH_VERSINFO[0] == 5 && BASH_VERSINFO[1] >= 1) ))' 2>/dev/null; then
            ok "supervisor: bash $(bash -c 'echo "${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]}"')"
        elif have bash; then
            bad "supervisor: bash >= 5.1 for 'wait -n -p' (this is $(bash -c 'echo "$BASH_VERSION"'))"
        else
            bad "supervisor: bash >= 5.1"
        fi
        have setsid && ok "supervisor: setsid" || bad "supervisor: setsid (util-linux or BusyBox)"
        ;;
    private-net)
        py=${OSP_PYTHON:-python3}
        # A full standard library: Debian's python3-minimal lacks asyncio and ctypes.
        if have "$py" && "$py" -I -c 'import sys, asyncio, ctypes, ipaddress, subprocess
sys.exit(0 if sys.version_info >= (3, 8) else 1)' 2>/dev/null; then
            ok "private-net: $py ($("$py" -I -c 'import sys; print("%d.%d" % sys.version_info[:2])'))"
        else
            bad "private-net: Python >= 3.8 with asyncio and ctypes as '$py' (Debian/Ubuntu: python3, not python3-minimal; or set OSP_PYTHON)"
        fi
        [ -f /etc/hosts ] && ok "private-net: /etc/hosts" \
            || bad "private-net: /etc/hosts (the private network binds its own over it)"
        for f in private-net.sh osp-netns.py osp-egress.py; do
            [ -r "/app/web/$f" ] && ok "private-net: /app/web/$f" || bad "private-net: /app/web/$f (copy web/ from the kit)"
        done
        ;;
    *)
        bad "unknown part '$part' (session, gate, supervisor, private-net)"
        ;;
    esac
done

if [ "$fail" = 0 ]; then
    echo "[check-deps] everything web/ needs is here ($parts)"
else
    echo "[check-deps] WARNING: this image lacks what web/ needs (above); its sessions will fail at start-up" >&2
fi
exit 0
