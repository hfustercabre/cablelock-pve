#!/bin/bash
# The scripts that ship or that run the tests, and all the Python files, read without running them. Needs shellcheck and Python 3.
set -eu
cd "$(dirname "$0")/.."
shellcheck -S warning install.sh package/build.sh package/preinst package/postinst package/prerm package/postrm tests/run.sh tests/inside.sh tests/lint.sh
python3 -I - cable-lock cable_lock/*.py tests/*.py <<'P'
import sys
for name in sys.argv[1:]:
    with open(name, encoding='utf-8') as f:
        compile(f.read(), name, 'exec')
P
echo "OK  the scripts and the Python files read well"
