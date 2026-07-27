#!/usr/bin/env bash
# Run this before `sam build` if you've edited dashboard_static/ - keeps
# the DashboardFunction's bundled copy in sync with the shared source.
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/../dashboard_static"
DEST="$HERE/functions/dashboard/static"
cp "$SRC/index.html" "$DEST/index.html"
cp "$SRC/css/style.css" "$DEST/css/style.css"
cp "$SRC/js/dashboard.js" "$DEST/js/dashboard.js"
echo "Synced dashboard_static/ -> aws_backend/functions/dashboard/static/"
