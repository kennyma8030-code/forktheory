#!/usr/bin/env bash
# What a CI machine needs before it can run the tests: packages, Bun, and WORKERS
# Postgres servers on the ports from 5440 up. Every pytest process gets a server
# of its own (tests/pgtest.py), kept in memory: nothing in them is worth a disk.
#
# All of it is fetched at once, because each part mostly waits for the network,
# and this ends as soon as the packages are there. pytest reads the tests
# meanwhile and then waits for the rest itself (tests/conftest.py). What went
# wrong with the rest is in background.log.
set -euo pipefail
WORKERS=${WORKERS:-4}
# The machine comes with Postgres 18, which is what production runs. Starting
# that takes a third of the time a container's image takes to arrive.
PG=/usr/lib/postgresql/18/bin
DATA=/dev/shm/pg

servers() {
  # Unpacked by hand: apt would spend seconds on whether to restart services.
  vector="apt-get download -qq postgresql-18-pgvector"
  $vector || { sudo apt-get update -qq && $vector; }
  sudo dpkg --extract postgresql-18-pgvector_*.deb /
  # The order of words in production's language, not of bytes.
  locale -a | grep -qi '^en_US.utf-\?8$' || sudo locale-gen en_US.UTF-8
  echo "pgvector after ${SECONDS}s"
  "$PG/initdb" --pgdata "${DATA}0" --username postgres --auth trust --encoding UTF8 \
    --locale en_US.UTF-8 --no-sync --no-instructions
  echo "create database nyceatstest" | "$PG/postgres" --single -D "${DATA}0" postgres
  for ((w = 1; w < WORKERS; w++)); do cp -r "${DATA}0" "$DATA$w"; done
  for ((w = 0; w < WORKERS; w++)); do
    "$PG/pg_ctl" start --no-wait --pgdata "$DATA$w" --log "server$w.log" --options "-p $((5440 + w)) \
      -c unix_socket_directories= -c fsync=off -c synchronous_commit=off -c full_page_writes=off"
  done
  echo "servers started after ${SECONDS}s"
}

bun() {
  npm install --global --silent bun@1 # runs ops/pipeline_alerts.ts, as Railway does
  echo "Bun after ${SECONDS}s"
}

(servers & bun & wait) > background.log 2>&1 &

python -m pip install --quiet --disable-pip-version-check uv
# Compiled here on every processor, not by each pytest process for itself.
python -m uv pip install --system --quiet --compile-bytecode -r requirements-dev.txt
echo "packages after ${SECONDS}s"
