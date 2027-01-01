# Offline tests

Logic that does not need a VM. These tests run anywhere with ansible-core and
python3 — no lab, no collections, no root — and cover the parts of the role
where a mistake is silent: assertions that must fire (and must not), template
conditionals whose output a reviewer cannot see, pagination and reconciliation
safety, runtime/API compatibility, and CA/GSS-TSIG validation. The Molecule
scenario on the test lab still covers live
behaviour: daemons running, API answers, real configuration validation. The
lab-only `molecule/integrations` scenario adds real MariaDB, mock phpIPAM and
local Kerberos KDC coverage for synchronization and GSS-TSIG.

Run everything:

```bash
tests/run-all.sh
```

The GitHub Actions workflow runs this suite and YAML lint in one job, and Ansible lint and the
Molecule syntax check in another. Only the second needs collections, which it takes from pinned
GitHub commits instead of Galaxy. Proxmox scenarios remain lab-only.

Or a single file:

```bash
ansible-playbook tests/unit-ddns-zones.yml
ANSIBLE_ROLES_PATH=.. ansible-playbook tests/role-asserts.yml
ansible-playbook tests/templates.yml -e out_dir=/tmp/kea-role-tests
ansible-playbook tests/config-render.yml -e out_dir=/tmp/kea-role-tests
ansible-playbook tests/runtime-facts.yml -e out_dir=/tmp/kea-role-tests
ANSIBLE_ROLES_PATH=.. ansible-playbook tests/service-timers.yml -e out_dir=/tmp/kea-role-tests
ANSIBLE_ROLES_PATH=.. ansible-playbook tests/gss-asserts.yml
ANSIBLE_ROLES_PATH=.. ansible-playbook tests/tls-ca-asserts.yml
python3 tests/test-phpipam-pagination.py
python3 tests/test-phpipam-reconciliation.py
```

| File | Covers | Guards against |
|---|---|---|
| `unit-ddns-zones.yml` | `__kea_ddns_subnet_coverage` and the zone-name patterns from `vars/main.yml`: a /64 outside its /48 zone, the corrected zone, shared-network subnets, host bits, uppercase nibbles, a family without zones, malformed names; inherited DDNS suffixes; global reservations | The reverse-zone mismatch or missing suffix that makes Kea drop DNS updates; reservations Kea never reads; zone-name typos |
| `role-asserts.yml` | `tasks/assert.yml` end to end: the coverage and format asserts fire with a usable message, the API-auth assert rejects `0.0.0.0` without users and accepts loopback and `::ffff:127.0.0.1`, and a corrected DDNS configuration passes everything | An assert that never fires, fires on the safe default, or fires with a message that does not name the fix |
| `database-schema.yml`, `fake-bin/kea-admin` | The real `tasks/database_schema.yml` tasks with a fake `kea-admin`: initialization and re-check flows, plus the password environment seen by `kea-admin` and its client | A missing `KEA_ADMIN_DB_PASSWORD` causing `kea-admin` to authenticate with an empty password |
| `templates.yml` | `systemd-override.conf.j2` escaping of `"`, `\`, `$` and backtick; `kea-ddns-kinit.service.j2` cache environment, writable paths and `PrivateTmp` behavior for state-directory, omitted and shared-`/tmp` caches | A unit file that renders into invalid syntax; a kinit timer renewing a cache the GSS-TSIG hook never reads or cannot write |
| `config-render.yml` | DHCPv4/v6 and DDNS output for Kea 1.8.2, 2.1.5 and 2.5.0, plus per-server GSS-TSIG principals | Parameters unsupported by an older parser and empty global principal keys |
| `runtime-facts.yml` | Config-only version/account resolution and automatic API mode selection with a fake Kea 1.8.2 binary | The former assumption that every config-only run uses Kea 3.x daemon API mode |
| `service-timers.yml`, `fake-bin/systemctl` | The real `tasks/services.yml` with a fake `systemctl`: a disabled feature's timer is stopped, an absent one is left alone | The phpIPAM sync still changing reservations after it was turned off |
| `gss-asserts.yml`, `tls-ca-asserts.yml` | Per-server GSS-TSIG principals, kinit principal validation, identical/conflicting/distinct CA destinations | Valid configurations being rejected or conflicting files being silently overwritten |
| `test-phpipam-pagination.py` | `files/kea-phpipam-sync.py`'s `reservation-get-page` walk against mocked answers: normal paging, last pages without `next`, repeated cursors, empty pages with/without continuations, incomplete responses and errors | Endless loops and silently truncated reservation walks |
| `test-phpipam-reconciliation.py` | Multiple IPv6 addresses per MAC, duplicate/current-record handling, normalized comparisons, IPv4 ambiguity and replacement-aware `max_deletes` | Data loss and safety-cap bypasses during reconciliation |

`role-asserts.yml` includes the role by name, so it needs `ANSIBLE_ROLES_PATH`
pointing at the role's parent directory; `run-all.sh` sets it. The playbooks
fake `ansible_facts` for the platform assert (localhost is not an EL host) and
run entirely in memory — nothing is written except the template renders under
`out_dir`.
