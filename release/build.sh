#!/bin/sh
set -eu
python -m PyInstaller --noconfirm --"${1:-onefile}" --clean --noupx \
  --paths src --name cmdjet --specpath build --distpath "dist/${1:-onefile}" \
  --collect-data jsonschema_specifications --collect-data mcp \
  --copy-metadata mcp --hidden-import uvicorn.logging \
  --hidden-import uvicorn.loops.auto --hidden-import uvicorn.protocols.http.auto \
  --hidden-import uvicorn.protocols.websockets.auto --hidden-import uvicorn.lifespan.on \
  release/entry.py
case "${1:-onefile}" in
  onefile) dist/onefile/cmdjet --compact --doctor ;;
  onedir) dist/onedir/cmdjet/cmdjet --compact --doctor ;;
esac
