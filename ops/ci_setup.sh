#!/usr/bin/env bash
# What a CI machine needs before it can run the tests, all fetched at once,
# because each part mostly waits for the network: packages, Bun, and WORKERS
# Postgres servers on the ports from 5440 up. Every pytest process gets a server
# of its own (tests/pgtest.py), kept in memory: nothing in them is worth a disk.
#
# This ends without waiting for the servers. pytest takes as long to read the
# tests, and then waits for them itself (tests/conftest.py). What went wrong
# with them is in servers.log.
set -euo pipefail
WORKERS=${WORKERS:-4}
IMAGE=pgvector/pgvector:pg18 # Postgres 18 is what production runs

servers() {
  docker pull --quiet "$IMAGE"
  for ((w = 0; w < WORKERS; w++)); do
    docker run --detach --name "pg$w" --network host --tmpfs /var/lib/postgresql \
      --env POSTGRES_DB=nyceatstest --env POSTGRES_HOST_AUTH_METHOD=trust \
      "$IMAGE" -c port=$((5440 + w)) -c listen_addresses=127.0.0.1 \
      -c fsync=off -c synchronous_commit=off -c full_page_writes=off &
  done
  wait
  echo "servers started after ${SECONDS}s"
}

packages() {
  python -m pip install --quiet --disable-pip-version-check uv
  # Compiled here on every processor, not by each pytest process for itself.
  python -m uv pip install --system --quiet --compile-bytecode -r requirements-dev.txt
  echo "packages after ${SECONDS}s"
}

bun() {
  npm install --global --silent bun@1 # runs ops/pipeline_alerts.ts, as Railway does
  echo "Bun after ${SECONDS}s"
}

servers > servers.log 2>&1 &
packages & packages=$!
bun & bun=$!
wait $packages
wait $bun
