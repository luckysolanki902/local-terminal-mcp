#!/bin/sh
set -eu
python -m PyInstaller --noconfirm --"${1:-onedir}" --clean --noupx \
  --name cmdjet-lite --specpath build --distpath "dist/${1:-onedir}" \
  --paths src --exclude-module cmdjet.server --exclude-module mcp \
  --exclude-module uvicorn --exclude-module cryptography \
  --exclude-module setuptools --exclude-module starlette \
  release/lite.py
