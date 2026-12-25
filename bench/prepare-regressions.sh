#!/bin/sh
# Run inside the disposable lab after the passing-suite benchmark.
set -eu
test -x .venv/bin/pytest
test "$(uname -s)" = Darwin || { echo "Requires Apple Clang" >&2; exit 2; }
for item in flask:7203feabf723edae0286ae5dc64fec8ac4c91735 jinja:66587ce989e5a478e0bb165371fa2b9d42b7040f hiredis:013a4835170059a3370109f8a898be6519e2624e; do
    project=${item%:*}
    fix=${item#*:}
    org=pallets
    if [ "$project" = hiredis ]; then org=redis; fi
    git clone "https://github.com/$org/$project.git" "$project"
    git -C "$project" checkout --detach "$fix^"
    if [ "$project" != hiredis ]; then
        git -C "$project" restore --source="$fix" -- tests
    fi
done
uv pip install --python .venv/bin/python -e ./jinja -e ./flask blinker==1.9.0 asgiref==3.14.0 werkzeug==3.1.9 markupsafe==3.0.4
# Positive controls. Keep the same tests, changing only the implementations.
git -C flask restore --source=7203feabf723edae0286ae5dc64fec8ac4c91735 -- src
git -C jinja restore --source=66587ce989e5a478e0bb165371fa2b9d42b7040f -- src
git -C hiredis restore --source=013a4835170059a3370109f8a898be6519e2624e -- read.c ffc.h
for suite in flask/tests/test_basic.py jinja/tests/test_regression.py; do
    .venv/bin/pytest -q -o asyncio_default_fixture_loop_scope=function "$suite"
done
make -C hiredis -B CFLAGS=-Werror libhiredis.a
git -C flask restore --source=HEAD -- src
git -C jinja restore --source=HEAD -- src
git -C hiredis restore --source=HEAD -- read.c ffc.h
