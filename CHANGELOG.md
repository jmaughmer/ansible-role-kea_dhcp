# Changelog

## Unreleased

### Upgrade notes (action needed)

- **TLS certificates and keys come from `ssl_certificates`,** the list the Apache, phpIPAM and MariaDB roles also read. It replaces `kea_api_tls_cert_content`, `kea_api_tls_key_content`, `kea_ha_tls_cert_content`, `kea_ha_tls_key_content` and the `kea_ctrl_agent_tls_cert_content` and `_key_content` names. A run that still sets one of them fails and says so. CAs stay in `kea_api_tls_ca_content` and `kea_ha_tls_ca_content`. Files you put at `kea_api_tls_cert_file` and `kea_api_tls_key_file` yourself keep working while the list is empty.
- **API endpoints move off kea-ctrl-agent on Kea 2.7.2 and newer.** ISC deprecated kea-ctrl-agent, and with the default `kea_api_mode: auto` each daemon now serves the REST API itself:

  | Daemon | New port |
  |---|---|
  | `kea-dhcp4` | `:8004` |
  | `kea-dhcp6` | `:8006` |
  | `kea-dhcp-ddns` | `:8053` |

  This applies to ISC's 3.x packages and AppStream on EL10. kea-ctrl-agent (`:8000`) is stopped and disabled. Point API clients at the new ports. Requests may keep their `"service"` parameter, which the daemons ignore. In the phpIPAM role, set `phpipam_kea_api_urls`. Set `kea_api_mode: ctrl_agent` to keep the old endpoint for now. EPEL's Kea on EL8/EL9 stays on kea-ctrl-agent.
- **`kea_dhcp4_interfaces` and `kea_dhcp6_interfaces` default to `[]`** instead of `["*"]`. The role fails until a family that has subnets lists its interfaces. Set `["*"]` to keep the old behaviour.
- **A non-loopback `kea_api_host` needs `kea_api_users`.** Otherwise the role fails, unless `kea_api_allow_unauthenticated: true`.
- **HA listener ports accept only the HA peers.** firewalld now uses rich rules (`kea_firewalld_ha_restrict_to_peers`) instead of opening the ports to the zone. The role also closes Kea ports it no longer uses, such as `:8000` after the API move (`kea_firewalld_remove_stale`), unless another service listens on them.
- **SELinux ports are no longer labelled on stock RHEL.** RHEL's targeted policy has no Kea module, and Kea runs unconfined, so labels are not needed. Earlier releases labelled the API and HA ports `http_port_t`, changing 8000 (`soundd_port_t`) and 8002 (`xen_port_t`) on the way. Remove those local changes if you like, which also restores the policy's own types:
  ```bash
  semanage port -l -C            # list local port changes
  semanage port -d -p tcp 8000   # repeat for each Kea port listed
  ```
  `kea_selinux_permissive_domain` now fails unless a Kea policy module is loaded.
- **phpIPAM sync deletion guards.**
  - A phpIPAM subnet that does not exist is an error.
  - An empty answer for a subnet no longer removes every reservation in it, unless `kea_phpipam_allow_empty_source: true`.
  - Kea's certificate is checked with `kea_phpipam_api_verify_tls` and `kea_phpipam_api_ca_file`, no longer with phpIPAM's `kea_phpipam_verify_tls`.
- **Configuration changes reload Kea instead of restarting it**, so HA no longer resyncs after every change. Package, drop-in, SELinux and certificate changes still restart. Run HA clusters with `serial: 1` (see the README).

### Renamed variables (the old names still work)

| Old | New |
|---|---|
| `kea_ctrl_agent_enabled` | `kea_api_enabled` |
| `kea_ctrl_agent_host` | `kea_api_host` |
| `kea_ctrl_agent_tls_*` | `kea_api_tls_*` |
| `kea_phpipam_api_url` | `kea_phpipam_api_urls` (one URL per service) |

### Removed

- The standalone Molecule scenarios (`ha`, `ha-lb`, `ha-backup`, `migrate`, `integration`,
  `distro`, `provided` and `el8`) are not shipped; only `molecule/default` is included,
  covering the base role on EL9 and EL10. The paths they covered (the HA topologies, the
  ctrl-agent migration, SQL databases and phpIPAM sync against a live instance, AppStream
  Kea, supplied certificates) are listed under "Not covered by the scenario" in the README.

### Added

- `kea_api_mode` (`auto`, `daemon`, `ctrl_agent`) and the per-daemon API ports `kea_api_dhcp4_port`, `kea_api_dhcp6_port`, `kea_api_ddns_port`.
- HTTPS between HA peers, with client certificates required by default (`kea_ha_tls_*`).
- A port check before anything is configured: the role fails if another service already listens on a port Kea needs, or if two Kea ports collide (`kea_port_check`).
- `kea_db_init` creates or upgrades every MySQL / PostgreSQL database Kea uses (the lease and hosts databases of both families), not only `kea_hosts_database`. It installs the database client that `kea-admin` needs.
- phpIPAM sync options:
  - a private CA and client certificates for the Kea API (`kea_phpipam_api_ca_file`, `_cert_file`, `_key_file`)
  - a private CA for phpIPAM (`kea_phpipam_ca_file`)
  - `kea_phpipam_max_deletes`
- Documentation:
  - NTP servers (DHCPv4 option 42; DHCPv6 options 31 and 56)
  - default gateway, DNS servers, domain name and search list, for both families
  - Firewall and Operations sections (rolling upgrades, health checks, backups, troubleshooting)
- Validation that fails bad input before anything is changed: `kea_api_users` entries need a safe `user` and a non-empty `password`; `kea_krb5_realm` is required when `kea_krb5_manage` is true; at least one of `kea_dhcp4_enabled`, `kea_dhcp6_enabled`, `kea_ddns_enabled` must be on; HA peer addresses must be IPs when `kea_firewalld_ha_restrict_to_peers` restricts the rich rules; `kea_hook_host_cmds` and `kea_ddns_gss_tsig_enabled` are rejected with `kea_install_source: distro` on EL8/EL9; `kea_phpipam_api_urls` must cover every family in `kea_phpipam_subnet_map`; password files (Kea 1.9.0) and API or HA TLS (Kea 2.0) are rejected when the detected Kea is older.
- The `default` scenario runs `kea_sysctl_manage: true` (the role's default), and `verify.yml` asserts the values in `/etc/sysctl.d/90-kea.conf`.
- GSS-TSIG against Microsoft DNS:
  - `kea_ddns_gss_tsig_ignore_bad_direction` (default `true`): Microsoft DNS answers updates with a signature strict direction verification rejects, so the hook reports `RESP_CORRUPT` instead of the server's real verdict. On Kea 3.2 and newer the role renders `ignore-bad-direction: true`; older Kea has no such parameter and the role leaves it out.
  - `kea-ddns-kinit.service` / `.timer` refresh the hook's Kerberos ticket every 6h by default (`kea_ddns_gss_tsig_kinit_timer_enabled`, `kea_ddns_gss_tsig_kinit_interval`): AD tickets obtained from the keytab expire, and the hook does not fall back to the keytab when the credential cache is empty or expired.

### Fixed

- `kea_install_source: distro` failed on EL10: AppStream's Kea 3.0 rejects control sockets under `/run/kea`. The role now uses `/var/run/kea` for every install source, which EPEL's Kea on EL8/EL9 also accepts.
- Template tasks no longer print database passwords and TSIG secrets under `--diff`.
- Re-runs no longer contact ISC's Cloudsmith repository to check the repository file, so a slow or unreachable CDN no longer fails them.
- HA without a dedicated listener used `http://` peer URLs even when kea-ctrl-agent served HTTPS.
- The phpIPAM sync could not reach a Kea API that requires client certificates, or one whose certificate comes from a private CA.
- The README wrongly said that no passwords appear in the Kea configuration, and that AppStream's Kea on EL10 lacks `host_cmds` and GSS-TSIG.
- `kea_install_source: distro` failed `kea-dhcp4 -t` / `kea-dhcp6 -t` on EL8: the templates now write `cache-threshold`, `parked-packet-limit`, `early-global-reservations-lookup` and the `reservations-*` lookups only when the detected Kea knows them (EPEL's Kea 1.8 knows none).
- `kea-admin` took the database password with `-p` on its command line, where any local user can read it from `/proc/<pid>/cmdline`. It now comes through `MYSQL_PWD` / `PGPASSWORD`, and the `include_tasks` loop over the databases is `no_log` too.
- `--check` failed where `kea_db_init: true` ran the schema tasks, where Kea was not installed yet, and where `semanage` was not installed yet: the read-only queries now run outside check mode, the changing tasks and the `semanage` edits are skipped in check mode, and the results that depend on them default instead of crashing.
- A DDNS-only host (`kea_dhcp4_enabled: false`, `kea_dhcp6_enabled: false`) failed version detection; it now asks `kea-dhcp-ddns`.
- The phpIPAM sync exited 0 when Kea refused a `reservation-add` or `reservation-del`, hiding drift from systemd. It now counts those errors, says so in its log and exits 1. A subnet family without an API URL now logs a clear error instead of an unhandled `KeyError`.
- Turning `kea_phpipam_sync_enabled` off left `kea-phpipam-sync.timer` running and enabled; it is now stopped and disabled.
- A run tagged `kea_install,kea_service` (without `kea_firewall`) never gathered service facts, so Kea units no longer wanted kept running and enabled.
- Certificates or CAs placed under a shared directory, e.g. `/etc/pki/tls/certs`, had that directory's group taken to the Kea group and its mode cut to `0750`. Only Kea's own `<kea_config_dir>/tls` is managed now; other directories are created when missing and otherwise left alone.
- `epel-release` on RHEL was installed with `disable_gpg_check`. The Fedora EPEL GPG key for the target release is imported first, and the RPM is checked.
- A local SELinux file-context rule for a path that merely starts with a Kea directory (`/etc/kea-backup` hiding `/etc/kea`) skipped the equivalence rule; the check is anchored to the whole path now. `restorecon` and `firewall-cmd` get their arguments as a list, so paths and zone names need no quoting, and a GSS-TSIG keytab outside `kea_config_dir` is relabelled too.
- An alternate loopback `kea_api_host` (`127.0.0.2`, …) counted as loopback for the API's authentication check but not for the firewall. One shared check decides both now.
- The README listed the wrong collections (`community.crypto` missing, `requirements.yml` still carried the unused `containers.podman`) and had operators run `kea-phpipam-sync` by a name that is not on `$PATH`; it is at `/usr/local/libexec/kea-phpipam-sync`. `kea_epel_manage` now defaults to true only with the `isc` source or on EL8/EL9; AppStream Kea on EL10 needs no EPEL.
- Molecule verify compares `/etc/sysctl.d/90-kea.conf` with whitespace removed: `ansible.posix.sysctl` writes `key=value`, so the earlier `key = value` substring assertions could never match.
- `kea_ddns_gss_tsig_enabled` with `kea_install_source: isc` could never work: ISC packages the GSS-TSIG hook in `isc-kea-gss-tsig`, separate from `isc-kea-hooks`, and the role never installed it. It now does (EL10's `kea-hooks` already includes the library).
- `kea_api_mode: ctrl_agent`, or HA without a dedicated listener, on Kea 3.2 and newer now fails with an explanation — ISC removed kea-ctrl-agent from the 3.2 packages — instead of a bare "no package isc-kea-ctrl-agent" from dnf.
- The iPXE client class also matches an RFC 3004 length-prefixed User-Class option, not only the bare string iPXE itself sends.
- An IPv4-mapped loopback `kea_api_host` (`::ffff:127.0.0.1`) counts as loopback for the API's authentication check and the firewall default, like every other 127.x address.
