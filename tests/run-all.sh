#!/usr/bin/env bash
# The role's offline test suite: the DDNS zone and reverse-zone coverage
# assertions, the role-level assert scenarios, database-schema password
# handling, the conditional template rendering, timer shutdown and the phpIPAM sync's
# pagination/reconciliation guards. No lab, no collections,
# no root: needs ansible-core (ansible-playbook) and python3 on PATH; override
# the former with ANSIBLE_PLAYBOOK. Run from anywhere:
#
#   tests/run-all.sh
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
playbook="${ANSIBLE_PLAYBOOK:-ansible-playbook}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# role-asserts.yml includes the role by name; make the role's parent
# directory resolvable as the roles path.
export ANSIBLE_ROLES_PATH="$(dirname "$(dirname "$here")")"

echo "== unit-ddns-zones: zone-name and reverse-zone coverage assertions =="
"$playbook" "$here/unit-ddns-zones.yml"

echo "== role-asserts: tasks/assert.yml scenarios =="
"$playbook" "$here/role-asserts.yml"

echo "== database-schema: kea-admin password environment =="
"$playbook" "$here/database-schema.yml"

echo "== gss-asserts: effective GSS-TSIG principal scenarios =="
"$playbook" "$here/gss-asserts.yml"

echo "== tls-ca-asserts: API and HA CA destination scenarios =="
"$playbook" "$here/tls-ca-asserts.yml"

echo "== templates: conditional unit-file rendering =="
"$playbook" "$here/templates.yml" -e "out_dir=$tmp"

echo "== config-render: Kea version compatibility =="
"$playbook" "$here/config-render.yml" -e "out_dir=$tmp"

echo "== service-timers: unwanted timers are stopped =="
"$playbook" "$here/service-timers.yml" -e "out_dir=$tmp"

echo "== runtime-facts: config-only API mode selection =="
"$playbook" "$here/runtime-facts.yml" -e "out_dir=$tmp"

echo "== test-phpipam-pagination: reservation walk guard =="
python3 "$here/test-phpipam-pagination.py"

echo "== test-phpipam-reconciliation: reservation data safety =="
python3 "$here/test-phpipam-reconciliation.py"

echo "All offline tests passed."
