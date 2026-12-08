from tests.conftest import auth_headers


def test_register_login_me(client):
    r = client.post("/api/v1/auth/register", json={"email": "New@Mail.com", "password": "password123", "full_name": "N"})
    assert r.status_code == 201
    assert r.json()["email"] == "new@mail.com"
    assert r.json()["role"] == "user"
    assert "password_hash" not in r.json()

    tok = client.post("/api/v1/auth/login", json={"email": "new@mail.com", "password": "password123"})
    assert tok.status_code == 200
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok.json()['access_token']}"})
    assert me.status_code == 200 and me.json()["email"] == "new@mail.com"


def test_register_duplicate_email(client):
    body = {"email": "dup@mail.com", "password": "password123", "full_name": "D"}
    assert client.post("/api/v1/auth/register", json=body).status_code == 201
    r = client.post("/api/v1/auth/register", json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "email_taken"


def test_register_validation(client):
    r = client.post("/api/v1/auth/register", json={"email": "not-an-email", "password": "short", "full_name": ""})
    assert r.status_code == 422


def test_login_wrong_password(client, make_user):
    u = make_user()
    r = client.post("/api/v1/auth/login", json={"email": u.email, "password": "nope-nope"})
    assert r.status_code == 401


def test_me_requires_token(client):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"postgres": "ok", "redis": "ok"}
    assert "X-Instance" in r.headers


def test_inactive_user_rejected(client, make_user, db):
    u = make_user()
    h = auth_headers(client, u)
    db.get(type(u), u.id).is_active = False
    db.commit()
    assert client.get("/api/v1/auth/me", headers=h).status_code == 401
