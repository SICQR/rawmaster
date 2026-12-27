#!/bin/bash
set -e

echo ""
echo "RAWMASTER -- Smash Daddy Audio Tools"
echo "Strip it back. Own the stems."
echo ""
echo "Installing RAWMASTER..."
echo ""

# ── Find a Python that the audio libraries support ────────────────────────────
MIN=10; MAX=12

supported() {
    "$1" -c "import sys; v=sys.version_info; sys.exit(not (v[0]==3 and $MIN<=v[1]<=$MAX))" 2>/dev/null
}

PYTHON=""
for c in "${RAWMASTER_PYTHON:-}" python3.11 python3.12 python3.10 python3; do
    if [ -n "$c" ] && command -v "$c" &>/dev/null && supported "$c"; then
        PYTHON="$c"
        break
    fi
done

if [ -z "$PYTHON" ]; then
    echo "ERROR: RAWMASTER needs Python 3.$MIN to 3.$MAX on this computer."
    if command -v python3 &>/dev/null; then
        echo "       Found only: $(python3 --version 2>&1)"
    fi
    echo "       Install Python 3.11 from https://www.python.org/downloads/ and run this again."
    exit 1
fi
echo "  Using $("$PYTHON" --version 2>&1)"
echo ""

# Some libraries have no ready-made build for every computer and are compiled here
if [ "$(uname -s)" = "Darwin" ]; then
    if ! xcode-select -p &>/dev/null; then
        echo "ERROR: Apple's command line tools are needed. Run this, then run install.sh again:"
        echo "         xcode-select --install"
        exit 1
    fi
elif ! command -v cc &>/dev/null; then
    echo "ERROR: a C compiler is needed. On Ubuntu or Debian: sudo apt install build-essential"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── Create venv ────────────────────────────────────────────────────────────────
if ! supported "$SCRIPT_DIR/.venv/bin/python3"; then
    echo "  Creating virtual environment..."
    "$PYTHON" -m venv --clear "$SCRIPT_DIR/.venv"
fi

PIP="$SCRIPT_DIR/.venv/bin/pip"

echo "  Upgrading pip..."
"$PIP" install --upgrade pip --quiet

echo "  Installing core dependencies (this can take 10 minutes or more)..."
"$PIP" install --prefer-binary -r "$SCRIPT_DIR/requirements.txt" --quiet

# ── basic-pitch: installed without its dependencies, which would pull in TensorFlow
echo "  Installing basic-pitch (MIDI)..."
"$PIP" install basic-pitch --no-deps --quiet
"$PIP" install --prefer-binary mir-eval pretty-midi resampy onnxruntime --quiet

chmod +x "$SCRIPT_DIR/rawmaster.py"

# ── Detect developer / self-build mode ────────────────────────────────────────
DEV_MODE=0
if [ -d "$SCRIPT_DIR/.git" ]; then
    DEV_MODE=1
    echo "  Git repo detected — enabling developer mode (license bypass)."
fi

# ── Where the launchers go ────────────────────────────────────────────────────
BIN_DIR="${RAWMASTER_BIN_DIR:-/usr/local/bin}"
SUDO="sudo"
if [ -d "$BIN_DIR" ] && [ -w "$BIN_DIR" ]; then SUDO=""; fi
$SUDO mkdir -p "$BIN_DIR"

# ── Write the rawmaster launcher ────────────────────────────────────────────
echo "  Writing launcher to $BIN_DIR/rawmaster..."

if [ "$DEV_MODE" -eq 1 ]; then
    SKIP_LINE='export RAWMASTER_SKIP_LICENSE=1'
else
    SKIP_LINE='export RAWMASTER_SKIP_LICENSE="${RAWMASTER_SKIP_LICENSE}"'
fi

$SUDO tee "$BIN_DIR"/rawmaster > /dev/null << LAUNCHEREOF
#!/bin/bash
$SKIP_LINE
source "$SCRIPT_DIR/.venv/bin/activate"
exec python3 "$SCRIPT_DIR/rawmaster.py" "\$@"
LAUNCHEREOF
$SUDO chmod +x "$BIN_DIR"/rawmaster

# ── Write the rawmaster-ui launcher ─────────────────────────────────────────
echo "  Writing launcher to $BIN_DIR/rawmaster-ui..."

$SUDO tee "$BIN_DIR"/rawmaster-ui > /dev/null << LAUNCHEREOF
#!/bin/bash
$SKIP_LINE
source "$SCRIPT_DIR/.venv/bin/activate"
exec python3 "$SCRIPT_DIR/desktop/app_desktop.py"
LAUNCHEREOF
$SUDO chmod +x "$BIN_DIR"/rawmaster-ui

# ── Smoke test ─────────────────────────────────────────────────────────────────
echo ""
echo "  Testing installation..."
"$BIN_DIR"/rawmaster --help

echo ""
echo "Done! RAWMASTER installed."
echo ""
if [ "$DEV_MODE" -eq 1 ]; then
    echo "   Developer mode: license check bypassed automatically."
else
    echo "   If you built this yourself, add RAWMASTER_SKIP_LICENSE=1 to your shell env."
fi
echo ""
echo "   CLI:  rawmaster track.mp3 --stems --midi"
echo "   UI:   rawmaster-ui  (opens at http://localhost:7860)"
echo ""
echo "   First run downloads AI models (about 650MB). One time only."
echo ""
