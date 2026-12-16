#!/usr/bin/env bash
# One command from a fresh clone: install, run both IPOs offline, score the gold set, test.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python -m saakshya demo
.venv/bin/python -m pytest -q
echo
echo "Reviewer UI: .venv/bin/python -m saakshya serve"
echo "Then open http://127.0.0.1:8765"
