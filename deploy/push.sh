#!/bin/sh
# Builds the image here and installs it on a server over SSH, so the server does not have to reach
# Docker Hub, PyPI or npm. Usage: deploy/push.sh user@host [--base]
# --base also sends the Postgres and Caddy images. It is needed the first time.
set -eu
host=${1:?Usage: deploy/push.sh user@host [--base]}
cd "$(dirname "$0")/.."

[ -n "${NODE_EXTRA_CA_CERTS:-}" ] && ca="--secret id=extra_ca,src=$NODE_EXTRA_CA_CERTS" || ca=
# shellcheck disable=SC2086
docker build --platform linux/amd64 $ca -t atoms-demo:amd64 .
images=atoms-demo:amd64

if [ "${2:-}" = --base ]; then
  base=$(awk '/^    image: (postgres|caddy):/ {print $2}' compose.prod.yaml)
  native=linux/$(docker version --format '{{.Server.Arch}}')
  for image in $base; do
    docker pull -q --platform linux/amd64 "$image"
    docker tag "$image" "$image-amd64"
    docker pull -q --platform "$native" "$image" # Give the local tag back to this machine's own platform.
    images="$images $image-amd64"
  done
fi

ssh "$host" 'mkdir -p atoms-demo/deploy'
# shellcheck disable=SC2086
docker save $images | gzip | ssh "$host" 'gunzip | docker load'
tar -cf - compose.prod.yaml .env.example deploy/caddy | ssh "$host" 'tar -xf - -C atoms-demo'
ssh "$host" '
  set -e
  cd atoms-demo
  docker tag atoms-demo:amd64 atoms-demo:latest
  for image in $(docker images --format "{{.Repository}}:{{.Tag}}" | grep -E "^(postgres|caddy):.*-amd64$" || true); do
    docker tag "$image" "${image%-amd64}"
  done
  if [ ! -f .env ]; then
    echo "Images are installed. Now create ~/atoms-demo/.env (see deploy/README.md) and run this script again."
    exit 0
  fi
  docker compose -f compose.prod.yaml up -d --no-build --wait
  docker image prune -f >/dev/null
  docker compose -f compose.prod.yaml ps
'
