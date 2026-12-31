#!/usr/bin/env bash
# Build the XIAOLAB DAQ web server into a folder of this computer, add the command xiaolab-daq-web, and run
# the server as a systemd service. Run ./setup.sh first, as your normal user; then, the first time:
#
#   sudo ./build.sh --service-user $YOUR_USER --admin $YOUR_USER
#
# and afterwards just  sudo ./build.sh  (the service keeps its account and port).
#
#   FOLDER           a name (the build goes to /opt/NAME) or an absolute path, without blanks or special
#                    characters; default: XIAOLAB_DAQ_WEB
#   --service-user   the account that runs the server, testDAQ and the tools (it needs the raw data folder);
#                    needed the first time, then taken from the installed service
#   --port N         where the server listens, on localhost only; default 8765 (or the installed one)
#   --admin NAME     make the first admin account NAME (asks for its password) if there is no account yet
#   --no-service     leave systemd alone: start the server yourself with FOLDER/run_web.sh. Not for the FOLDER
#                    the installed service runs from (its code would change under the running server)
#   --bin-dir DIR    where the command goes, as a link to FOLDER/run_web.sh; default /usr/local/bin
#   --no-link        leave the command alone. To try a build in another FOLDER: --no-service --no-link (a build
#                    with the service into another FOLDER is refused: it would move the installed service)
#   --unit-dir DIR   write the service file into DIR and do not touch systemd (to check it); as --no-service,
#                    not for the FOLDER the installed service runs from
#   --workspace DIR  the folder that holds ad9694daqtrigchain (testDAQ, raw2root_new) and SJTU_TOFmeter (the
#                    analysis scripts), for the default program paths; it must hold ad9694daqtrigchain, and
#                    have no blanks or special characters in its path; the service gets it as
#                    XIAOLAB_DAQ_WORKSPACE. Default: the installed service's, else the folder above this one
#                    if ad9694daqtrigchain is there
#   --force          build and restart the service even while a run sequence is going (see below)
#
# The service restarts the server when it crashes and at boot. A single run goes on when the server restarts
# (KillMode=process: testDAQ is not stopped with the server), so building again during a single run is safe.
# Not during a run sequence: an install restarts the server, which must not happen in the middle of a sequence,
# so build.sh refuses while one is going (wait until it has ended, or end it on the Run page), unless --force.
# BUILD_INFO in FOLDER records the version and the git commit of this folder (read only: git writes
# nothing here). The build uses only the packages in wheels/ (setup.sh downloads them from pypi.org),
# so it needs no network, and it never writes into this folder. Building again makes the new build in
# FOLDER.new, beside the earlier one, and swaps the two while the service is stopped for the restart; if anything
# fails, or the new server does not start, the earlier build is put back (and started again).
#
# Check a build, as your normal user:  ./run_tests.sh --build /opt/NAME
# Remove it all:   sudo systemctl disable --now xiaolab-daq-web; sudo rm -rf /opt/NAME
#                  /usr/local/bin/xiaolab-daq-web /etc/systemd/system/xiaolab-daq-web.service
set -euo pipefail
umask 022                                       # every user can read and run the build
src="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
test_root="${XIAOLAB_BUILD_TEST:-}"             # empty: this computer (the tests only: see below)
name=XIAOLAB_DAQ_WEB
bin_dir="$test_root/usr/local/bin"
make_link=1
command=xiaolab-daq-web
service=1 service_user="" port="" admin="" unit_dir="$test_root/etc/systemd/system" workspace=""
workspace_given=0                               # --workspace on the command line (else the installed one)
unit_name=xiaolab-daq-web.service
python="${PYTHON:-/usr/bin/python3}"
marker="XIAOLAB DAQ GUI build"                  # first line of BUILD_INFO: only such folders are replaced
systemctl=systemctl tick=1                      # tick: seconds between two looks at the service
force=0                                         # --force: build also while a run sequence is going

fail() { echo "build.sh: $*" >&2; exit 1; }
is_build() { [ -f "$1/BUILD_INFO" ] && [ "$(head -n 1 "$1/BUILD_INFO")" = "$marker" ]; }
# The tests (tests/test_d7q6_build.py) run build.sh as a normal user with XIAOLAB_BUILD_TEST=DIR: every place of the
# computer it uses is then inside DIR (DIR/opt, DIR/usr/local/bin, DIR/etc/systemd/system, DIR/run/systemd/system,
# the service account's home folder), and DIR/systemctl, a stand-in, answers instead of systemd
if [ -n "$test_root" ]; then
    [ "$(id -u)" != 0 ] || fail "XIAOLAB_BUILD_TEST is for the tests, never as root"
    [ "$test_root" != / ] && [ "$(realpath -e "$test_root" 2>/dev/null)" = "$test_root" ] && [ -x "$test_root/systemctl" ] \
        || fail "XIAOLAB_BUILD_TEST: $test_root is not the full path of a test folder with a stand-in systemctl"
    systemctl="$test_root/systemctl" tick=0
fi

while [ $# -gt 0 ]; do
    case "$1" in
        --service-user) service_user="${2:?--service-user needs an account}"; shift 2 ;;
        --port) port="${2:?--port needs a number}"; shift 2 ;;
        --admin) admin="${2:?--admin needs a user name}"; shift 2 ;;
        --no-service) service=0; shift ;;
        --bin-dir) bin_dir="${2:?--bin-dir needs a folder}"; shift 2 ;;
        --no-link) make_link=0; shift ;;
        --unit-dir) unit_dir="${2:?--unit-dir needs a folder}"; shift 2 ;;
        --workspace) workspace="${2:?--workspace needs a folder}"; workspace_given=1; shift 2 ;;
        --force) force=1; shift ;;
        -h|--help) awk 'NR > 1 && /^#/ {sub(/^# ?/, ""); print; next} NR > 1 {exit}' "$0"; exit 0 ;;
        -*) fail "unknown option $1 (see ./build.sh --help)" ;;
        *) name="$1"; shift ;;
    esac
done
case "$name" in
    /*) dest="$(realpath -m "$name")" ;;
    */*|.|..|"") fail "FOLDER is a plain name (built in /opt/NAME) or an absolute path, not '$name'" ;;
    *) dest="$(realpath -m "$test_root/opt/$name")" ;;
esac
# (F14) the service file names FOLDER in ExecStart, where a blank splits the command and % is a systemd specifier
[[ "$dest" =~ ^[A-Za-z0-9._/-]+$ ]] || fail "FOLDER: use a folder without blanks or special characters, not '$dest'"
old="$dest.previous"
new="$dest.new"
link="$bin_dir/$command"
unit="$unit_dir/$unit_name"
systemd=0                                       # really install and restart the service (root, the real place)
[ "$service" = 1 ] && [ "$unit_dir" = "$test_root/etc/systemd/system" ] && systemd=1
if [ -n "$test_root" ]; then                    # a test never writes outside its folder
    for p in "$dest" "$bin_dir" "$unit_dir"; do
        case "$(realpath -m "$p")/" in "$test_root"/*) ;; *) fail "XIAOLAB_BUILD_TEST: $p is outside $test_root" ;; esac
    done
fi

# ---- checks: nothing is changed before all of them pass ----
case "$dest/" in "$src"/*) fail "FOLDER must be outside the source folder $src" ;; esac
case "$src/" in "$dest"/*) fail "FOLDER must not contain the source folder $src" ;; esac
[ -d "$(dirname "$dest")" ] || fail "$(dirname "$dest") does not exist"
[ -w "$(dirname "$dest")" ] || fail "cannot write in $(dirname "$dest"): run it with sudo"
if [ -e "$dest" ] && ! is_build "$dest"; then fail "$dest exists and is not a build of this project; not touching it"; fi
if [ -e "$old" ] && ! is_build "$old"; then fail "$old exists and is not a build of this project; not touching it"; fi
if [ -e "$new" ] && ! is_build "$new"; then fail "$new exists and is not a build of this project; not touching it"; fi
if [ "$make_link" = 1 ]; then
    [ -d "$bin_dir" ] && [ -w "$bin_dir" ] || fail "cannot write in $bin_dir: run it with sudo, or choose --bin-dir"
    if [ -e "$link" ] && [ ! -L "$link" ]; then fail "$link exists and is not a link; not replacing it"; fi
fi
installed="$test_root/etc/systemd/system/$unit_name"
# (F8) the folder the installed service runs from: a build there must restart the server (else the running server
# would run on with its code replaced: two versions at once), and a build with the service into another folder would
# move the installed service to it (a trial build must not)
running_from=""
if [ -f "$installed" ]; then
    running_from="$(sed -n 's|^ExecStart=\(.*\)/run_web.sh .*|\1|p' "$installed")"
    [ -z "$running_from" ] || running_from="$(realpath -m "$running_from")"
fi
if [ -n "$running_from" ] && [ "$systemd" != 1 ] && [ "$running_from" = "$dest" ]; then
    how=--no-service; [ "$service" = 0 ] || how=--unit-dir
    fail "the installed service $unit_name runs from $dest: with $how its code would change under the running server. Build without $how (the server restarts with the new build), or choose another FOLDER for a trial build."
fi
if [ -n "$running_from" ] && [ "$systemd" = 1 ] && [ "$running_from" != "$dest" ]; then
    fail "the installed service $unit_name runs from $running_from: a build with the service into $dest would move the service to it. To try a build in another FOLDER, add --no-service --no-link. To move the service for good, remove it first (sudo systemctl disable --now $unit_name; sudo rm /etc/systemd/system/$unit_name) and build again with --service-user."
fi
if [ "$service" = 1 ]; then
    if [ -f "$installed" ]; then                # the service keeps its account and port unless given anew
        service_user="${service_user:-$(sed -n 's/^User=//p' "$installed")}"
        port="${port:-$(sed -n 's/.* --port \([0-9]*\).*/\1/p' "$installed")}"
        workspace="${workspace:-$(sed -n 's/^Environment=XIAOLAB_DAQ_WORKSPACE=//p' "$installed")}"
    fi
    if [ -z "$workspace" ] && [ -d "$(dirname "$src")/ad9694daqtrigchain" ]; then workspace="$(dirname "$src")"; fi
    if [ -n "$workspace" ]; then
        [ -d "$workspace" ] || fail "--workspace $workspace is not a folder"
        workspace="$(realpath "$workspace")"
        [[ "$workspace" =~ ^[A-Za-z0-9._/-]+$ ]] || fail "--workspace: use a folder without blanks or special characters"
        if [ ! -d "$workspace/ad9694daqtrigchain" ]; then       # (F14) the default program paths start there
            [ "$workspace_given" = 0 ] || fail "--workspace $workspace does not hold ad9694daqtrigchain (testDAQ, raw2root_new): give the folder that holds it"
            echo "Note: the installed service's workspace $workspace does not hold ad9694daqtrigchain: give the right one with --workspace DIR, or set the program paths on the Settings page"
        fi
    fi
    [ -n "$service_user" ] || fail "the first build needs --service-user NAME: the account that runs the server and testDAQ (e.g. the owner of the raw data folder); or --no-service"
    id -u "$service_user" >/dev/null 2>&1 || fail "there is no account $service_user"
    [ "$(id -u "$service_user")" != 0 ] || fail "the server never runs as root: choose a normal account"
    [ -d "$unit_dir" ] && [ -w "$unit_dir" ] || fail "cannot write in $unit_dir: run it with sudo, or --no-service"
    if [ "$systemd" = 1 ]; then
        [ -d "$test_root/run/systemd/system" ] || fail "this computer does not run systemd: use --no-service"
    fi
fi
port="${port:-8765}"
case "$port" in ''|*[!0-9]*) fail "--port needs a number, not '$port'" ;; esac
if [ -n "$admin" ] && [ "$systemd" != 1 ]; then fail "--admin goes with the service (it makes the account in the service account's files)"; fi
[ -f "$src/requirements.lock" ] || fail "requirements.lock is missing in $src"
ls "$src"/wheels/*.whl >/dev/null 2>&1 || fail "no packages in $src/wheels: run ./setup.sh first (as your normal user)"
[ -d "$src/src/xiaolab_daq_gui/web" ] || fail "the code is missing: $src/src/xiaolab_daq_gui/web"
[ -x "$python" ] || fail "no Python at $python (set PYTHON=...)"

# An install restarts the server, and that must not happen in the middle of a run sequence. While one goes, the file
# sequence.json in the state folder of the installed service's account says "running" (web/sequence.py; read here
# as a file, no network). sequence_going prints what goes (nothing: none), and fails when it cannot tell. It looks
# twice: now, and again right before the service stops (a sequence may start on the page while the build is made).
sequence_going() {
    local owner="$seq_owner" home
    home="$(getent passwd "$owner" | cut -d: -f6)" && [ -n "$owner" ] && [ -n "$home" ] \
        || { echo "no home folder for the service's account '$owner'"; return 1; }
    "$python" -I - "$test_root$home/.local/state/xiaolab_daq_gui/sequence.json" 2>&1 <<'PY'
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        seq = json.load(f)
except FileNotFoundError:               # this account never ran a sequence
    sys.exit()
except (OSError, ValueError) as err:
    sys.exit("cannot read %s: %s" % (sys.argv[1], getattr(err, "strerror", None) or err))
if isinstance(seq, dict) and seq.get("state") == "running":
    k, n = seq.get("index"), seq.get("labels")
    print("sequence %s by %s" % (seq.get("id"), seq.get("by"))
          + (", run %d of %d" % (k + 1, len(n)) if isinstance(k, int) and isinstance(n, list) else ""))
PY
}
refuse_if_sequence() {
    local going restart="Installing restarts the server, and that must not happen in the middle of a sequence"
    if ! going="$(sequence_going)"; then
        [ "$force" = 1 ] || fail "cannot tell whether a run sequence is going ($going). $restart: look at the Run page, and if no sequence is going there, build again with --force."
        echo "Note: cannot tell whether a run sequence is going ($going); building anyway (--force)."
    elif [ -n "$going" ]; then
        [ "$force" = 1 ] || fail "a run sequence is going ($going). $restart: wait until it has ended, or end it on the Run page (Stop after this run, or Stop), then build again; or build now anyway with --force."
        echo "Note: a run sequence is going ($going); building anyway (--force): the server restarts in the middle of it."
    fi
}
seq_owner=""                                    # the account the installed service runs as: its sequence counts
if [ "$systemd" = 1 ] && [ -f "$installed" ]; then
    seq_owner="$(sed -n 's/^User=//p' "$installed")"
    refuse_if_sequence
fi

# the git version of this folder, read only: as root, git may read this folder of another user
# (safe.directory) but must not write into it (no index refresh: --no-optional-locks)
revision="not a git repository"
if command -v git >/dev/null 2>&1 && [ -d "$src/.git" ]; then
    git_ro=(git -c safe.directory="$src" -C "$src" --no-optional-locks)
    revision="$("${git_ro[@]}" describe --tags --always 2>/dev/null || echo unknown)"
    changed="$("${git_ro[@]}" status --porcelain 2>/dev/null | wc -l)"
    if [ "$changed" -gt 0 ]; then
        revision="$revision + $changed file(s) changed and not committed"
        echo "Note: $src has $changed file(s) that are not committed; BUILD_INFO says so"
    fi
fi

# ---- build in FOLDER.new: the build in FOLDER stays as it is, as the server runs from it (and starts the programs
# of every run from it). The two swap places while the service is stopped for the restart; the earlier build waits in
# FOLDER.previous until the new server runs. If anything fails, or the new server does not start, it is put back ----
created=0 moved_old=0 swapped=0 stopped=0 finished=0 unit_was=""
# the server runs when its service stays active for 6 s: after a failed start systemd waits 5 s (RestartSec) before
# it tries again, and the service is not active in between
server_up() {
    for _ in 1 2 3 4 5 6; do sleep "$tick"; "$systemctl" is-active --quiet "$unit_name" || return 1; done
}
swap() {        # the new build into FOLDER, the earlier one to FOLDER.previous
    if [ -e "$dest" ]; then mv -T "$dest" "$old"; moved_old=1; fi
    mv -T "$new" "$dest"
    swapped=1
}
cleanup() {
    trap '' INT TERM HUP PIPE                   # from here no Ctrl-C, kill or dropped ssh session cuts it half way
    [ "$finished" = 1 ] && return
    set +e                                      # put back all that can be
    local msg="nothing was installed"
    if [ "$stopped" = 1 ]; then "$systemctl" stop "$unit_name"; fi
    if [ "$swapped" = 1 ] && mv -T "$dest" "$new"; then swapped=0; fi
    if [ "$swapped" = 0 ] && [ "$moved_old" = 1 ] && mv -T "$old" "$dest"; then
        moved_old=0 msg="the earlier build is back in $dest"
    fi
    if [ "$swapped" = 0 ] && [ "$created" = 1 ]; then rm -rf "$new"; fi
    if [ -n "$unit_was" ]; then printf '%s\n' "$unit_was" > "$unit"; "$systemctl" daemon-reload; fi
    if [ "$swapped" = 1 ] || [ "$moved_old" = 1 ]; then
        msg="the earlier build could not be put back: see $dest and $old"
    elif [ "$stopped" = 1 ] && is_build "$dest"; then          # the service was stopped: it starts again
        if "$systemctl" start "$unit_name" && server_up; then msg="$msg, and the server runs again"
        else msg="$msg, but the server does not start: see sudo journalctl -u $unit_name"; fi
    fi
    echo "build.sh: $msg" >&2
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP PIPE               # Ctrl-C, kill, a dropped ssh session: clean up too
echo "Building $dest from $src with $("$python" -V 2>&1)"
if [ ! -e "$dest" ] && is_build "$old"; then mv -T "$old" "$dest"; fi   # an install cut off between its two moves
rm -rf "$old" "$new"                            # left by an install that was cut off (checked above: builds)
mkdir "$new"
created=1
echo "$marker" > "$new/BUILD_INFO"              # a build of this project, also if cut off

# 1. Python environment, from wheels/ only (no network; no pip.conf may add other sources)
export PIP_CONFIG_FILE=/dev/null
unset PIP_INDEX_URL PIP_EXTRA_INDEX_URL PIP_FIND_LINKS PIP_NO_INDEX
"$python" -m venv --prompt SJTU_XIAOLAB "$new/SJTU_XIAOLAB"
py="$new/SJTU_XIAOLAB/bin/python"
"$py" -m pip --disable-pip-version-check install --no-cache-dir --quiet --root-user-action=ignore \
    --no-index --find-links "$src/wheels" -r "$src/requirements.lock"
# its own scripts (pip, activate, ...) name the folder it was made in: they get FOLDER's ("$py" needs no change)
"$py" -I - "$new/SJTU_XIAOLAB" "$dest/SJTU_XIAOLAB" <<'PY'
import pathlib, sys
made, final = sys.argv[1], sys.argv[2]
for p in [pathlib.Path(made, "pyvenv.cfg"), *pathlib.Path(made, "bin").iterdir()]:
    if p.is_file() and not p.is_symlink() and made.encode() in p.read_bytes():
        p.write_bytes(p.read_bytes().replace(made.encode(), final.encode()))
PY

# 2. the code and the page, compiled here once, so that no user has to write .pyc files
mkdir "$new/src"
cp -R "$src/src/xiaolab_daq_gui" "$new/src/"
find "$new/src" -name __pycache__ -prune -exec rm -rf {} +
"$py" -m compileall -q "$new/src" >/dev/null
cp "$src/run_web.sh" "$src/README.md" "$src/INSTALL.md" "$src/CHANGELOG.md" "$src/requirements.lock" "$new/"

# 3. check the build: the code loads from it, with its packages, and the page is complete
version="$(cd "$new" && env -i PATH=/usr/bin:/bin PYTHONPATH="$new/src" "$py" -B -c '
import sys
import xiaolab_daq_gui
import uproot, aiohttp
from xiaolab_daq_gui.web.server import STATIC, create_app
if not xiaolab_daq_gui.__file__.startswith(sys.argv[1] + "/"):
    sys.exit("the code was loaded from " + xiaolab_daq_gui.__file__)
for need in ("index.html", "js/app.js", "i18n/zh.json", "vendor/uplot/uPlot.iife.min.js"):
    if not (STATIC / need).is_file():
        sys.exit("the page lacks " + need)
print(xiaolab_daq_gui.__version__)' "$new/src")"

# 4. build record, permissions, the command
{
    echo "$marker"
    echo "version:  v$version"
    echo "built:    $(date '+%Y-%m-%d %H:%M:%S') by ${SUDO_USER:-$(id -un)}"
    echo "source:   $src"
    echo "commit:   $revision"
    echo "python:   $("$py" -V 2>&1)"
    echo "packages: $(grep -v '^#' "$src/requirements.lock" | tr '\n' ' ')"
    if [ "$service" = 1 ]; then echo "service:  $unit_name as $service_user on port $port"; fi
    if [ "$service" = 1 ]; then echo "programs: ${workspace:-none given: set the program paths on the Settings page, or build with --workspace DIR}"; fi
} > "$new/BUILD_INFO"
chmod -R a+rX,go-w "$new"
before=""
if [ "$make_link" = 1 ]; then
    before="$(readlink "$link" 2>/dev/null || true)"
    ln -sfn "$dest/run_web.sh" "$link"
fi
echo "Built $dest (XIAOLAB DAQ v$version, commit $revision)."
if [ -n "$before" ] && [ "$before" != "$dest/run_web.sh" ]; then
    echo "Note: $command started $before until now; from now on it starts this build"
fi

# 5. the service: written, then (as root, in the real place) enabled, stopped, the swap, and started again
if [ "$service" = 1 ]; then
    if [ "$systemd" = 1 ] && [ -f "$unit" ]; then unit_was="$(cat "$unit")"; fi    # put back if the new one fails
    tmp_unit="$(mktemp "$unit_dir/.$unit_name.XXXXXX")"
    cat > "$tmp_unit" <<UNIT
# Made by $src/build.sh on $(date '+%Y-%m-%d %H:%M:%S'); build.sh writes it again on every build.
[Unit]
Description=XIAOLAB DAQ web server (testDAQ control and live view of the 8 AD9694 cards)
Documentation=file://$dest/README.md
After=network-online.target remote-fs.target
Wants=network-online.target

[Service]
Type=simple
User=$service_user
ExecStart=$dest/run_web.sh serve --host 127.0.0.1 --port $port
Restart=on-failure
RestartSec=5
# a run goes on when the server stops or restarts: only the server is stopped, not testDAQ
KillMode=process
# run folders and files writable by the group, as the raw data folder: the analysis of another group member puts
# its results into the run folder (runNNNNN/L0, L1, ...); private files keep their own modes (0600, folders 0700)
UMask=0002
Environment=PYTHONUNBUFFERED=1
${workspace:+Environment=XIAOLAB_DAQ_WORKSPACE=$workspace}

[Install]
WantedBy=multi-user.target
UNIT
    chmod 644 "$tmp_unit"
    mv "$tmp_unit" "$unit"
    if [ "$systemd" = 1 ]; then
        "$systemctl" daemon-reload
        "$systemctl" enable "$unit_name" >/dev/null 2>&1
        if [ "$force" = 0 ] && [ -n "$seq_owner" ]; then refuse_if_sequence; fi    # started during the build?
        stopped=1
        "$systemctl" stop "$unit_name"         # no server runs while the folders swap (a run goes on: KillMode=process)
        swap
        "$systemctl" start "$unit_name"
        if server_up; then
            echo "The service $unit_name runs (as $service_user, port $port)."
        elif [ "$moved_old" = 1 ]; then
            fail "the new server did not start; see: sudo systemctl status $unit_name; sudo journalctl -u $unit_name"
        else            # the first build: nothing to go back to
            echo "build.sh: the service did not start; see: sudo systemctl status $unit_name; sudo journalctl -u $unit_name" >&2
        fi
        finished=1
        if [ -n "$admin" ]; then
            if runuser -u "$service_user" -- "$dest/run_web.sh" user list | grep -q "^$admin "; then
                echo "The account $admin exists already."
            else
                echo "The first admin, $admin: choose a password (at least 8 characters)."
                runuser -u "$service_user" -- "$dest/run_web.sh" user add "$admin" --role admin
            fi
        fi
    else
        echo "Wrote $unit (systemd left alone: --unit-dir)."
    fi
fi
if [ "$swapped" = 0 ]; then swap; fi           # no restart (--no-service, --unit-dir): swapped now
finished=1
trap '' INT TERM HUP PIPE                       # a Ctrl-C here would leave a half-deleted FOLDER.previous,
rm -rf "$old"                                   # which the next build.sh refuses to touch

echo
echo "Open the page:  on your computer  ssh -L $port:localhost:$port $(hostname -s 2>/dev/null || echo THIS_SERVER)   then  http://localhost:$port"
[ "$service" = 1 ] || echo "Start it:       $dest/run_web.sh serve --port $port    (as the account that runs the DAQ)"
echo "Accounts:       sudo -u ${service_user:-ACCOUNT} $command user add NAME --role viewer|operator|admin"
echo "Check it:       $src/run_tests.sh --build $dest    (as your normal user)"
