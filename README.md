# ansible-role-kea_dhcp

Ansible role that installs and configures the [ISC Kea](https://www.isc.org/kea/) DHCP server on RHEL 8, 9 and 10 (and compatible: AlmaLinux, Rocky, Oracle Linux).

Features:

- DHCPv4 and DHCPv6 with subnets, shared networks, pools, prefix delegation and host reservations (global or per subnet). Lease times can be set globally or per subnet.
- DHCPv4 address conflict detection: the ping check hook pings an address before offering it.
- High availability clusters (hot-standby, load-balancing, passive-backup) using the HA hook, with a dedicated HA listener, HTTPS with client certificates between peers, and firewall rules that admit only the peers.
- A REST API with HTTP basic auth and optional TLS, served by the Kea daemons themselves on Kea 2.7.2+ or by the Control Agent on older Kea. Reservations can be added and removed at run time with `host_cmds`, and an optional phpIPAM sync service is included.
- Performance tuning: multi-threading sized for your lease backend, lease caching, reservation lookup tuning, kernel socket buffers and systemd limits.
- PXE / network boot for BIOS, UEFI (x86, x64, ARM64), UEFI HTTP boot, iPXE chainloading and DHCPv6 boot URLs.
- Dynamic DNS via `kea-dhcp-ddns`, aimed at Microsoft DNS. Secure-only zones work through GSS-TSIG (Kerberos).
- Logging options: file, syslog or stdout, with severity, rotation, extra loggers and forensic lease logging.
- SELinux port and file labeling, a fapolicyd trust file for non-RPM files, and FIPS checks (TSIG algorithms, crypto policy for AD Kerberos).
- Configuration changes are applied with a reload, so Kea keeps its leases in memory and HA keeps its state. Package, systemd and certificate changes restart Kea; `kea-dhcp-ddns` also restarts on configuration changes because the GSS-TSIG hook reads its credentials during startup.
- Molecule tests on the Proxmox test lab's VMs (EL9 and EL10, SELinux enforcing): DHCPv4/v6, DDNS, PXE, the control API, reservations, logging, kernel sysctl tuning and the fapolicyd trust file; see **Testing**.

## Requirements

- Ansible core 2.15 or newer. RHEL 8 targets need ansible-core 2.16 or older on the controller, because 2.17+ no longer supports EL8's Python 3.6, which is where the dnf bindings live. Both 2.15 and 2.16 are end-of-life upstream, so keep a separate, pinned controller environment for EL8 hosts and use a supported release for the rest.
- Collections from `requirements.yml`: `ansible.posix`, `community.general`, and `community.crypto` (required when using `ssl_certificates`).
- Managed hosts need access to the package repositories: ISC's Cloudsmith repository by default (or a local mirror), plus EPEL, which provides `log4cplus` for the ISC packages. The role enables EPEL unless `kea_epel_manage: false`. With `kea_install_source: distro` on EL10, everything comes from AppStream and EPEL is not needed.

```bash
ansible-galaxy collection install -r requirements.yml
```

## Package source

| `kea_install_source` | Repository | Notes |
|---|---|---|
| `isc` (default) | ISC Cloudsmith, `kea_isc_repo_series: "3-0"` | Kea 3.x. From 3.0, every hook (HA, host_cmds, GSS-TSIG, legal log) is open source; all but GSS-TSIG ship in `isc-kea-hooks`, and the role installs the separate `isc-kea-gss-tsig` package when `kea_ddns_gss_tsig_enabled` is true. |
| `distro` | EPEL (EL8/9), AppStream (EL10) | EL10: AppStream's Kea 3.0, with every hook in `kea-hooks`. EL8/EL9: EPEL's Kea 1.8 / 2.6, without `host_cmds`, GSS-TSIG or ping check, so set `kea_hook_host_cmds: false`, and the API stays on kea-ctrl-agent. On EL8's Kea 1.8 the tuning and API features that need newer Kea are left out of the configuration or rejected: the reservation lookups `kea_reservations_global` / `_in_subnet` / `_out_of_pool` need 1.9.1, `kea_cache_threshold` needs 1.9.4, `kea_parked_packet_limit` needs 2.1.1 and `kea_early_global_reservations_lookup` needs 2.1.4; API and HA password files (`kea_api_users`, `kea_ha_basic_auth_user`) need 1.9.0, and TLS for the API or HA (`kea_api_tls_enabled`, `kea_ha_tls_enabled`) needs 2.0 or newer. |

The interface service-socket retry settings are emitted only on Kea 2.1.5 and newer. DDNS `ddns-update-on-renew` and the legacy conflict-resolution switch need 1.9.1 or newer; the newer conflict-resolution mode and TTL percentage need 2.5.0 or newer. Older configurations omit those keys instead of sending parameters the daemon rejects.

If you mirror the repository (Satellite, Pulp, Artifactory), set `kea_manage_repo: false`.

## Quick start

```yaml
- hosts: dhcp_servers
  become: true
  roles:
    - role: ansible-role-kea_dhcp
      vars:
        kea_dhcp4_interfaces: [ens192]
        # Global options, sent to every subnet unless the subnet sets its own.
        kea_dhcp4_option_data:
          - { name: domain-name-servers, data: "10.0.0.53, 10.0.0.54" }
          - { name: domain-name, data: corp.example.com }
          - { name: domain-search, data: "corp.example.com, example.com" }
        kea_dhcp4_subnets:
          - id: 1
            subnet: 10.0.10.0/24
            pools: [{ pool: 10.0.10.100 - 10.0.10.250 }]
            option-data:
              - { name: routers, data: 10.0.10.1 }     # default gateway
            reservations:
              - { hw-address: "aa:bb:cc:dd:ee:01", ip-address: 10.0.10.10, hostname: printer01 }
          - id: 2
            subnet: 10.0.20.0/24                      # a site with its own DNS and suffix
            pools: [{ pool: 10.0.20.100 - 10.0.20.250 }]
            option-data:
              - { name: routers, data: 10.0.20.1 }
              - { name: domain-name-servers, data: "10.0.20.53, 10.0.0.53" }
              - { name: domain-name, data: site2.corp.example.com }
              - { name: domain-search, data: "site2.corp.example.com, corp.example.com" }
```

| Setting | DHCPv4 option | DHCPv6 option |
|---|---|---|
| Default gateway | `routers` (3), comma-separated, preferred first | none, see [DHCPv6](#dhcpv6) |
| DNS servers | `domain-name-servers` (6) | `dns-servers` (23) |
| Domain name | `domain-name` (15), a single name | none, use `domain-search` |
| Search list | `domain-search` (119), comma-separated | `domain-search` (24) |

Options set in a subnet replace the global option of the same name; they are not merged. Kea checks the most specific level first: reservation, then pool, subnet, shared network, client class and global. Some clients, older Windows releases among them, ignore `domain-search` (option 119), so set `domain-name` as well.

Subnets, shared networks, reservations, options and client classes all use Kea's own JSON schema, written as YAML. Anything in the [Kea ARM](https://kea.readthedocs.io/) can be expressed there. For global settings the role does not model, use `kea_dhcp4_extra_config` (and the `dhcp6`, `ddns` and `ctrl_agent` equivalents), which are merged recursively into the generated configuration.

Set `kea_dhcp4_interfaces` / `kea_dhcp6_interfaces` for every family that has subnets. The role does not default to `"*"`, because Kea would then answer on every interface, management networks included. Relayed-only servers still list the interface the relayed traffic arrives on.

Every subnet needs a stable, unique `id`. The role checks this, because reservations in a database, HA and lease files all refer to the subnet by its id.

Before installing a configuration file, the role validates it with `kea-<daemon> -t`. The configuration files can contain database passwords and TSIG secrets, so those tasks never print a diff, even under `--diff`.

Before it configures, labels or opens any port, the role runs `ss` to check that no other service already listens on one Kea needs. That covers the API ports, the HA listeners, UDP 67/547 and the DDNS port. If another service holds one, the role fails and names the process. Kea's own listeners don't count, so re-runs and the move from kea-ctrl-agent to the daemon sockets go through. It also fails if two of the role's port variables are set to the same port. Set `kea_port_check: false` to skip the check.

## Lease times

The `kea_dhcp4_*` and `kea_dhcp6_*` lifetime variables set the server-wide defaults, in seconds. Any subnet or shared network can set its own with Kea's keys. A subnet inherits from its shared network, and both inherit from the globals, so set only what differs.

| Variable (global) | Default | Per-subnet key |
|---|---|---|
| `kea_dhcp{4,6}_valid_lifetime` | `4000` | `valid-lifetime` |
| `kea_dhcp{4,6}_renew_timer` / `_rebind_timer` | `1000` / `2000` | `renew-timer` / `rebind-timer` |
| `kea_dhcp6_preferred_lifetime` | `3000` | `preferred-lifetime` |
| `kea_dhcp{4,6}_min_valid_lifetime` / `_max_valid_lifetime` | unset | `min-valid-lifetime` / `max-valid-lifetime` |
| `kea_dhcp6_min_preferred_lifetime` / `_max_preferred_lifetime` | unset | `min-preferred-lifetime` / `max-preferred-lifetime` |
| `kea_dhcp4_offer_lifetime` | unset (0) | `offer-lifetime` |
| `kea_calculate_tee_times` | `false` | `calculate-tee-times` |

The min/max bounds limit what a client may ask for. Without them Kea always hands out `valid-lifetime`.

```yaml
kea_dhcp4_subnets:
  - id: 1                      # office: a day
    subnet: 10.0.10.0/24
    pools: [{ pool: 10.0.10.100 - 10.0.10.250 }]
    valid-lifetime: 86400
    renew-timer: 43200
    rebind-timer: 75600
  - id: 2                      # guest Wi-Fi: an hour, clients may ask for 30 min to 2 h
    subnet: 10.0.20.0/24
    pools: [{ pool: 10.0.20.10 - 10.0.20.250 }]
    valid-lifetime: 3600
    min-valid-lifetime: 1800
    max-valid-lifetime: 7200
    calculate-tee-times: true  # T1/T2 at 50% / 87.5% of the lifetime granted

kea_dhcp6_subnets:
  - id: 1
    subnet: "2001:db8:10::/64"
    pools: [{ pool: "2001:db8:10::1000 - 2001:db8:10::1fff" }]
    valid-lifetime: 86400
    preferred-lifetime: 43200
    renew-timer: 21600
    rebind-timer: 34560
```

Kea refuses a configuration where `renew-timer` exceeds `rebind-timer`, or either exceeds `valid-lifetime`. The role's `kea-<daemon> -t` check catches this before anything is installed. In DHCPv6, `preferred-lifetime` should not exceed `valid-lifetime`.

## Address conflict detection (ping check)

With `kea_ping_check_enabled: true`, `kea-dhcp4` pings an address before offering it. If anything replies, Kea drops the offer, records the address as declined and offers another one. This catches devices that were given a static address inside a pool.

```yaml
kea_ping_check_enabled: true
kea_dhcp4_offer_lifetime: 60     # hold offers, so only the first offer is pinged
# kea_ping_check_min_ping_requests: 1
# kea_ping_check_reply_timeout: 100   # ms per echo request
kea_dhcp4_subnets:
  - id: 3
    subnet: 10.0.30.0/24       # a slow WAN segment: wait longer
    user-context: { min-ping-requests: 2, reply-timeout: 250 }
  - id: 4
    subnet: 10.0.40.0/24       # high-churn segment: skip the check
    user-context: { enable-ping-check: false }
```

- DHCPv4 only. For DHCPv6, clients run duplicate address detection themselves and send a DECLINE, which Kea already handles.
- Hosts that drop ICMP echo (Windows' firewall does by default) are not detected.
- Every offer waits up to `min-ping-requests × reply-timeout`, so ISC does not recommend it for high-throughput servers.
- The hook ships with ISC's packages and with AppStream's Kea 3.0 on EL10, not with EPEL's Kea on EL8/EL9. The role fails early in that case.
- Pinging needs `CAP_NET_RAW`. The packaged units already grant it, and the role's systemd drop-in adds it again for `kea-dhcp4`.

## Authoritative mode

`kea_dhcp4_authoritative` decides what `kea-dhcp4` does when a client asks to keep an address Kea has no lease for. This happens when a laptop comes back from sleep, moves from another network, or Kea has lost its lease file.

- `false` (the default, as in Kea): Kea ignores the request. The client waits for it to time out, often 10 seconds or more, before starting over with DHCPDISCOVER, and some clients keep using the stale address meanwhile.
- `true`: Kea answers with DHCPNAK, and the client starts over at once.

Turn it on where Kea is the only DHCP server for a segment, which includes an HA pair. Leave it off while another server can still answer on the same network, for example during a migration from Windows DHCP with both servers running. In that case Kea would NAK clients the other server leased to.

A subnet or shared network can override the global value:

```yaml
kea_dhcp4_authoritative: false
kea_dhcp4_subnets:
  - id: 1
    subnet: 10.0.10.0/24
    authoritative: true        # Kea alone serves this segment
```

This setting is DHCPv4 only. For a DHCPv6 client on the wrong link, Kea already answers with a NotOnLink status.

## NTP servers

NTP servers are handed out as ordinary options, either globally or per subnet or shared network. A subnet's list replaces the global one.

| Family | Option | Kea name | Value |
|---|---|---|---|
| DHCPv4 | 42 | `ntp-servers` | comma-separated IPv4 addresses |
| DHCPv6 | 31 | `sntp-servers` | comma-separated IPv6 addresses |
| DHCPv6 | 56 | `ntp-server` | a container that holds one suboption: `ntp-server-address`, `ntp-server-multicast` or `ntp-server-fqdn` |

```yaml
kea_dhcp4_option_data:
  - { name: ntp-servers, data: "10.0.0.123, 10.0.0.124" }
kea_dhcp4_subnets:
  - id: 2
    subnet: 10.0.20.0/24       # a branch office with its own time source
    option-data:
      - { name: routers, data: 10.0.20.1 }
      - { name: ntp-servers, data: 10.0.20.1 }

kea_dhcp6_option_data:
  - { name: sntp-servers, data: "2001:db8::123, 2001:db8::124" }
  # Option 56 (RFC 5908). List the container, then its suboption.
  - { name: ntp-server }
  - { name: ntp-server-address, space: v6-ntp-server-suboptions, data: "2001:db8::123" }
```

- Use option 42, not `time-servers` (option 4). Option 4 is the RFC 868 Time protocol, which NTP clients do not use.
- RFC 5908 permits one suboption per option 56 instance, so the role's option-data can publish only one address or FQDN that way. For more than one server, use `sntp-servers`, which most DHCPv6 clients request anyway (NetworkManager, systemd-networkd, dhcpcd).
- Kea sends these options only when the client asks for them. To send them regardless, add `always-send: true` to the entry.
- Clients have to use what they receive. On RHEL, NetworkManager passes the DHCP NTP servers to chronyd through `/run/chrony-dhcp` (the `sourcedir` line in `chrony.conf`). Windows ignores option 42 by default, and domain members take their time from the domain hierarchy.

## DHCPv6

```yaml
kea_dhcp6_enabled: true
kea_dhcp6_interfaces: [ens192]
kea_dhcp6_option_data:
  - { name: dns-servers, data: "2001:db8::53, 2001:db8::54" }
  - { name: domain-search, data: "corp.example.com, example.com" }
kea_dhcp6_subnets:
  - id: 1
    subnet: 2001:db8:10::/64
    interface: ens192
    pools: [{ pool: 2001:db8:10::1000 - 2001:db8:10::ffff }]
    pd-pools:
      - { prefix: "2001:db8:80::", prefix-len: 48, delegated-len: 56 }
    option-data:                 # replaces the global lists for this subnet
      - { name: dns-servers, data: "2001:db8:10::53, 2001:db8::53" }
      - { name: domain-search, data: "site1.corp.example.com, corp.example.com" }
    reservations:
      - duid: "00:03:00:01:aa:bb:cc:dd:ee:02"
        ip-addresses: ["2001:db8:10::10"]
      - hw-address: "aa:bb:cc:dd:ee:03"
        prefixes: ["2001:db8:80:100::/56"]
# Pin the server DUID so it survives reinstalls.
kea_dhcp6_server_id: { type: LL, htype: 1, identifier: "aabbccddeeff" }
```

Use the server's own MAC address as the `identifier`. Server DUIDs must be unique, so set this per host (`host_vars`), including on each HA node. With type `LLT`, also give a fixed, non-zero `time`: `time: 0` tells Kea to fill it in itself, so the DUID changes after a reinstall. Changing the DUID of a running server is safe but not free: clients renew with the old one, get no answer, and carry on through rebind.

**Reservations by MAC address.** A DHCPv6 packet has no MAC field. Kea takes the address from a relay's client link-layer address option (79, RFC 6939) if there is one, then from the client's DUID, then from its link-local address. A DUID belongs to the whole host, not to one adapter, so a PC with wired and Wi-Fi adapters can show the same MAC on both, and an `hw-address` reservation (including those from the phpIPAM sync) can match the wrong one. To avoid that:

- Turn on option 79 in the router's DHCPv6 relay, and have Kea trust nothing else:
  ```yaml
  kea_dhcp6_extra_config:
    mac-sources: [client-link-addr-option]
  ```
  Clients on a directly attached network then have no MAC, and `hw-address` reservations do not match them.
- Or reserve by `duid`, which identifies the host whichever adapter it uses.

DHCPv6 cannot hand out a default gateway. Hosts learn their default route from the router advertisements (RAs) on the link. For clients to ask Kea for addresses at all, the router's RAs need the M (managed) flag, and the O (other configuration) flag if clients should fetch only DNS and other options. There is no domain-name option either. The `domain-search` list takes its place.

## High availability

Put the same variables on every node, for example in `group_vars/dhcp_servers.yml`. Each node finds itself in `kea_ha_peers` by `kea_ha_this_server_name`, which defaults to `inventory_hostname`.

```yaml
kea_ha_enabled: true
kea_ha_mode: hot-standby          # or load-balancing / passive-backup
kea_ha_peers:
  - { name: kea1, address: 10.0.0.11, role: primary }
  - { name: kea2, address: 10.0.0.12, role: standby }   # "secondary" for load-balancing
  # - { name: kea3, address: 10.0.0.13, role: backup }
kea_dhcp6_enabled: true           # both families get their own HA relationship
```

- By default each DHCP daemon runs a dedicated HTTP listener for HA traffic: DHCPv4 on `kea_ha_dhcp4_port` (8001) and DHCPv6 on `kea_ha_dhcp6_port` (8002). firewalld accepts those ports only from the addresses in `kea_ha_peers`, through rich rules. Set `kea_firewalld_ha_restrict_to_peers: false` to open them to the whole zone.
- If you set `kea_ha_dedicated_listener: false`, peers talk through kea-ctrl-agent instead, so the role keeps running it even on Kea 3.x. `kea_api_host` must then be an address the peers can reach.
- In `load-balancing` mode, split each pool between the servers with the `HA_<server-name>` classes, for example `client-class: HA_kea1`. See the Kea ARM, "Load-Balancing Configuration".
- Lease updates between peers carry MAC addresses and host names, so turn on HTTPS. Each node needs a certificate signed by a CA all peers trust, with the node's IP address as a subjectAltName and both `serverAuth` and `clientAuth` extended key usage. The node uses it for its own listener and for its connections to the partner. With `kea_ha_tls_require_client_certs` (the default), the listener refuses any peer without such a certificate:
  ```yaml
  kea_ha_tls_enabled: true
  kea_ha_tls_ca_content: "{{ vault_ca }}"
  ssl_certificates:                                     # see "TLS certificates"
    - name: "{{ ansible_facts['fqdn'] }}"               # this node's certificate
      certificate:
        content: "{{ vault_kea_ha_cert }}"
      key:
        content: "{{ vault_kea_ha_key }}"
  ```
  The files default to the API's (`kea_api_tls_*_file`), so one certificate can serve both. Without a dedicated listener, peers connect to kea-ctrl-agent, so `kea_ha_tls_enabled` must then equal `kea_api_tls_enabled`.
- `kea_ha_basic_auth_user` and `kea_ha_basic_auth_password` make the HA client send credentials. Only kea-ctrl-agent checks them, which happens without a dedicated listener. The dedicated listener does not authenticate requests, so protect it with client certificates and the peer-only firewall rules above.
- Timers (`kea_ha_heartbeat_delay`, `kea_ha_max_response_delay`, `kea_ha_max_unacked_clients`, ...) map one to one to the HA hook parameters. Use `kea_ha_extra_parameters` for anything else.

When reservations live in a shared hosts database, every node sees changes made through the API at once. When reservations come from the inventory, the role writes the same configuration to every node.

Run plays against a cluster with `serial: 1`, so one node at a time changes (see [Operations](#operations)). The playbook below runs the HA pair one node at a time and lets the pair settle before moving on:

```yaml
- hosts: dhcp_servers
  become: true
  serial: 1
  roles:
    - ansible-role-kea_dhcp
  post_tasks:
    - name: Wait for HA to settle
      ansible.builtin.uri:
        url: http://127.0.0.1:8004/
        method: POST
        body_format: json
        body: { command: ha-heartbeat }
        url_username: admin
        url_password: "{{ vault_kea_admin_password }}"
        force_basic_auth: true
      register: hb
      until: hb.json[0].arguments.state | default('') in ['hot-standby', 'load-balancing', 'passive-backup']
      retries: 30
      delay: 5
```

## API and run-time reservations (phpIPAM and others)

Since Kea 2.7.2, each daemon can serve the REST API itself, and ISC has deprecated kea-ctrl-agent (it logs a deprecation warning at startup). `kea_api_mode` picks where the API lives:

| `kea_api_mode` | API endpoints | kea-ctrl-agent |
|---|---|---|
| `auto` (default) | On Kea 2.7.2+ (ISC's 3.x packages, AppStream on EL10): one port per daemon. On older Kea (EPEL on EL8/EL9): `:8000`. | Stopped and disabled on 2.7.2+. It keeps running on older Kea, and for HA without a dedicated listener. |
| `daemon` | One port per daemon. The role fails on Kea older than 2.7.2. | Stopped and disabled |
| `ctrl_agent` | `kea_api_host:kea_ctrl_agent_port` (`:8000`) for every service | Running |

`ctrl_agent` mode and HA without a dedicated listener need kea-ctrl-agent, which ISC deprecated
in 3.0 and removed from the 3.2 packages; on Kea 3.2 and newer the role fails with an
explanatory error instead of a missing package.

The daemons listen on `kea_api_host` (default `127.0.0.1`):

| Daemon | Port variable | Default |
|---|---|---|
| `kea-dhcp4` | `kea_api_dhcp4_port` | `8004` |
| `kea-dhcp6` | `kea_api_dhcp6_port` | `8006` |
| `kea-dhcp-ddns` | `kea_api_ddns_port` | `8053` |

Kea binds one address per HTTP listener, so the two wildcards differ. `0.0.0.0` is all IPv4 addresses and accepts IPv4 only; `'::'` is the IPv6 wildcard and, with the RHEL-default `net.ipv6.bindv6only = 0`, that socket takes IPv4 clients too (they appear as `::ffff:10.0.0.5`). So `kea_api_host: '::'` is the single-socket way to serve both families — check `ss -ltn 'sport = :8004'` shows `[::]:8004`, since a hardened host with `bindv6only = 1` binds IPv6 only, and on older Kea the Control Agent's IPv6 is worth verifying the same way. Either wildcard counts as network-reachable: `kea_api_users` is required and firewalld opens the API ports to the zone, so HTTPS and TLS client certificates (`kea_api_tls_cert_required`) are the natural pairing. The role's own API calls and the phpIPAM sync's default URLs use the loopback instead: `127.0.0.1` for `0.0.0.0`, `[::1]` for `'::'`.

Authentication, TLS and the firewall rules are the same in every mode. A daemon accepts and ignores the `service` parameter, so a client that sends `"service": ["dhcp4"]` only needs its URL changed when moving off kea-ctrl-agent. Each daemon still has its local UNIX control socket too. By default the role loads the `lease_cmds`, `host_cmds` and `stat_cmds` hooks.

```yaml
kea_api_host: 10.0.0.11
kea_api_users:
  - { user: admin, password: "{{ vault_kea_admin_password }}" }
  - { user: phpipam, password: "{{ vault_kea_phpipam_password }}" }
kea_api_tls_enabled: true          # optional: HTTPS
kea_api_tls_ca_content: "{{ vault_ca }}"
ssl_certificates:                  # see "TLS certificates"
  - name: kea1.example.com
    certificate:
      content: |
        -----BEGIN CERTIFICATE-----
        ...
        -----END CERTIFICATE-----
    key:
      content: !vault |
        $ANSIBLE_VAULT;1.1;AES256
        ...

# Reservations added through the API are stored in a hosts database.
kea_hosts_database:
  type: mysql                # or postgresql
  name: kea
  host: db.example.com
  user: kea
  password: "{{ vault_kea_db_password }}"
kea_db_init: true            # run kea-admin db-init / db-upgrade once
```

API passwords are written to files in `/etc/kea` (mode 0640) and referenced with `password-file`, so they never appear in the Kea configuration. Database passwords (`kea_hosts_database.password`, SQL lease databases) and TSIG secrets are written into the configuration files, which are mode 0640 and owned by root and the Kea group.

When `kea_api_host` is not a loopback address, the role requires `kea_api_users`. Anyone who can reach an unauthenticated API can reconfigure or stop Kea. If a firewall or VPN already guards the port, set `kea_api_allow_unauthenticated: true`.

With `kea_api_tls_cert_required: true`, clients must also present a certificate signed by `kea_api_tls_ca_file`.

### TLS certificates

Certificates and keys for the API and HA come from `ssl_certificates`, the list the Apache, phpIPAM and MariaDB roles also read, so one inventory variable can serve every role on a host.

- The API uses `kea_api_tls_certificate` if you set it, then the entry named after the host's FQDN, then the first entry. HA uses `kea_ha_tls_certificate`, which defaults to the API's choice. If HA uses a different entry, also set `kea_ha_tls_cert_file` and `kea_ha_tls_key_file`.
- Only entries in use are written, as `/etc/kea/tls/<name>.crt` (0644) and `<name>.key` (`root:kea` 0640). `kea_api_tls_cert_file`, `kea_api_tls_key_file` and the HA paths link to them.
- Put any intermediate certificates in `certificate.content`, after the server certificate. `ssl_certificates` has no CA field, so CAs stay in `kea_api_tls_ca_content` and `kea_ha_tls_ca_content`. Identical API/HA CA entries are deduplicated; if both listeners name the same CA file with different contents, the role stops and asks for a distinct `kea_ha_tls_ca_file`.
- Encrypt each key with Ansible Vault (`ansible-vault encrypt_string --stdin-name content < server.key`). Before writing anything, the role checks that each certificate and key are valid PEM, the key has no passphrase, the key belongs to the certificate, and the certificate hasn't expired. If a check fails, the run stops with the existing files and running Kea untouched. Keys stay out of the output, including with `-vvv` and `--diff`.
- If the list is empty, the role writes no certificates and expects something else to put the files at those paths.

`reservation-add` and `reservation-del` need a hosts database. Reservations written in the configuration file are read-only through the API.

Example call from any application:

```bash
curl -su phpipam:secret -H 'Content-Type: application/json' http://10.0.0.11:8004/ -d '{
  "command": "reservation-add",
  "arguments": {"reservation": {"subnet-id": 1, "hw-address": "aa:bb:cc:dd:ee:10",
                                "ip-address": "10.0.10.20", "hostname": "lab-host"}}}'
```

### phpIPAM sync

phpIPAM has no built-in push to Kea, so the role can install a small sync service, `/usr/local/libexec/kea-phpipam-sync`, that runs on a systemd timer. It reads every address that has a MAC in the mapped phpIPAM subnets and reconciles them with Kea reservations through `reservation-get-page`, `reservation-add` and `reservation-del`. Turn it on for one node only. With a shared hosts database, the whole cluster gets the changes.

```yaml
# host_vars/kea1.yml
kea_phpipam_sync_enabled: true
kea_phpipam_url: https://ipam.example.com
kea_phpipam_app_id: kea                    # API app with "App code" security
kea_phpipam_token: "{{ vault_phpipam_token }}"
kea_phpipam_subnet_map:
  - { phpipam_subnet_id: 7, kea_subnet_id: 1, family: 4 }
  - { phpipam_subnet_id: 9, kea_subnet_id: 1, family: 6 }
kea_phpipam_sync_interval: 5min
```

The sync uses the dhcp4 and dhcp6 API URLs that match `kea_api_mode`. Set `kea_phpipam_api_urls` (`{dhcp4: …, dhcp6: …}`) to point it somewhere else. It authenticates to the Kea API with the first entry of `kea_api_users`; set `kea_phpipam_api_user` and `kea_phpipam_api_password` to use a different one.

- **TLS.** With `kea_api_tls_enabled`, the sync checks Kea's certificate against `kea_api_tls_ca_file` (`kea_phpipam_api_ca_file`). When the API requires client certificates, it presents the server's own certificate (`kea_phpipam_api_cert_file` / `_key_file`), which then needs the `clientAuth` extended key usage. phpIPAM's certificate is checked separately (`kea_phpipam_verify_tls`, `kea_phpipam_ca_file`).
- **Deletions.** With `kea_phpipam_delete_missing` (the default), reservations whose address is gone from phpIPAM are removed. Three guards stop a phpIPAM fault from wiping Kea:
  - A subnet that phpIPAM does not know is an error, not an empty list.
  - If phpIPAM returns no addresses at all for a subnet, the sync refuses to remove every reservation in it, unless `kea_phpipam_allow_empty_source: true`.
  - `kea_phpipam_max_deletes` caps all removals per subnet and run, including reservations deleted and re-added because an address or hostname changed.

  DHCPv6 addresses belonging to one MAC are combined into one reservation's `ip-addresses` list. Conflicting duplicate records in Kea, and multiple different IPv4 addresses for one MAC (which DHCPv4 cannot represent in one reservation), are errors rather than silent last-one-wins updates. A non-advancing or inconsistent API pagination response also fails the run instead of reconciling a partial list.

  A refused subnet is logged, makes the run fail (visible with `systemctl status kea-phpipam-sync`), and leaves Kea unchanged.

Run it by hand as root with `/usr/local/libexec/kea-phpipam-sync --dry-run -v`.

## Performance tuning

| Variable | Default | Purpose |
|---|---|---|
| `kea_multi_threading_enabled` | `true` | Packet processing on a thread pool. |
| `kea_dhcp{4,6}_thread_pool_size` / `_packet_queue_size` | `null` | `null` uses ISC's recommended sizes for the lease backend (memfile 4/28 v4, MySQL 12/792, PostgreSQL 8/88 ...). |
| `kea_cache_threshold` | `0.25` | Reuse a lease on renew without a backend write. |
| `kea_dhcp{4,6}_host_reservation_identifiers` | `[hw-address, client-id]` / `[hw-address, duid]` | Fewer identifiers mean fewer lookups. |
| `kea_reservations_global` / `_in_subnet` / `_out_of_pool` | `false` / `true` / `false` | Turn off lookups you don't need. `kea_dhcp4_reservations` / `kea_dhcp6_reservations` need global lookups, and the role fails if they are off. `out_of_pool: true` is faster when every reservation is outside the pools. |
| `kea_dhcp4_socket_type` | `raw` | `udp` is faster when every client is relayed. |
| `kea_dhcp4_lease_database.lfc-interval` | `3600` | Lease file cleanup interval for memfile. |
| `kea_sysctl_settings` | larger `rmem`/`wmem`, `netdev_max_backlog` | Absorbs bursts after an outage. Written to `/etc/sysctl.d/90-kea.conf`. |
| `kea_systemd_limit_nofile` | `65536` | Applied with a systemd drop-in, along with restart on failure. |

## PXE boot

```yaml
kea_pxe_enabled: true
kea_pxe_next_server: 10.0.0.20              # TFTP server
kea_pxe_v4_architectures:                   # defaults shown in defaults/main.yml
  - { name: PXE_BIOS, arch: "0x0000", boot_file: pxelinux.0 }
  - { name: PXE_UEFI_X64, arch: "0x0007", boot_file: shimx64.efi }
  - { name: PXE_UEFI_BC, arch: "0x0009", boot_file: shimx64.efi }
  - { name: PXE_UEFI_ARM64, arch: "0x000b", boot_file: shimaa64.efi }
kea_pxe_http_boot_url_x64: http://10.0.0.20/EFI/BOOT/BOOTX64.EFI   # UEFI HTTP boot
kea_pxe_ipxe_script_url: http://10.0.0.20/boot.ipxe                # iPXE chainload
kea_pxe_v6_architectures:
  - { name: PXE6_UEFI_X64, arch: "0x0007", url: "tftp://[2001:db8::20]/shimx64.efi" }
```

Each architecture becomes a client class matched on option 93 (DHCPv4) or option 61 (DHCPv6). When an iPXE script URL is set, clients that identify as iPXE (user class, option 77) get the script, and the firmware classes skip them. HTTP boot clients also get `vendor-class-identifier: HTTPClient`, which UEFI requires. To restrict network boot to some subnets, set `kea_pxe_enabled: false` and add classes yourself in `kea_dhcp4_client_classes`, using `only-in-additional-list` / `evaluate-additional-classes` on the subnet (Kea 2.7.4 and newer; on EPEL's Kea 1.8/2.6 these are still `only-if-required` / `require-client-classes`).

## Dynamic DNS with Microsoft DNS

Windows clients send their name in the FQDN option (81 for v4, 39 for v6). Kea then asks `kea-dhcp-ddns` to update the A/AAAA and PTR records. The defaults follow Windows DHCP's "Always dynamically update DNS records" setting: the server updates both records for the client, and Kea removes them when the lease expires. Domain-joined Windows PCs also register themselves, so decide who owns their names: see [Windows clients](#windows-clients-that-register-themselves).

```yaml
kea_ddns_enabled: true
kea_ddns_qualifying_suffix: corp.example.com.
kea_ddns_dns_servers:
  - { ip-address: 10.0.0.53 }
  - { ip-address: 10.0.0.54 }
kea_ddns_forward_domains: [{ name: corp.example.com. }]
kea_ddns_reverse_domains: [{ name: 10.0.10.in-addr.arpa. }]
# Set this when taking over records created by Windows DHCP or by clients:
# kea_ddns_conflict_resolution_mode: no-check-without-dhcid
```

`kea_ddns_qualifying_suffix` completes short and generated names. Every subnet that sends updates needs one, here or as `ddns-qualifying-suffix` on the subnet or shared network, because a name without a domain matches no forward zone and Kea drops the whole update. The role fails when it is missing.

**Who may update a name** is set by `kea_ddns_conflict_resolution_mode`:

| Mode | Kea may update a name when | Use it for |
|---|---|---|
| `check-exists-with-dhcid` (default) | it is new, or has a DHCID record from any client | dual-stack hosts, and laptops that move between wired and Wi-Fi |
| `check-with-dhcid` | it is new, or has this client's own DHCID record | networks with untrusted clients |
| `no-check-without-dhcid`, `no-check-with-dhcid` | always | taking over existing records |

A client usually has a different ID for IPv4 and IPv6 and for each adapter, so `check-with-dhcid` refuses the second record for the same name. The default allows it and still protects static records, which have no DHCID. The price is that any DHCP client can take over another client's name by sending it. On guest or other untrusted subnets, set `ddns-conflict-resolution-mode: check-with-dhcid`, or keep them out of DNS with `ddns-send-updates: false`. Kea before 2.5.0 has only an on/off switch, where both check modes behave like `check-with-dhcid`.

**Lost updates.** Kea sends each update once. If `kea-dhcp-ddns` or the DNS server is down, it is lost. `kea_ddns_update_on_renew: true` (the default) sends it again at the next renewal, which also keeps records fresh where Windows DNS scavenging is on. It costs one DNS update per renewal; turn it off on very large networks without scavenging.

For DHCPv6 clients (with `kea_dhcp6_enabled: true`), the same forward zone gets AAAA records. Add an `ip6.arpa` zone for the PTRs, which is required as soon as you list any reverse zone; its name is the prefix's nibbles in reverse order. The DNS servers can be reached over IPv6 as well:

```yaml
kea_ddns_dns_servers:
  - { ip-address: 10.0.0.53 }
  - { ip-address: "2001:db8:10::53" }
kea_ddns_reverse_domains:
  - { name: 10.0.10.in-addr.arpa. }
  - { name: 0.1.0.0.8.b.d.0.1.0.0.2.ip6.arpa. }   # 2001:db8:10::/48
  # A zone can name its own servers instead of using kea_ddns_dns_servers:
  - name: 0.0.0.0.0.2.0.0.8.b.d.0.1.0.0.2.ip6.arpa.   # 2001:db8:20::/64
    dns-servers:
      - { ip-address: "2001:db8:10::54" }
```

Quote IPv6 addresses in YAML. Unquoted, an all-digit address such as `2001:0:0:0:0:0:0:53` is read as a base-60 number, and one ending in `::` breaks a `{ }` mapping.

The reverse zones must together cover the whole subnet you serve: Kea matches each update to the reverse zone whose prefix covers the address, and writes the PTR at the address's full depth inside that zone. A `/48` zone entry therefore covers every `/64` (and any smaller prefix) within it — one entry is enough, no matter how many subnets you serve from the zone. A subnet wider than a single reverse-zone boundary is supported too, as long as the configured zones together span it completely: a `10.10.0.0/23` subnet, for example, is covered by both `0.10.10.in-addr.arpa.` and `1.10.10.in-addr.arpa.`, or by the single containing `10.in-addr.arpa.` / `10.10.in-addr.arpa.` zone, while either `/24` zone alone leaves half of it uncovered. Once any reverse zone is listed, Kea drops the whole update for an address outside all of them, so the A or AAAA record is lost along with the PTR. This applies across families: with only `in-addr.arpa` zones, no DHCPv6 client gets an AAAA record. The role fails at deploy time instead of letting the updates go nowhere, so check the zone names' prefixes against your `kea_dhcp4_subnets` / `kea_dhcp6_subnets` (2620:11d:3001:5000::/64 lives in the 2620:11d:3001::/48 zone `1.0.0.3.d.1.1.0.0.2.6.2.ip6.arpa.`, not in `3.0.0.3.d.1.1.0.0.2.6.2.ip6.arpa.`, which is 2620:11d:3003::/48). Subnets with `ddns-send-updates: false` are skipped by this check.

**Zones set to "Nonsecure and secure"** work as shown above.

**Zones set to "Secure only"**, the AD-integrated default, need GSS-TSIG:

1. Create an AD service account, for example `kea-ddns`. An ordinary domain user is enough: by default, any authenticated account may create records in a secure zone, and it then owns them. To change records that other accounts own, grant it rights in the zone's ACL. Do not add it to `DnsUpdateProxy`: records created by that group's members are left unsecured, so any other account can take them over.
2. Export a keytab on a domain controller:
   ```powershell
   ktpass -princ kea-ddns@CORP.EXAMPLE.COM -mapuser CORP\kea-ddns -pass * `
          -crypto AES256-SHA1 -ptype KRB5_NT_PRINCIPAL -out kea-ddns.keytab
   ```
3. Configure the role:
   ```yaml
   kea_ddns_gss_tsig_enabled: true
   # Every DC hosts its own DNS/<fqdn> SPN, so give each server its own
   # principal; the global one is only a fallback for entries without one.
   kea_ddns_gss_tsig_server_principal: DNS/dc1.corp.example.com@CORP.EXAMPLE.COM
   kea_ddns_gss_tsig_client_principal: kea-ddns@CORP.EXAMPLE.COM
   kea_ddns_gss_tsig_keytab_b64: "{{ vault_kea_ddns_keytab_b64 }}"   # base64 of the keytab
   kea_ddns_gss_tsig_servers:
     - { id: dc1, ip-address: 10.0.0.53, server-principal: DNS/dc1.corp.example.com@CORP.EXAMPLE.COM }
     - { id: dc2, ip-address: 10.0.0.54, server-principal: DNS/dc2.corp.example.com@CORP.EXAMPLE.COM }
     # or over IPv6:
     # - { id: dc1-v6, ip-address: "2001:db8:10::53", server-principal: DNS/dc1.corp.example.com@CORP.EXAMPLE.COM }
   kea_krb5_manage: true
   kea_krb5_realm: CORP.EXAMPLE.COM
   kea_krb5_kdcs: [dc1.corp.example.com, dc2.corp.example.com]
   ```

   The hook negotiates GSS anti-replay on the GSS-TSIG session by default
   (ISC's default). The ISC ARM reports Microsoft DNS misbehaving with it, and
   the anti-replay and sequence services add nothing for DNS update, which was
   designed for UDP, so the role renders `gss-replay-flag: false`
   (`kea_ddns_gss_tsig_gss_replay_flag`). Set it to `true` for strict
   GSS-TSIG conformance against non-Microsoft servers.

   Microsoft DNS also answers updates with a GSS signature that strict
   direction verification rejects (invalid MIC, "Packet was replayed in wrong
   direction"), so the hook reports `DHCP_DDNS_*_RESP_CORRUPT` instead of the
   server's real verdict. Kea 3.2 added a global `ignore-bad-direction`
   parameter for exactly this, and the role renders
   `ignore-bad-direction: true` (`kea_ddns_gss_tsig_ignore_bad_direction`).
   Trade-off: a response that fails verification in that one class is accepted
   as valid, so a spoofed response in the same class would be trusted. Kea
   before 3.2 has no such parameter and the role leaves it out. Set the
   variable to `false` on Kea 3.2+ only where strict verification against
   non-Microsoft servers matters.

   AD tickets obtained from the keytab expire (Active Directory's default max
   lifetime is 10h), and the hook's `gss_acquire_cred` does not fall back to
   the keytab when the credential cache is empty or expired: it needs a live
   TGT in the cache. Without one, every update fails until someone runs
   `kinit` as the Kea user. The role therefore installs
   `kea-ddns-kinit.timer`, which runs `kinit -k -t <keytab> <client principal>`
   as the Kea user every hour (`kea_ddns_gss_tsig_kinit_interval`; off with
   `kea_ddns_gss_tsig_kinit_timer_enabled: false`, e.g. when something else
   keeps the cache fresh). The unit sets `KRB5CCNAME` to
   `kea_ddns_gss_tsig_credentials_cache`, so the renewal lands in the cache
   the hook reads. Check it with `systemctl list-timers
   kea-ddns-kinit.timer` and
   `sudo -u <kea user> KRB5CCNAME=FILE:<kea_lib_dir>/kea-ddns.ccache klist -e`
   (a plain `klist -e` shows the default cache, not the hook's). The unit grants write access to the cache's parent directory (or shared `/tmp`) despite `ProtectSystem=strict`, and does not private-mount `/tmp` when the daemon needs to share it. The timer runs only when DDNS and GSS-TSIG are both enabled. Each DNS server can have its own `server-principal` and `client-principal`; global values are optional fallbacks, while an active kinit timer uses an explicit `kea_ddns_gss_tsig_kinit_principal`, the global client-principal fallback, or one common per-server client principal; different per-server client principals require an explicit kinit principal.

   One Microsoft DNS refusal is not fixable from the Kea side: a zone that
   accepts secure updates still refuses an update that adds a record to a name
   already carrying records owned by another principal — typically the host's
   own computer account, which registers its A/AAAA records itself. The
   service account can delete those records but not add alongside them. Pick
   one owner per name, as described in the next section. The DNS server's debug
   log states the refusal reason verbatim when in doubt.

Classic TSIG keys (`kea_ddns_tsig_keys`) are supported for BIND-style servers. Windows DNS does not support them.

### Windows clients that register themselves

By default, Windows PCs register their own A, AAAA and PTR records even when the DHCP server does so too, and they overwrite records that are already there. In a "Secure only" zone the first to register a name owns it and the other is refused. Pick one owner:

- **The PCs (recommended for domain members).** They keep their records current themselves, under their own computer accounts. Turn Kea's updates off for their subnets and let it register phones, printers and Linux hosts:
  ```yaml
  kea_dhcp4_subnets:
    - id: 10
      subnet: 10.0.10.0/24
      ddns-send-updates: false      # domain PCs register themselves
  ```
  Linux hosts and other devices in those subnets then get no record from Kea either.
- **Kea.** Stop the PCs from registering with the Group Policy setting *Computer Configuration > Administrative Templates > Network > DNS Client > Dynamic update* set to *Disabled*. Records the PCs already own stay theirs, so delete them, or grant the Kea account rights to them, before Kea can take over.

### Clients that send no hostname (IP phones, printers, IoT)

Windows DHCP can only register a name the client sends, so devices such as Cisco IP phones, which often send neither the Hostname option (12, DHCPv4 only) nor the Client FQDN option (81 in DHCPv4, 39 in DHCPv6), never appear in DNS. Kea has two ways to name them, and both work for IPv6 as well as IPv4.

**Generated names (the default).** With `kea_ddns_replace_client_name: when-not-present`, Kea makes up a name from the prefix and the leased address, so a phone at 10.0.20.15 is registered as `dhcp-10-0-20-15.corp.example.com`. The name follows the address, not the device. Change the prefix globally, or per subnet for a voice VLAN:

```yaml
kea_ddns_replace_client_name: when-not-present   # never | always | when-present | when-not-present
kea_ddns_generated_prefix: dhcp
kea_dhcp4_subnets:
  - id: 20
    subnet: 10.0.20.0/24                          # voice VLAN
    pools: [{ pool: 10.0.20.100 - 10.0.20.250 }]
    ddns-generated-prefix: phone                  # phone-10-0-20-15.voice.corp.example.com
    ddns-qualifying-suffix: voice.corp.example.com.
    # Or keep phones out of DNS entirely:
    # ddns-send-updates: false
```

DHCPv6 works the same way; the address text in the generated name is the leased IPv6 address hyphenated, each `:` becoming `-` and a `::` becoming `--`:

```yaml
kea_dhcp6_subnets:
  - id: 20
    subnet: "2001:db8:20::/64"                        # same voice VLAN
    pools: [{ pool: "2001:db8:20::1000 - 2001:db8:20::1fff" }]
    ddns-generated-prefix: phone
    ddns-qualifying-suffix: voice.corp.example.com.
    # phone-2001-db8-20--15.voice.corp.example.com
```

A reservation's `hostname` always wins over a generated name, so reserved devices keep a fixed name.

**Names built from the MAC address (`ddns_tuning` hook).** The `ddns_tuning` hook (open source from Kea 3.0, in ISC's packages) computes the hostname from an expression. This example names a phone that sends no hostname `SEP<MAC>`, the device name Cisco CUCM uses, and keeps the client's own name when it sends one:

```yaml
kea_dhcp4_extra_hooks:
  - library: "{{ kea_hooks_dir }}/libdhcp_ddns_tuning.so"
    parameters: {}          # no global expression: only subnets that set one are affected
kea_dhcp4_subnets:
  - id: 20
    subnet: 10.0.20.0/24
    pools: [{ pool: 10.0.20.100 - 10.0.20.250 }]
    ddns-qualifying-suffix: voice.corp.example.com.
    user-context:
      ddns-tuning:
        hostname-expr: "ifelse(option[12].exists, option[12].text, concat('SEP', ucase(hexstring(pkt4.mac, ''))))"
```

A phone with MAC `00:1e:7a:12:34:56` is registered as `SEP001E7A123456.voice.corp.example.com`. Notes:

- `ucase` makes the MAC part upper case, so the name matches the form CUCM shows. It needs Kea 2.5.2 or newer; drop it on older releases and the name is simply lower case. DNS names are case-insensitive either way, so lookups for `SEP001e7a123456` still match.
- The expression replaces the client's name for every client in the subnet. Without the `ifelse`, devices that do send a name are renamed too. A reservation's `hostname` still takes priority.
- `parameters.hostname-expr` sets a server-wide expression; a subnet's `user-context` overrides it. The same holds in DHCPv6, which has its own example below.
- `pkt4.mac` is the client hardware address as seen in the packet. Behind a DHCP relay it is still the client's MAC, not the relay's.

**The same name on DHCPv6.** A DHCPv6 packet carries no MAC at all, so there is no `pkt4.mac` counterpart. The client's identity is its DUID, which arrives as option 1, and on phones that DUID is derived from the MAC: DUID-LL and DUID-LLT both end with it. Taking the last six bytes therefore rebuilds the same name:

```yaml
kea_dhcp6_extra_hooks:
  - library: "{{ kea_hooks_dir }}/libdhcp_ddns_tuning.so"
    parameters: {}
kea_dhcp6_subnets:
  - id: 20
    subnet: "2001:db8:20::/64"
    pools: [{ pool: "2001:db8:20::1000 - 2001:db8:20::1fff" }]
    ddns-qualifying-suffix: voice.corp.example.com.
    user-context:
      ddns-tuning:
        hostname-expr: "ifelse(option[39].exists, '', concat('SEP', ucase(hexstring(substring(option[1].hex, -6, 6), ''))))"
```

The same phone, MAC `00:1e:7a:12:34:56`, now gets its A and AAAA records under one name: `SEP001E7A123456.voice.corp.example.com`. That relies on the default `kea_ddns_conflict_resolution_mode: check-exists-with-dhcid`; with `check-with-dhcid`, or on Kea before 2.5.0, the second record is refused unless the phone sends the same ID over both protocols. Everything noted above applies here too, with two additions. A client that sends its own name (option 39) keeps it, because the hook leaves the name alone when the expression returns an empty string; do not use `option[39].text` here, which is Kea's description of the whole option (`type=39(CLIENT_FQDN), flags: ...`), not the name. And DUIDs that do not embed a MAC (DUID-EN, randomized DUIDs) still get a stable name, but it will not match the device's IPv4 name, so check the DUID types your phones send if they must match.

**Cisco phone options.** Option 150 (the CUCM TFTP server list) is not a standard option, so define it once and send it on the voice subnet. Option 66 (`tftp-server-name`) is the fallback some models use:

```yaml
kea_dhcp4_option_def:
  - { name: cisco-tftp, code: 150, type: ipv4-address, array: true, space: dhcp4 }
kea_dhcp4_subnets:
  - id: 20
    subnet: 10.0.20.0/24
    option-data:
      - { name: routers, data: 10.0.20.1 }
      - { name: cisco-tftp, data: "10.0.0.10, 10.0.0.11" }
      - { name: tftp-server-name, data: 10.0.0.10 }
```

DHCPv6 has no option 150, and Kea's DHCPv6 server has no built-in TFTP option (its standard `tftp-servers` is a DOCSIS sub-option for cable modems, and `bootfile-url` (59) is for netboot clients, not phones). Cisco phones look for the TFTP server list in the *TFTP Server Addresses* sub-option (type 1) inside the Vendor-Specific Information option (option 17, enterprise number 9 = Cisco), the way CUCM recommends for IPv6, so define the sub-option once in Kea's `vendor-9` space and send it with the outer vendor option on the voice subnet:

```yaml
kea_dhcp6_option_def:
  - { name: cisco-tftp, code: 1, type: ipv6-address, array: true, space: vendor-9 }
kea_dhcp6_subnets:
  - id: 20
    subnet: "2001:db8:20::/64"                        # the same voice VLAN as above
    option-data:
      - { name: cisco-tftp, space: vendor-9, data: "2001:db8::10, 2001:db8::11", always-send: true }
      - { name: vendor-opts, data: "9", always-send: true }   # option 17, carrying enterprise 9
```

Keep `always-send: true` on both entries. On the `cisco-tftp` sub-option it is required: a client can only request option 17 as a whole, and for vendors other than CableLabs (4491) Kea adds only the sub-options marked `always-send`, so without it a phone that requests option 17 gets an empty enterprise-9 option and no TFTP servers. On `vendor-opts` it covers models that do not list option 17 in their Option Request Option. The `9` is Cisco's enterprise number, not an option code: DHCPv6 option 9 is `relay-msg`, which relays use and which must not be configured. A CUCM-registered phone learns everything else from the configuration file it fetches over TFTP, so `dns-servers`, `sntp-servers` and the search list cover the rest; a SIP phone without CUCM can instead point at its call servers with the standard `sip-server-addr` (22) / `sip-server-dns` (21) options.

Phones learn the voice VLAN from CDP or LLDP on the switch, not from DHCP, so a separate voice subnet keeps these options, the DNS suffix and longer lease times to phones only.

### Cisco wireless access points and their clients

A lightweight Cisco access point finds its wireless controller (WLC) from DHCP when the two are on different subnets. In DHCPv4 it expects option 43 in Cisco's own format: sub-option 241 (`0xf1`) with the controllers' management addresses. Option 43 means something different to every vendor, so send it only to access points, which identify themselves in option 60 as `Cisco AP ...`. DHCPv6 has a standard option for this, `capwap-ac-v6` (52):

```yaml
kea_dhcp4_option_def:                        # one list: add it to any phone options
  - { name: wlc, code: 241, type: ipv4-address, array: true, space: cisco-ap }
kea_dhcp4_client_classes:
  - name: cisco-ap
    test: "substring(option[60].hex, 0, 8) == 'Cisco AP'"
    option-def:
      - { name: vendor-encapsulated-options, code: 43, type: empty, encapsulate: cisco-ap }
    option-data:
      - { name: wlc, space: cisco-ap, data: "10.0.0.30, 10.0.0.31" }
      - { name: vendor-encapsulated-options }
kea_dhcp6_subnets:
  - id: 30
    subnet: "2001:db8:30::/64"                 # access point management VLAN
    option-data:
      - { name: capwap-ac-v6, data: "2001:db8::30, 2001:db8::31", always-send: true }
```

With two controllers the access point receives `f1 08 0a 00 00 1e 0a 00 00 1f`: the sub-option, its length (4 bytes per controller) and the addresses. Compare that with a packet capture if an access point does not join.

Wireless clients need no special options, but they move between subnets and often ask for an address from the previous one. Where Kea is the only DHCP server, set `authoritative: true` on those subnets so that it refuses at once and the client starts over, instead of waiting for a timeout. See [Authoritative mode](#authoritative-mode).

## Firewall

When firewalld is running (`kea_firewalld_manage`, zone `kea_firewalld_zone`):

- The `dhcp` and `dhcpv6` services are allowed for the enabled families.
- The API ports are opened to the zone when `kea_api_host` is not a loopback address (`kea_firewalld_open_api`).
- HA ports accept only the peers' addresses, through rich rules (`kea_firewalld_ha_restrict_to_peers`).
- With `kea_firewalld_remove_stale` (the default), the role also removes what it no longer needs. Examples are kea-ctrl-agent's port after the API moves to the daemons, an old API port, the rule for a former HA peer, and `dhcp`/`dhcpv6` after the corresponding DHCP family is disabled. It leaves a port alone if another service is now listening on it.

## SELinux, fapolicyd and FIPS

**SELinux.** When SELinux is enabled, the role works with it and never changes the mode. Turn this off with `kea_selinux_manage: false`.

- RHEL's targeted policy (8, 9 and 10) has no Kea module. Kea's binaries are labelled `bin_t`, and Kea runs as `unconfined_service_t`, which may bind any port. So by default the role labels no ports, and changes no existing port types. 8000 (`soundd_port_t`) and 8002 (`xen_port_t`), for example, stay as they are.
- If a Kea policy module is loaded, so Kea runs in its own domain, the role labels the API and HA ports with that policy's `kea*_port_t` type. Set `kea_selinux_port_type` to choose the type, or to label ports in any case.
- It runs `restorecon` on `/etc/kea`, `/var/lib/kea` and `/var/log/kea`. If you move those directories with `kea_config_dir`, `kea_lib_dir` or `kea_log_dir`, the role adds `semanage fcontext -e` equivalence rules first, so the new paths get the same labels.
- It labels the GSS-TSIG keytab `krb5_keytab_t`.
- You can set booleans (`kea_selinux_booleans`) and extra file contexts (`kea_selinux_fcontexts`).
- For troubleshooting only, and only with a Kea policy module, `kea_selinux_permissive_domain: true` puts just the Kea domain (`kea_selinux_domain`, default `kea_t`) in permissive mode. Collect denials with `ausearch -m AVC -c kea`, build a local module, then turn it back off. Without a module the role refuses this setting, since SELinux doesn't restrict Kea in the first place.

**fapolicyd.** fapolicyd already trusts everything installed by RPM, which covers Kea, its hooks and Python. When fapolicyd is present, the role writes `/etc/fapolicyd/trust.d/kea-dhcp` with the path, size and SHA-256 of every file it deploys outside RPM, then runs `fapolicyd-cli --update`. That covers the phpIPAM sync script, plus anything you list in `kea_fapolicyd_trusted_files` (for example custom hook libraries). Because the role recomputes the hashes on every run, updated files stay trusted.

**FIPS.** The role does not switch FIPS mode on, because that needs `fips-mode-setup` or a FIPS install, and a reboot. What it does on FIPS hosts:

- `kea_fips_required: true` fails the play when the host is not in FIPS mode.
- In FIPS mode, TSIG keys must use HMAC-SHA256 or stronger. The role rejects HMAC-MD5, which is also what Kea uses when a key has no algorithm.
- Active Directory Kerberos only offers AES-SHA1 encryption types, and the default FIPS policy on RHEL 9 and later rejects them. To use GSS-TSIG against Windows DNS on such a host, set `kea_crypto_policy: "FIPS:AD-SUPPORT"` and reboot. The role warns when this applies.
- Kea, its TLS (API, HA, databases) and the phpIPAM sync all use the system OpenSSL, so they follow the system FIPS policy. Use RSA keys of 2048 bits or more, or ECDSA P-256/P-384, for the API certificates.

## Operations

**Configuration changes.** Configuration, password-file and HA changes reload the daemons. A reload sends SIGHUP through the units' `ExecReload`. Kea re-reads its files, keeps its in-memory leases, and HA keeps its state. Package upgrades, systemd drop-in changes, SELinux port changes and new certificates restart the affected daemons. In a cluster a restart makes HA resync with the partner, so:

- Run plays with `serial: 1`, and wait for `ha-heartbeat` to report the normal state before the next node (see the example under [High availability](#high-availability)).
- DHCP configuration changes normally reload `kea-dhcp4` and `kea-dhcp6`, preserving leases and HA state. `kea-dhcp-ddns` intentionally restarts instead: its GSS-TSIG hook consumes `client-keytab` and `credentials-cache` in `configure()` at process start, and a SIGHUP reload can leave the hook using stale credential setup. DNS updates sent during the restart are lost, because the DHCP servers do not retry them; with `kea_ddns_update_on_renew` (the default) Kea sends them again at the next renewal.
- With `kea_package_state: latest`, upgrade one node at a time, and read ISC's release notes first. HA peers should run the same Kea version except during the upgrade.

**Health checks.** These commands go to a daemon's API (`:8004` for DHCPv4), or to kea-ctrl-agent with `"service": ["dhcp4"]`:

| Command | Answers |
|---|---|
| `status-get` | uptime, reload time, multi-threading and HA state |
| `ha-heartbeat` | HA state (`hot-standby`, `load-balancing`, `partner-down`, ...) |
| `statistic-get-all` / `stat-lease4-get` | packet counters and per-subnet lease use (`stat_cmds`) |
| `config-get` | the running configuration (Kea masks passwords) |

**Backups.**
- With memfile, leases live in `kea_lib_dir` (`kea-leases4.csv`, `kea-leases6.csv`, plus `.2` files while lease file cleanup runs every `lfc-interval`). Back up that directory, or rely on the HA partner, which holds a full copy.
- Back up SQL lease and hosts databases with the database's own tools.
- The configuration is generated by the role, so the inventory is its backup.

**Troubleshooting.**
- `kea-dhcp4 -t /etc/kea/kea-dhcp4.conf` checks a configuration. The role runs the same check before installing one.
- Logs are in `kea_log_dir`. Raise one area with an extra logger, for example `kea-dhcp4.packets` at DEBUG level 55, rather than the whole daemon.
- If no DHCPv4 offers go out for directly connected clients, check `kea_dhcp4_interfaces` and that `kea_dhcp4_socket_type` is `raw`.
- If HA stays in `waiting` or `communications-interrupted`, test the peer URL from each node: `curl --cacert … --cert … --key … https://<peer>:8001/`. Check the firewall rich rules (`firewall-cmd --list-rich-rules`) and the certificates' IP subjectAltNames.

## Logging

| Variable | Default |
|---|---|
| `kea_log_output` | `file`: `/var/log/kea/kea-dhcp4.log`, `kea-dhcp6.log`, `kea-dhcp-ddns.log`, and `kea-ctrl-agent.log` when it runs. Also `syslog`, `stdout` or `stderr`. |
| `kea_log_severity` / `kea_log_debuglevel` | `INFO` / `0` |
| `kea_log_maxsize` / `kea_log_maxver` | 10 MiB / 8 files. Kea rotates the files itself. |
| `kea_log_pattern` | empty, which uses Kea's default pattern (best for log shippers) |
| `kea_dhcp4_extra_loggers` (and v6, ddns, ctrl_agent) | extra child loggers, e.g. `kea-dhcp4.packets` at DEBUG |
| `kea_dhcp4_loggers` (and v6, ...) | complete override of the loggers list |
| `kea_legal_log_enabled` | forensic lease log in `/var/log/kea/kea-legal{4,6}.*.txt` |

## Variables

All variables, with comments, are in [`defaults/main.yml`](defaults/main.yml). The main switches:

| Variable | Default |
|---|---|
| `kea_dhcp4_enabled` / `kea_dhcp6_enabled` | `true` / `false` |
| `kea_dhcp4_interfaces` / `kea_dhcp6_interfaces` | `[]`, required once a family has subnets |
| `kea_dhcp4_authoritative` | `false` (see [Authoritative mode](#authoritative-mode)) |
| `kea_ddns_enabled` | `false` |
| `kea_api_enabled` | `true` |
| `kea_api_mode` | `auto` (see [API](#api-and-run-time-reservations-phpipam-and-others)) |
| `kea_api_host` / `kea_api_users` | `127.0.0.1` / `[]` (users are required for a non-loopback host) |
| `kea_api_tls_enabled` / `kea_ha_tls_enabled` | `false` / `false` |
| `ssl_certificates` | `[]` (see [TLS certificates](#tls-certificates)) |
| `kea_ha_enabled` | `false` |
| `kea_pxe_enabled` | `false` |
| `kea_ping_check_enabled` | `false` |
| `kea_phpipam_sync_enabled` | `false` |
| `kea_firewalld_manage` / `kea_selinux_manage` / `kea_fapolicyd_manage` | `true` / `true` / `true` |
| `kea_fips_required` | `false` |
| `kea_validate_config` | `true` |
| `kea_port_check` | `true` |

Tags: `kea_assert`, `kea_install`, `kea_ports`, `kea_tuning`, `kea_database`, `kea_config`, `kea_security` (`kea_selinux`, `kea_fips`, `kea_fapolicyd`), `kea_firewall`, `kea_service`, `kea_phpipam`. Later tasks rely on facts that `kea_install` sets, such as the detected Kea version and API mode, so include it when you limit a run with tags.

See [CHANGELOG.md](CHANGELOG.md) for changes that need action when upgrading the role.

## Testing

Tests run on the Proxmox test lab through `/root/labnet/mlab`. The `default` scenario converges
two real KVM VMs cloned from the lab's fleet onto its isolated labnet network — EL9 and EL10 side
by side, SELinux enforcing and firewalld managed when present — and covers DHCPv4/v6, DDNS, PXE,
the control API, run-time reservations, logging, kernel sysctl tuning and the port check. It
converges a second time to prove idempotence before `verify.yml` checks every daemon, the API
answers, the configuration, the sysctl tuning file and the fapolicyd trust file. The sequence is
destroy → syntax → create → prepare → converge → idempotence → verify → destroy.

```bash
/root/labnet/mlab test -s default
MLAB_RESUME=1 /root/labnet/mlab test -s default
```

The focused `integrations` scenario uses one EL10 VM with local MariaDB, mock phpIPAM and
Kerberos KDC fixtures. It exercises SQL-backed reservation reconciliation, the phpIPAM sync
service, GSS-TSIG rendering, and a real kinit/klist/kvno cycle without external credentials:

```bash
/root/labnet/mlab test -s integrations
MLAB_RESUME=1 /root/labnet/mlab test -s integrations
```

`mlab` claims a free VMID in the 9400–9499 band and an isolated ephemeral directory for each run,
allowing parallel runs. `MLAB_RESUME=1` resumes the existing run. The VMIDs are supplied as
`LAB_VMID_0` and `LAB_VMID_1` for `default`, or `LAB_VMID` for `integrations`; the scenarios have
no fallback VMID. Tests run on the lab's molecule control machine, where `molecule`,
`molecule-proxmox` and the role's collections are preinstalled. The driver's connection secrets
and SSH key live only in its own config files, and hosts, tokens and subnets never leave the
control machine. The Test Lab project's `molecule-labnet/` directory documents the lab itself.

The lab overrides are:

| Variable | Purpose | Scenario default |
|---|---|---|
| `LAB_PROXMOX_SECRETS` | Proxmox connection secrets file | `/root/.config/molecule/proxmox-secrets.yml` |
| `LAB_NODE` | Proxmox node | `galactica` |
| `LAB_SSH_USER` | Driver SSH user | `labadmin` |
| `LAB_SSH_KEY` | Driver SSH identity file | `/root/.ssh/id_ed25519` |
| `LAB_FULL` | Full VM clone | `true` |
| `LAB_STORAGE` | Proxmox storage | `galactica-fast` |
| `LAB_POOL` | Proxmox resource pool | `testlab` |
| `LAB_TIMEOUT` | Driver timeout in seconds | `300` |
| `LAB_TEMPLATE_EL9` | EL9/EL8 template for `default` | `template-alma9` |
| `LAB_TEMPLATE_EL10` | EL10 template | `template-alma10` |
| `LAB_VMID_0`, `LAB_VMID_1` | VMIDs supplied by `mlab` for `default` | required; no fallback |
| `LAB_VMID` | VMID supplied by `mlab` for `integrations` | required; no fallback |

For example, exercise EL8 with the pinned ansible-core 2.16 / Python 3.6 control environment:

```bash
LAB_TEMPLATE_EL9=template-alma8 /root/labnet/mlab test -s default
```

Lint with `yamllint .` and `ansible-lint` (configured by [`.yamllint`](.yamllint) and
[`.ansible-lint`](.ansible-lint)). GitHub Actions runs the offline tests, syntax check, and both
linters; Proxmox Molecule remains a lab-only test. When the local checkout differs from the CT
clone, use the Test Lab project's `run-molecule.sh` wrapper to synchronize and verify an isolated
copy before invoking `mlab`. Logic that does not need a VM — the DDNS
zone-name and reverse-zone coverage assertions, the role-level assert scenarios (including the
API authentication rule), the conditional template rendering and the phpIPAM sync's pagination
guard — runs offline with `tests/run-all.sh`: ansible-core and python3 only, no lab, no
collections, no root. See [`tests/README.md`](tests/README.md) for what each file covers. Run
the lint and Molecule from the control machine.

Not covered by the scenario: the HA topologies — hot-standby with failover, load-balancing and
passive-backup modes (the removed `ha`/`ha-lb`/`ha-backup` scenarios); the kea-ctrl-agent to
daemon-API migration on a live host (`migrate`) and the ctrl-agent API mode itself (`el8`); the
MariaDB lease databases, Kea from AppStream rather than ISC packages (`distro`), the
supplied-certificate path with vaulted test keys (`provided`), and the EL8-on-ansible-core-2.16
pin. Fapolicyd enforcement, GSS-TSIG against Active Directory (the integrations scenario uses a
local KDC instead), PostgreSQL databases and EPEL's older Kea remain uncovered by the container
matrix.

## License

MIT
