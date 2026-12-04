import json
import time
import hashlib
import hmac
import pytest
from sqlalchemy import delete
from backend import stalwart
from backend.models import *
from examples.verify_webhook import verify_event


def test_webhook_signature_and_replay_window():
    body = json.dumps(
        {"id": "evt-1", "version": 1, "event": "message.received"}
    ).encode()
    timestamp = str(int(time.time()))
    signature = (
        "sha256="
        + hmac.new(
            b"secret", timestamp.encode() + b"." + body, hashlib.sha256
        ).hexdigest()
    )
    assert verify_event(body, timestamp, signature, "secret")["id"] == "evt-1"
    with pytest.raises(ValueError):
        verify_event(body + b" ", timestamp, signature, "secret")
    with pytest.raises(ValueError):
        verify_event(body, "1", signature, "secret")


def test_stalwart_creates_regular_mailbox_without_updating_accounts(monkeypatch):
    monkeypatch.setattr(stalwart, "ensure_domain", lambda name: "domain1")
    monkeypatch.setattr(stalwart, "find_account", lambda *_: (_ for _ in ()).throw(stalwart.ProviderError("Hosted account not found in Stalwart")))
    requests = []

    def call(method, args):
        requests.append((method, args))
        return {"created": {"postlane": {"id": "mailbox1"}}}

    monkeypatch.setattr(stalwart, "call", call)
    assert stalwart.ensure_mailbox("hello@example.com", "Hello", "test-password") == "mailbox1"
    [(method, args)] = requests
    assert method == "x:Account/set"
    assert set(args) == {"create"}
    account = args["create"]["postlane"]
    assert account["domainId"] == "domain1"
    assert account["name"] == "hello"
    assert account["roles"] == {"@type": "User"}
    assert account["credentials"]["0"]["secret"] == "test-password"

    monkeypatch.setattr(stalwart, "call", lambda *_: {})
    with pytest.raises(stalwart.ProviderError, match="did not confirm"):
        stalwart.ensure_mailbox("hello@example.com", "Hello", "test-password")


def test_stalwart_links_existing_mailbox_with_postlane_connection_credential(monkeypatch):
    monkeypatch.setattr(stalwart, "ensure_domain", lambda _: "domain1")
    monkeypatch.setattr(stalwart, "find_account", lambda _: ({"id": "existing1"}, None))
    requests = []

    def call(method, args):
        requests.append((method, args))
        return {"updated": {"existing1": None}}

    monkeypatch.setattr(stalwart, "call", call)
    assert stalwart.ensure_mailbox("migrated@example.com", "Migrated", "new-secret") == "existing1"
    assert requests == [(
        "x:Account/set",
        {"update": {"existing1": {"credentials/0/secret": "new-secret"}}},
    )]


def test_hosted_mailbox_uses_stalwart_and_deletes_stalwart_account(
    client, owner, monkeypatch
):
    calls = []
    monkeypatch.setattr(stalwart, "ensure_mailbox", lambda *args: calls.append(args))
    deleted = []
    monkeypatch.setattr(stalwart, "delete_mailbox", lambda email: deleted.append(email))
    with SessionLocal() as db:
        db.add(Domain(name="example.com", verified=True))
        db.commit()

    data = {
        "email": "hosted@example.com", "name": "Hosted", "provider": "hosted",
        "password": "temporary-test-password",
    }
    response = client.post("/api/mailboxes", json=data)
    assert response.status_code == 201
    mailbox_id = response.json()["id"]
    assert calls == [("hosted@example.com", "Hosted", data["password"])]
    assert client.post("/api/mailboxes", json=data).status_code == 409
    assert len(calls) == 1
    with SessionLocal() as db:
        assert db.get(Mailbox, mailbox_id).hosted_engine == "stalwart"
    assert client.delete(f"/api/mailboxes/{mailbox_id}").status_code == 200
    assert deleted == ["hosted@example.com"]


def test_catchall_settings_use_stalwart_for_stalwart_hosted_destination(
    client, mailbox, monkeypatch
):
    monkeypatch.setattr(stalwart, "find_domain", lambda _: "domain1")
    monkeypatch.setattr(stalwart, "find_account", lambda _: ("account1", None))
    state = {"catchAllAddress": None}

    def call(method, args):
        if method == "x:Domain/get":
            return {"list": [{"id": "domain1", **state}]}
        assert method == "x:Domain/set"
        state.update(args["update"]["domain1"])
        return {"updated": {"domain1": None}}

    monkeypatch.setattr(stalwart, "call", call)
    with SessionLocal() as db:
        box = db.get(Mailbox, mailbox["id"])
        box.provider = "hosted"
        domain = Domain(name="example.com", verified=True)
        db.add(domain)
        db.flush()
        path = f"/api/domains/{domain.id}/catchall"
        db.commit()

    data = {"destination": "hello@example.com"}
    with SessionLocal() as db:
        db.get(Mailbox, mailbox["id"]).hosted_engine = "stalwart"
        db.commit()
    assert client.put(path, json=data).json()["active"] is True
    assert client.get(path).json()["destination"] == data["destination"]
    assert client.delete(path).status_code == 200
    assert client.get(path).json()["active"] is False


def test_hosted_quota_is_readable_with_a_grant_and_writable_only_by_admin(
    client, owner, mailbox, monkeypatch
):
    with SessionLocal() as db:
        box = db.get(Mailbox, mailbox["id"])
        box.provider = "hosted"
        box.hosted_engine = "stalwart"
        db.commit()
    quota = {"value": None}
    monkeypatch.setattr(stalwart, "mailbox_quota", lambda _: quota["value"])

    def set_quota(address, value):
        assert address == "hello@example.com"
        quota["value"] = value
        return value

    monkeypatch.setattr(stalwart, "set_mailbox_quota", set_quota)
    path = f"/api/mailboxes/{mailbox['id']}/quota"
    assert client.get(path).json() == {"limit_bytes": None}
    assert client.put(path, json={"limit_mib": 0}).status_code == 422
    assert client.put(path, json={"limit_mib": 3072}).json() == {"limit_bytes": 3 * 1024**3}
    with SessionLocal() as db:
        db.get(User, owner["id"]).role = "member"
        db.commit()
    assert client.get(path).json() == {"limit_bytes": 3 * 1024**3}
    assert client.put(path, json={"limit_mib": None}).status_code == 403
    with SessionLocal() as db:
        db.execute(delete(Grant).where(Grant.user_id == owner["id"]))
        db.commit()
    assert client.get(path).status_code == 404


def test_alias_update_preserves_existing_aliases_and_uses_state(monkeypatch):
    account = {
        "id": "acct1",
        "name": "hello",
        "domainId": "domain1",
        "aliases": {
            "existing": {"name": "support", "domainId": "domain1", "enabled": True}
        },
    }
    monkeypatch.setattr(stalwart, "find_account", lambda address: (account, "state1"))
    monkeypatch.setattr(stalwart, "find_domain", lambda name: "domain1")
    calls = []

    def fake_call(method, args):
        calls.append((method, args))
        return {"updated": {"acct1": None}}

    monkeypatch.setattr(stalwart, "call", fake_call)
    stalwart.add_alias("hello@example.com", "sales@example.com")
    args = calls[0][1]
    assert args["ifInState"] == "state1"
    aliases = args["update"]["acct1"]["aliases"]
    assert aliases["existing"]["name"] == "support"
    assert any(a["name"] == "sales" for a in aliases.values())


def test_alias_api_requires_verified_domain(client, mailbox, monkeypatch):
    with SessionLocal() as db:
        db.get(Mailbox, mailbox["id"]).provider = "hosted"
        db.commit()
    calls = []
    monkeypatch.setattr(stalwart, "add_alias", lambda *a: calls.append(a))
    path = f"/api/mailboxes/{mailbox['id']}/aliases"
    assert client.post(path, json={"email": "sales@example.com"}).status_code == 422
    assert not calls
    with SessionLocal() as db:
        db.add(Domain(name="example.com", verified=True))
        db.commit()
    assert client.post(path, json={"email": "sales@example.com"}).status_code == 201
    assert calls == [("hello@example.com", "sales@example.com")]


def test_oauth_callback_requires_browser_binding(client, owner):
    assert (
        client.get("/api/oauth/callback?state=stolen-state&code=example").status_code
        == 400
    )


def test_read_only_user_cannot_edit_or_send(client, mailbox, owner):
    r = client.post(
        "/api/users",
        json={
            "name": "Reader",
            "email": "reader@example.com",
            "password": "reader-password-123",
        },
    )
    reader = r.json()
    client.post(
        "/api/grants",
        json={
            "user_id": reader["id"],
            "mailbox_id": mailbox["id"],
            "can_write": False,
            "can_send": False,
        },
    )
    login = client.post(
        "/api/auth/login",
        json={"email": "reader@example.com", "password": "reader-password-123"},
    ).json()
    client.headers["X-CSRF-Token"] = login["csrf"]
    assert client.get("/api/messages/" + mailbox["message_id"]).status_code == 200
    assert (
        client.patch(
            "/api/messages/" + mailbox["message_id"], json={"starred": True}
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/drafts", json={"mailbox_id": mailbox["id"], "body": "Not allowed"}
        ).status_code
        == 404
    )


def test_mfa_production_gate(client, owner, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "PRODUCTION", True)
    assert client.get("/api/mailboxes").status_code == 403
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/mfa/setup").status_code == 200


def test_queued_send_is_idempotent_and_cancellable(client, mailbox):
    from backend.security import encrypt

    with SessionLocal() as db:
        db.get(Mailbox, mailbox["id"]).config = encrypt({"configured": True})
        db.commit()
    draft = client.post(
        "/api/drafts",
        json={
            "mailbox_id": mailbox["id"],
            "to": "client@example.com",
            "subject": "Hello",
            "body": "Hello",
        },
    ).json()
    path = "/api/drafts/" + draft["id"]
    assert client.post(path + "/send", json={}).status_code == 200
    assert client.post(path + "/send", json={}).status_code == 409
    assert client.post(path + "/cancel").json()["status"] == "draft"


def test_n8n_workflow_contains_no_embedded_credentials():
    from pathlib import Path

    workflow = json.loads(Path("examples/n8n-label-invoices.json").read_text())
    assert workflow["active"] is False
    http_nodes = [
        n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.httpRequest"
    ]
    assert len(http_nodes) == 2
    for node in http_nodes:
        assert node["parameters"]["genericAuthType"] == "httpHeaderAuth"
        assert "credentials" not in node
