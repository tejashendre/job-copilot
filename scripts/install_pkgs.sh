#!/bin/bash
# Installs the project into cloud sessions. Does nothing on Tejas's machine.
# Never fails the session: a broken install is reported, then Claude can fix it.

if [ "$CLAUDE_CODE_REMOTE" != "true" ]; then
  exit 0
fi

cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/..}" || exit 0

if ! python3 -m pip install -q -e ".[dev]" 2>/tmp/pip_err.txt; then
  # Ubuntu 24.04 can mark the system Python as externally managed.
  python3 -m pip install -q --break-system-packages -e ".[dev]" 2>>/tmp/pip_err.txt \
    || echo "install_pkgs: pip install failed, see /tmp/pip_err.txt"
fi
exit 0
