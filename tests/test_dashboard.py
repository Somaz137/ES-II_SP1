import re
import time

import pytest

from room_store import RoomStore


def test_dashboard_renders_and_saves_profile(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app

    path = tmp_path / "demo.sqlite3"
    client = create_app(path, demo=True).test_client()
    response = client.get("/room/1/")
    assert response.status_code == 200
    assert b"SIMULATED" in response.data
    assert client.get("/api/room/1").json["status"] is None
    response = client.post("/room/1/profile", data={"temp_c_low": 20, "temp_c_high": 27, "hold_s": 9})
    assert response.status_code == 303
    store = RoomStore(path)
    assert store.load_profile() == {"limits": {"temp_c": [20, 27]}, "hold_s": 9}
    assert client.post("/room/1/profile", data={"hold_s": 0}).status_code == 400
    assert client.post("/room/1/profile", data={"hold_s": 9}, headers={"Origin": "http://example.com"}).status_code == 403
    store.write("status", {"communication_alert_id": "example", "communication_timed_out": False,
                           "updated_at": time.time()})
    assert client.post("/room/1/acknowledge", data={"alert_id": "old"}).status_code == 409
    assert client.post("/room/1/acknowledge", data={"alert_id": "example"}).status_code == 303
    assert store.read("communication_ack") == "example"


from types import SimpleNamespace

from monitoring_state import create_monitoring_state, process_serial_line
from room_session import RoomSession
from settings import RUNTIME_DEFAULTS
from status_output import status_record

API_KEYS = {"room", "status", "profile", "profile_error", "trends", "events", "events_has_more",
            "health", "timing", "online", "now"}
HEALTH_KEYS = {"monitor", "serial", "bme680", "dust", "occupancy", "profile", "alarm", "bsec_state"}
LINE = '{"type":"reading","temp_c":%s,"humidity_pct":48,"pressure_hpa":1008,"gas_ohms":12000}'


@pytest.fixture
def app_store(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app

    path = tmp_path / "room.sqlite3"
    return create_app(path).test_client(), RoomStore(path)


def publish_live(store, temps, *, timing=None, occupancy="occupied", extra=None):
    """Run real readings through the session with the wall clock anchored to now."""
    session = RoomSession(store, timing=timing)
    state = create_monitoring_state(0, 120, 120)
    transport = SimpleNamespace(connected=True, last_error=None)
    anchor = time.time() - 3 * (len(temps) - 1)
    for index, temp in enumerate(temps):
        now = 3 * index
        state = process_serial_line(state, LINE % temp, now)
        state = process_serial_line(state, '{"type":"dust","sensor_mv":920}', now)
        status = status_record(state, now, transport, monotonic_origin=0, utc_origin=anchor)
        status.update(extra or {"occupancy_source": "camera", "occupancy_observation_age_s": 4})
        session.update(status, now, anchor + now, occupancy)
    return session


def test_api_without_status_uses_defaults(app_store):
    client, _ = app_store
    data = client.get("/api/room/1").json
    assert set(data) == API_KEYS
    assert data["status"] is None and data["profile"] is None and data["profile_error"] is None
    assert data["timing"] == RUNTIME_DEFAULTS
    assert data["events"] == [] and data["events_has_more"] is False
    assert set(data["health"]) == HEALTH_KEYS
    assert data["health"]["monitor"] == {"state": "waiting", "updated_at": None, "age_s": None}
    assert data["health"]["serial"]["state"] == "unknown"
    assert set(data["trends"]) == {"temp_c", "humidity_pct", "pressure_hpa", "gas_ohms", "dust_mv",
                                   "air_quality", "dust_ugm3"}
    assert data["trends"]["gas_ohms"] == {"name": "Gas resistance", "unit": "Ω",
                                          "limit_checked": False, "estimate": False, "buckets": []}
    assert data["trends"]["air_quality"] == {"name": "Air quality index", "unit": "",
                                             "limit_checked": False, "estimate": True, "buckets": []}
    assert data["trends"]["dust_ugm3"]["estimate"] is True
    assert data["trends"]["temp_c"]["limit_checked"] is True
    assert abs(data["now"] - time.time()) < 5


def test_api_returns_alert_profile_trends_and_health(app_store):
    client, store = app_store
    profile = {"limits": {"temp_c": [20, 27]}, "hold_s": 3}
    store.save_profile(profile)
    timing = {**RUNTIME_DEFAULTS, "status_stale_after_s": 30, "fault_check_interval_s": 5}
    publish_live(store, [31, 31, 31], timing=timing)
    data = client.get("/api/room/1?metric=ignored").json
    assert data["profile"] == {**profile, "label": ""} and data["timing"] == timing
    alert = data["status"]["limit_alerts"][0]
    assert {key: alert[key] for key in ("metric", "direction", "limit", "value")} == {
        "metric": "temp_c", "direction": "high", "limit": 27, "value": 31}
    assert data["status"]["limit_monitoring"]["state"] == "running"
    assert [event["kind"] for event in data["events"]] == ["limit_alert"]
    assert set(data["events"][0]) == {"id", "at", "kind", "message"}
    for key in ("temp_c", "humidity_pct", "pressure_hpa", "gas_ohms", "dust_mv"):
        assert data["trends"][key]["buckets"], key
        assert set(data["trends"][key]["buckets"][0]) == {"at", "avg", "min", "max"}
    temps = data["trends"]["temp_c"]["buckets"]
    assert [bucket["at"] for bucket in temps] == sorted(bucket["at"] for bucket in temps)
    health = data["health"]
    assert health["monitor"]["state"] == "current" and health["monitor"]["age_s"] < 5
    assert health["serial"]["state"] == "connected" and health["serial"]["error"] is None
    assert health["bme680"]["state"] == "fresh" and health["bme680"]["measurement_current"]
    assert health["dust"]["state"] == "fresh"
    assert health["occupancy"] == {"state": "occupied", "reported_state": "occupied",
                                   "source": "camera", "observation_age_s": pytest.approx(4, abs=2),
                                       "override": None, "camera": None}
    assert health["profile"] == {"state": "loaded", "reported_state": "loaded", "error": None}


def test_health_ages_count_from_server_time_and_overdue_status_is_not_current(app_store):
    client, store = app_store
    publish_live(store, [24], extra={"occupancy_source": "none", "occupancy_observation_age_s": None},
                 occupancy="unknown")
    status = store.read("status")
    status["updated_at"] -= 40
    store.write("status", status)
    health = client.get("/api/room/1").json["health"]
    assert health["monitor"]["state"] == "overdue" and health["monitor"]["age_s"] >= 40
    assert health["bme680"]["measurement_age_s"] >= 40
    assert health["bme680"]["state"] == "unknown" and health["bme680"]["reported_state"] == "fresh"
    assert health["occupancy"]["source"] == "none" and health["occupancy"]["observation_age_s"] is None
    assert health["profile"]["reported_state"] == "none"


def test_events_page_through_query_parameters(app_store):
    client, store = app_store
    store.publish({}, [], [("fault", f"Event {n}.") for n in range(5)], 100)
    first = client.get("/api/room/1?limit=2").json
    assert [event["message"] for event in first["events"]] == ["Event 4.", "Event 3."]
    assert first["events_has_more"] is True
    older = client.get(f"/api/room/1?limit=10&events_before={first['events'][-1]['id']}").json
    assert [event["message"] for event in older["events"]] == ["Event 2.", "Event 1.", "Event 0."]
    assert older["events_has_more"] is False
    store.publish({}, [], [("fault", "More.")] * 250, 100)
    assert len(client.get("/api/room/1?limit=1000").json["events"]) == 200
    for query in ("limit=0", "limit=x", "events_before=-1", "events_before=abc"):
        assert client.get("/api/room/1?" + query).status_code == 400, query


def test_dashboard_reports_its_own_profile_error(app_store):
    client, store = app_store
    store.profile_path.write_text("[]", encoding="utf-8")
    data = client.get("/api/room/1").json
    assert data["profile"] is None and data["profile_error"]


@pytest.mark.parametrize("form, message", [
    ({"temp_c_low": "20", "hold_s": "9"}, "Enter both Temperature limits, or leave both blank."),
    ({"humidity_pct_high": "60", "hold_s": "9"}, "Enter both Humidity limits, or leave both blank."),
    ({"temp_c_low": "20", "temp_c_high": "27", "hold_s": ""}, "Enter the sustained duration in seconds."),
    ({"temp_c_low": "20", "temp_c_high": "abc", "hold_s": "9"}, "Temperature upper limit must be a finite number."),
    ({"temp_c_low": "inf", "temp_c_high": "27", "hold_s": "9"}, "Temperature lower limit must be a finite number."),
    ({"temp_c_low": "27", "temp_c_high": "20", "hold_s": "9"}, "Temperature lower limit must be less than the upper limit."),
    ({"hold_s": "-1"}, "The sustained duration must be positive."),
    ({"hold_s": "soon"}, "The sustained duration must be a finite number of seconds."),
])
def test_profile_form_errors_name_the_field_and_keep_input(app_store, form, message):
    client, store = app_store
    response = client.post("/room/1/profile", data=form)
    assert response.status_code == 400
    page = response.get_data(as_text=True)
    assert message in page
    assert "could not convert" not in page
    for key, value in form.items():
        if value:
            assert f'name="{key}" value="{value}"' in page or f'name="{key}" required value="{value}"' in page
    assert store.load_profile() is None


@pytest.mark.parametrize("status", [
    {"communication_alert_id": "token", "updated_at": time.time()},
    {"communication_alert_id": "token", "communication_timed_out": False},
    {"communication_alert_id": "token", "communication_timed_out": False, "updated_at": "now"},
])
def test_acknowledge_with_incomplete_status_is_rejected(app_store, status):
    client, store = app_store
    store.write("status", status)
    assert client.post("/room/1/acknowledge", data={"alert_id": "token"}).status_code == 409
    assert store.read("communication_ack") is None


def test_acknowledge_uses_published_staleness_limit(app_store):
    client, store = app_store
    status = {"communication_alert_id": "token", "communication_timed_out": False,
              "updated_at": time.time() - 20}
    store.write("status", status)
    assert client.post("/room/1/acknowledge", data={"alert_id": "token"}).status_code == 409
    store.write("status", {**status, "timing": {**RUNTIME_DEFAULTS, "status_stale_after_s": 30}})
    assert client.post("/room/1/acknowledge", data={"alert_id": "token"}).status_code == 303
    store.write("status", {**status, "communication_timed_out": True, "updated_at": time.time()})
    assert client.post("/room/1/acknowledge", data={"alert_id": "token"}).status_code == 409


def test_requests_for_other_hosts_and_cross_site_posts_are_refused(app_store):
    client, _ = app_store
    assert client.get("/api/room/1", headers={"Host": "example.com"}).status_code == 403
    assert client.get("/room/1/", headers={"Host": "localhost:5000"}).status_code == 200
    assert client.post("/room/1/profile", data={"hold_s": "9"},
                       headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_page_lists_every_stored_series(app_store):
    # The overview charts four measurements; pressure, raw gas and dust signals are on the System page.
    client, _ = app_store
    page = client.get("/room/1/").get_data(as_text=True)
    for key in ("temp_c", "humidity_pct", "air_quality", "dust_ugm3"):
        assert f'<button type="button" data-metric="{key}"' in page and f'id="{key}"' in page
    page = client.get("/room/1/system").get_data(as_text=True)
    for key in ("pressure_hpa", "gas_ohms", "dust_mv"):
        assert f'id="{key}"' in page


ALARM = {"wanted_level": 2, "requested_level": 2, "confirmed_level": 2, "state": "confirmed",
         "reason": None, "silenced": False, "silenced_at": None, "silence_token": "run-1",
         "confirmation_age_s": 1.5, "send_error": None}


def test_silence_request_is_stored_for_the_monitor(app_store):
    client, store = app_store
    store.write("status", {"updated_at": time.time(), "alarm": ALARM})
    assert client.post("/room/1/silence", data={"token": "run-1"}).status_code == 303
    assert store.read("alarm_silence") == "run-1"


# updated_at is an age in seconds here: the test turns it into a clock time when it runs, so a
# slow suite does not make the status stale before the test starts.
@pytest.mark.parametrize("status, token, reason", [
    (None, "run-1", "No current monitor status"),
    ({"updated_at": -40, "alarm": ALARM}, "run-1", "No current monitor status"),
    ({"updated_at": "now", "alarm": ALARM}, "run-1", "No current monitor status"),
    ({"updated_at": 0}, "run-1", "No local alarm state"),
    ({"updated_at": 0, "alarm": "on"}, "run-1", "No local alarm state"),
    ({"updated_at": 0, "alarm": {**ALARM, "silence_token": None}}, "run-1",
     "No unsilenced limit alert"),
    ({"updated_at": 0, "alarm": ALARM}, "run-2", "changed"),
    ({"updated_at": 0, "alarm": ALARM}, "", "changed"),
])
def test_silence_without_an_unsilenced_alert_is_rejected(app_store, status, token, reason):
    client, store = app_store
    if status is not None:
        if isinstance(status["updated_at"], int):
            status = {**status, "updated_at": time.time() + status["updated_at"]}
        store.write("status", status)
    response = client.post("/room/1/silence", data={"token": token})
    assert response.status_code == 409
    assert reason in response.get_data(as_text=True)
    assert store.read("alarm_silence") is None


def test_cross_site_silence_is_refused(app_store):
    client, store = app_store
    store.write("status", {"updated_at": time.time(), "alarm": ALARM})
    assert client.post("/room/1/silence", data={"token": "run-1"},
                       headers={"Origin": "http://example.com"}).status_code == 403
    assert client.post("/room/1/silence", data={"token": "run-1"},
                       headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/room/1/silence", data={"token": "run-1"},
                       headers={"Host": "example.com"}).status_code == 403
    assert store.read("alarm_silence") is None


def test_alarm_health_entry(app_store):
    client, store = app_store
    assert client.get("/api/room/1").json["health"]["alarm"] == {
        "state": "unknown", "reported_state": None, "wanted_level": None, "confirmed_level": None,
        "silenced": None, "confirmation_age_s": None}
    store.write("status", {"updated_at": time.time() - 2, "alarm": ALARM})
    data = client.get("/api/room/1").json
    assert data["status"]["alarm"] == ALARM
    health = data["health"]["alarm"]
    assert health["state"] == "confirmed" and health["reported_state"] == "confirmed"
    assert health["wanted_level"] == 2 and health["confirmed_level"] == 2 and health["silenced"] is False
    assert health["confirmation_age_s"] == pytest.approx(3.5, abs=1)
    store.write("status", {"updated_at": time.time() - 40, "alarm": ALARM})
    health = client.get("/api/room/1").json["health"]["alarm"]
    assert health["state"] == "unknown" and health["reported_state"] == "confirmed"
    store.write("status", {"updated_at": time.time()})
    assert client.get("/api/room/1").json["health"]["alarm"]["reported_state"] == "unknown"


def test_page_has_hidden_silence_control(app_store):
    client, _ = app_store
    page = client.get("/room/1/").get_data(as_text=True)
    assert 'id="alarm"' in page
    assert '<form id="silence" action="/room/1/silence" method="post" hidden>' in page
    assert 'name="token"' in page and "Silence alarm" in page


def test_label_is_trimmed_saved_returned_and_escaped(app_store):
    client, store = app_store
    form = {"temp_c_low": "20", "temp_c_high": "27", "hold_s": "9"}
    assert client.post("/room/1/profile", data={**form, "label": "  Bed 3 "}).status_code == 303
    assert store.load_profile() == {"limits": {"temp_c": [20, 27]}, "hold_s": 9, "label": "Bed 3"}
    assert client.get("/api/room/1").json["profile"]["label"] == "Bed 3"
    assert 'value="Bed 3"' in client.get("/room/1/limits").get_data(as_text=True)
    assert client.post("/room/1/profile", data={**form, "label": "<b>Bed</b>"}).status_code == 303
    page = client.get("/room/1/limits").get_data(as_text=True)
    assert "<b>Bed</b>" not in page and "&lt;b&gt;Bed&lt;/b&gt;" in page
    assert client.post("/room/1/profile", data={**form, "label": ""}).status_code == 303
    assert store.load_profile() == {"limits": {"temp_c": [20, 27]}, "hold_s": 9}
    assert client.get("/api/room/1").json["profile"]["label"] == ""


@pytest.mark.parametrize("label, message", [("x" * 41, "at most 40 characters"),
                                            ("Bed\x073", "control characters")])
def test_invalid_label_is_refused_and_kept_in_the_form(app_store, label, message):
    client, store = app_store
    response = client.post("/room/1/profile", data={"hold_s": "9", "label": label})
    assert response.status_code == 400
    page = response.get_data(as_text=True)
    assert message in page
    if len(label) == 41:
        assert f'value="{label}"' in page  # the typed text is kept
    assert store.load_profile() is None


def test_system_limit_trends_follow_the_published_limits(app_store):
    client, store = app_store
    store.write("status", {"updated_at": time.time(), "air_quality": {"limit": None},
                           "dust_ugm3": {"limit": 100}})
    trends = client.get("/api/room/1").json["trends"]
    assert trends["air_quality"]["limit_checked"] is False
    assert trends["dust_ugm3"]["limit_checked"] is True


def test_api_returns_the_new_measurement_blocks(app_store):
    client, store = app_store
    publish_live(store, [24, 24])
    status = client.get("/api/room/1").json["status"]
    assert status["air_quality"]["state"] == "establishing_baseline"  # it follows the dust value
    assert status["air_quality"]["source"] == "from dust sensor"
    assert status["bosch_iaq"]["state"] == "unavailable"  # this line has no Bosch fields
    assert status["dust_ugm3"]["state"] == "establishing_baseline"
    assert status["dust_ugm3"]["source"] == "estimate"
    assert status["gas_calibration"] and "gas_ohms" in status["last_reading"]
    assert status["dust"]["sensor_mv"] == 920


def test_page_has_no_form_for_system_limits(app_store):
    client, _ = app_store
    page = client.get("/room/1/limits").get_data(as_text=True)
    assert 'name="label"' in page and 'maxlength="40"' in page
    assert 'name="air_quality' not in page and 'name="dust' not in page
    assert 'id="system-limits"' in page and 'id="profile-label"' in page


PAGES = [("/room/1/", "Overview"), ("/room/1/trends", "Trends"), ("/room/1/events", "Events"),
         ("/room/1/limits", "Patient limits"), ("/room/1/system", "System")]


@pytest.mark.parametrize("path, title", PAGES)
def test_each_page_renders_and_marks_its_nav_item(app_store, path, title):
    client, _ = app_store
    response = client.get(path)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert page.count('aria-current="page"') == 1
    assert f'href="{path}" aria-current="page"' in page
    assert f"<h1>{title}</h1>" in page
    for other, name in PAGES:
        assert f'href="{other}"' in page and name in page


@pytest.mark.parametrize("path, _", PAGES)
def test_attention_panel_and_controls_are_on_every_page(app_store, path, _):
    client, _store = app_store
    page = client.get(path).get_data(as_text=True)
    assert 'id="attention"' in page and 'aria-live="polite"' in page
    assert '<form id="silence" action="/room/1/silence" method="post" hidden>' in page
    assert '<form id="ack" action="/room/1/acknowledge" method="post" hidden>' in page
    assert f'name="next" value="{path}"' in page
    assert 'id="att-calm-sub"' in page  # where the stale state repeats the last confirmed condition
    assert "Online access: off" in page and "Sign in" not in page


def test_label_appears_in_the_top_bar(app_store):
    client, store = app_store
    assert "Room 1</span>" in client.get("/room/1/trends").get_data(as_text=True)
    store.save_profile({"limits": {}, "hold_s": 9, "label": "Bed 3"})
    assert "Room 1 · Bed 3</span>" in client.get("/room/1/trends").get_data(as_text=True)


@pytest.mark.parametrize("next_path, expected", [
    ("/room/1/trends", "/room/1/trends"), ("/room/1/events", "/room/1/events"), ("/room/1/system", "/room/1/system"),
    ("https://example.com/", "/room/1/"), ("//example.com", "/room/1/"), ("/nowhere", "/room/1/"),
    (None, "/room/1/"), ("/", "/")])
def test_silence_and_acknowledge_return_to_the_page_they_came_from(app_store, next_path, expected):
    client, store = app_store
    extra = {} if next_path is None else {"next": next_path}
    store.write("status", {"updated_at": time.time(), "alarm": ALARM,
                           "communication_alert_id": "token", "communication_timed_out": False})
    response = client.post("/room/1/silence", data={"token": "run-1", **extra})
    assert response.status_code == 303 and response.location.endswith(expected)
    assert response.location.split("//")[-1].partition("/")[2] == expected.lstrip("/")
    response = client.post("/room/1/acknowledge", data={"alert_id": "token", **extra})
    assert response.status_code == 303 and response.location.split("//")[-1].partition("/")[2] == expected.lstrip("/")


def test_profile_save_returns_to_the_limits_page(app_store):
    client, _ = app_store
    response = client.post("/room/1/profile", data={"temp_c_low": "20", "temp_c_high": "27", "hold_s": "9"})
    assert response.status_code == 303 and response.location.endswith("/room/1/limits")


def test_profile_errors_are_shown_beside_their_field(app_store):
    client, _ = app_store
    response = client.post("/room/1/profile", data={"temp_c_low": "27", "temp_c_high": "20", "hold_s": ""})
    assert response.status_code == 400
    page = response.get_data(as_text=True)
    assert 'id="temp_c-error">Temperature lower limit must be less than the upper limit.</p>' in page
    assert 'id="hold_s-error">Enter the sustained duration in seconds.</p>' in page
    assert 'aria-describedby="temp_c-error"' in page and 'aria-invalid="true"' in page
    assert 'href="/room/1/limits" aria-current="page"' in page


def test_limits_page_shows_limits_in_force(app_store):
    client, store = app_store
    store.save_profile({"limits": {"temp_c": [20, 27]}, "hold_s": 300, "label": "Bed 3"})
    page = client.get("/room/1/limits").get_data(as_text=True)
    assert "20 to 27 °C" in page and "5 min" in page
    assert page.count("no limit set") >= 1  # humidity
    assert "pressure" not in page.lower().split("in force now")[0].split("limits-title")[1]


def test_seven_day_trend_window(app_store):
    client, store = app_store
    now = time.time()
    samples = [("temp_c", now - age, 20 + age / 86400) for age in (60, 2 * 86400, 6 * 86400, 8 * 86400)]
    store.publish({}, samples, [], now)
    day = client.get("/api/room/1").json["trends"]["temp_c"]["buckets"]
    assert len(day) == 1
    week = client.get("/api/room/1?window=7d").json["trends"]["temp_c"]["buckets"]
    assert len(week) == 3
    assert all(bucket["at"] % 600 == 0 for bucket in week)
    assert client.get("/api/room/1?window=24h").json["trends"]["temp_c"]["buckets"] == day
    for query in ("window=90d", "window=", "window=7"):
        assert client.get("/api/room/1?" + query).status_code == 400, query


def test_trends_30d_uses_hour_buckets(app_store):
    client, store = app_store
    now = time.time()
    store.publish({}, [("temp_c", now - age * 86400, 20.0) for age in (1, 12, 29)], [], now)
    month = client.get("/api/room/1?window=30d").json["trends"]["temp_c"]["buckets"]
    assert len(month) == 3
    assert all(bucket["at"] % 3600 == 0 for bucket in month)


def test_store_trends_default_matches_the_24_hour_window(tmp_path):
    store = RoomStore(tmp_path / "room.sqlite3")
    now = 10 * 86400
    store.publish({}, [("temp_c", now - 30, 21.0), ("temp_c", now - 3 * 86400, 22.0)], [], now)
    assert [bucket["avg"] for bucket in store.trends(now)["temp_c"]] == [21.0]
    week = store.trends(now, span_s=7 * 86400, bucket_s=600)["temp_c"]
    assert [bucket["avg"] for bucket in week] == [22.0, 21.0]


def test_occupancy_override_is_stored_for_the_monitor(app_store):
    client, store = app_store
    before = time.time()
    assert client.post("/room/1/occupancy", data={"mode": "occupied"}).status_code == 303
    stored = store.read("occupancy_override")
    assert stored["mode"] == "occupied" and stored["set_from"] == "local" and stored["id"]
    assert before - 1 <= stored["set_at"] <= time.time() + 5


def test_occupancy_override_rejects_unknown_mode(app_store):
    client, store = app_store
    assert client.post("/room/1/occupancy", data={"mode": "maybe"}).status_code == 400
    assert client.post("/room/1/occupancy", data={}).status_code == 400
    assert store.read("occupancy_override") is None


def test_cross_site_occupancy_post_is_refused(app_store):
    client, store = app_store
    assert client.post("/room/1/occupancy", data={"mode": "occupied"},
                       headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert store.read("occupancy_override") is None


def test_overview_has_occupancy_control(app_store):
    client, _ = app_store
    page = client.get("/room/1/").get_data(as_text=True)
    assert 'action="/room/1/occupancy"' in page
    for value, label in (("auto", "Automatic (camera)"), ("occupied", "Occupied"), ("not_occupied", "Not occupied")):
        assert re.search(rf'<button[^>]*name="mode"[^>]*value="{value}"[^>]*>\s*{re.escape(label)}\s*</button>', page)
    assert "disabled" not in re.search(r'<form[^>]*action="/room/1/occupancy".*?</form>', page, re.S).group(0)


def test_health_occupancy_entry_reports_manual_and_camera(app_store):
    client, store = app_store
    override = {"mode": "occupied", "set_at": 100.0, "set_from": "online", "expires_at": 1000.0}
    camera = {"state": "occupied", "camera_working": True, "last_seen_at": 5.0, "seen": 9, "checks": 12,
              "needed": 9, "held": False}
    store.write("status", {"updated_at": time.time(), "occupancy": "occupied", "occupancy_source": "manual",
                           "occupancy_override": override, "occupancy_camera": camera})
    health = client.get("/api/room/1").json["health"]["occupancy"]
    assert health["source"] == "manual" and health["override"] == override and health["camera"] == camera
    store.write("status", {"updated_at": time.time(), "occupancy": "unknown"})
    health = client.get("/api/room/1").json["health"]["occupancy"]
    assert health["override"] is None and health["camera"] is None


def test_system_row_script_shows_last_check_result_and_last_sighting():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "src" / "static/room.js").read_text(encoding="utf-8")
    assert "cam.last_result" in script and "cam.last_check_at" in script
    assert "last person seen" in script and "no person seen yet" in script


def test_occupancy_events_have_their_own_family():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    script = (root / "src" / "static/room.js").read_text(encoding="utf-8")
    assert 'if (event.kind.startsWith("occupancy")) return "occupancy";' in script
    assert 'occupancy: "Occupancy"' in script and 'occupancy: "none"' in script
    assert '("occupancy", "Occupancy")' in (root / "src" / "templates/events.html").read_text(encoding="utf-8")


def test_system_camera_row_needs_a_camera_for_the_model_text():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "src" / "static/room.js").read_text(encoding="utf-8")
    assert "o.source === \"camera\" || manual\n      ? (cam ? `Model YOLOX" in script
    assert '"No camera configured")' in script


def test_dashboard_save_writes_no_limit(app_store):
    client, store = app_store
    assert client.post("/room/1/profile", data={"temp_c_low": 20, "temp_c_high": 27, "hold_s": 9}).status_code == 303
    text = store.profile_path.read_text(encoding="utf-8")
    assert "humidity_pct: no_limit" in text and "null" not in text and "pressure" not in text
    assert client.post("/room/1/profile", data={"hold_s": 9}).status_code == 303
    assert store.load_profile()["limits"] == {}
    assert "temp_c: no_limit" in store.profile_path.read_text(encoding="utf-8")


def test_pressure_tile_on_system_page_not_patient_page(app_store):
    client, store = app_store
    overview = client.get("/room/1/").get_data(as_text=True)
    assert 'id="tile-pressure_hpa"' not in overview and 'data-metric="pressure_hpa"' not in overview
    limits = client.get("/room/1/limits").get_data(as_text=True)
    assert "pressure_hpa_low" not in limits
    assert 'id="pressure_hpa"' in client.get("/room/1/system").get_data(as_text=True)
    assert 'id="pressure_hpa-trend"' in client.get("/room/1/trends").get_data(as_text=True)
    script = client.get("/static/room.js").get_data(as_text=True)
    assert 'const PATIENT = ["temp_c", "humidity_pct"];' in script


def test_trends_has_separate_index_and_dust_series(app_store):
    from settings import SYSTEM_DEFAULTS

    client, store = app_store
    now = time.time() // 60 * 60 - 5  # both samples fall in one 1-minute bucket, whatever the clock
    table = SYSTEM_DEFAULTS["dust_index"]["breakpoints"]
    store.publish({"updated_at": now, "air_quality": {"limit": None, "breakpoints": table},
                   "dust_ugm3": {"limit": None}},
                  [("dust_ugm3", now - 30, 22.2), ("dust_ugm3", now - 20, 40.0),
                   ("air_quality", now - 30, 999)], [], now)  # an old stored Bosch row must not show
    trends = client.get("/api/room/1").json["trends"]
    assert trends["dust_ugm3"]["unit"] == "µg/m³" and trends["air_quality"]["unit"] == ""
    dust, index = trends["dust_ugm3"]["buckets"], trends["air_quality"]["buckets"]
    assert [b["at"] for b in dust] == [b["at"] for b in index]
    assert dust[0]["min"] == 22.2 and dust[0]["max"] == 40.0
    # avg 31.1 -> 51 + 49 / 26.3 * 22.0 = 92; 22.2 -> 75; 40.0 -> 101 + 49 / 19.9 * 4.5 = 112
    assert (index[0]["min"], index[0]["avg"], index[0]["max"]) == (75, 92, 112)


def test_trends_index_uses_the_system_file_table_before_the_first_status(app_store):
    client, store = app_store
    now = time.time()
    store.publish({}, [("dust_ugm3", now - 30, 22.2)], [], now)
    trends = client.get("/api/room/1").json["trends"]
    assert [b["avg"] for b in trends["air_quality"]["buckets"]] == [75]


def test_bosch_iaq_on_system_page(app_store):
    client, _ = app_store
    page = client.get("/room/1/system").get_data(as_text=True)
    assert 'id="bosch-iaq"' in page and 'id="bosch-accuracy"' in page
    assert "bosch" not in client.get("/room/1/").get_data(as_text=True).lower()
    script = client.get("/static/room.js").get_data(as_text=True)
    assert "status?.bosch_iaq" in script and "from dust sensor" in script


def test_air_quality_tile_shows_index_and_from_dust_note_on_overview(app_store):
    client, _ = app_store
    page = client.get("/room/1/").get_data(as_text=True)
    assert 'id="tile-air_quality"' in page and "index</span>" in page and 'id="tile-dust_ugm3"' in page


@pytest.fixture
def counted(app_store, monkeypatch):
    import dashboard

    calls, clock = [], [1000.0]
    real = RoomStore.trends

    def counting(self, *args, **kwargs):
        calls.append(kwargs.get("span_s"))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(RoomStore, "trends", counting)
    monkeypatch.setattr(dashboard, "cache_clock", lambda: clock[0])
    return app_store[0], calls, clock


def test_long_window_trends_cached_for_trends_cache_s(counted):
    client, calls, clock = counted
    for window in ("7d", "30d"):
        calls.clear()
        first = client.get(f"/api/room/1?window={window}").json["trends"]
        clock[0] += 59
        assert client.get(f"/api/room/1?window={window}").json["trends"] == first
        assert len(calls) == 1  # the second call did not query the store
        clock[0] += 2  # 61 s after the first call
        client.get(f"/api/room/1?window={window}")
        assert len(calls) == 2


def test_24h_window_not_cached(counted):
    client, calls, _ = counted
    client.get("/api/room/1")
    client.get("/api/room/1?window=24h")
    assert len(calls) == 2


# ---- CR-17 page part: the "not watched" cover ----

def test_page_receives_not_watched_after_s(app_store):
    client, store = app_store
    assert client.get("/api/room/1").json["timing"]["not_watched_after_s"] == 60
    publish_live(store, [24], timing={**RUNTIME_DEFAULTS, "not_watched_after_s": 45})
    assert client.get("/api/room/1").json["timing"]["not_watched_after_s"] == 45


def test_cover_markup_present_and_has_no_close_control(app_store):
    client, _ = app_store
    page = client.get("/room/1/").get_data(as_text=True)
    start = page.index('id="not-watched"')
    cover = page[page.rindex("<", 0, start):page.index("</div>", start)]
    assert 'role="alert"' in cover and "hidden" in cover
    assert "<button" not in cover and "<a " not in cover and "<input" not in cover
    script = open("src/static/room.js", encoding="utf-8").read()
    assert "NOT WATCHED" in script and "Monitor not recovered since" in script
    assert "the patient is not watched" in script and "check the room" in script


def test_status_age_is_reported_for_old_valid_status(app_store):
    client, store = app_store
    publish_live(store, [24])
    status = store.read("status")
    status["updated_at"] -= 100  # valid JSON, valid fields, only old
    store.write("status", status)
    data = client.get("/api/room/1").json
    assert data["status"]["updated_at"] == status["updated_at"]
    monitor = data["health"]["monitor"]
    assert monitor["age_s"] >= 100 and monitor["not_watched"] is True
    status["updated_at"] += 90
    store.write("status", status)
    assert client.get("/api/room/1").json["health"]["monitor"]["not_watched"] is False


# ---- CR-1: all rooms and one room ----

BOARD = "/dev/serial/by-id/usb-Espressif_ESP32-S3_AAA-if00"
ROOM_PAGES = ["/", "/trends", "/events", "/limits", "/system"]


def room_status(**changes):
    """A published status that is current, with one reading."""
    status = {"updated_at": time.time(), "occupancy": "occupied", "limit_alerts": [], "limit_pending": [],
              "last_reading": {"temp_c": 24.5, "humidity_pct": 48},
              "dust_ugm3": {"value": 12.3, "state": "current"},
              "communication_alert_active": False, "communication_timed_out": False,
              "sensor_alert_active": False, "camera_fault_active": False, "dust": {"alert_active": False},
              "alarm": {"silence_token": "tok"}, "restored": [], "restored_id": None,
              "timing": {}}
    status.update(changes)
    return status


@pytest.fixture
def rooms_app(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app
    from rooms import RoomRegistry

    registry = RoomRegistry(tmp_path / "rooms.sqlite3")
    registry.add("Alpha", BOARD, None)
    registry.add("Bravo", "simulated", None)
    registry.add("Charlie", "simulated", None)
    return create_app(registry=registry).test_client(), registry


def test_all_rooms_cards_sorted_by_alarm(rooms_app):
    client, registry = rooms_app
    alert = {"metric": "temp_c", "name": "Temperature", "direction": "high", "limit": 27, "value": 31}
    registry.store(1).write("status", room_status())  # calm
    registry.store(2).write("status", room_status(limit_alerts=[alert]))  # red
    registry.store(3).write("status", room_status(limit_pending=[{**alert, "elapsed_s": 3}]))  # amber
    data = client.get("/api/rooms").json
    assert [(r["name"], r["tone"]) for r in data["rooms"]] == [("Bravo", "red"), ("Charlie", "amber"), ("Alpha", "calm")]
    first = data["rooms"][0]
    assert first["id"] == 2 and first["url"] == "/room/2/" and first["simulated"] is True
    assert first["temp_c"] == 24.5 and first["humidity_pct"] == 48 and first["dust_ugm3"] == 12.3
    assert first["occupancy"] == "occupied" and first["state"]
    page = client.get("/").get_data(as_text=True)
    assert page.index("Bravo") < page.index("Charlie") < page.index("Alpha")
    assert 'href="/room/2/"' in page


def test_all_rooms_card_for_room_without_status_or_with_old_status(rooms_app):
    client, registry = rooms_app
    registry.store(2).write("status", room_status(updated_at=time.time() - 30))
    registry.store(3).write("status", room_status(updated_at=time.time() - 300))
    tones = {r["name"]: r["tone"] for r in client.get("/api/rooms").json["rooms"]}
    assert tones == {"Alpha": "amber", "Bravo": "amber", "Charlie": "red"}  # none, overdue, not watched


def test_simulated_banner_on_every_simulated_room_page(rooms_app):
    client, _ = rooms_app
    for room_id, simulated in ((1, False), (2, True), (3, True)):
        for path in ROOM_PAGES:
            page = client.get(f"/room/{room_id}{path}").get_data(as_text=True)
            assert ("SIMULATED" in page) is simulated, (room_id, path)
    assert client.get("/api/room/2").json["room"]["simulated"] is True
    assert client.get("/api/room/1").json["room"]["simulated"] is False
    cards = {r["name"]: r["simulated"] for r in client.get("/api/rooms").json["rooms"]}
    assert cards == {"Alpha": False, "Bravo": True, "Charlie": True}
    assert "SIMULATED" in client.get("/").get_data(as_text=True)


def test_controls_post_to_one_room_only(rooms_app):
    client, registry = rooms_app
    for room_id in (1, 2):
        registry.store(room_id).write("status", room_status(communication_alert_id="a", restored_id="r"))
    before = registry.store(1).profile_path.read_text(encoding="utf-8")
    assert client.post("/room/2/silence", data={"token": "tok"}).status_code == 303
    assert client.post("/room/2/acknowledge", data={"alert_id": "r"}).status_code == 303
    assert client.post("/room/2/occupancy", data={"mode": "occupied"}).status_code == 303
    assert client.post("/room/2/profile", data={"temp_c_low": 20, "temp_c_high": 27, "hold_s": 9}).status_code == 303
    second, first = registry.store(2), registry.store(1)
    assert second.read("alarm_silence") == "tok" and second.read("communication_ack") == "r"
    assert second.read("occupancy_override")["mode"] == "occupied"
    assert second.load_profile()["limits"] == {"temp_c": [20, 27]}
    for key in ("alarm_silence", "communication_ack", "occupancy_override"):
        assert first.read(key) is None
    assert first.profile_path.read_text(encoding="utf-8") == before
    assert registry.store(3).read("alarm_silence") is None


def test_unknown_room_id_is_404(rooms_app):
    client, registry = rooms_app
    for path in ROOM_PAGES:
        assert client.get(f"/room/99{path}").status_code == 404
    assert client.get("/api/room/99").status_code == 404
    for path in ("silence", "acknowledge", "occupancy", "profile"):
        assert client.post(f"/room/99/{path}", data={"mode": "auto"}).status_code == 404
    registry.remove(3)  # a removed room is also gone from the pages
    assert client.get("/room/3/").status_code == 404 and client.get("/api/room/3").status_code == 404
    assert [r["id"] for r in client.get("/api/rooms").json["rooms"]] == [1, 2]


def test_room_pages_link_to_their_own_room(rooms_app):
    client, _ = rooms_app
    page = client.get("/room/2/limits").get_data(as_text=True)
    assert 'action="/room/2/profile"' in page and 'href="/room/2/trends"' in page and 'href="/"' in page
    assert 'data-room-id="2"' in page and "Bravo" in page


# ---------- Rooms page, camera check and preview (CR-1) ----------

CAM_A = "/dev/v4l/by-id/usb-Cam_A-video-index0"
CAM_B = "/dev/v4l/by-path/pci-0:2-usb-0:2:1.0-video-index0"
BOARD_B = "/dev/serial/by-id/usb-Espressif_ESP32-S3_BBB-if00"


class FakeDevices:
    def list_boards(self):
        return [BOARD, BOARD_B]

    def list_cameras(self):
        return [CAM_A, CAM_B]


class FakeCameras:
    """Stands in for OpenCV and the person detector: no camera is opened."""

    def __init__(self, seen=True, frames=1000):
        self.seen, self.count, self.checked, self.opened = seen, frames, [], []

    def check(self, camera):
        self.checked.append(camera)
        return self.seen

    def frames(self, camera):
        self.opened.append(camera)
        for number in range(self.count):
            yield b"JPEG%d" % number


@pytest.fixture
def rooms_admin(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app
    from rooms import RoomRegistry

    registry = RoomRegistry(tmp_path / "rooms.sqlite3", max_rooms=3)
    registry.add("Alpha", BOARD, CAM_A)
    clock, cameras = [0.0], FakeCameras()

    def make(**extra):
        return create_app(registry=registry, devices=FakeDevices(), camera_tools=cameras, preview_s=60,
                          clock=lambda: clock[0], **extra).test_client()
    return make, registry, cameras, clock


def test_in_use_device_shown_and_not_selectable(rooms_admin):
    make, registry, _, _ = rooms_admin
    page = make().get("/rooms").get_data(as_text=True)
    assert "In use by Alpha" in page or "In use by Room 1" in page
    assert re.search(r'<option[^>]*value="%s"[^>]*disabled' % re.escape(BOARD), page)
    assert re.search(r'<option[^>]*value="%s"[^>]*disabled' % re.escape(CAM_A), page)
    assert not re.search(r'<option[^>]*value="%s"[^>]*disabled' % re.escape(CAM_B), page)
    assert "data-preview=\"%s\"" % CAM_A not in page and "data-preview=\"%s\"" % CAM_B in page


def test_add_a_room_from_the_page_and_the_device_in_use_is_refused(rooms_admin):
    make, registry, _, _ = rooms_admin
    client = make()
    response = client.post("/rooms/add", data={"name": "Bravo", "board": BOARD_B, "camera": CAM_B})
    assert response.status_code == 200 and [room.name for room in registry.list()] == ["Alpha", "Bravo"]
    response = client.post("/rooms/add", data={"name": "Charlie", "board": BOARD, "camera": ""})
    assert response.status_code == 400 and "in use" in response.get_data(as_text=True)
    response = client.post("/rooms/add", data={"name": "Charlie", "board": "/dev/ttyACM0", "camera": ""})
    assert response.status_code == 400 and len(registry.list()) == 2  # only listed devices


def test_room_add_remove_writes_event(rooms_admin):
    make, registry, _, _ = rooms_admin
    client = make()
    client.post("/rooms/add", data={"name": "Bravo", "board": "simulated", "camera": ""})
    messages = [event["message"] for event in registry.store(1).events()]
    assert "Room Bravo added by local." in messages
    assert client.post("/rooms/remove", data={"room_id": "2"}).status_code == 200
    assert [room.name for room in registry.list()] == ["Alpha"]
    assert "Room Bravo removed by local." in [event["message"] for event in registry.store(1).events()]
    assert client.post("/rooms/remove", data={"room_id": "9"}).status_code == 400


def test_check_camera_returns_person_seen(rooms_admin):
    make, _, cameras, _ = rooms_admin
    client = make()
    response = client.post("/rooms/check-camera", data={"camera": CAM_B})
    assert response.json == {"person_seen": True} and cameras.checked == [CAM_B]
    cameras.seen = False
    assert client.post("/rooms/check-camera", data={"camera": CAM_B}).json == {"person_seen": False}
    assert client.post("/rooms/check-camera", data={"camera": CAM_A}).status_code == 409  # in use by a room
    assert client.post("/rooms/check-camera", data={"camera": "/dev/video0"}).status_code == 400
    assert cameras.checked == [CAM_B, CAM_B]


def test_preview_refused_for_in_use_camera(rooms_admin):
    make, _, cameras, _ = rooms_admin
    client = make()
    assert client.get("/rooms/preview", query_string={"camera": CAM_A}).status_code == 409
    assert client.get("/rooms/preview", query_string={"camera": "/dev/video0"}).status_code == 400
    assert cameras.opened == []


def test_preview_stops_after_60_s_and_writes_one_event(rooms_admin):
    make, registry, cameras, clock = rooms_admin

    def ticking(camera):
        for number in range(1000):
            clock[0] += 10  # each frame takes 10 s on the fake clock
            yield b"JPEG%d" % number
    cameras.frames = ticking
    client = make()
    response = client.get("/rooms/preview", query_string={"camera": CAM_B})
    assert response.status_code == 200 and response.mimetype == "multipart/x-mixed-replace"
    body = response.get_data()
    assert body.count(b"image/jpeg") == 5  # frames at 10 s to 50 s; the one at 60 s is past the limit
    assert response.headers["Cache-Control"] == "no-store"
    events = [event for event in registry.store(1).events() if event["kind"] == "camera_preview"]
    assert len(events) == 1 and CAM_B in events[0]["message"] and "by local" in events[0]["message"]
    # the camera is free again: a second preview can start
    assert client.get("/rooms/preview", query_string={"camera": CAM_B}).status_code == 200


def test_preview_frames_are_not_stored(rooms_admin, tmp_path):
    make, registry, _, _ = rooms_admin
    make().get("/rooms/preview", query_string={"camera": CAM_B}).get_data()
    assert not [path for path in tmp_path.rglob("*") if path.suffix in {".jpg", ".jpeg", ".png"}]
    assert b"JPEG" not in registry.store(1).path.read_bytes()


def test_preview_refused_online(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app
    from rooms import RoomRegistry
    from users import UserStore

    users = UserStore(tmp_path / "u.yaml")
    users.add("sara", "admin", "12345678")
    registry = RoomRegistry(tmp_path / "rooms.sqlite3")
    registry.add("Alpha", "simulated", None)
    cameras = FakeCameras()
    app = create_app(registry=registry, online=True, secret={"secret_key": "k" * 40}, users=users,
                     devices=FakeDevices(), camera_tools=cameras)
    client = app.test_client()
    base = "https://x.trycloudflare.com"
    page = client.get("/signin", base_url=base).get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    client.post("/signin", data={"name": "sara", "pin": "12345678", "csrf_token": token}, base_url=base)
    assert client.get("/rooms", base_url=base).status_code == 200
    assert client.get("/rooms/preview", query_string={"camera": CAM_B}, base_url=base).status_code == 403
    assert cameras.opened == []
    page = client.get("/rooms", base_url=base).get_data(as_text=True)
    assert "data-preview" not in page
    # a change needs the admin's own PIN again
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    form = {"name": "Bravo", "board": "simulated", "camera": "", "csrf_token": token}
    assert client.post("/rooms/add", data=form, base_url=base).status_code == 403
    assert len(registry.list()) == 1
    assert client.post("/rooms/add", data={**form, "admin_pin": "12345678"}, base_url=base).status_code == 200
    assert len(registry.list()) == 2
    assert client.post("/rooms/check-camera", data={"camera": CAM_B, "csrf_token": token},
                       base_url=base).status_code == 403  # no PIN
    assert cameras.checked == []


def test_preview_frees_the_camera_when_the_page_closes(rooms_admin):
    make, _, _, _ = rooms_admin
    client = make()
    response = client.get("/rooms/preview", query_string={"camera": CAM_B}, buffered=False)
    next(iter(response.response))  # the page reads one frame, then closes
    assert client.get("/rooms/preview", query_string={"camera": CAM_B}).status_code == 409
    response.close()
    assert client.get("/rooms/preview", query_string={"camera": CAM_B}).status_code == 200


# ---------- Remove limit and Add limit (CR-22) ----------

FULL = {"temp_c_low": "20", "temp_c_high": "25", "humidity_pct_low": "50", "humidity_pct_high": "60", "hold_s": "9"}


def limits_app(tmp_path):
    from dashboard import create_app

    path = tmp_path / "room.sqlite3"
    client = create_app(path).test_client()
    assert client.post("/room/1/profile", data=FULL).status_code == 303
    return client, RoomStore(path)


def test_remove_limit_saves_no_limit(tmp_path):
    pytest.importorskip("flask")
    client, store = limits_app(tmp_path)
    # the page sends the typed values too (the fields stay for "Add limit"); the removed flag wins
    assert client.post("/room/1/profile", data={**FULL, "humidity_pct_removed": "1"}).status_code == 303
    assert store.load_profile()["limits"] == {"temp_c": [20, 25]}
    assert "humidity_pct: no_limit" in store.profile_path.read_text()
    assert client.post("/room/1/profile", data={**FULL, "humidity_pct_removed": "1",
                                                "temp_c_removed": "1"}).status_code == 303
    assert store.load_profile()["limits"] == {}


def test_remove_limit_writes_event_per_metric(tmp_path):
    pytest.importorskip("flask")
    client, store = limits_app(tmp_path)
    client.post("/room/1/profile", data={**FULL, "humidity_pct_removed": "1", "temp_c_removed": "1"})
    removed = [e["message"] for e in store.events() if e["kind"] == "limit_removed"]
    assert sorted(removed) == ["Humidity limit removed (was 50–60 %) by local.",
                               "Temperature limit removed (was 20–25 °C) by local."]
    # nothing was removed when the row had no limit before, or when it is kept
    client.post("/room/1/profile", data={**FULL, "humidity_pct_removed": "1"})
    client.post("/room/1/profile", data=FULL)
    assert len([e for e in store.events() if e["kind"] == "limit_removed"]) == 2


def test_viewer_cannot_remove_limit(tmp_path):
    pytest.importorskip("flask")
    from dashboard import create_app
    from users import UserStore

    users = UserStore(tmp_path / "u.yaml")
    users.add("sara", "admin", "12345678")
    users.add("vera", "viewer", "33333333")
    path = tmp_path / "room.sqlite3"
    store = RoomStore(path)
    store.save_profile({"limits": {"temp_c": [20, 25]}, "hold_s": 9})
    client = create_app(path, online=True, secret={"secret_key": "k" * 40}, users=users).test_client()
    base = "https://x.trycloudflare.com"
    page = client.get("/signin", base_url=base).get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    client.post("/signin", data={"name": "vera", "pin": "33333333", "csrf_token": token}, base_url=base)
    response = client.post("/room/1/profile", data={**FULL, "temp_c_removed": "1", "csrf_token": token}, base_url=base)
    assert response.status_code == 403
    assert store.load_profile()["limits"] == {"temp_c": [20, 25]}
    page = client.get("/room/1/limits", base_url=base).get_data(as_text=True)
    assert re.search(r'<button[^>]*data-remove-limit[^>]*disabled', page)


def limits_page(tmp_path):
    client, _ = limits_app(tmp_path)
    return client.get("/room/1/limits").get_data(as_text=True)


def test_each_row_has_a_range_state_and_a_no_limit_state(tmp_path):
    pytest.importorskip("flask")
    client, store = limits_app(tmp_path)
    client.post("/room/1/profile", data={**FULL, "humidity_pct_removed": "1"})
    page = client.get("/room/1/limits").get_data(as_text=True)
    temp = re.search(r'<div class="lrow"[^>]*data-limit-row="temp_c"[^>]*>', page).group(0)
    humidity = re.search(r'<div class="lrow"[^>]*data-limit-row="humidity_pct"[^>]*>', page).group(0)
    assert 'data-state="range"' in temp and 'data-state="nolimit"' in humidity
    assert page.count("Remove limit") >= 2 and page.count("Add limit") >= 2 and "No limit" in page
    # the removed flag is not sent unless the script turns it on: without script, blank fields still work
    assert re.search(r'<input type="hidden" name="temp_c_removed" value="1" disabled>', page)


def test_remove_without_save_changes_nothing(tmp_path):
    """Page logic: the Remove button only changes the row on the page. It sends no request."""
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "src/static/room.js").read_text()
    start = source.index("// ---------- limit rows")
    handler = source[start:source.index("// ---------- system ----------")]
    assert "fetch(" not in handler and ".submit(" not in handler.replace("requestSubmit", "")
    assert "_removed" in handler and "data-remove-limit" in (Path(__file__).resolve().parents[1]
                                                            / "src/templates/limits.html").read_text()


def test_confirmation_markup_before_removing_save(tmp_path):
    pytest.importorskip("flask")
    page = limits_page(tmp_path)
    dialog = re.search(r'<dialog id="confirm-remove".*?</dialog>', page, re.S).group(0)
    assert "Remove the humidity limit? No humidity alerts will be raised." in dialog
    assert "Remove the temperature limit? No temperature alerts will be raised." in dialog
    assert "Remove limit and save" in dialog and "Keep the limit" in dialog
    assert re.search(r'<form[^>]*id="profile-form"', page)
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "src/static/room.js").read_text()
    assert "confirm-remove" in source and "showModal" in source
