#!/usr/bin/env bash
# MedGov MultiChain network: three nodes, each in its own container.
#   gov       governance authority: chain admin, runs the governance contract, writes decisions/policy/consent
#   hospital  where the AI agent runs: writes governance requests and audit records only
#   auditor   read-only node that re-checks every decision
#
#   ./chain/chain.sh up            new chain: image, 3 nodes, connect permissions, then the Python bootstrap
#   ./chain/chain.sh status        node info, peers, permissions
#   ./chain/chain.sh stop          stop the containers (chain data is kept)
#   ./chain/chain.sh start         start the same chain again after stop or a reboot
#   ./chain/chain.sh clean         delete the containers, the chain and config/chain.json
#   ./chain/chain.sh cli NODE ...  multichain-cli on a node, e.g. ./chain/chain.sh cli gov liststreams
#   ./chain/chain.sh shell NODE    shell inside a node
#
# Uses Rancher Desktop's nerdctl if present (as in the course labs), otherwise docker.
# Override with CTR=docker ./chain/chain.sh up
set -euo pipefail
cd "$(dirname "$0")/.."

CTR="${CTR:-$HOME/.rd/bin/nerdctl}"
command -v "$CTR" >/dev/null 2>&1 || CTR=docker
CHAIN=medgov
NET=medgovnet
NODES="gov hospital auditor"
RPCUSER=mc
RPCPASS=medgovpass
NETPORT=7447
RPCPORT=7446
# Filters run slowly under amd64 emulation on Apple Silicon, so every node gets larger time limits.
RPCARGS="-rpcuser=$RPCUSER -rpcpassword=$RPCPASS -rpcallowip=0.0.0.0/0 -rpcport=$RPCPORT -sendfiltertimeout=2000 -acceptfiltertimeout=5000"
PY="${PYTHON:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3

hostport() { case $1 in gov) echo 7420 ;; hospital) echo 7421 ;; auditor) echo 7422 ;; esac; }
cname()    { echo "medgov-$1"; }
x()        { local n=$1; shift; "$CTR" exec "$(cname "$n")" "$@"; }
cli()      { local n=$1; shift; x "$n" multichain-cli $CHAIN -rpcuser=$RPCUSER -rpcpassword=$RPCPASS -rpcport=$RPCPORT "$@"; }
ip_of()    { "$CTR" inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(cname "$1")"; }
die()      { echo "ERROR: $*" >&2; exit 1; }
# Start multichaind in the background inside a container. Its output is redirected *inside* the
# container; otherwise the daemon keeps the exec pipe open and "nerdctl exec" never returns.
startd()   { local n=$1; shift; x "$n" sh -c "multichaind $* -daemon >/dev/null 2>&1 </dev/null"; }

wait_rpc() {
  for _ in $(seq 1 60); do
    cli "$1" getinfo >/dev/null 2>&1 && return 0
    sleep 2
  done
  die "node $1 did not answer RPC within 2 minutes"
}

pick_image() {
  # Reuse a MultiChain 2.3.3 image from the earlier course labs if one exists, else build ours.
  for img in medgov-multichain:2.3.3 aobc-multichain:2.3.3 mclab:2.3.3 fakenews-multichain:2.3.3; do
    if "$CTR" image inspect "$img" >/dev/null 2>&1 &&
       "$CTR" run --rm --platform linux/amd64 --entrypoint sh "$img" -c 'command -v multichaind' >/dev/null 2>&1; then
      IMG=$img; echo "using existing image $IMG"; return
    fi
  done
  IMG=medgov-multichain:2.3.3
  echo "building $IMG (first time only, downloads MultiChain 2.3.3)..."
  "$CTR" build --platform linux/amd64 -t "$IMG" chain/
}

run_containers() {
  "$CTR" network inspect $NET >/dev/null 2>&1 || "$CTR" network create $NET >/dev/null
  for n in $NODES; do
    "$CTR" rm -f "$(cname "$n")" >/dev/null 2>&1 || true
    "$CTR" run -d --name "$(cname "$n")" --hostname "$n" --network $NET --platform linux/amd64 \
      -p "127.0.0.1:$(hostport "$n"):$RPCPORT" --entrypoint sh "$IMG" -c 'sleep infinity' >/dev/null
    echo "container $(cname "$n") started, RPC on 127.0.0.1:$(hostport "$n")"
  done
}

join() {
  # First start without permission prints the node's address and exits; the gov node grants it; restart.
  local n=$1 perms=$2 seed out addr
  seed="$(ip_of gov):$NETPORT"
  out=$(x "$n" sh -c "timeout 90 multichaind $CHAIN@$seed $RPCARGS 2>&1" 2>/dev/null || true)  # exits 1 by design
  addr=$(echo "$out" | grep -oE 'grant [1-9A-HJ-NP-Za-km-z]{25,40}' | head -1 | awk '{print $2}')
  [ -n "$addr" ] || { echo "$out"; die "could not read the wallet address of $n"; }
  cli gov grant "$addr" "$perms" >/dev/null
  echo "gov granted $perms to $n ($addr)"
  startd "$n" "$CHAIN@$seed" $RPCARGS
  wait_rpc "$n"
}

write_config() {
  mkdir -p config
  cat > config/chain.json <<EOF
{
  "chain": "$CHAIN",
  "rpc_user": "$RPCUSER",
  "rpc_password": "$RPCPASS",
  "container_tool": "$CTR",
  "nodes": {
    "gov":      {"rpc_url": "http://127.0.0.1:$(hostport gov)"},
    "hospital": {"rpc_url": "http://127.0.0.1:$(hostport hospital)"},
    "auditor":  {"rpc_url": "http://127.0.0.1:$(hostport auditor)"}
  }
}
EOF
  echo "wrote config/chain.json (wallet addresses are filled in by the bootstrap)"
}

up() {
  pick_image
  run_containers
  echo "== creating chain $CHAIN on gov"
  x gov multichain-util create $CHAIN -default-network-port=$NETPORT -default-rpc-port=$RPCPORT \
      -target-block-time=5 >/dev/null
  startd gov $CHAIN $RPCARGS
  wait_rpc gov
  echo "== connecting hospital and auditor"
  join hospital connect,send,receive
  join auditor connect
  write_config
  echo "== bootstrap: streams, permissions, stream filters, contract hash, policy v1"
  "$PY" -m medgov chain bootstrap
  status
}

start() {
  for n in $NODES; do "$CTR" start "$(cname "$n")" >/dev/null; done
  startd gov $CHAIN $RPCARGS
  wait_rpc gov
  local seed; seed="$(ip_of gov):$NETPORT"
  for n in hospital auditor; do
    startd "$n" "$CHAIN@$seed" $RPCARGS
    wait_rpc "$n"
  done
  status
}

status() {
  for n in $NODES; do
    echo "== $n ($(cname "$n"), RPC 127.0.0.1:$(hostport "$n"))"
    cli "$n" getinfo 2>/dev/null | grep -E '"(chainname|nodeaddress|blocks|connections)"' || echo "  not running"
  done
  echo "== permissions (gov view)"
  cli gov listpermissions 2>/dev/null | grep -E '"(address|type|name)"' | paste - - - 2>/dev/null | head -40 || true
}

case "${1:-up}" in
  up)     up ;;
  start)  start ;;
  status) status ;;
  stop)   for n in $NODES; do "$CTR" stop "$(cname "$n")" >/dev/null 2>&1 || true; done; echo stopped ;;
  clean)  for n in $NODES; do "$CTR" rm -f "$(cname "$n")" >/dev/null 2>&1 || true; done
          "$CTR" network rm $NET >/dev/null 2>&1 || true; rm -f config/chain.json; echo removed ;;
  cli)    shift; n=$1; shift; cli "$n" "$@" ;;
  shell)  "$CTR" exec -it "$(cname "$2")" sh ;;
  *)      sed -n '2,16p' "$0"; exit 1 ;;
esac
