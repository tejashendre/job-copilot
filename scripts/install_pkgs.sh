#!/bin/bash
# Installs the project into cloud sessions. Does nothing on the owner's machine.
# Never fails the session: a broken install is reported, then Claude can fix it.
# Order: system Python, then --break-system-packages, then a .venv (langdetect can fail to
# build against the system setuptools; a venv has its own). In the venv case tests run with
# `.venv/bin/python -m pytest -q`.

if [ "$CLAUDE_CODE_REMOTE" != "true" ]; then
  exit 0
fi

cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/..}" || exit 0

: > /tmp/pip_err.txt
if python3 -m pip install -q -e ".[dev]" 2>>/tmp/pip_err.txt \
  || python3 -m pip install -q --break-system-packages -e ".[dev]" 2>>/tmp/pip_err.txt; then
  exit 0
fi

if python3 -m venv .venv 2>>/tmp/pip_err.txt && .venv/bin/python -m pip install -q -e ".[dev]" 2>>/tmp/pip_err.txt; then
  echo "install_pkgs: system install failed, installed into .venv; run tests with .venv/bin/python -m pytest -q"
else
  echo "install_pkgs: pip install failed, see /tmp/pip_err.txt"
fi
exit 0
