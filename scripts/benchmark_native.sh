#!/usr/bin/env bash
# 只启动私有 Unix socket 上的临时数据库。
set -euo pipefail
[[ $# -eq 3 ]] || { echo "用法：$0 postgres|mysql 数据库bin目录 Python解释器"; exit 2; }
kind=$1
bins=$(realpath "$2")
python=$(realpath "$3")
cd "$(dirname "$0")/.."
scratch=$(mktemp -d /tmp/n2sql-native-check.XXXXXXXX)
chmod 700 "$scratch"
ulimit -f 262144
pid=""
cleanup() {
    if [[ "$kind" == postgres && -f "$scratch/data/postmaster.pid" ]]; then
        timeout 15 "$bins/pg_ctl" -D "$scratch/data" stop -m fast -w >/dev/null || true
    fi
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
        kill -TERM "$pid" 2>/dev/null || true
        for _ in {1..40}; do kill -0 "$pid" 2>/dev/null || break; sleep 0.2; done
        if kill -0 "$pid" 2>/dev/null; then echo "测试进程未退出，保留目录" >&2; return; fi
    fi
    if [[ -f "$scratch/data/postmaster.pid" ]]; then echo "PG 未确认退出，保留目录" >&2; return; fi
    rm -rf -- "$scratch"
}
trap cleanup EXIT
export TMPDIR="$scratch"
case "$kind" in
    postgres)
        export LC_ALL=C
        timeout 70 "$bins/initdb" -D "$scratch/data" -A trust -U n2sql -E UTF8 >"$scratch/init.log"
        timeout 15 "$bins/pg_ctl" -D "$scratch/data" -l "$scratch/server.log" -w -o "-h '' -k '$scratch' -p 55427 -F -c shared_buffers=16MB" start >/dev/null || { cat "$scratch/server.log" >&2; exit 1; }
        socket="$scratch"
        ;;
    mysql)
        base=$(dirname "$bins")
        timeout 70 "$bins/mysqld" --no-defaults --initialize-insecure --basedir="$base" --datadir="$scratch/data" --innodb-buffer-pool-size=16M --log-error="$scratch/init.log" || { cat "$scratch/init.log" >&2; exit 1; }
        socket="$scratch/mysql.sock"
        mysqlx=()
        if [[ "$("$bins/mysqld" --version)" != *" 5.7."* ]]; then mysqlx=(--mysqlx=OFF); fi
        "$bins/mysqld" --no-defaults --basedir="$base" --datadir="$scratch/data" --pid-file="$scratch/server.pid" --socket="$socket" --skip-networking "${mysqlx[@]}" --innodb-buffer-pool-size=16M --log-error="$scratch/server.log" &
        pid=$!
        for _ in {1..50}; do
            if "$bins/mysqladmin" --no-defaults --socket="$socket" -u root ping --silent >/dev/null 2>&1; then break; fi
            kill -0 "$pid" 2>/dev/null || { cat "$scratch/server.log" >&2; exit 1; }
            sleep 0.2
        done
        ;;
    *) exit 2 ;;
esac
export PYTHONPATH="$PWD/src:${PYTHONPATH:-}"
timeout 30 "$python" -m benchmarks.evaluators.native_smoke "$kind" "$socket"
