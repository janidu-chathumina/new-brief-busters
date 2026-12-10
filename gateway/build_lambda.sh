#!/usr/bin/env bash
# Build gateway/dist/lookup_lambda.zip: handler + brief_auditor package + cases.jsonl.
#   ./gateway/build_lambda.sh [path/to/cases.jsonl]
#
# What it does: packs the Gateway Lambda target (the case lookup tool) into one zip file.
# When to run: before uploading the Lambda. deploy_gateway.sh runs it for you (step 1).
# Why: the Lambda must answer lookups on its own, so it bundles the case database and
# the same brief_auditor code the agent uses (same answers in both places). It is pure
# Python, so no pip install is needed in the zip.
#
# Stop on any error, on an unset variable, or on a failed command in a pipe.
set -euo pipefail
# HERE = this script's folder (gateway/); ROOT = the project folder above it.
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
# The case database: first argument, or the default path in the agent's data folder.
CASES="${1:-$ROOT/app/agent/data/cases.jsonl}"
[ -f "$CASES" ] || { echo "cases.jsonl not found: $CASES"; exit 1; }
# Start from an empty build folder so no old files end up in the zip.
BUILD="$HERE/dist/build"
rm -rf "$BUILD" && mkdir -p "$BUILD"
# Copy the handler, the shared code package and the case database into the build folder.
cp "$HERE/lambda_function.py" "$BUILD/"
cp -r "$ROOT/app/agent/brief_auditor" "$BUILD/brief_auditor"
# Remove Python cache folders: they are not needed and only make the zip bigger.
find "$BUILD" -name "__pycache__" -prune -exec rm -rf {} +
cp "$CASES" "$BUILD/cases.jsonl"
# Zip with Python (the zip tool may not be installed). Paths are relative, so
# lambda_function.py sits at the top of the zip, where Lambda looks for the handler.
(cd "$BUILD" && python3 -c "import zipfile,os
z=zipfile.ZipFile('../lookup_lambda.zip','w',zipfile.ZIP_DEFLATED)
[z.write(os.path.join(d,f), os.path.relpath(os.path.join(d,f),'.')) for d,_,fs in os.walk('.') for f in fs]
z.close()")
# Clean up the build folder and print the zip path and size.
rm -rf "$BUILD"
echo "built $HERE/dist/lookup_lambda.zip ($(du -h "$HERE/dist/lookup_lambda.zip" | cut -f1))"
