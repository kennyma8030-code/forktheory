#!/usr/bin/env bash
# What a CI machine needs before it can run the tests, all fetched at once,
# because each part mostly waits for the network: packages, Bun, and WORKERS
# Postgres servers on the ports from 5440 up. Every pytest process gets a server
# of its own (tests/pgtest.py), kept in memory: nothing in them is worth a disk.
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
  for ((w = 0; w < WORKERS; w++)); do
    # Over TCP: while it sets itself up the server answers on its socket only.
    for ((n = 0; ; n++)); do
      docker exec "pg$w" pg_isready -q -h 127.0.0.1 -p $((5440 + w)) -d nyceatstest && break
      ((n < 150)) || { docker logs "pg$w"; return 1; }
      sleep 0.2
    done
  done
}

packages() {
  python -m pip install --quiet --disable-pip-version-check uv
  python -m uv pip install --system --quiet -r requirements-dev.txt
}

servers & servers=$!
packages & packages=$!
npm install --global --silent bun@1 & bun=$! # runs ops/pipeline_alerts.ts, as Railway does
wait $servers
wait $packages
wait $bun
