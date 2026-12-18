"""Recovery checks run only in the isolated test database."""
from datetime import timedelta

from sqlalchemy import text

from backend.core.security import create_access_token, verify_password
from backend.models import User, utcnow


def test_failed_login_reasons_are_super_admin_only(api, client):
    user = api.post("/admin/users", "admin", {
        "username": "recovery.failure", "password": "Recovery-test-682",
        "full_name": "Recovery test", "phone": "+255799998101", "roles": ["OVERSIGHT"],
    })
    client.post("/auth/login", data={"username": user["username"], "password": "Wrong-test-682"})
    client.post("/auth/login", data={"username": "recovery.missing", "password": "Wrong-test-682"})
    rows = api.get("/admin/login-failures", "admin")
    assert any(row["username"] == user["username"] and row["reason"] == "bad_password" for row in rows)
    assert any(row["username"] == "recovery.missing" and row["reason"] == "unknown_user" for row in rows)
    filtered = api.get("/admin/login-failures?username=recovery.failure", "admin")
    assert filtered and all(row["username"] == user["username"] for row in filtered)
    for _ in range(4):
        client.post("/auth/login", data={"username": user["username"], "password": "Wrong-test-682"})
    client.post("/auth/login", data={"username": user["username"], "password": "Recovery-test-682"})
    assert api.get("/admin/login-failures?username=recovery.failure", "admin")[0]["reason"] == "locked"
    api.post(f"/admin/users/{user['id']}/deactivate", "admin")
    api.post(f"/admin/users/{user['id']}/unlock", "admin")
    client.post("/auth/login", data={"username": user["username"], "password": "Recovery-test-682"})
    assert api.get("/admin/login-failures?username=recovery.failure", "admin")[0]["reason"] == "inactive"
    for role in ("supervisor1", "tofficer1", "fhifin1", "central1"):
        api.get("/admin/login-failures", role, expect=403)
        api.post("/admin/user-password-reset", role, {
            "new_password": "Temporary-test-947", "confirmation": "RESET NON-SUPER-ADMIN PASSWORDS",
            "expected_count": 0, "reason": "Testing access restrictions",
        }, expect=403)
    assert "Recovery-test-682" not in str(rows) and "Wrong-test-682" not in str(rows)


def test_bulk_reset_preserves_all_super_admins_and_revokes_other_sessions(api, client, db):
    extra = api.post("/admin/users", "admin", {
        "username": "recovery.super", "password": "Protected-test-682",
        "full_name": "Protected test", "phone": "+255799998102", "roles": ["SUPER_ADMIN"],
    })
    target = db.query(User).filter_by(username="clerk1").one()
    old_token = create_access_token(target)
    protected_ids = set(db.execute(text(
        "select ur.user_id from user_roles ur join roles r on r.id=ur.role_id where r.name='SUPER_ADMIN'"
    )).scalars())
    assert extra["id"] in protected_ids and len(protected_ids) >= 2
    db.commit()
    keys = ("hashed_password", "must_change_password", "password_changed_at", "failed_login_count", "locked_until", "is_active")
    snapshot = {user.id: {key: getattr(user, key) for key in keys} for user in db.query(User).all()}
    # Restore the real pre-test state, not the synthetic lockout, on teardown.
    target.failed_login_count = 4
    target.locked_until = utcnow() + timedelta(hours=1)
    db.commit()
    count = len(snapshot) - len(protected_ids)
    body = {"confirmation": "RESET NON-SUPER-ADMIN PASSWORDS",
            "expected_count": count, "reason": "Recover accounts after sign-in failures"}
    try:
        api.post("/admin/user-password-reset", "admin", {**body, "confirmation": "wrong"}, expect=422)
        api.post("/admin/user-password-reset", "admin", {**body, "expected_count": count + 1}, expect=409)
        db.expire_all()
        assert all(user.hashed_password == snapshot[user.id]["hashed_password"] for user in db.query(User))
        result = api.post("/admin/user-password-reset", "admin", body)
        assert (result["reset_count"], result["super_admins_unchanged"]) == (count, len(protected_ids))
        # Each account gets its own random password, shown once: one leaked password opens one account only.
        issued = {row["username"]: row["temporary_password"] for row in result["passwords"]}
        assert len(issued) == count and len(set(issued.values())) == count and all(len(p) == 12 for p in issued.values())
        clerk_password = issued["clerk1"]
        db.expire_all()
        for user in db.query(User):
            if user.id in protected_ids:
                assert {key: getattr(user, key) for key in keys} == snapshot[user.id]
            else:
                assert user.hashed_password != snapshot[user.id]["hashed_password"]
                assert user.must_change_password and user.password_changed_at
                assert user.failed_login_count == 0 and user.locked_until is None
                assert user.is_active == snapshot[user.id]["is_active"]
        assert verify_password(issued[target.username], db.get(User, target.id).hashed_password)
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401
        signed_in = client.post("/auth/login", data={"username": "clerk1", "password": clerk_password})
        assert signed_in.status_code == 200 and signed_in.json()["must_change_password"]
        headers = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
        assert client.get("/worklogs", headers=headers).status_code == 403
        changed = client.post("/auth/change-password", headers=headers, json={
            "current_password": clerk_password, "new_password": "Individual-test-983",
        })
        assert changed.status_code == 200
        audit_text = str(api.get("/admin/audit-events", "admin"))
        assert not any(password in audit_text for password in issued.values())
    finally:
        db.rollback()
        for uid, values in snapshot.items():
            db.query(User).filter_by(id=uid).update(values)
        db.commit()


def test_a_device_blocked_after_wrong_passwords_can_be_cleared_or_reset(api, client):
    user = api.post("/admin/users", "admin", {
        "username": "recovery.blocked", "password": "Recovery-test-731",
        "full_name": "Recovery blocked", "phone": "+255799998131", "roles": ["OVERSIGHT"],
    })
    wrong = lambda: client.post("/auth/login", data={"username": "recovery.blocked", "password": "Wrong-test-731"})
    for _ in range(5):
        wrong()
    blocked = client.post("/auth/login", data={"username": "recovery.blocked", "password": "Recovery-test-731"})
    assert blocked.status_code == 429  # this device waits; the account itself is not locked
    listed = next(u for u in api.get("/admin/users", "admin") if u["id"] == user["id"])
    assert listed["is_locked"] is False and listed["failed_signins"] == 5  # so the screen offers "Clear failed sign-ins"
    row = api.get("/admin/login-failures?username=recovery.blocked", "admin")[0]
    assert (row["user_id"], row["blocked"], row["is_locked"], row["failed_signins"]) == (user["id"], True, False, 5)

    api.post(f"/admin/users/{user['id']}/unlock", "admin")
    assert next(u for u in api.get("/admin/users", "admin") if u["id"] == user["id"])["failed_signins"] == 0
    assert client.post("/auth/login", data={"username": "recovery.blocked", "password": "Recovery-test-731"}).status_code == 200

    # A password reset also lets the blocked device try again.
    for _ in range(5):
        wrong()
    api.call("POST", f"/admin/users/{user['id']}/reset-password", "admin", json={"new_password": "Temporary-test-731"}, expect=204)
    assert api.get("/admin/login-failures?username=recovery.blocked", "admin")[0]["blocked"] is False
    assert client.post("/auth/login", data={"username": "recovery.blocked", "password": "Temporary-test-731"}).status_code == 200
    unknown = client.post("/auth/login", data={"username": "recovery.nobody", "password": "x"})
    assert unknown.status_code == 400
    assert api.get("/admin/login-failures?username=recovery.nobody", "admin")[0]["user_id"] is None
