# private-net.sh - run an app in a private network of its own (osp-netns.py),
# for an app whose servers cannot listen on Unix sockets: several servers on
# TCP, fixed ports, or one server that cannot choose its address. SOURCE it
# from a bash entrypoint, after web/session-env.sh and web/supervise.sh:
#
#     . /app/web/session-env.sh
#     . /app/web/supervise.sh
#     . /app/web/private-net.sh
#
#     osp_spawn_private app --forward 8000 -- /opt/app/bin/server --port 8000
#     # ...wait for $OSP_APP_SOCK_DIR/app.sock, start the gate, osp_supervise
#
# osp_spawn_private NAME [--forward PORT] [--no-egress] [--egress-port PORT]
#                   [--secret-env VAR=FILE]... -- COMMAND [ARGS...]
#
#   Starts COMMAND under the supervisor (as a `critical` service named NAME),
#   without OSP_APP_TOKEN in its environment, in a private network when there
#   is to be one (below):
#   --forward PORT     a forwarder from $OSP_APP_SOCK_DIR/app.sock, where the
#                      gate connects, to 127.0.0.1:PORT, where COMMAND
#                      listens. Leave it out for an app that listens on
#                      app.sock itself.
#   outbound access    by default, in a private network: the session's proxy
#                      (osp-egress.py, a second `critical` service named
#                      `egress`, on the node's network, on a Unix socket in the
#                      session directory) and a relay inside the private
#                      network on 127.0.0.1:3128 (--egress-port), which
#                      COMMAND gets as HTTP_PROXY / HTTPS_PROXY. The proxy
#                      refuses loopback, link-local (the cloud metadata
#                      service), multicast and the node's own addresses.
#                      --no-egress: no way out at all.
#   --secret-env VAR=FILE
#                      COMMAND, and only COMMAND, gets VAR set to the first
#                      line of FILE (one made with osp_secret_file): an app's
#                      internal token, with no command line. Repeatable.
#
# Whether there is a private network: OSP_PRIVATE_NET, settable by the caller
# (an app definition, a user, `docker run -e`):
#
#   auto (default)  make one if this system allows it. If it cannot be made:
#                   under Apptainer / Singularity, refuse to start (the reason
#                   and the kernel settings are in the log); elsewhere (a
#                   container with a network of its own: Docker), start
#                   without it and say so.
#   1               make one, or refuse to start.
#   0               never: the app's ports are on the container's network.
#                   Under Apptainer / Singularity that is the node's network,
#                   open to every session and user of the node, and two
#                   sessions on one node collide on fixed ports. Honored, with
#                   a warning in the log: the user's choice.
#
# Also read:
#
#   OSP_PYTHON      the Python (3.8+, a full standard library) that runs the
#                   kit's scripts. Default `python3`. Set it in the image when
#                   its Python lives elsewhere (an app's own venv, say).
#
# Set here:
#
#   OSP_PRIVATE_NET_ACTIVE  1 when the app runs in a private network, else 0
#                           (exported, so the app's own scripts can read it)
#   OSP_EGRESS_SOCK         the outbound proxy's socket, when there is one
#
# Systems that offer such an app must allow unprivileged user and network
# namespaces: user.max_user_namespaces and user.max_net_namespaces > 0,
# kernel.unprivileged_userns_clone = 1 where it exists, no AppArmor or seccomp
# rule against it. web/check-deps.sh private-net checks the image's side.

if [ -z "${BASH_VERSION:-}" ] || ! declare -F osp_spawn >/dev/null; then
    echo "[private-net] source web/private-net.sh from bash, after web/supervise.sh" >&2
    exit 1
fi

_osp_pn_decided=""

_osp_pn_log() { printf '[private-net] %s\n' "$*" >&2; }

_osp_under_apptainer() {
    [ -n "${APPTAINER_CONTAINER:-}${SINGULARITY_CONTAINER:-}" ] || [ -d /.singularity.d ]
}

# The name the kernel reports for OSP_PYTHON once it runs (/proc/<pid>/comm,
# at most 15 characters): what the supervisor's launch check expects.
_osp_py_comm() {
    local c=${OSP_PYTHON##*/}
    printf '%s' "${c:0:15}"
}

# osp_private_net_decide: apply OSP_PRIVATE_NET, once per session. Exits the
# entrypoint (status 1) when the app must not start.
osp_private_net_decide() {
    [ -n "$_osp_pn_decided" ] && return 0
    local mode=${OSP_PRIVATE_NET:-auto} why
    case "$mode" in
        auto|1|0) ;;
        *) _osp_pn_log "OSP_PRIVATE_NET must be auto, 1 or 0, got '$mode'"; exit 1 ;;
    esac
    OSP_PYTHON=${OSP_PYTHON:-python3}
    if ! command -v "$OSP_PYTHON" >/dev/null 2>&1; then
        _osp_pn_log "no Python to run the kit's scripts ('$OSP_PYTHON'): install python3, or set OSP_PYTHON"
        exit 1
    fi
    OSP_PRIVATE_NET_ACTIVE=0
    if [ "$mode" = 0 ]; then
        if _osp_under_apptainer; then
            _osp_pn_log "OSP_PRIVATE_NET=0: no private network. The app's ports are on this node's network,"
            _osp_pn_log "open to every session and user of the node; two sessions on one node collide on them."
        else
            _osp_pn_log "OSP_PRIVATE_NET=0: no private network; the app's ports are on this container's network."
        fi
    elif why=$("$OSP_PYTHON" -I /app/web/osp-netns.py --check 2>&1); then
        OSP_PRIVATE_NET_ACTIVE=1
    elif [ "$mode" = 1 ] || _osp_under_apptainer; then
        _osp_pn_log "cannot make a private network on this system: $why"
        _osp_pn_log "without one the app's ports would be open to every session and user of this node,"
        _osp_pn_log "so it does not start. The system must allow unprivileged user and network namespaces;"
        _osp_pn_log "OSP_PRIVATE_NET=0 starts it without one, at the user's own risk."
        exit 1
    else
        _osp_pn_log "no private network here ($why). Not under Apptainer / Singularity, so taking this"
        _osp_pn_log "for a container with a network of its own (Docker); starting without one."
    fi
    export OSP_PRIVATE_NET_ACTIVE OSP_PYTHON
    _osp_pn_decided=1
}

osp_spawn_private() {
    local name=${1:-} fwd="" egress=1 eport=3128 comm
    local -a args=()
    [ -n "$name" ] || { _osp_pn_log "osp_spawn_private: no NAME"; exit 1; }
    shift
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --forward)     fwd=${2:-}; shift 2 || { _osp_pn_log "--forward needs a port"; exit 1; } ;;
            --egress-port) eport=${2:-}; shift 2 || { _osp_pn_log "--egress-port needs a port"; exit 1; } ;;
            --no-egress)   egress=0; shift ;;
            --secret-env)  args+=(--secret-env "${2:-}"); shift 2 || { _osp_pn_log "--secret-env needs VAR=FILE"; exit 1; } ;;
            --)            shift; break ;;
            *)             _osp_pn_log "osp_spawn_private: unknown option '$1'"; exit 1 ;;
        esac
    done
    [ "$#" -gt 0 ] || { _osp_pn_log "osp_spawn_private: no COMMAND after --"; exit 1; }
    osp_private_net_decide

    [ -n "$fwd" ] && args+=(--forward "$OSP_APP_SOCK_DIR/app.sock=$fwd")
    if [ "$OSP_PRIVATE_NET_ACTIVE" = 1 ]; then
        if [ "$egress" = 1 ]; then
            OSP_EGRESS_SOCK="$OSP_APP_SOCK_DIR/egress.sock"
            export OSP_EGRESS_SOCK
            args+=(--relay "$eport=$OSP_EGRESS_SOCK")
        fi
    else
        args+=(--shared-net)
    fi
    comm=$(_osp_py_comm)

    # The app first, so the supervisor stops it last, after the gate and the
    # proxy. osp-netns.py stays as the parent of the app and its helpers, and
    # is the process the supervisor watches: any of them ending ends it.
    osp_spawn critical "$name" "$comm" -- env -u OSP_APP_TOKEN \
        "$OSP_PYTHON" -I /app/web/osp-netns.py run "${args[@]}" -- "$@"
    # The outbound proxy, on the node's network, on a Unix socket only. The
    # relay connects to it when something first goes out.
    if [ "$OSP_PRIVATE_NET_ACTIVE" = 1 ] && [ "$egress" = 1 ]; then
        osp_spawn critical egress "$comm" -- env -u OSP_APP_TOKEN \
            "$OSP_PYTHON" -I /app/web/osp-egress.py proxy --listen-unix "$OSP_EGRESS_SOCK"
    fi
}
