#!/usr/bin/env bash
# The XIAOLAB DAQ web server and its accounts, from this folder: the source folder (after ./setup.sh) or a
# build made by build.sh (whose systemd service starts it so).
#
#   ./run_web.sh [serve] [--port 8765]               the server, on this computer's localhost only
#   ./run_web.sh user add NAME --role admin          accounts: user list | add | password | role | remove
#
# Open the page through port forwarding: ssh -L 8765:localhost:8765 $YOUR_SERVER, then http://localhost:8765
set -euo pipefail
here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"     # also when started through a symlink
if [ ! -x "$here/SJTU_XIAOLAB/bin/python" ]; then
    echo "No Python environment in $here: run ./setup.sh there (source folder) or build.sh again." >&2
    exit 1
fi
export PYTHONPATH="$here/src"
# one thread for numpy's math libraries, so the server leaves the cores to others
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}" OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"
# -P: the folder it is started in is not put first on Python's path, so that a module someone left there (say
# argparse.py in a shared folder) is never run as the service account (A13)
exec "$here/SJTU_XIAOLAB/bin/python" -P -m xiaolab_daq_gui.web "$@"
