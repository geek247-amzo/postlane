"""Narrow Stalwart v0.16 management adapter. No arbitrary JMAP proxy."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit
import httpx
from . import config, mail_settings
from .providers import ProviderError

MAILBOX_PERMISSIONS = (
    "authenticate", "emailReceive", "emailSend", "imapAuthenticate",
    "imapAppend", "imapCapability", "imapCopy", "imapCreate", "imapDelete",
    "imapEnable", "imapExamine", "imapExpunge", "imapFetch", "imapId", "imapIdle",
    "imapList", "imapLsub", "imapMove", "imapNamespace", "imapRename",
    "imapSearch", "imapSelect", "imapSort", "imapStatus", "imapStore",
    "imapSubscribe", "imapThread",
)


def call(method, args, *, url=None, token=None):
    if url is None or token is None:
        try:
            configured_url, configured_token, _ = mail_settings.load()
        except OSError as ex:
            raise ProviderError("Could not read the Stalwart API credential file") from ex
        url = url or configured_url
        token = token or configured_token
    url = (url or "").rstrip("/")
    if not url or not token:
        raise ProviderError(
            "Configure STALWART_API_URL and its restricted API token to manage aliases"
        )
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ProviderError("Stalwart management requires a trusted HTTPS endpoint")
    ca_file = os.getenv("STALWART_CA_FILE", "").strip()
    if ca_file and not Path(ca_file).is_file():
        raise ProviderError("Configured Stalwart CA bundle is unavailable")
    try:
        with httpx.Client(
            timeout=25, trust_env=False, verify=ca_file or True
        ) as client:
            r = client.post(
                url,
                headers={"Authorization": "Bearer " + token},
                json={
                    "using": ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"],
                    "methodCalls": [[method, args, "call"]],
                },
            )
        if not r.is_success:
            raise ProviderError(f"Stalwart returned HTTP {r.status_code}")
        name, result, _ = r.json()["methodResponses"][0]
        if name == "error" or any(
            result.get(k) for k in ("notCreated", "notUpdated", "notDestroyed")
        ):
            raise ProviderError(
                "Stalwart rejected the operation. Check permissions or a conflicting address."
            )
        return result
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as ex:
        raise ProviderError(
            "Could not complete the Stalwart management request"
        ) from ex


def management_status():
    url, token, source = mail_settings.load()
    return {"configured": bool(url and token), "url": url, "source": source}


def find_domain(name):
    result = call("x:Domain/query", {"filter": {"name": name}, "limit": 20})
    rows = call(
        "x:Domain/get", {"ids": result.get("ids", []), "properties": ["id", "name", "isEnabled"]}
    ).get("list", [])
    matches = [d for d in rows if d.get("name", "").lower() == name.lower()]
    if len(matches) != 1:
        raise ProviderError(
            "Create this domain in Stalwart before managing its aliases"
        )
    return matches[0]["id"]


def dkim_records(name):
    """Return Stalwart's published DKIM selectors and TXT values for a domain."""
    domain_id = find_domain(name)
    zone = call("x:Domain/get", {
        "ids": [domain_id], "properties": ["id", "dnsZoneFile"],
    }).get("list", [])
    if not zone or not zone[0].get("dnsZoneFile"):
        return []
    lines = zone[0]["dnsZoneFile"].splitlines()
    records = []
    i = 0
    while i < len(lines):
        line = lines[i]
        match = re.match(r"\s*([^\s]+\._domainkey\.[^\s]+)\s+IN\s+TXT\s*(.*)", line, re.I)
        if not match:
            i += 1
            continue
        host, remainder = match.groups()
        parts = [remainder]
        if "(" in remainder and ")" not in remainder:
            i += 1
            while i < len(lines):
                parts.append(lines[i])
                if ")" in lines[i]:
                    break
                i += 1
        value = "".join(re.findall(r'"((?:\\.|[^"\\])*)"', " ".join(parts)))
        value = value.replace('\\"', '"').replace('\\\\', '\\')
        if value:
            records.append({"host": host.rstrip("."), "value": value})
        i += 1
    return records


def inventory():
    """Return a deliberately limited administrative inventory, never credentials."""
    domain_ids = call("x:Domain/query", {"limit": 200}).get("ids", [])
    domains = call("x:Domain/get", {
        "ids": domain_ids, "properties": ["id", "name"],
    }).get("list", []) if domain_ids else []
    domain_names = {row["id"]: row.get("name", "") for row in domains}
    account_ids = call("x:Account/query", {"limit": 500}).get("ids", [])
    accounts = call("x:Account/get", {
        "ids": account_ids,
        "properties": ["id", "name", "domainId", "aliases"],
    }).get("list", []) if account_ids else []
    aliases = []
    for account in accounts:
        domain = domain_names.get(account.get("domainId"), "")
        address = f"{account.get('name', '')}@{domain}" if domain else ""
        raw_aliases = account.get("aliases") or {}
        entries = raw_aliases.values() if isinstance(raw_aliases, dict) else raw_aliases
        for alias in entries:
            alias_domain = domain_names.get(alias.get("domainId"), "")
            if address and alias_domain:
                aliases.append({
                    "address": f"{alias.get('name', '')}@{alias_domain}",
                    "goto": address,
                })
    route_ids = call("x:MtaRoute/query", {"limit": 100}).get("ids", [])
    routes = call("x:MtaRoute/get", {
        "ids": route_ids, "properties": ["id", "@type", "address"],
    }).get("list", []) if route_ids else []
    return {
        "domains": [{"domain_name": row.get("name", "")} for row in domains],
        "mailboxes": [
            {"username": f"{row.get('name', '')}@{domain_names.get(row.get('domainId'), '')}"}
            for row in accounts
        ],
        "aliases": aliases,
        "relays": [{"hostname": row.get("address", "")} for row in routes if row.get("@type") == "Relay"],
    }


def ensure_domain(name):
    """Create a hosted domain in Stalwart, preserving existing settings."""
    name = name.strip().lower().rstrip(".")
    try:
        return find_domain(name)
    except ProviderError as ex:
        if "Create this domain" not in str(ex):
            raise
    result = call("x:Domain/set", {
        "create": {"postlane": {"name": name, "isEnabled": True}},
    })
    created = result.get("created", {}).get("postlane", {})
    if not created.get("id"):
        raise ProviderError("Stalwart did not confirm domain creation")
    return created["id"]


def ensure_mailbox(email, name, password, quota_bytes=3221225472):
    """Create a hosted account without changing credentials on an existing one."""
    local, domain = email.strip().lower().rsplit("@", 1)
    domain_id = ensure_domain(domain)
    try:
        account, _ = find_account(f"{local}@{domain}")
        result = call("x:Account/set", {
            "update": {account["id"]: {"credentials/0/secret": password}},
        })
        if account["id"] not in (result.get("updated") or {}):
            raise ProviderError("Stalwart did not confirm mailbox credential setup")
        return account["id"]
    except ProviderError as ex:
        if "Hosted account not found" not in str(ex):
            raise
    result = call("x:Account/set", {"create": {"postlane": {
        "@type": "User", "name": local, "domainId": domain_id,
        "description": name,
        "credentials": {"0": {"@type": "Password", "secret": password}},
        "encryptionAtRest": {"@type": "Disabled"},
        "permissions": {"@type": "Replace", "enabledPermissions": {
            permission: True for permission in MAILBOX_PERMISSIONS
        }}, "roles": {"@type": "User"},
        "quotas": {"maxDiskQuota": quota_bytes},
    }}})
    created = result.get("created", {}).get("postlane", {})
    if not created.get("id"):
        raise ProviderError("Stalwart did not confirm mailbox creation")
    return created["id"]


def delete_mailbox(email):
    account, _ = find_account(email)
    result = call("x:Account/set", {"destroy": [account["id"]]})
    if account["id"] not in result.get("destroyed", []):
        raise ProviderError("Stalwart did not confirm mailbox deletion")


def catchall(domain):
    domain_id = find_domain(domain)
    rows = call("x:Domain/get", {
        "ids": [domain_id], "properties": ["id", "catchAllAddress"],
    }).get("list", [])
    address = rows[0].get("catchAllAddress", "") if rows else ""
    return {"address": "@" + domain, "destination": address,
            "active": bool(address)}


def set_catchall(domain, destination):
    domain_id = find_domain(domain)
    result = call("x:Domain/set", {
        "update": {domain_id: {"catchAllAddress": destination}},
    })
    if domain_id not in result.get("updated", {}):
        raise ProviderError("Stalwart did not confirm catch-all update")
    return catchall(domain)


def delete_catchall(domain):
    domain_id = find_domain(domain)
    result = call("x:Domain/set", {
        "update": {domain_id: {"catchAllAddress": None}},
    })
    if domain_id not in result.get("updated", {}):
        raise ProviderError("Stalwart did not confirm catch-all removal")


def queued_messages(limit=100):
    query = call("x:QueuedMessage/query", {"limit": min(max(int(limit), 1), 100)})
    ids = query.get("ids", [])
    if not ids:
        return []
    rows = call("x:QueuedMessage/get", {
        "ids": ids,
        "properties": ["id", "createdAt", "nextRetry", "returnPath", "recipients", "size", "receivedFromIp"],
    }).get("list", [])
    result = []
    for row in rows:
        recipients = row.get("recipients", {})
        result.append({
            "id": row.get("id", ""),
            "created_at": row.get("createdAt"),
            "next_retry": row.get("nextRetry"),
            "sender": row.get("returnPath", ""),
            "recipients": [
                {"address": address, "status": value.get("status", {})}
                for address, value in recipients.items()
            ],
            "size": row.get("size", 0),
            "source_ip": row.get("receivedFromIp", ""),
        })
    return result


def retry_queued_message(message_id):
    from datetime import datetime, timezone

    due = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    result = call("x:QueuedMessage/set", {
        "update": {message_id: {"nextRetry": due}},
    })
    if message_id not in result.get("updated", {}):
        raise ProviderError("Stalwart did not confirm the queue retry")


def cancel_queued_message(message_id):
    result = call("x:QueuedMessage/set", {"destroy": [message_id]})
    if message_id not in result.get("destroyed", []):
        raise ProviderError("Stalwart did not confirm queue cancellation")


def outbound_strategy():
    result = call("x:MtaOutboundStrategy/get", {
        "ids": ["singleton"], "properties": ["id", "route"],
    }).get("list", [])
    return result[0].get("route", {}) if result else {}


def relay_routes():
    query = call("x:MtaRoute/query", {"limit": 100})
    rows = call("x:MtaRoute/get", {
        "ids": query.get("ids", []),
        "properties": ["id", "@type", "name", "description", "address", "port",
                       "protocol", "implicitTls", "authUsername", "allowInvalidCerts"],
    }).get("list", [])
    return [{k: row.get(k) for k in ("id", "name", "description", "address", "port",
               "protocol", "implicitTls", "authUsername", "allowInvalidCerts")}
            for row in rows if row.get("@type") == "Relay"]


def save_relay_route(name, address, port, username=None, password=None,
                     protocol="smtp", implicit_tls=False, description=""):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_. -]{0,63}", name):
        raise ProviderError("Relay name contains unsupported characters")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", address) or len(address) > 253:
        raise ProviderError("Relay server must be a hostname or IPv4 address")
    if not 1 <= int(port) <= 65535:
        raise ProviderError("Relay port must be between 1 and 65535")
    if protocol not in {"smtp", "lmtp"}:
        raise ProviderError("Unsupported relay protocol")
    query = call("x:MtaRoute/query", {"limit": 100})
    ids = query.get("ids", [])
    rows = call("x:MtaRoute/get", {"ids": ids, "properties": [
        "id", "@type", "name", "address", "port", "protocol", "implicitTls",
        "authUsername", "description",
    ]}).get("list", []) if ids else []
    matches = [r for r in rows if r.get("@type") == "Relay" and r.get("name") == name]
    if len(matches) > 1:
        raise ProviderError("Duplicate relay names exist; resolve them in Stalwart first")
    route = {"@type": "Relay", "name": name, "address": address, "port": int(port),
             "protocol": protocol, "implicitTls": bool(implicit_tls),
             "allowInvalidCerts": False, "description": description or None}
    if username:
        route["authUsername"] = username
        if password:
            route["authSecret"] = {"@type": "Value", "secret": password}
        elif not matches or matches[0].get("authUsername") != username:
            raise ProviderError("Enter the relay password when enabling authentication")
    else:
        route["authUsername"] = None
        route["authSecret"] = None
    if matches:
        route.pop("@type", None)
        result = call("x:MtaRoute/set", {"update": {matches[0]["id"]: route}})
        if matches[0]["id"] not in result.get("updated", {}):
            raise ProviderError("Stalwart did not confirm relay update")
        return matches[0]["id"]
    result = call("x:MtaRoute/set", {"create": {"postlane": route}})
    route_id = result.get("created", {}).get("postlane", {}).get("id")
    if not route_id:
        raise ProviderError("Stalwart did not confirm relay creation")
    return route_id


def delete_relay_route(route_id):
    route_rows = call("x:MtaRoute/get", {"ids": [route_id], "properties": ["id", "name", "@type"]}).get("list", [])
    if not route_rows or route_rows[0].get("@type") != "Relay":
        raise ProviderError("Relay route not found")
    name = route_rows[0].get("name", "")
    policy = outbound_strategy()
    serialized = str(policy)
    if name and name in serialized:
        raise ProviderError("Remove this relay from outbound domain rules before deleting it")
    result = call("x:MtaRoute/set", {"destroy": [route_id]})
    if route_id not in result.get("destroyed", []):
        raise ProviderError("Stalwart did not confirm relay deletion")


def relay_assignments():
    policy = outbound_strategy()
    rules = policy.get("match", {}) if isinstance(policy, dict) else {}
    if not isinstance(rules, dict):
        return []
    result = []
    pattern = re.compile(r"^sender_domain == '([a-z0-9.-]+)'$")
    for condition in rules.values():
        if not isinstance(condition, dict):
            continue
        match = pattern.fullmatch(str(condition.get("if", "")))
        route = condition.get("then", "")
        if match and isinstance(route, str) and re.fullmatch(r"'[A-Za-z0-9_. -]{1,64}'", route):
            result.append({"domain": match.group(1), "relay": route[1:-1]})
    return result


def assign_relay(domain, relay_name=None):
    domain = domain.strip().lower().rstrip(".")
    if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", domain):
        raise ProviderError("Enter a valid domain name")
    if relay_name is not None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,63}", relay_name):
            raise ProviderError("Invalid relay name")
        relays = relay_routes()
        if not any(r.get("name") == relay_name for r in relays):
            raise ProviderError("Choose an existing relay route")
    policy = outbound_strategy()
    match = policy.get("match", {}) if isinstance(policy, dict) else {}
    if not isinstance(match, dict):
        raise ProviderError("Unsupported outbound policy format; edit it in Stalwart")
    rules = {str(k): v for k, v in match.items()}
    for key, rule in list(rules.items()):
        if isinstance(rule, dict) and rule.get("if") == f"sender_domain == '{domain}'":
            del rules[key]
    if relay_name is not None:
        rules[str(max([int(k) for k in rules if k.isdigit()] + [-1]) + 1)] = {
            "if": f"sender_domain == '{domain}'", "then": f"'{relay_name}'",
        }
    result = call("x:MtaOutboundStrategy/set", {"update": {"singleton": {
        "route": {"match": rules, "else": policy.get("else", "'mx'")}
    }}})
    if "singleton" not in result.get("updated", {}):
        raise ProviderError("Stalwart did not confirm outbound policy update")


def find_account(address, *, extra_properties=()):
    local, domain = address.rsplit("@", 1)
    domain_id = find_domain(domain)
    result = call(
        "x:Account/query",
        {"filter": {"name": local, "domainId": domain_id}, "limit": 20},
    )
    fetched = call(
        "x:Account/get",
        {
            "ids": result.get("ids", []),
            "properties": ["id", "name", "domainId", "emailAddress", "aliases", *extra_properties],
        },
    )
    matches = [
        a
        for a in fetched.get("list", [])
        if a.get("name") == local and a.get("domainId") == domain_id
    ]
    if len(matches) != 1:
        raise ProviderError("Hosted account not found in Stalwart")
    return matches[0], fetched.get("state")


def mailbox_quota(address):
    account, _ = find_account(address, extra_properties=("quotas",))
    return (account.get("quotas") or {}).get("maxDiskQuota")


def set_mailbox_quota(address, limit_bytes):
    account, _ = find_account(address)
    account_id = account["id"]
    result = call("x:Account/set", {
        "update": {account_id: {"quotas/maxDiskQuota": limit_bytes}},
    })
    if account_id not in (result.get("updated") or {}):
        raise ProviderError("Stalwart did not confirm the quota update")
    return limit_bytes


def aliases(address):
    account, _ = find_account(address)
    raw = account.get("aliases", {})
    entries = (
        list(raw.items())
        if isinstance(raw, dict)
        else [(str(i), v) for i, v in enumerate(raw)]
    )
    domain_ids = list({v["domainId"] for _, v in entries})
    domains = (
        call("x:Domain/get", {"ids": domain_ids, "properties": ["id", "name"]}).get(
            "list", []
        )
        if domain_ids
        else []
    )
    names = {d["id"]: d["name"] for d in domains}
    return [
        {
            "id": key,
            "email": v["name"] + "@" + names.get(v["domainId"], "unknown"),
            "enabled": v.get("enable", True),
        }
        for key, v in entries
    ]


def add_alias(address, alias):
    account, state = find_account(address)
    raw = account.get("aliases", {})
    if not isinstance(raw, dict):
        raise ProviderError("Unsupported alias representation from the mail server")
    local, domain = alias.rsplit("@", 1)
    domain_id = find_domain(domain)
    if any(
        v.get("name") == local and v.get("domainId") == domain_id for v in raw.values()
    ):
        raise ProviderError("This alias already exists")
    positions = []
    for key in raw:
        if not str(key).isdigit():
            raise ProviderError("Unsupported alias position from the mail server")
        positions.append(int(key))
    position = str(max(positions, default=-1) + 1)
    raw_alias = {
        "name": local,
        "domainId": domain_id,
        "description": "Managed by Postlane",
    }
    args = {"update": {account["id"]: {f"aliases/{position}": raw_alias}}}
    if state:
        args["ifInState"] = state
    result = call("x:Account/set", args)
    if account["id"] not in result.get("updated", {}):
        raise ProviderError("Mail server did not confirm the alias update")


def remove_alias(address, alias_id):
    account, state = find_account(address)
    raw = account.get("aliases", {})
    alias_id = str(alias_id)
    if (
        not isinstance(raw, dict)
        or not alias_id.isdigit()
        or alias_id not in raw
    ):
        raise ProviderError("Alias not found")
    args = {"update": {account["id"]: {f"aliases/{alias_id}": None}}}
    if state:
        args["ifInState"] = state
    result = call("x:Account/set", args)
    if account["id"] not in result.get("updated", {}):
        raise ProviderError("Mail server did not confirm the alias removal")
