#!/usr/bin/env bash
# Download a CSV to a temp file, validate it, then move it over the target.
#
# Usage: bash scripts/download_csv.sh <url> <target-path> [required-header-substring]
#
# Rejects: curl failures (HTTP errors via -f), empty files, HTML error pages
# (<!DOCTYPE / <html), and files missing the expected header. The existing
# target file is left untouched when validation fails, and the script exits
# non-zero so the job fails instead of committing garbage.
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "usage: $0 <url> <target-path> [required-header-substring]" >&2
  exit 2
fi
URL="$1"
TARGET="$2"
REQUIRED="${3:-}"

mkdir -p "$(dirname "$TARGET")"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

echo "Downloading $TARGET ..."
if ! curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 20 --max-time 180 -o "$TMP" "$URL"; then
  echo "::error::Download failed for $TARGET; keeping existing file."
  exit 1
fi

if [ ! -s "$TMP" ]; then
  echo "::error::Downloaded $TARGET is empty; keeping existing file."
  exit 1
fi

# Strip UTF-8 BOM for checks
HEAD_TXT="$(head -c 2048 "$TMP" | sed '1s/^\xEF\xBB\xBF//')"
if printf '%s' "$HEAD_TXT" | grep -qiE '^[[:space:]]*<(!doctype|html|head|body)|<html'; then
  echo "::error::Downloaded $TARGET looks like an HTML page, not CSV; keeping existing file."
  exit 1
fi

if ! printf '%s' "$HEAD_TXT" | head -n 5 | grep -q ','; then
  echo "::error::Downloaded $TARGET does not look like CSV (no comma-separated header); keeping existing file."
  exit 1
fi

if [ -n "$REQUIRED" ] && ! printf '%s' "$HEAD_TXT" | grep -qi -- "$REQUIRED"; then
  echo "::error::Downloaded $TARGET is missing expected header '$REQUIRED'; keeping existing file."
  exit 1
fi

LINES="$(wc -l < "$TMP")"
if [ "$LINES" -lt 2 ]; then
  echo "::error::Downloaded $TARGET has no data rows; keeping existing file."
  exit 1
fi

mv "$TMP" "$TARGET"
trap - EXIT
echo "Saved $TARGET ($(wc -c < "$TARGET") bytes, $LINES lines)"
