import json
from fastapi.testclient import TestClient
from backend.models import SessionLocal, ApiKey, now
from backend.security import digest


def test_automation_keys_cannot_use_work(client, owner, mailbox):
    token = "fake-scoped-key"
    with SessionLocal() as db:
        db.add(
            ApiKey(
                user_id=owner["id"],
                name="Automation",
                prefix="fake-test",
                token_hash=digest(token),
                scopes=json.dumps(["messages:read"]),
                mailbox_ids=json.dumps([mailbox["id"]]),
                expires=now() + 3600,
            )
        )
        db.commit()
    headers = {"Authorization": "Bearer " + token}
    assert client.get("/api/work/connections", headers=headers).status_code == 403
    assert client.post("/api/work/codex/login", headers=headers).status_code == 403


def test_google_scope_and_pkce(client, owner, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    c = client.post(
        "/api/work/connections",
        json={"name": "Drive", "provider": "drive", "settings": {}},
    ).json()
    r = client.post("/api/work/connections/" + c["id"] + "/google")
    from urllib.parse import urlsplit, parse_qs

    query = parse_qs(urlsplit(r.json()["url"]).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["http://testserver/api/work/oauth/callback"]
    assert "drive.readonly" in query["scope"][0]
    assert "test-client-secret" not in r.text
