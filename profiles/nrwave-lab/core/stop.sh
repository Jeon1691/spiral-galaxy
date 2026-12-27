#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Remove only labeled lab containers by ID. Never remove a name collision.
set -eu
[ "$#" -eq 1 ] || { echo "usage: $0 NAME" >&2; exit 2; }
name=$1
ids=$(docker ps -aq --no-trunc --filter "label=org.spiralgalaxy.nrwave=$name")
for id in $ids; do
    case "$(docker inspect --format '{{.Name}}' "$id")" in
        "/$name-db"|"/$name") docker rm -fv "$id" >/dev/null ;;
        *) ;;
    esac
done
