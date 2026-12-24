#!/usr/bin/python3
"""Sync phpIPAM addresses that carry a MAC address into Kea reservations.

Reads addresses from the phpIPAM REST API and reconciles them with the
reservations Kea holds in its hosts database, through the Kea REST API (each
daemon's own HTTP socket on Kea 2.7.2+, or kea-ctrl-agent on older Kea) and
the host_cmds hook (reservation-get-page / -add / -del).

Safety: a subnet that phpIPAM does not know is an error, not an empty list,
and the script will not remove every reservation in a subnet because phpIPAM
returned no addresses unless "allow_empty_source" is set. "max_deletes" caps
all reservation-del operations per subnet and run, including replacements
(delete followed by add).

Configuration is a JSON file (default /etc/kea/kea-phpipam-sync.json)
written by the ansible-role-kea_dhcp role.
"""

import argparse
import base64
import json
import logging
import ssl
import sys
import urllib.error
import urllib.request

LOG = logging.getLogger("kea-phpipam-sync")


def normalise_mac(mac):
    mac = (mac or "").strip().lower().replace("-", ":").replace(".", "")
    if not mac:
        return ""
    if ":" not in mac and len(mac) == 12:
        mac = ":".join(mac[i:i + 2] for i in range(0, 12, 2))
    return mac


def tls_context(verify=True, ca_file="", cert_file="", key_file=""):
    """TLS settings for one server: certificate checks, private CA, client cert."""
    ctx = ssl.create_default_context(cafile=ca_file or None)
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    if cert_file:
        ctx.load_cert_chain(cert_file, key_file or None)
    return ctx


def http_json(url, payload=None, headers=None, ctx=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    if not url.startswith("https://"):
        ctx = None
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as err:
        body = err.read().decode(errors="replace")
        try:
            return json.loads(body)
        except ValueError:
            raise RuntimeError(f"{url}: HTTP {err.code}: {body[:200]}") from err


class Kea:
    def __init__(self, cfg):
        # One URL per service: the daemons' own API sockets (Kea 2.7.2+), or
        # kea-ctrl-agent's URL for both. "kea_api_url" is the older form.
        self.urls = cfg.get("kea_api_urls") or {
            "dhcp4": cfg["kea_api_url"], "dhcp6": cfg["kea_api_url"]}
        self.headers = {}
        if cfg.get("kea_api_user"):
            token = f"{cfg['kea_api_user']}:{cfg['kea_api_password']}"
            self.headers["Authorization"] = "Basic " + base64.b64encode(token.encode()).decode()
        self.ctx = tls_context(cfg.get("kea_api_verify_tls", True), cfg.get("kea_api_ca_file", ""),
                               cfg.get("kea_api_cert_file", ""), cfg.get("kea_api_key_file", ""))

    def command(self, service, command, arguments):
        if service not in self.urls:
            raise RuntimeError(f"No Kea API URL configured for service '{service}'")
        # The daemons ignore "service"; kea-ctrl-agent needs it.
        payload = {"command": command, "service": [service], "arguments": arguments}
        answer = http_json(self.urls[service], payload, self.headers, self.ctx)
        if isinstance(answer, list):
            answer = answer[0]
        return answer

    def reservations(self, service, subnet_id):
        hosts, source_index, from_host_id = [], 0, 0
        # Include the implicit first request in the set. A next map which points
        # back to an already requested cursor means the API made no progress;
        # returning the hosts collected so far would silently truncate a sync.
        seen_cursors = {(0, 0)}
        while True:
            args = {"subnet-id": subnet_id, "limit": 1000}
            if source_index or from_host_id:
                args.update({"source-index": source_index, "from": from_host_id})
            answer = self.command(service, "reservation-get-page", args)
            if not isinstance(answer, dict):
                raise RuntimeError("reservation-get-page returned a non-object response")
            if answer.get("result") == 3:  # empty: no more pages
                return hosts
            if answer.get("result") != 0:
                raise RuntimeError(f"reservation-get-page failed: {answer.get('text')}")
            arguments = answer.get("arguments") or {}
            if not isinstance(arguments, dict):
                raise RuntimeError("reservation-get-page returned non-object arguments")
            page_hosts = arguments.get("hosts") or []
            if not isinstance(page_hosts, list):
                raise RuntimeError("reservation-get-page returned a non-list hosts field")
            hosts.extend(page_hosts)
            nxt = arguments.get("next")
            if nxt is None:
                # Some Kea versions omit next on the final page instead of
                # returning result 3. An empty page with a positive count is
                # incomplete, however, and must not be treated as a clean EOF.
                try:
                    count = int(arguments.get("count", 0) or 0)
                except (TypeError, ValueError) as err:
                    raise RuntimeError("reservation-get-page returned a non-integer count") from err
                if not page_hosts and count > 0:
                    raise RuntimeError(
                        "reservation-get-page ended with an empty page and a nonzero count")
                return hosts
            if not isinstance(nxt, dict):
                raise RuntimeError("reservation-get-page returned an invalid next cursor")
            try:
                source_index = int(nxt.get("source-index", 0))
                from_host_id = int(nxt.get("from", 0))
            except (TypeError, ValueError) as err:
                raise RuntimeError("reservation-get-page returned a non-integer cursor") from err
            cursor = (source_index, from_host_id)
            if cursor in seen_cursors:
                raise RuntimeError(
                    f"reservation-get-page cursor did not advance ({cursor}); "
                    "refusing to return partial reservations")
            seen_cursors.add(cursor)


def phpipam_get(cfg, path):
    url = f"{cfg['phpipam_url'].rstrip('/')}/api/{cfg['phpipam_app_id']}/{path}"
    ctx = tls_context(cfg.get("phpipam_verify_tls", True), cfg.get("phpipam_ca_file", ""))
    return http_json(url, headers={"token": cfg["phpipam_token"]}, ctx=ctx)


def phpipam_addresses(cfg, subnet_id):
    # phpIPAM answers 404 both for an empty subnet and for one that does not
    # exist, so check the subnet first: a wrong or deleted subnet must not
    # read as "no addresses" and wipe the Kea reservations.
    subnet = phpipam_get(cfg, f"subnets/{subnet_id}/")
    if not subnet.get("success"):
        raise RuntimeError(f"phpIPAM subnet {subnet_id} not found: {subnet.get('message')}")
    answer = phpipam_get(cfg, f"subnets/{subnet_id}/addresses/")
    if not answer.get("success"):
        if answer.get("code") == 404:
            return []
        raise RuntimeError(f"phpIPAM subnet {subnet_id}: {answer.get('message')}")
    return answer.get("data") or []


def desired_reservations(cfg, mapping):
    family = int(mapping.get("family", 4))
    if family not in (4, 6):
        raise ValueError(f"unsupported phpIPAM family {family}; expected 4 or 6")
    wanted = {}
    for addr in phpipam_addresses(cfg, mapping["phpipam_subnet_id"]):
        mac = normalise_mac(addr.get("mac"))
        if not mac or not addr.get("ip"):
            continue
        if family == 4:
            if mac in wanted:
                if wanted[mac].get("ip-address") != addr["ip"]:
                    raise RuntimeError(
                        f"multiple IPv4 addresses for MAC {mac} in phpIPAM subnet "
                        f"{mapping['phpipam_subnet_id']}; DHCPv4 reservations use one ip-address")
            else:
                wanted[mac] = {
                    "subnet-id": int(mapping["kea_subnet_id"]),
                    "hw-address": mac,
                    "ip-address": addr["ip"],
                }
            res = wanted[mac]
        else:
            # DHCPv6 permits several addresses for one client. Keep them all in
            # the single reservation rather than overwriting earlier addresses.
            res = wanted.setdefault(mac, {
                "subnet-id": int(mapping["kea_subnet_id"]),
                "hw-address": mac,
                "ip-addresses": [],
            })
            if addr["ip"] not in res["ip-addresses"]:
                res["ip-addresses"].append(addr["ip"])
        if addr.get("hostname"):
            res["hostname"] = addr["hostname"].strip().lower()
    for res in wanted.values():
        if family != 4:
            res["ip-addresses"].sort()
    return wanted


def comparable(host, family):
    keys = ["hw-address", "hostname"] + (["ip-address"] if family == 4 else ["ip-addresses"])
    result = {k: host.get(k) for k in keys if host.get(k) not in (None, "", [])}
    if "hw-address" in result:
        result["hw-address"] = normalise_mac(result["hw-address"])
    if "hostname" in result:
        result["hostname"] = result["hostname"].strip().lower()
    if family != 4 and isinstance(result.get("ip-addresses"), list):
        # Address order is not significant to Kea and must not cause churn.
        result["ip-addresses"] = sorted(result["ip-addresses"])
    return result


def index_current(hosts, family, subnet_id):
    """Index current hosts without hiding conflicting duplicate records."""
    current = {}
    for host in hosts:
        mac = normalise_mac(host.get("hw-address"))
        if not mac:
            continue
        if mac in current:
            # The same host can be returned by more than one backend. Identical
            # records are harmless; conflicting records need an explicit error
            # rather than a last-one-wins dictionary overwrite.
            if comparable(current[mac], family) == comparable(host, family):
                continue
            raise RuntimeError(
                f"multiple different Kea reservations for MAC {mac} in subnet {subnet_id}; "
                "refusing to reconcile ambiguous records")
        current[mac] = host
    return current


def sync_subnet(kea, cfg, mapping, dry_run):
    family = int(mapping.get("family", 4))
    service = "dhcp4" if family == 4 else "dhcp6"
    subnet_id = int(mapping["kea_subnet_id"])
    wanted = desired_reservations(cfg, mapping)
    current = index_current(kea.reservations(service, subnet_id), family, subnet_id)
    added = removed = errors = 0

    doomed = [mac for mac in current if mac not in wanted]
    if not cfg.get("delete_missing", True):
        doomed = []
    replacements = [
        mac for mac, host in current.items()
        if mac in wanted and comparable(host, family) != comparable(wanted[mac], family)
    ]
    if current and not wanted and doomed and not cfg.get("allow_empty_source", False):
        raise RuntimeError(
            f"phpIPAM returned no addresses for subnet {mapping['phpipam_subnet_id']}; refusing to remove "
            f"all {len(current)} reservations in Kea subnet {subnet_id} (set allow_empty_source to allow it)")
    # A replacement is a delete followed by an add, so it consumes the same
    # safety budget as a reservation which is simply absent from phpIPAM.
    removals = doomed + replacements
    max_deletes = int(cfg.get("max_deletes", 0) or 0)
    if max_deletes and len(removals) > max_deletes:
        raise RuntimeError(
            f"{len(removals)} reservations in Kea subnet {subnet_id} would be removed, more than "
            f"max_deletes ({max_deletes}); nothing changed")

    for mac, host in list(current.items()):
        if mac in wanted and comparable(host, family) == comparable(wanted[mac], family):
            continue
        if mac not in wanted and not cfg.get("delete_missing", True):
            continue
        LOG.info("%s subnet %s: removing reservation %s", service, subnet_id, mac)
        if not dry_run:
            answer = kea.command(service, "reservation-del", {
                "subnet-id": subnet_id, "identifier-type": "hw-address", "identifier": mac})
            if answer.get("result") not in (0, 3):
                LOG.error("reservation-del %s failed: %s", mac, answer.get("text"))
                errors += 1
                continue
        removed += 1
        current[mac] = None

    for mac, res in wanted.items():
        if current.get(mac) is not None:
            continue
        LOG.info("%s subnet %s: adding reservation %s -> %s", service, subnet_id, mac,
                 res.get("ip-address") or res.get("ip-addresses"))
        if not dry_run:
            answer = kea.command(service, "reservation-add", {"reservation": res})
            if answer.get("result") != 0:
                LOG.error("reservation-add %s failed: %s", mac, answer.get("text"))
                errors += 1
                continue
        added += 1
    return added, removed, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-c", "--config", default="/etc/kea/kea-phpipam-sync.json")
    parser.add_argument("-n", "--dry-run", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(message)s")

    with open(args.config, encoding="utf-8") as fh:
        cfg = json.load(fh)
    kea = Kea(cfg)
    failed = False
    for mapping in cfg["subnet_map"]:
        try:
            added, removed, errors = sync_subnet(kea, cfg, mapping, args.dry_run)
            LOG.info("phpIPAM subnet %s -> Kea subnet %s: %d added, %d removed (%d errors)",
                     mapping["phpipam_subnet_id"], mapping["kea_subnet_id"], added, removed, errors)
            if errors:
                failed = True
        except (RuntimeError, OSError, ValueError) as err:
            LOG.error("phpIPAM subnet %s: %s", mapping.get("phpipam_subnet_id"), err)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
