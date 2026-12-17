# Test environment for agents in a throwaway Linux sandbox (e.g. Claude Cowork).
#
# Usage (from anywhere):   source tools/sandbox_env.sh
#                          python -m unittest discover -s tests -v
#
# Python packages and the OpenGL libraries Qt needs live in <repo>/.sandbox/ (git-ignored), so they
# survive between sessions. The first run installs them (~600 MB, a few minutes); later runs only
# set PYTHONPATH, LD_LIBRARY_PATH and QT_QPA_PLATFORM=offscreen. Delete .sandbox/ to start over;
# change SANDBOX_PACKAGES to add packages (a new package list triggers a reinstall).
# Not needed on a normal workstation – use `pip install -e .` there.

SANDBOX_PACKAGES="rdflib pyshifty[rdflib]>=0.6 PySide6-Essentials"
SANDBOX_DEBS="libegl1 libglvnd0 libgl1 libglx0 libopengl0 libxkbcommon0 libfontconfig1"

_repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_pyver="$(python3 -c 'import sys; print("py%d.%d" % sys.version_info[:2])')"
SANDBOX_DIR="$_repo/.sandbox"
_pylib="$SANDBOX_DIR/$_pyver"
_libroot="$SANDBOX_DIR/libroot"
_marker="$_pylib/.installed"

if [ ! -f "$_marker" ] || [ "$(cat "$_marker")" != "$SANDBOX_PACKAGES" ]; then
    echo "sandbox_env: installing Python packages into $_pylib ..."
    mkdir -p "$_pylib"
    # HOME/TMPDIR in /tmp: the sandbox home is often full
    HOME=/tmp TMPDIR=/tmp pip install -q --no-cache-dir --upgrade --target "$_pylib" $SANDBOX_PACKAGES \
        && echo "$SANDBOX_PACKAGES" > "$_marker"
fi

if [ ! -e "$_libroot/usr/lib/x86_64-linux-gnu/libEGL.so.1" ]; then
    echo "sandbox_env: fetching OpenGL libraries for Qt ..."
    _debs="$(mktemp -d)"
    chmod 777 "$_debs"   # apt downloads as user _apt
    (cd "$_debs" && apt-get download $SANDBOX_DEBS >/dev/null 2>&1)
    mkdir -p "$_libroot"
    for _d in "$_debs"/*.deb; do [ -e "$_d" ] && dpkg -x "$_d" "$_libroot"; done
    rm -rf "$_debs"
fi

export PYTHONPATH="$_pylib:$_repo${PYTHONPATH:+:$PYTHONPATH}"
export LD_LIBRARY_PATH="$_libroot/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export QT_QPA_PLATFORM=offscreen
export HOME=/tmp   # Qt/pyshifty caches; the sandbox home is often full

if python3 -c "import rdflib, PySide6.QtWidgets, PySide6.QtSvgWidgets" 2>/dev/null; then
    echo "sandbox_env: ready ($_pyver, packages in .sandbox/)"
else
    echo "sandbox_env: WARNING – imports still fail; delete .sandbox/ and source again" >&2
fi
unset _repo _pyver _pylib _libroot _marker _debs _d
