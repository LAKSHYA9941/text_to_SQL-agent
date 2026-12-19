#!/usr/bin/env bash
# Build a Lambda zip without Docker / ECR.
# Run from anywhere; creates backend/function.zip targeting Linux x86_64 Python 3.12.
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON_BIN="${PYTHON_BIN:-python3}"
PYTHON_VERSION="${PYTHON_VERSION:-3.12}"

rm -rf build function.zip
"$PYTHON_BIN" -m pip install \
  --platform manylinux2014_x86_64 \
  --implementation cp \
  --python-version "$PYTHON_VERSION" \
  --only-binary=:all: \
  --target build \
  -r requirements.txt

cp -r app build/
find build -type d -name "__pycache__" -prune -exec rm -rf {} +
(cd build && zip -qr ../function.zip .)
ls -lh function.zip
echo "Upload function.zip to AWS Lambda. Handler: app.main.handler"
