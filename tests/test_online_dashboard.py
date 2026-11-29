import re
import time

import pytest

from room_store import RoomStore

PIN = "12345678"
NURSE_PIN, VIEWER_PIN = "22222222", "33333333"
BASE = "https://quiet-river.trycloudflare.com"
PAGES = ["/", "/room/1/trends", "/room/1/events", "/room/1/limits", "/room/1/system"]
CONTROLS = [("/room/1/profile", {"temp_c_low": 20, "temp_c_high": 27, "hold_s": 9}), ("/room/1/silence", {"token": "t"}),
            ("/room/1/acknowledge", {"alert_id": "a"}), ("/room/1/occupancy", {"mode": "occupied"}), ("/signout", {})]


class FakeTunnel:
    def __init__(self, state="active", url=BASE + "/", reason=None, **extra):
        self.value = {"state": state, "url": url, "reason": reason, "attempt": 1, "attempts": 6,
                      "retry_in_s": None, **extra}
        self.calls = []

    def state(self):
        return dict(self.value)

    def start(self):
        self.calls.append("start")
        self.value.update(state="starting", url=None, reason=None)

    def stop(self):
        self.calls.append("stop")
        self.value.update(state="off", url=None, reason=None)


@pytest.fixture
def online(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app
    from online_auth import LoginLimiter
    from users import UserStore

    (tmp_path / "secret.yaml").write_text("password_hash: old\nsecret_key: " + "k" * 64 + "\n")
    from online_auth import read_secret
    secret = read_secret(tmp_path / "secret.yaml")
    users = UserStore(tmp_path / "users.yaml")
    users.add("sara", "admin", PIN)
    users.add("anna", "nurse", NURSE_PIN)
    users.add("vera", "viewer", VIEWER_PIN)
    path = tmp_path / "room.sqlite3"
    clock = [0.0]
    app = create_app(path, online=True, secret=secret, users=users, tunnel=FakeTunnel(),
                     limiter=LoginLimiter(clock=lambda: clock[0]))
    return app.test_client(), RoomStore(path), secret, clock


def csrf(client, path="/signin"):
    page = client.get(path, base_url=BASE).get_data(as_text=True)
    match = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert match, page
    return match.group(1)


def sign_in(client, pin=PIN, headers=None, name="sara"):
    token = csrf(client)
    return client.post("/signin", data={"name": name, "pin": pin, "csrf_token": token, "next": "/room/1/limits"},
                       base_url=BASE, headers=headers or {})


@pytest.mark.parametrize("path", PAGES + ["/users", "/rooms"])
def test_online_view_needs_sign_in(online, path):
    client = online[0]
    response = client.get(path, base_url=BASE)
    assert response.status_code == 303 and response.headers["Location"].startswith("/signin?next=")
    assert "temp_c" not in response.get_data(as_text=True)


def test_online_data_calls_answer_401_without_sign_in(online):
    client = online[0]
    for path in ("/api/room/1", "/api/rooms"):
        response = client.get(path, base_url=BASE)
        assert response.status_code == 401 and response.json == {"error": "signed_out"}
    assert client.get("/signin", base_url=BASE).status_code == 200
    assert client.get("/static/room.js", base_url=BASE).status_code == 200


def test_expired_session_api_returns_401(online, monkeypatch):
    client = online[0]
    sign_in(client)
    assert client.get("/api/room/1", base_url=BASE).status_code == 200
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 9 * 3600)
    assert client.get("/api/room/1", base_url=BASE).status_code == 401
    assert client.get("/", base_url=BASE).status_code == 303


def test_removed_user_is_signed_out_at_the_next_request(online, tmp_path):
    from users import UserStore
    client = online[0]
    sign_in(client, NURSE_PIN, name="anna")
    assert client.get("/api/room/1", base_url=BASE).status_code == 200
    UserStore(tmp_path / "users.yaml").remove("anna")
    assert client.get("/api/room/1", base_url=BASE).status_code == 401


def test_page_shows_signed_out_on_401():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "src"
    for script in ("room.js", "rooms.js"):
        text = (root / "static" / script).read_text()
        assert "401" in text and "Signed out" in text
    for template in ("room.html", "all_rooms.html"):
        assert "Signed out · sign in again" in (root / "templates" / template).read_text()


@pytest.mark.parametrize("path, form", CONTROLS)
def test_online_controls_are_refused_without_sign_in(online, path, form):
    client, store = online[0], online[1]
    assert client.post(path, data=form, base_url=BASE).status_code == 403
    token = csrf(client)
    assert client.post(path, data={**form, "csrf_token": token}, base_url=BASE).status_code == 403
    assert store.load_profile() is None and store.read("occupancy_override") is None


def test_online_controls_need_the_session_csrf_token(online):
    client, store = online[0], online[1]
    assert sign_in(client).status_code == 303
    form = {"temp_c_low": 20, "temp_c_high": 27, "hold_s": 9}
    assert client.post("/room/1/profile", data=form, base_url=BASE).status_code == 403
    assert client.post("/room/1/profile", data={**form, "csrf_token": "forged"}, base_url=BASE).status_code == 403
    assert store.load_profile() is None
    token = csrf(client, "/room/1/limits")
    assert client.post("/room/1/profile", data={**form, "csrf_token": token}, base_url=BASE).status_code == 303
    assert store.load_profile() == {"limits": {"temp_c": [20, 27]}, "hold_s": 9}


def test_sign_in_needs_its_csrf_token(online):
    client = online[0]
    csrf(client)
    response = client.post("/signin", data={"name": "sara", "pin": PIN}, base_url=BASE)
    assert response.status_code == 403


def test_signed_in_session_expires_after_its_lifetime(online, monkeypatch):
    client = online[0]
    sign_in(client)
    token = csrf(client, "/room/1/limits")
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 9 * 3600)
    response = client.post("/room/1/profile", data={"hold_s": 9, "csrf_token": token}, base_url=BASE)
    assert response.status_code == 403


def test_sign_in_and_out_are_recorded_with_the_name_but_without_secrets(online):
    client, store, secret, _ = online
    assert sign_in(client, "00000000").status_code == 401
    assert sign_in(client, "00000000", name="12345678").status_code == 401
    assert sign_in(client).headers["Location"].endswith("/room/1/limits")
    token = csrf(client, "/")
    assert client.post("/signout", data={"csrf_token": token}, base_url=BASE).status_code == 303
    events = store.events()
    assert [event["kind"] for event in events] == ["online_signed_out", "online_signed_in",
                                                    "online_signin_failed", "online_signin_failed"]
    messages = [event["message"] for event in events]
    assert messages[0].startswith("sara") and "sara" in messages[1]
    assert "unknown user" in messages[2] and "sara" in messages[3]
    text = repr(events)
    for hidden in (PIN, "00000000", secret["secret_key"], "12345678"):
        assert hidden not in text
    assert client.post("/room/1/profile", data={"hold_s": 9, "csrf_token": token}, base_url=BASE).status_code == 403


def test_sign_in_is_rate_limited_per_client_and_per_name(online):
    client, _, _, clock = online
    one = {"CF-Connecting-IP": "203.0.113.1"}
    for _ in range(5):
        assert sign_in(client, "00000000", one).status_code == 401
    response = sign_in(client, PIN, one)
    assert response.status_code == 429
    assert "Too many failed sign-ins" in response.get_data(as_text=True)
    other = client.application.test_client()
    assert sign_in(other, PIN, {"CF-Connecting-IP": "203.0.113.2"}).status_code == 429  # same name, other client
    assert sign_in(other, NURSE_PIN, {"CF-Connecting-IP": "203.0.113.2"}, name="anna").status_code == 303
    clock[0] += 301
    assert sign_in(client, PIN, one).status_code == 303


def test_online_origin_sends_protective_headers(online):
    client = online[0]
    sign_in(client)
    for path in ("/", "/api/room/1", "/signin"):
        headers = client.get(path, base_url=BASE).headers
        assert headers["Cache-Control"] == "no-store"
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Referrer-Policy"] == "no-referrer"
        policy = headers["Content-Security-Policy"]
        assert "default-src 'self'" in policy and "frame-ancestors 'none'" in policy
        assert "unsafe-inline" not in policy


def test_session_cookie_is_secure_httponly_and_strict(online):
    client = online[0]
    cookie = client.get("/signin", base_url=BASE).headers["Set-Cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie


@pytest.mark.parametrize("path", PAGES)
def test_pages_have_no_inline_script_or_style(online, path):
    sign_in(online[0])
    page = online[0].get(path, base_url=BASE).get_data(as_text=True)
    assert "style=" not in page
    assert not re.search(r"<script(?![^>]*\bsrc=)", page)
    assert not re.search(r"\son[a-z]+=", page)


def test_no_secret_appears_in_pages_or_data(online):
    client, _, secret, _ = online
    sign_in(client)
    texts = [client.get(path, base_url=BASE).get_data(as_text=True)
             for path in PAGES + ["/api/room/1", "/users", "/signin"]]
    for text in texts:
        for hidden in (PIN, NURSE_PIN, secret["secret_key"], "pbkdf2", "scrypt:"):
            assert hidden not in text


def test_viewer_cannot_post_controls(online):
    client, store, _, _ = online
    sign_in(client, VIEWER_PIN, name="vera")
    token = csrf(client, "/room/1/limits")
    for path, form in CONTROLS[:-1]:
        assert client.post(path, data={**form, "csrf_token": token}, base_url=BASE).status_code == 403
    assert store.load_profile() is None and store.read("occupancy_override") is None
    assert store.read("alarm_silence") is None and store.read("communication_ack") is None
    page = client.get("/room/1/limits", base_url=BASE).get_data(as_text=True)
    assert re.search(r"<button[^>]*data-control[^>]*disabled", page)
    assert "/users" not in page


def test_nurse_can_silence_ack_occupancy_and_limits(online):
    client, store, _, _ = online
    now = time.time()
    store.write("status", {"updated_at": now, "alarm": {"silence_token": "tok"}, "restored_id": "r1"})
    sign_in(client, NURSE_PIN, name="anna")
    token = csrf(client, "/room/1/limits")
    ok = lambda path, form: client.post(path, data={**form, "csrf_token": token}, base_url=BASE).status_code
    assert ok("/room/1/profile", {"temp_c_low": 20, "temp_c_high": 27, "hold_s": 9}) == 303
    assert ok("/room/1/silence", {"token": "tok"}) == 303
    assert ok("/room/1/acknowledge", {"alert_id": "r1"}) == 303
    assert ok("/room/1/occupancy", {"mode": "occupied"}) == 303
    assert store.read("alarm_silence") == "tok" and store.read("alarm_silence_by") == "anna (online)"
    assert store.read("communication_ack_by") == "anna (online)"
    assert store.read("occupancy_override")["by"] == "anna"
    assert any("saved by anna (online)" in event["message"] for event in store.events())


def test_only_admin_manages_users_and_rooms(online):
    client, _, _, _ = online
    sign_in(client, NURSE_PIN, name="anna")
    token = csrf(client, "/room/1/limits")
    assert client.get("/users", base_url=BASE).status_code == 403
    assert client.get("/rooms", base_url=BASE).status_code == 403
    assert client.post("/rooms/add", data={"name": "x", "board": "simulated", "csrf_token": token,
                                           "admin_pin": NURSE_PIN}, base_url=BASE).status_code == 403
    for path, form in [("/users/add", {"name": "x1", "role": "admin", "pin": "11112222"}),
                       ("/users/remove", {"name": "vera"}), ("/users/reset-pin", {"name": "sara", "pin": "11112222"})]:
        assert client.post(path, data={**form, "csrf_token": token, "admin_pin": NURSE_PIN},
                           base_url=BASE).status_code == 403


def test_admin_change_needs_pin_again_and_writes_event(online, tmp_path):
    from users import UserStore
    client, store, _, _ = online
    sign_in(client)
    token = csrf(client, "/users")
    form = {"name": "omar", "role": "nurse", "pin": "44445555", "csrf_token": token}
    assert client.post("/users/add", data=form, base_url=BASE).status_code == 403
    assert client.post("/users/add", data={**form, "admin_pin": "00000000"}, base_url=BASE).status_code == 403
    users = UserStore(tmp_path / "users.yaml")
    assert users.get("omar") is None
    assert client.post("/users/add", data={**form, "admin_pin": PIN}, base_url=BASE).status_code == 200
    assert users.get("omar").role == "nurse"
    assert any(event["message"] == "User omar added (nurse) by sara (online)." for event in store.events())
    page = client.get("/users", base_url=BASE).get_data(as_text=True)
    assert "44445555" not in page
    assert client.post("/users/remove", data={"name": "sara", "csrf_token": token, "admin_pin": PIN},
                       base_url=BASE).status_code == 400 or users.get("sara")  # sara is not the last admin only if another exists
    assert client.post("/users/reset-pin", data={"name": "omar", "pin": "55556666", "csrf_token": token,
                                                 "admin_pin": PIN}, base_url=BASE).status_code == 200
    assert users.check("omar", "55556666")


def test_cannot_remove_last_admin_on_the_page(online, tmp_path):
    from users import UserStore
    client = online[0]
    sign_in(client)
    token = csrf(client, "/users")
    response = client.post("/users/remove", data={"name": "sara", "csrf_token": token, "admin_pin": PIN}, base_url=BASE)
    assert response.status_code == 400 and "last admin" in response.get_data(as_text=True)
    assert UserStore(tmp_path / "users.yaml").get("sara")


def test_online_secret_file_is_not_changed_by_user_actions(online, tmp_path):
    import os
    secret_file = tmp_path / "secret.yaml"
    before = (secret_file.read_bytes(), os.stat(secret_file).st_mtime_ns)
    client = online[0]
    sign_in(client)
    token = csrf(client, "/users")
    client.post("/users/add", data={"name": "omar", "role": "viewer", "pin": "44445555", "csrf_token": token,
                                    "admin_pin": PIN}, base_url=BASE)
    client.post("/signout", data={"csrf_token": token}, base_url=BASE)
    assert (secret_file.read_bytes(), os.stat(secret_file).st_mtime_ns) == before


def test_local_counts_as_admin_by_local(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app
    from users import UserStore
    path = tmp_path / "room.sqlite3"
    users = UserStore(tmp_path / "users.yaml")
    client = create_app(path, users=users).test_client()
    assert client.get("/users").status_code == 200
    assert client.post("/users/add", data={"name": "omar", "role": "admin", "pin": "44445555"}).status_code == 200
    assert users.get("omar").role == "admin"
    assert client.post("/room/1/profile", data={"temp_c_low": 20, "temp_c_high": 27, "hold_s": 9}).status_code == 303
    assert client.post("/room/1/occupancy", data={"mode": "occupied"}).status_code == 303
    store = RoomStore(path)
    assert store.read("occupancy_override")["by"] == "local"
    messages = [event["message"] for event in store.events()]
    assert "Patient limits saved by local." in messages and "User omar added (admin) by local." in messages


def test_cross_site_posts_are_refused_online(online):
    client = online[0]
    sign_in(client)
    token = csrf(client, "/room/1/limits")
    response = client.post("/room/1/profile", data={"hold_s": 9, "csrf_token": token}, base_url=BASE,
                           headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 403


def test_local_origin_has_no_sign_in_and_keeps_controls(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app

    client = create_app(tmp_path / "room.sqlite3", tunnel=FakeTunnel()).test_client()
    page = client.get("/room/1/system").get_data(as_text=True)
    assert "Sign in" not in page and "Online link active" in page and BASE in page
    assert "Copy link" in page
    assert client.get("/signin").status_code == 404
    assert client.post("/room/1/profile", data={"hold_s": 9}).status_code == 303
    assert client.get("/api/room/1").json["online"]["url"] == BASE + "/"
    assert "Content-Security-Policy" not in client.get("/room/1/").headers


@pytest.mark.parametrize("state, words", [
    ({"state": "off", "url": None, "reason": None}, "Online access: off"),
    ({"state": "starting", "url": None, "reason": None}, "Online access: starting"),
    ({"state": "failed", "url": None, "reason": "cloudflared not found"},
     "Online access failed: cloudflared not found"),
    ({"state": "starting", "url": None, "reason": "cloudflared stopped (exit code 1): 429 Too Many Requests",
      "attempt": 3, "retry_in_s": 20}, "Online access: starting (attempt 3 of 6, retrying in 20 s)"),
    ({"state": "starting", "url": None, "reason": "cloudflared stopped (exit code 1): 429 Too Many Requests",
      "attempt": 3}, "Last attempt: cloudflared stopped (exit code 1): 429 Too Many Requests"),
    ({"state": "failed", "url": None, "reason": "cloudflared stopped (exit code 1): 429 Too Many Requests"},
     "Online access failed: cloudflared stopped (exit code 1): 429 Too Many Requests")])
def test_local_system_page_shows_the_tunnel_state(tmp_path, state, words):
    pytest.importorskip("flask")
    from dashboard import create_app

    tunnel = FakeTunnel(**state)
    page = create_app(tmp_path / "room.sqlite3", tunnel=tunnel).test_client().get("/room/1/system").get_data(as_text=True)
    assert words in page


def test_online_app_needs_a_secret(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app

    with pytest.raises(ValueError):
        create_app(tmp_path / "room.sqlite3", online=True, secret=None, users=None)


def test_add_user_command_asks_for_the_pin_and_stores_a_hash(tmp_path, monkeypatch, capsys):
    pytest.importorskip("flask")
    import dashboard
    from users import UserStore

    answers = iter(["12345678", "12345678"])
    monkeypatch.setattr(dashboard.getpass, "getpass", lambda prompt: next(answers))
    users_path = tmp_path / "users.yaml"
    assert dashboard.main(["--add-user", "sara", "--role", "admin", "--users", str(users_path)]) == 0
    assert UserStore(users_path).check("sara", "12345678").role == "admin"
    assert "12345678" not in users_path.read_text() + capsys.readouterr().out
    assert dashboard.main(["--list-users", "--users", str(users_path)]) == 0
    assert "sara\tadmin" in capsys.readouterr().out
    assert dashboard.main(["--add-user", "bert", "--users", str(users_path)]) == 1  # no role


def test_set_password_option_is_gone():
    pytest.importorskip("flask")
    import dashboard
    with pytest.raises(SystemExit):
        dashboard.main(["--set-password"])


def test_online_without_an_admin_runs_the_local_dashboard_only(tmp_path, monkeypatch, capsys):
    pytest.importorskip("flask")
    import dashboard
    from flask import Flask

    ran = []
    monkeypatch.setattr(Flask, "run", lambda self, **kwargs: ran.append(kwargs))
    started = []
    monkeypatch.setattr(dashboard, "start_online", lambda *args, **kwargs: started.append(args))
    assert dashboard.main(["--online", "--db", str(tmp_path / "r.sqlite3"),
                           "--secret", str(tmp_path / "absent.yaml"), "--users", str(tmp_path / "u.yaml")]) == 0
    assert ran == [{"host": "127.0.0.1", "port": 5000}] and not started
    assert "--add-user NAME --role admin" in capsys.readouterr().out


def test_tunnel_changes_are_recorded_as_events_without_the_link(tmp_path):
    pytest.importorskip("flask")
    from dashboard import record_tunnel_change

    store = RoomStore(tmp_path / "r.sqlite3")
    base = {"url": None, "reason": None, "attempt": 1, "attempts": 6, "retry_in_s": None}
    reason = "cloudflared stopped (exit code 1): 429 Too Many Requests"
    record_tunnel_change(store, {**base, "state": "starting"})
    record_tunnel_change(store, {**base, "state": "starting", "reason": reason, "attempt": 2, "retry_in_s": 5})
    record_tunnel_change(store, {**base, "state": "starting", "reason": reason, "attempt": 2})
    record_tunnel_change(store, {**base, "state": "active", "url": BASE, "attempt": 2})
    record_tunnel_change(store, {**base, "state": "failed", "reason": "cloudflared not found"})
    record_tunnel_change(store, {**base, "state": "off"})
    events = store.events()
    assert [(e["kind"], e["message"]) for e in events] == [
        ("online_stopped", "Online access stopped"),
        ("online_failed", "Online access failed: cloudflared not found"),
        ("online_started", "Online access started (sign-in needed)"),
        ("online_retry", "Online access: " + reason + ". Attempt 2 of 6 in 5 s."),
        ("online_starting", "Online access starting (cloudflared started)")]
    assert BASE not in repr(events)


def local_controls(page):
    return re.findall(r'<form[^>]*action="/online/(retry|stop)"[^>]*>.*?</form>', page, re.S)


@pytest.mark.parametrize("state, shown", [("failed", "retry"), ("off", "retry"), ("starting", "stop"),
                                          ("active", "stop")])
def test_local_system_page_has_retry_and_stop_controls(tmp_path, state, shown):
    pytest.importorskip("flask")
    from dashboard import create_app

    page = create_app(tmp_path / "r.sqlite3", tunnel=FakeTunnel(state)).test_client().get("/room/1/system").get_data(
        as_text=True)
    forms = re.findall(r'(<form[^>]*action="/online/(retry|stop)"[^>]*>)(.*?)</form>', page, re.S)
    assert {name for _, name, _ in forms} == {"retry", "stop"}
    for tag, name, body in forms:
        assert "data-control" in body and 'method="post"' in tag
        assert ("hidden" in tag) == (name != shown)
    assert ("Start online access" if state == "off" else "Retry online access") in page
    assert "Stop online access" in page


def test_local_retry_and_stop_start_and_stop_the_tunnel(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app

    tunnel = FakeTunnel("failed", url=None, reason="cloudflared stopped (exit code 1)")
    client = create_app(tmp_path / "r.sqlite3", tunnel=tunnel).test_client()
    response = client.post("/online/retry")
    assert response.status_code == 303 and response.headers["Location"].endswith("/room/1/system")
    assert tunnel.calls == ["start"]
    assert client.post("/online/stop").status_code == 303 and tunnel.calls == ["start", "stop"]


def test_local_retry_refuses_cross_site_posts(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app

    tunnel = FakeTunnel("failed", url=None)
    client = create_app(tmp_path / "r.sqlite3", tunnel=tunnel).test_client()
    assert client.post("/online/retry", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/online/retry", headers={"Origin": "https://evil.example"}).status_code == 403
    assert tunnel.calls == []


def test_without_a_tunnel_there_are_no_online_controls(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app

    client = create_app(tmp_path / "r.sqlite3").test_client()
    assert not local_controls(client.get("/room/1/system").get_data(as_text=True))
    assert client.post("/online/retry").status_code == 404


def test_online_origin_refuses_retry_and_stop_even_signed_in(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app
    from users import UserStore

    users = UserStore(tmp_path / "u.yaml")
    users.add("sara", "admin", PIN)
    tunnel = FakeTunnel("failed", url=None)
    client = create_app(tmp_path / "r.sqlite3", online=True, secret={"secret_key": "k" * 40}, users=users,
                        tunnel=tunnel).test_client()
    assert client.post("/online/retry", base_url=BASE).status_code == 403
    sign_in(client)
    page = client.get("/room/1/system", base_url=BASE).get_data(as_text=True)
    assert not local_controls(page)
    token = csrf(client, "/room/1/limits")
    for path in ("/online/retry", "/online/stop"):
        assert client.post(path, data={"csrf_token": token}, base_url=BASE).status_code == 403
    assert tunnel.calls == []


def test_online_occupancy_override_needs_sign_in_and_records_online(online):
    client, store = online[0], online[1]
    assert client.post("/room/1/occupancy", data={"mode": "occupied"}, base_url=BASE).status_code == 403
    token = csrf(client)
    assert client.post("/room/1/occupancy", data={"mode": "occupied", "csrf_token": token},
                       base_url=BASE).status_code == 403
    assert store.read("occupancy_override") is None
    sign_in(client)
    token = csrf(client, "/")
    assert client.post("/room/1/occupancy", data={"mode": "not_occupied", "csrf_token": token},
                       base_url=BASE).status_code == 303
    stored = store.read("occupancy_override")
    assert stored["mode"] == "not_occupied" and stored["set_from"] == "online"


def test_online_occupancy_buttons_are_disabled_for_a_viewer(online):
    client = online[0]
    sign_in(client, VIEWER_PIN, name="vera")
    page = client.get("/room/1/", base_url=BASE).get_data(as_text=True)
    form = re.search(r'<form[^>]*action="/room/1/occupancy".*?</form>', page, re.S).group(0)
    assert form.count("disabled") == 3
    client = client.application.test_client()
    sign_in(client, NURSE_PIN, name="anna")
    page = client.get("/room/1/", base_url=BASE).get_data(as_text=True)
    assert "disabled" not in re.search(r'<form[^>]*action="/room/1/occupancy".*?</form>', page, re.S).group(0)
