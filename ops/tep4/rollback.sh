#!/usr/bin/env bash
# Revert to the old EXL3 recipe stack.
set -uo pipefail
docker rm -f dsv41-tep4 >/dev/null 2>&1 || true
if docker inspect dsv41-flash >/dev/null 2>&1; then
  docker start dsv41-flash
else
  cd /home/ll/dsv41-flash-cmp170hx-recipe && ./start.sh start
fi
echo "rolled back to recipe stack (dsv41-flash)"
