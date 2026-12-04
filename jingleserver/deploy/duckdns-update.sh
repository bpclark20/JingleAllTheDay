#!/bin/sh
# Point a DuckDNS name at whichever ISP this machine is currently reaching the
# internet through. No `ip=` is sent, so DuckDNS records the request's source
# address: after a dual-WAN failover that is automatically the backup WAN's IP,
# and after fail-back it is the primary's again.
#
# Reads DUCKDNS_DOMAIN (the subdomain only, e.g. "myjingles" for
# myjingles.duckdns.org) and DUCKDNS_TOKEN from /etc/jingleserver/duckdns.env.
set -eu

: "${DUCKDNS_DOMAIN:?DUCKDNS_DOMAIN is not set}"
: "${DUCKDNS_TOKEN:?DUCKDNS_TOKEN is not set}"

result=$(curl --silent --show-error --max-time 20 \
    "https://www.duckdns.org/update?domains=${DUCKDNS_DOMAIN}&token=${DUCKDNS_TOKEN}&ip=")

if [ "$result" = "OK" ]; then
    echo "duckdns: OK (${DUCKDNS_DOMAIN})"
else
    echo "duckdns: update failed: ${result}" >&2
    exit 1
fi
