#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
python3 -V
python3 -m unittest discover -s tests -v
node --version
node --check ui.js
node --test tests/ui.test.js tests/demo.test.js
prove -v tests/api.t
