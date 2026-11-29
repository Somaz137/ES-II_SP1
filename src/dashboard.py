"""Serve the local room dashboard from SQLite without owning sensor inputs."""
import argparse
import atexit
from datetime import timedelta
import getpass
import signal
import sys
import threading
import math
from pathlib import Path
import re
import time
from uuid import uuid4

from flask import Flask, Response, abort, g, jsonify, redirect, render_template, request, session, url_for

from occupancy_override import MODES
from online_auth import SECRET_FILE, LoginLimiter, new_csrf_token, new_session_key, prompt_pin, read_secret, tokens_match
from users import ROLES, USERS_FILE, User, UserStore, validate_pin

from room_store import (DEFAULT_DB, EVENT_LIMIT_MAX, LABEL_MAX, METRICS, SERIES, SYSTEM_METRICS,
                        validate_label)
import devices as device_lists
from rooms import SIMULATED, BroadcastEvents, FixedRegistry, Room, open_registry
from air_quality import index_buckets
from settings import (LOCAL_DASHBOARD_PORT, RUNTIME_DEFAULTS, SYSTEM_DEFAULTS, load_online_settings,
                      load_runtime_settings, load_system_settings)


# (endpoint, path after /room/<id>, title) for each page of one room, in navigation order.
PAGES = [("index", "/", "Overview"), ("trends", "/trends", "Trends"), ("events", "/events", "Events"),
         ("limits", "/limits", "Patient limits"), ("system", "/system", "System")]
# The pages a form may return to: All rooms, or a page of one room. Nothing else, so no open redirect.
NEXT_PAGE = re.compile(r"/|/rooms|/users|/room/[0-9]+(?:/(?:trends|events|limits|system)?)?")
# The local dashboard has no sign-in: the person at this computer counts as an admin. Events say "by local".
LOCAL_USER = User("local", "admin")
# Card order on the All rooms page: red first, then amber, then calm.
TONE_ORDER = {"red": 0, "amber": 1, "calm": 2}
OCCUPANCY_WORDS = {"occupied": "Occupied", "not_occupied": "Not occupied", "no_camera": "No camera",
                   "unknown": "Unknown"}
# System estimates that have an alert. The air quality index has none; it follows the dust value.
ALERTING_SYSTEM = ("dust_ugm3",)
# Trend window name: (span in seconds, bucket size in seconds). Readings are kept 30 days.
TREND_WINDOWS = {"24h": (86400, 60), "7d": (7 * 86400, 600), "30d": (30 * 86400, 3600)}
# Windows whose trend query is slow (millions of rows) are kept for trends_cache_s seconds.
CACHED_WINDOWS = ("7d", "30d")
cache_clock = time.monotonic  # replaced in tests
# Online, only these need no sign-in: the sign-in page and its form, and the style and script files.
OPEN_ENDPOINTS = {"signin", "signin_post", "static"}
TUNNEL_OFF = {"state": "off", "url": None, "reason": None, "attempt": None, "attempts": None, "retry_in_s": None}
TUNNEL_HELP = {
    "off": "The dashboard is served on this computer only. Start online access with dashboard.py --online.",
    "starting": "Waiting for cloudflared to report the link.",
    "active": ("This link changes each time online access starts. Everyone who opens it must sign in "
               "with a user name and an 8-digit PIN."),
    "failed": "The dashboard still works on this computer. Monitoring and the local alarm are not affected.",
}
# Online origin only. The pages use no inline script or style.
ONLINE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
                                "base-uri 'none'; object-src 'none'"),
}


def duration_words(seconds):
    """Whole minutes and hours in words, e.g. 300 -> '5 min', 90 -> '1 min 30 s'."""
    total = max(0, round(seconds))
    hours, minutes, secs = total // 3600, total % 3600 // 60, total % 60
    parts = [f"{hours} h"] * bool(hours) + [f"{minutes} min"] * bool(minutes) + [f"{secs} s"] * bool(secs)
    return " ".join(parts) or "0 s"


def tunnel_words(state):
    """(state line, help line) for the System page; the page script shows the same text."""
    kind = state.get("state")
    if kind == "active":
        return "Online link active", TUNNEL_HELP["active"]
    if kind == "failed":
        return f"Online access failed: {state.get('reason')}", TUNNEL_HELP["failed"]
    if kind != "starting":
        return "Online access: off", TUNNEL_HELP["off"]
    attempt, attempts, retry_in = state.get("attempt"), state.get("attempts"), state.get("retry_in_s")
    line = "Online access: starting"
    if attempt and attempts:
        line += f" (attempt {attempt} of {attempts}" + (
            f", retrying in {retry_in} s)" if retry_in is not None else ")")
    reason = state.get("reason")
    return line, (f"Last attempt: {reason}. " + TUNNEL_HELP["failed"]) if reason else TUNNEL_HELP["starting"]


def number_text(value):
    return f"{value:g}"


def in_force(profile):
    """Rows for the 'In force now' list, worded; None when no profile is loaded."""
    if profile is None:
        return None
    rows = [("Label", profile.get("label") or "not set")]
    for metric, (name, unit) in METRICS.items():
        pair = profile["limits"].get(metric)
        rows.append((name, f"{number_text(pair[0])} to {number_text(pair[1])} {unit}" if pair else "no limit set"))
    rows.append(("Sustained time", duration_words(profile["hold_s"])))
    return rows


def effective_timing(status):
    """Timing published by the monitor; the defaults apply before the first status."""
    published = status.get("timing") if isinstance(status, dict) else None
    return {**RUNTIME_DEFAULTS, **(published if isinstance(published, dict) else {})}


def parse_number(text):
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


class ProfileFormError(ValueError):
    """Invalid profile form; `fields` maps a field group to its messages."""

    def __init__(self, fields):
        self.fields = fields
        super().__init__(" ".join(message for messages in fields.values() for message in messages))


def parse_profile_form(form):
    """Convert form text to a profile; each error message names its field."""
    fields, limits = {}, {}

    def error(field, message):
        fields.setdefault(field, []).append(message)

    for metric, (name, _) in METRICS.items():
        if form.get(metric + "_removed") == "1":  # "Remove limit" was pressed: no limit, whatever the fields hold
            continue
        low = form.get(metric + "_low", "").strip()
        high = form.get(metric + "_high", "").strip()
        if not low and not high:
            continue
        if not low or not high:
            error(metric, f"Enter both {name} limits, or leave both blank.")
            continue
        pair = [parse_number(low), parse_number(high)]
        for value, label in zip(pair, ("lower", "upper")):
            if value is None:
                error(metric, f"{name} {label} limit must be a finite number.")
        if None in pair:
            continue
        if pair[0] >= pair[1]:
            error(metric, f"{name} lower limit must be less than the upper limit.")
        limits[metric] = pair
    hold_text = form.get("hold_s", "").strip()
    hold = parse_number(hold_text) if hold_text else None
    if not hold_text:
        error("hold_s", "Enter the sustained duration in seconds.")
    elif hold is None:
        error("hold_s", "The sustained duration must be a finite number of seconds.")
    elif hold <= 0:
        error("hold_s", "The sustained duration must be positive.")
    label = form.get("label", "").strip()
    try:
        validate_label(label)
    except ValueError as problem:
        error("label", str(problem))
    if fields:
        raise ProfileFormError(fields)
    profile = {"limits": limits, "hold_s": hold}
    if label:  # an empty label is not written to the file
        profile["label"] = label
    return profile


def aged(value, extra):
    return None if value is None else value + extra


def bsec_saved_stamp(saved_at):
    """Local "YYYY-MM-DD HH:MM" of a saved_at time, or None when it is not a usable time."""
    if not isinstance(saved_at, (int, float)) or isinstance(saved_at, bool):
        return None
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(saved_at))
    except (OverflowError, OSError, ValueError):
        return None


def bsec_state_word(block):
    if not block:
        return "unknown"
    return "saved" if bsec_saved_stamp(block.get("saved_at")) is not None else "not_saved"


def bsec_state_facts(block, now):
    """The monitor's bsec_state block, its age and the System page wording."""
    saved_at, accuracy = block.get("saved_at"), block.get("accuracy")
    stamp = bsec_saved_stamp(saved_at) if block else None
    saved = stamp is not None
    if saved:
        text = f"Bosch calibration saved: {stamp}, accuracy {accuracy}"
    else:
        text = "Bosch calibration not saved yet" if block else "Bosch calibration unknown"
    return {"saved_at": saved_at if saved else None, "accuracy": accuracy,
            "saved_age_s": now - saved_at if saved else None,
            "last_request_at": block.get("last_request_at"),
            "last_reply_reason": block.get("last_reply_reason"),
            "last_restore_ok": block.get("last_restore_ok"), "text": text}


def system_health(status, now):
    """Derive component states from the status; ages are recalculated to `now`."""
    if not status:
        unknown = {"state": "unknown", "reported_state": None}
        return {"monitor": {"state": "waiting", "updated_at": None, "age_s": None},
                "serial": {**unknown, "error": None, "communication_timed_out": None,
                           "communication_alert_active": None, "last_contact_age_s": None},
                "bme680": {**unknown, "measurement_current": False, "measurement_age_s": None,
                           "alert_active": None},
                "dust": {**unknown, "age_s": None, "alert_active": None},
                "occupancy": {**unknown, "source": None, "observation_age_s": None, "override": None,
                              "camera": None},
                "profile": {**unknown, "error": None},
                "alarm": {**unknown, "wanted_level": None, "confirmed_level": None, "silenced": None,
                          "confirmation_age_s": None},
                "bsec_state": {**unknown, **bsec_state_facts({}, now)}}
    updated = status.get("updated_at")
    age = now - updated if isinstance(updated, (int, float)) else None
    current = age is not None and age <= effective_timing(status)["status_stale_after_s"]
    since = age or 0
    dust = status.get("dust") or {}
    monitoring = status.get("limit_monitoring") or {}

    def component(reported, **facts):
        return {"state": reported if current else "unknown", "reported_state": reported, **facts}

    # Older than this, the patient is not watched: the page shows a cover (also for a valid old status).
    not_watched = age is not None and age > effective_timing(status)["not_watched_after_s"]

    profile_state = ("error" if status.get("profile_error") else
                     "none" if monitoring.get("reason") == "no_profile" else "loaded")
    connected = status.get("transport_connected")
    alarm = status.get("alarm") if isinstance(status.get("alarm"), dict) else {}
    bsec = status.get("bsec_state") if isinstance(status.get("bsec_state"), dict) else {}
    return {
        "monitor": {"state": "current" if current else "overdue", "updated_at": updated, "age_s": age,
                    "not_watched": not_watched},
        "serial": component("unknown" if connected is None else "connected" if connected else "disconnected",
                            error=status.get("transport_error"),
                            communication_timed_out=status.get("communication_timed_out"),
                            communication_alert_active=status.get("communication_alert_active"),
                            last_contact_age_s=aged(status.get("last_contact_age_s"), since)),
        "bme680": component(status.get("input_status", "unknown"),
                            measurement_current=bool(current and status.get("measurement_current")),
                            measurement_age_s=aged(status.get("measurement_age_s"), since),
                            alert_active=status.get("sensor_alert_active")),
        "dust": component(dust.get("status", "unknown"), age_s=aged(dust.get("age_s"), since),
                          alert_active=dust.get("alert_active")),
        "occupancy": component(status.get("occupancy", "unknown"), source=status.get("occupancy_source"),
                               observation_age_s=aged(status.get("occupancy_observation_age_s"), since),
                               override=status.get("occupancy_override"), camera=status.get("occupancy_camera")),
        "profile": component(profile_state, error=status.get("profile_error")),
        "alarm": component(alarm.get("state", "unknown"), wanted_level=alarm.get("wanted_level"),
                           confirmed_level=alarm.get("confirmed_level"), silenced=alarm.get("silenced"),
                           confirmation_age_s=aged(alarm.get("confirmation_age_s"), since)),
        "bsec_state": component(bsec_state_word(bsec), **bsec_state_facts(bsec, now)),
    }


def room_card(room, status, now):
    """One card of the All rooms page: the room's alarm tone, its words and its latest values."""
    timing = effective_timing(status)
    updated = status.get("updated_at") if isinstance(status, dict) else None
    age = now - updated if isinstance(updated, (int, float)) and not isinstance(updated, bool) else None
    reading = (status or {}).get("last_reading") if isinstance(status, dict) else None
    reading = reading if isinstance(reading, dict) else {}
    dust = (status or {}).get("dust_ugm3") if isinstance(status, dict) else None
    current = age is not None and age <= timing["status_stale_after_s"]
    alerts = []
    if current:
        alerts = [f"{entry.get('name', 'Limit')} {'below' if entry.get('direction') == 'low' else 'above'} limit"
                  for entry in status.get("limit_alerts") or []]
        if status.get("communication_alert_active") and status.get("communication_timed_out"):
            alerts.append("No contact with the board")
        if status.get("sensor_alert_active"):
            alerts.append("Temperature and humidity readings are missing")
        if (status.get("dust") or {}).get("alert_active"):
            alerts.append("Dust readings are missing")
        if status.get("camera_fault_active"):
            alerts.append("Camera checks are failing")
    if age is None:
        tone, state = "amber", "No monitor status"
    elif age > timing["not_watched_after_s"]:
        tone, state = "red", "Not watched: monitor is not running"
    elif not current:
        tone, state = "amber", "Monitor overdue"
    elif alerts:
        tone, state = "red", alerts[0] + (f" (+{len(alerts) - 1})" if len(alerts) > 1 else "")
    elif status.get("limit_pending") or status.get("restored"):
        tone, state = "amber", "Needs a look"
    else:
        tone, state = "calm", "All clear"
    value = dust.get("value") if current and isinstance(dust, dict) else None
    temp = reading.get("temp_c") if current else None
    humidity = reading.get("humidity_pct") if current else None
    occupancy = status.get("occupancy") if current else None

    def text(number, digits, unit):
        return "—" if number is None else f"{number:.{digits}f} {unit}"
    return {"id": room.id, "name": room.name, "simulated": room.simulated, "url": f"/room/{room.id}/",
            "tone": tone, "state": state, "age_s": age,
            "temp_c": temp, "humidity_pct": humidity, "dust_ugm3": value, "occupancy": occupancy,
            "temp_text": text(temp, 1, "°C"), "humidity_text": text(humidity, 0, "%"),
            "dust_text": text(value, 0, "µg/m³"), "occupancy_text": OCCUPANCY_WORDS.get(occupancy, "—")}


def create_app(path=DEFAULT_DB, *, demo=False, online=False, secret=None, tunnel=None, session_hours=8,
               limiter=None, registry=None, users=None, devices=None, camera_tools=None,
               preview_s=RUNTIME_DEFAULTS["camera_preview_s"], clock=time.monotonic):
    """The local origin (full controls), or with `online` the origin cloudflared points at.

    `registry` lists the rooms. Without it, `path` is the data file of one room (a development aid and
    the tests); with `demo` that room is simulated.

    Online, every request counts as remote: every page and every data call needs a signed-in user
    (name and 8-digit PIN from `users`), and every POST also needs the CSRF token of the session.
    The role decides what a user may do: viewer reads, nurse also uses the controls, admin also
    manages users and rooms. `secret` holds the session key. The local origin counts as admin.
    """
    app = Flask(__name__)
    if registry is None:
        registry = FixedRegistry(Room(1, "Room 1", SIMULATED if demo else "single-room", None), path)
    broadcast = BroadcastEvents(registry)
    devices = devices or device_lists
    camera_tools = camera_tools or device_lists.CameraTools()
    preview = {"camera": None}  # the camera that has a preview now; one at a time, so two pages cannot fight for it
    preview_lock = threading.Lock()
    trend_cache = {}  # (room id, window) -> (cached at, series)
    lifetime_s = session_hours * 3600
    if online:
        if not secret or users is None:
            raise ValueError("Online access needs a session key and a user list. "
                             "Run dashboard.py --add-user NAME --role admin first.")
        app.secret_key = secret["secret_key"]
        app.config.update(SESSION_COOKIE_NAME="room_online", SESSION_COOKIE_SECURE=True,
                          SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                          SESSION_REFRESH_EACH_REQUEST=False,
                          PERMANENT_SESSION_LIFETIME=timedelta(seconds=lifetime_s))
        limiter = limiter or LoginLimiter()

    def user_of_session():
        """The user of this session, or None. The user is looked up at each request, so a removed user is out at once."""
        started = session.get("signed_in_at")
        if not isinstance(started, (int, float)) or not 0 <= time.time() - started < lifetime_s:
            return None
        try:
            return users.get(session.get("user"))
        except (OSError, ValueError):
            return None  # an unreadable user list signs everybody out; nobody gets in by mistake

    def current_user():
        if not online:
            return LOCAL_USER
        if not hasattr(g, "user"):
            g.user = user_of_session()
        return g.user

    def signed_in():
        return current_user() is not None

    def need(role):
        """Refuse the request unless the user has at least this role. The page also hides the control; this is the check."""
        user = current_user()
        if user is None or not user.can(role):
            abort(403, description="Your role does not allow this.")
        return user

    def by_words(user):
        """Who did it, in the words of an event: 'local', or 'nurse_anna (online)'."""
        return "local" if not online else f"{user.name} (online)"

    def by_name(user):
        return "local" if not online else user.name

    def csrf_token():
        if not online:
            return ""
        if "csrf" not in session:
            session["csrf"] = new_csrf_token()
        return session["csrf"]

    def tunnel_state():
        state = tunnel.state() if tunnel is not None else dict(TUNNEL_OFF)
        if online and not signed_in():
            state["url"] = None  # anonymous online visitors do not need the link
        state["line"], state["help"] = tunnel_words(state)
        return state

    @app.context_processor
    def online_context():
        user = current_user()
        # `locked`: the controls are shown but cannot be used (a viewer). Pages are not served to anyone not signed in.
        return {"online": online, "signed_in": user is not None, "locked": user is None or not user.can("nurse"),
                "is_admin": user is not None and user.can("admin"), "user_name": user.name if user else None,
                "csrf_token": csrf_token(), "tunnel": tunnel_state(),
                "tunnel_controls": tunnel is not None and not online}

    @app.before_request
    def online_gate():
        if not online:
            return None
        if request.method == "POST":
            if request.headers.get("Sec-Fetch-Site") == "cross-site":
                abort(403)
            if not tokens_match(session.get("csrf"), request.form.get("csrf_token")):
                abort(403)
        if request.endpoint in OPEN_ENDPOINTS or signed_in():
            return None
        if request.method == "POST":
            abort(403)
        if request.path.startswith("/api/"):
            return jsonify(error="signed_out"), 401
        target = request.path if NEXT_PAGE.fullmatch(request.path) else "/"
        return redirect("/signin?next=" + target, code=303)

    @app.after_request
    def online_headers(response):
        if online:
            response.headers.update(ONLINE_HEADERS)
        return response

    @app.before_request
    def local_form_only():
        if online:
            return
        if request.host.split(':', 1)[0] not in {'localhost', '127.0.0.1'}:
            abort(403)
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if request.headers.get("Sec-Fetch-Site") == "cross-site":
                abort(403)
            if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
                abort(403)

    def room_of(room_id):
        """The room and its data file, or 404 for a room that does not exist or was removed."""
        room = registry.get(room_id)
        if room is None:
            abort(404)
        return room, registry.store(room_id)

    def current_status(store):
        """The stored status if it is a mapping and not overdue, otherwise None."""
        status = store.read("status")
        status = status if isinstance(status, dict) else {}
        updated = status.get("updated_at")
        if (isinstance(updated, bool) or not isinstance(updated, (int, float))
                or time.time() - updated > effective_timing(status)["status_stale_after_s"]):
            return None
        return status

    def load_profile(store):
        try:
            return store.load_profile(), None
        except (OSError, ValueError) as error:
            return None, str(error)

    def render_page(endpoint, room, store, **context):
        profile, profile_error = load_profile(store)
        return render_template(("overview" if endpoint == "index" else endpoint) + ".html", page=endpoint, pages=PAGES,
                               room=room, simulated=room.simulated,
                               charts=SERIES, metrics=METRICS, system_metrics={key: SYSTEM_METRICS[key] for key in ALERTING_SYSTEM},
                               profile=profile, profile_error=profile_error,
                               label=(profile or {}).get("label", ""), **context)

    def last_profile_change(store):
        """Time of the newest profile change among the recent events, if any."""
        for event in store.events(None, EVENT_LIMIT_MAX):
            if event["kind"] == "profile_changed":
                return event["at"]
        return None

    def render_limits(room, store, error=None, form=None, field_errors=None):
        profile, profile_error = load_profile(store)
        saved = profile or {"limits": {}, "hold_s": ""}
        fields = {"hold_s": saved["hold_s"], "label": saved.get("label", "")}
        for metric in METRICS:
            fields[metric + "_low"], fields[metric + "_high"] = saved["limits"].get(metric, ["", ""])
        if form is not None:
            fields = {key: form.get(key, "") for key in fields}
        # A row is in the "No limit" state when it was removed on the page or both fields are blank.
        states = {metric: "nolimit" if (form is not None and form.get(metric + "_removed") == "1")
                  or not (str(fields[metric + "_low"]).strip() or str(fields[metric + "_high"]).strip())
                  else "range" for metric in METRICS}
        had = {metric: metric in saved["limits"] for metric in METRICS}  # a limit is in force now: removing it needs a confirmation
        return render_page("limits", room, store, fields=fields, states=states, had=had,
                           error=error or profile_error,
                           field_errors=field_errors or {}, label_max=LABEL_MAX,
                           changed_at=last_profile_change(store), in_force=in_force(profile))

    def room_cards():
        """One card for each room, red first, then amber, then calm; rooms of one tone keep their order."""
        now = time.time()
        cards = []
        for room in registry.list():
            try:
                status = registry.store(room.id).read("status")
            except Exception:  # one room's file cannot be read: its card says so, the others show
                status = None
            cards.append(room_card(room, status if isinstance(status, dict) else None, now))
        return sorted(cards, key=lambda card: (TONE_ORDER[card["tone"]], card["id"]))

    @app.get("/")
    def all_rooms():
        return render_template("all_rooms.html", cards=room_cards(), page="all_rooms")

    @app.get("/api/rooms")
    def rooms_data():
        return jsonify(rooms=room_cards(), now=time.time(), timing=effective_timing(None), online=tunnel_state())

    @app.get("/room/<int:room_id>/")
    def index(room_id):
        return render_page("index", *room_of(room_id))

    @app.get("/room/<int:room_id>/trends")
    def trends(room_id):
        return render_page("trends", *room_of(room_id))

    @app.get("/room/<int:room_id>/events")
    def events(room_id):
        return render_page("events", *room_of(room_id))

    @app.get("/room/<int:room_id>/limits")
    def limits(room_id):
        return render_limits(*room_of(room_id))

    @app.get("/room/<int:room_id>/system")
    def system(room_id):
        return render_page("system", *room_of(room_id))

    def back(room_id):
        """The page a form was posted from, if it is one of ours; otherwise this room's Overview."""
        target = request.form.get("next", "")
        return target if NEXT_PAGE.fullmatch(target) else url_for("index", room_id=room_id)

    def query_int(name, default):
        text = request.args.get(name)
        if text is None:
            return default
        if not text.isdigit() or int(text) < 1:
            abort(400)
        return int(text)

    @app.get("/api/room/<int:room_id>")
    def room_data(room_id):
        room, store = room_of(room_id)
        before = query_int("events_before", None)
        limit = min(query_int("limit", 50), EVENT_LIMIT_MAX)
        now = time.time()
        status = store.read("status")
        profile, profile_error = load_profile(store)
        events = store.events(before, limit)
        more = bool(events) and bool(store.events(events[-1]["id"], 1))
        def limit_checked(key):
            """Patient measurements, and the estimates whose system limit the monitor published."""
            if key in METRICS:
                return True
            block = status.get(key) if isinstance(status, dict) else None
            return key in SYSTEM_METRICS and isinstance(block, dict) and block.get("limit") is not None

        span, bucket = TREND_WINDOWS.get(request.args.get("window", "24h"), (None, None))
        if span is None:
            abort(400)
        window = request.args.get("window", "24h")
        hit = trend_cache.get((room_id, window))
        keep_s = effective_timing(status)["trends_cache_s"]
        if window in CACHED_WINDOWS and hit and cache_clock() - hit[0] < keep_s:
            series = dict(hit[1])
        else:
            series = store.trends(now, span_s=span, bucket_s=bucket)
            if window in CACHED_WINDOWS:
                trend_cache[(room_id, window)] = (cache_clock(), dict(series))
        # The index is not stored. It is worked out from the dust series, with the table the
        # monitor published, so the chart and the tile use one rule.
        table = (((status or {}).get("air_quality") or {}).get("breakpoints")
                 or SYSTEM_DEFAULTS["dust_index"]["breakpoints"])
        series["air_quality"] = index_buckets(series["dust_ugm3"], table)
        trends = {key: {"name": name, "unit": unit, "limit_checked": limit_checked(key),
                        "estimate": key in SYSTEM_METRICS, "buckets": series[key]}
                  for key, (name, unit) in SERIES.items()}
        if profile is not None:
            profile = {**profile, "label": profile.get("label", "")}
        return jsonify(room={"id": room.id, "name": room.name, "simulated": room.simulated},
                       status=status, profile=profile, profile_error=profile_error, trends=trends,
                       events=events, events_has_more=more, health=system_health(status, now),
                       timing=effective_timing(status), online=tunnel_state(), now=now)

    if online:
        def render_signin(error=None, code=200):
            target = request.values.get("next", "")
            return render_template("signin.html", error=error,
                                   next=target if NEXT_PAGE.fullmatch(target) else "/"), code

        @app.get("/signin")
        def signin():
            if signed_in():
                return redirect(url_for("all_rooms"), code=303)
            return render_signin()

        @app.post("/signin")
        def signin_post():
            # CF-Connecting-IP is only a rate-limit key, never a reason to trust a request.
            client = request.headers.get("CF-Connecting-IP") or request.remote_addr or "unknown"
            name = request.form.get("name", "").strip().lower()[:64]
            wait = limiter.wait_s(client, name)
            if wait:
                minutes = max(1, math.ceil(wait / 60))
                return render_signin(f"Too many failed sign-ins. Try again in {minutes} min.", 429)
            try:
                user = users.check(name, request.form.get("pin", ""))
            except (OSError, ValueError):
                return render_signin("Sign-in does not work now. Ask an admin.", 503)
            if user is None:
                limiter.failed(client, name)
                # An unknown name is not written to the log: it may be a typing error or a secret typed in the wrong box.
                known = False
                try:
                    known = users.get(name) is not None
                except (OSError, ValueError):
                    pass
                broadcast.add_event("online_signin_failed", f"Online sign-in failed for {name}" if known
                                    else "Online sign-in failed (unknown user)")
                return render_signin("The name or the PIN is not correct.", 401)
            limiter.succeeded(client)
            session.clear()
            session.permanent = True
            session["user"] = user.name
            session["signed_in_at"] = time.time()
            session["csrf"] = new_csrf_token()
            broadcast.add_event("online_signed_in", f"{user.name} signed in online ({user.role})")
            target = request.form.get("next", "")
            return redirect(target if NEXT_PAGE.fullmatch(target) else url_for("all_rooms"), code=303)

        @app.post("/signout")
        def signout():
            who = session.get("user") or "unknown"
            session.clear()
            broadcast.add_event("online_signed_out", f"{who} signed out online")
            return redirect(url_for("all_rooms"), code=303)

    def local_tunnel():
        """Starting and stopping the tunnel is for this computer only, never the online origin."""
        if online:
            abort(403)
        if tunnel is None:
            abort(404)
        return tunnel

    def back_to_system():
        """The System page the button was pressed on; the first room's if the form does not say."""
        target = request.form.get("next", "")
        if NEXT_PAGE.fullmatch(target) and target.endswith("/system"):
            return target
        rooms = registry.list()
        return url_for("system", room_id=rooms[0].id) if rooms else url_for("all_rooms")

    @app.post("/online/retry")
    def online_retry():
        local_tunnel().start()
        return redirect(back_to_system(), code=303)

    @app.post("/online/stop")
    def online_stop():
        local_tunnel().stop()
        return redirect(back_to_system(), code=303)

    @app.post("/room/<int:room_id>/profile")
    def profile(room_id):
        user = need("nurse")
        room, store = room_of(room_id)
        try:
            old = store.load_profile()
        except (OSError, ValueError):
            old = None
        try:
            new = parse_profile_form(request.form)
            store.save_profile(new)
        except ProfileFormError as error:
            return render_limits(room, store, str(error), request.form, error.fields), 400
        except ValueError as error:
            return render_limits(room, store, str(error), request.form), 400
        except OSError:
            return render_limits(room, store, "Could not save the patient profile.", request.form), 503
        who = by_words(user)
        store.add_event("profile_saved", f"Patient limits saved by {who}.")
        # One event for each limit that was taken away, so the log shows what stopped being watched.
        for metric, (name, unit) in METRICS.items():
            before = (old or {}).get("limits", {}).get(metric)
            if before and metric not in new["limits"]:
                store.add_event("limit_removed", f"{name} limit removed (was {number_text(before[0])}"
                                                 f"\u2013{number_text(before[1])} {unit}) by {who}.")
        return redirect(url_for("limits", room_id=room_id), code=303)

    @app.post("/room/<int:room_id>/acknowledge")
    def acknowledge(room_id):
        user = need("nurse")
        room, store = room_of(room_id)
        status = store.read("status")
        status = status if isinstance(status, dict) else {}
        token = request.form.get("alert_id")
        updated = status.get("updated_at")
        # One token clears every restored row; the communication token (latched alert) also works.
        known = (token == status.get("restored_id")
                 or (token == status.get("communication_alert_id")
                     and status.get("communication_timed_out") is False))
        if (not token or not known
                or isinstance(updated, bool) or not isinstance(updated, (int, float))
                or time.time() - updated > effective_timing(status)["status_stale_after_s"]):
            abort(409)
        store.write("communication_ack_by", by_words(user))  # before the token: the monitor reads it when the token changes
        store.write("communication_ack", token)
        return redirect(back(room_id), code=303)

    @app.post("/room/<int:room_id>/silence")
    def silence(room_id):
        """Ask the monitor to silence the buzzer of this room for the limit alerts shown."""
        user = need("nurse")
        room, store = room_of(room_id)
        status = current_status(store)
        if status is None:
            abort(409, description="No current monitor status. The alarm was not silenced.")
        alarm = status.get("alarm")
        if not isinstance(alarm, dict):
            abort(409, description="No local alarm state is published. The alarm was not silenced.")
        current = alarm.get("silence_token")
        if not current:
            abort(409, description="No unsilenced limit alert is active. Nothing was silenced.")
        if request.form.get("token") != current:
            abort(409, description="The active limit alerts changed. Reload the page and try again.")
        store.write("alarm_silence_by", by_words(user))
        store.write("alarm_silence", current)
        return redirect(back(room_id), code=303)

    @app.post("/room/<int:room_id>/occupancy")
    def occupancy(room_id):
        """Store a manual occupancy request for this room; mode auto returns to the camera."""
        user = need("nurse")
        room, store = room_of(room_id)
        mode = request.form.get("mode")
        if mode not in MODES:
            abort(400, description="Unknown occupancy setting. Nothing was changed.")
        store.write("occupancy_override", {"mode": mode, "set_at": time.time(),
                                           "set_from": "online" if online else "local", "by": by_name(user),
                                           "id": uuid4().hex})
        return redirect(back(room_id), code=303)

    def admin_pin_ok(user):
        """Online, an admin enters their own PIN again before each change; on this computer no PIN is needed."""
        if not online:
            return True
        client = request.headers.get("CF-Connecting-IP") or request.remote_addr or "unknown"
        if limiter.wait_s(client, user.name):
            return False
        if users.check(user.name, request.form.get("admin_pin", "")) is None:
            limiter.failed(client, user.name)
            return False
        return True

    def render_users(error=None, notice=None, code=200):
        return render_template("users.html", page="users", users=users.list(), roles=ROLES, error=error,
                               notice=notice, online_admin_pin=online), code

    @app.get("/users")
    def users_page():
        need("admin")
        if users is None:
            abort(404)
        return render_users()

    def change_users(action, done):
        """Run one user change for an admin: role, PIN again (online), the change, then one event."""
        admin = need("admin")
        if users is None:
            abort(404)
        if not admin_pin_ok(admin):
            return render_users("Enter your own PIN again to confirm this change.", code=403)
        try:
            words = action()
        except (ValueError, OSError) as problem:
            return render_users(str(problem), code=400)
        broadcast.add_event(done, f"{words} by {by_words(admin)}.")
        return render_users(notice=f"{words}.")

    @app.post("/users/add")
    def users_add():
        name, role, pin = request.form.get("name", "").strip().lower(), request.form.get("role", ""), request.form.get("pin", "")
        return change_users(lambda: (users.add(name, role, pin), f"User {name} added ({role})")[1], "user_added")

    @app.post("/users/remove")
    def users_remove():
        name = request.form.get("name", "")
        return change_users(lambda: (users.remove(name), f"User {name} removed")[1], "user_removed")

    @app.post("/users/reset-pin")
    def users_reset_pin():
        name, pin = request.form.get("name", ""), request.form.get("pin", "")
        return change_users(lambda: (users.reset_pin(name, pin), f"PIN reset for {name}")[1], "user_pin_reset")

    def device_rows():
        """Boards and cameras that are plugged in, each with the room that uses it (None when free)."""
        used = registry.in_use()
        rooms = {room.id: room.name for room in registry.list()}
        row = lambda path: {"path": path, "name": path.rsplit("/", 1)[-1],
                            "used_by": rooms.get(used.get(path)), "previewing": preview["camera"] == path}
        return [row(path) for path in devices.list_boards()], [row(path) for path in devices.list_cameras()]

    def render_rooms(error=None, notice=None, code=200):
        boards, cameras = device_rows()
        return render_template("rooms.html", page="rooms", rooms=registry.list(), boards=boards, cameras=cameras,
                               error=error, notice=notice, online_admin_pin=online, can_preview=not online,
                               can_change=hasattr(registry, "add"), max_rooms=getattr(registry, "max_rooms", 1),
                               preview_s=preview_s), code

    @app.get("/rooms")
    def rooms_page():
        need("admin")
        return render_rooms()

    def change_rooms(action, done):
        """Add or remove a room for an admin: role, PIN again (online), the change, then one event for every room."""
        admin = need("admin")
        if not hasattr(registry, "add"):
            abort(404)
        if not admin_pin_ok(admin):
            return render_rooms("Enter your own PIN again to confirm this change.", code=403)
        try:
            words = action()
        except (ValueError, OSError) as problem:
            return render_rooms(str(problem), code=400)
        broadcast.add_event(done, f"{words} by {by_words(admin)}.")
        return render_rooms(notice=f"{words}.")

    def listed(kind, value):
        """A device the page may use: it is plugged in now. Nothing else is opened, so a typed path does no harm."""
        if value == "" and kind == "camera":
            return None
        if value == SIMULATED and kind == "board":
            return SIMULATED
        if value not in (devices.list_boards() if kind == "board" else devices.list_cameras()):
            raise ValueError(f"That {kind} is not plugged in. Choose one from the list.")
        return value

    @app.post("/rooms/add")
    def rooms_add():
        name = request.form.get("name", "").strip()

        def add():
            board, camera = listed("board", request.form.get("board", "")), listed("camera", request.form.get("camera", ""))
            if camera and preview["camera"] == camera:
                raise ValueError("The camera shows a preview now. Close the preview first.")
            registry.add(name, board, camera)
            return f"Room {name} added"
        return change_rooms(add, "room_added")

    @app.post("/rooms/remove")
    def rooms_remove():
        def remove():
            room_id = request.form.get("room_id", "")
            room = registry.get(int(room_id)) if room_id.isdigit() else None
            if room is None:
                raise ValueError("There is no such room.")
            registry.remove(room.id)
            return f"Room {room.name} removed"
        return change_rooms(remove, "room_removed")

    def camera_for_use():
        """The camera of the request, if it is plugged in and no room or preview uses it."""
        try:
            camera = listed("camera", request.form.get("camera", request.args.get("camera", "")))
        except ValueError as problem:
            abort(400, description=str(problem))
        if not camera:
            abort(400, description="Choose a camera.")
        owner = registry.in_use().get(camera)
        if owner is not None:
            room = registry.get(owner)
            abort(409, description=f"The camera is in use by {room.name if room else 'a room'}.")
        return camera

    @app.post("/rooms/check-camera")
    def rooms_check_camera():
        admin = need("admin")
        if not admin_pin_ok(admin):
            abort(403, description="Enter your own PIN again.")
        camera = camera_for_use()
        if preview["camera"] == camera:
            abort(409, description="The camera shows a preview now.")
        try:
            return jsonify(person_seen=bool(camera_tools.check(camera)))
        except Exception as problem:  # any camera or detector failure is one answer for the page
            return jsonify(error=f"The camera check failed: {problem}"), 503

    @app.get("/rooms/preview")
    def rooms_preview():
        need("admin")
        if online:
            abort(403, description="The camera preview is only on this computer.")
        camera = camera_for_use()
        with preview_lock:
            if preview["camera"] is not None:
                abort(409, description="A camera preview is open already.")
            preview["camera"] = camera
        frames = camera_tools.frames(camera)
        broadcast.add_event("camera_preview", f"Camera preview started for {camera} by {by_words(current_user())}.")

        def release():
            """The camera is free again. Safe to call twice: at the end of the stream and when the response closes."""
            close = getattr(frames, "close", None)
            if close:
                close()
            if preview["camera"] == camera:
                preview["camera"] = None

        def stream():
            started = clock()
            try:
                for frame in frames:
                    if clock() - started >= preview_s:
                        break
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(frame)
                           + frame + b"\r\n")
            finally:  # the page closed (GeneratorExit), the time ended or the camera failed
                release()
        response = Response(stream(), mimetype="multipart/x-mixed-replace; boundary=frame")
        response.headers["Cache-Control"] = "no-store"
        response.call_on_close(release)
        return response

    return app


PROJECT_DIR = Path(__file__).resolve().parent
RUNTIME_FILE = PROJECT_DIR / "config" / "runtime.yaml"
SYSTEM_FILE = PROJECT_DIR / "config" / "system.yaml"


def record_tunnel_change(store, state):
    """Online start, retry, link, stop and failure as events; the link itself is not recorded."""
    if state["state"] == "starting":
        if state.get("retry_in_s") is not None:
            store.add_event("online_retry", f"Online access: {state['reason']}. Attempt {state['attempt']} of "
                                            f"{state['attempts']} in {state['retry_in_s']:g} s.")
        elif state.get("attempt") == 1 and not state.get("reason"):
            store.add_event("online_starting", "Online access starting (cloudflared started)")
    elif state["state"] == "active":
        store.add_event("online_started", "Online access started (sign-in needed)")
    elif state["state"] == "failed":
        store.add_event("online_failed", f"Online access failed: {state['reason']}")
    elif state["state"] == "off":
        store.add_event("online_stopped", "Online access stopped")


def report_tunnel_change(state):
    words = {"starting": "starting", "active": "link active", "failed": "failed", "off": "off"}
    word = words[state["state"]]
    if state["state"] == "starting" and state.get("attempt"):
        word += f" (attempt {state['attempt']} of {state['attempts']}" + (
            f", retrying in {state['retry_in_s']:g} s)" if state.get("retry_in_s") is not None else ")")
    detail = state["url"] or state["reason"] or ""
    print(f"Online access: {word}" + (f" · {detail}" if detail else ""), flush=True)


def start_online(path, demo, secret, settings, registry=None, users=None):
    """Serve the online origin on 127.0.0.1 and start cloudflared; returns the tunnel, or None."""
    from werkzeug.serving import make_server

    from online_tunnel import BoundedLog, Tunnel, tunnel_command

    # Online events belong to no one room: every room's event list gets them.
    store = BroadcastEvents(registry) if registry is not None else FixedRegistry(
        Room(1, "Room 1", SIMULATED if demo else "single-room", None), path).store(1)

    def changed(state):
        record_tunnel_change(store, state)
        report_tunnel_change(state)
    log_path = Path(settings["cloudflared_log"]).expanduser()
    if not log_path.is_absolute():
        log_path = PROJECT_DIR / log_path
    tunnel = Tunnel(tunnel_command(settings["cloudflared_path"], settings["online_port"],
                                   settings["cloudflared_tunnel"]),
                    public_url=settings["online_public_url"], waits=settings["online_retry_waits_s"],
                    log=BoundedLog(log_path), on_change=changed)
    app = create_app(path, demo=demo, online=True, secret=secret, tunnel=tunnel,
                     session_hours=settings["online_session_hours"], registry=registry, users=users)
    try:
        server = make_server("127.0.0.1", settings["online_port"], app, threaded=True)
    except OSError as error:
        print(f"Online access was not started: port {settings['online_port']} is not free ({error.strerror}). "
              "The local dashboard runs now.", flush=True)
        return None
    threading.Thread(target=server.serve_forever, name="online-origin", daemon=True).start()

    def stop():
        tunnel.stop()
        server.shutdown()
    atexit.register(stop)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # a normal exit runs the atexit cleanup
    print(f"Online origin on http://127.0.0.1:{settings['online_port']} (sign-in needed; only cloudflared uses it). "
          f"cloudflared output: {log_path}", flush=True)
    tunnel.start()
    return tunnel


def user_command(args, store, ask=None):
    """The terminal commands for users, the fallback when the page does not work. Returns the exit code."""
    ask = ask or getpass.getpass
    try:
        if args.add_user:
            if not args.role:
                print("Give a role: --role viewer, nurse or admin.")
                return 1
            store.add(args.add_user, args.role, prompt_pin(ask))
            print(f"User {args.add_user} ({args.role}) saved in {store.path}.")
        elif args.remove_user:
            store.remove(args.remove_user)
            print(f"User {args.remove_user} removed.")
        elif args.reset_pin:
            validate_name_exists = store.get(args.reset_pin)
            if validate_name_exists is None:
                raise ValueError(f"There is no user {args.reset_pin}.")
            store.reset_pin(args.reset_pin, prompt_pin(ask))
            print(f"PIN reset for {args.reset_pin}.")
        else:
            for user in store.list():
                print(f"{user.name}\t{user.role}")
    except (ValueError, OSError) as problem:
        print(problem)
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="Development: one room on this data file, no room registry")
    parser.add_argument("--rooms-db", type=Path, help="The room registry file (default src/rooms.sqlite3)")
    parser.add_argument("--demo", action="store_true", help="The three simulated rooms of monitor.py --demo")
    parser.add_argument("--online", action="store_true",
                        help="also serve the online origin (sign-in needed) and start a cloudflared tunnel")
    parser.add_argument("--add-user", metavar="NAME", help="add an online user (asks for an 8-digit PIN) and exit")
    parser.add_argument("--role", choices=ROLES, help="the role for --add-user")
    parser.add_argument("--remove-user", metavar="NAME", help="remove an online user and exit")
    parser.add_argument("--reset-pin", metavar="NAME", help="set a new PIN for an online user and exit")
    parser.add_argument("--list-users", action="store_true", help="list the online users and exit")
    parser.add_argument("--users", type=Path, default=USERS_FILE, help=argparse.SUPPRESS)
    parser.add_argument("--secret", type=Path, default=SECRET_FILE, help=argparse.SUPPRESS)
    parser.add_argument("--runtime", type=Path, default=RUNTIME_FILE)
    parser.add_argument("--system", type=Path, default=SYSTEM_FILE, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    store = UserStore(args.users)
    if args.add_user or args.remove_user or args.reset_pin or args.list_users:
        return user_command(args, store)
    path = args.db or DEFAULT_DB
    try:  # the limit on rooms and the preview time come from the same files as the monitor's
        system, runtime = load_system_settings(args.system), load_runtime_settings(args.runtime)
    except (OSError, ValueError) as problem:
        print(f"Settings were not read ({problem}). The built-in defaults apply.")
        system, runtime = SYSTEM_DEFAULTS, RUNTIME_DEFAULTS
    registry = None if args.db else open_registry(demo=args.demo, path=args.rooms_db, max_rooms=system["max_rooms"],
                                                  new_room_hold_s=system["new_room_hold_s"])
    tunnel = None
    if args.online:
        try:
            settings = load_online_settings(args.runtime)
            secret = read_secret(args.secret) or {"secret_key": new_session_key()}
            has_admin = any(user.role == "admin" for user in store.list())
        except (OSError, ValueError) as problem:
            settings, secret, has_admin = None, None, False
            print(f"Online access was not started: {problem}")
        if settings and not has_admin:
            print("Online access was not started: there is no admin user. Run python src/dashboard.py "
                  "--add-user NAME --role admin, then start again with --online. The local dashboard runs now.")
        elif settings:
            tunnel = start_online(path, args.demo, secret, settings, registry, store)
    create_app(path, demo=args.demo, tunnel=tunnel, registry=registry, users=store,
               preview_s=runtime["camera_preview_s"]).run(
        host="127.0.0.1", port=LOCAL_DASHBOARD_PORT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
