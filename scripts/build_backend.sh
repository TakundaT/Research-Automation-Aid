#!/usr/bin/env bash
# Package the Lambda code + dependencies into backend/build for CDK.
# Dependencies are installed for Linux arm64 / Python 3.12 to match the Lambda runtime.
set -euo pipefail
cd "$(dirname "$0")/../backend"
rm -rf build && mkdir build
pip install -q -r requirements.txt -t build \
  --platform manylinux2014_aarch64 --implementation cp --python-version 3.12 --only-binary=:all:
cp -r src/raa build/raa
find build -name '__pycache__' -type d -prune -exec rm -rf {} +
echo "built backend/build"
