"""Session key, sign-in rate limit and CSRF tokens for the online dashboard origin."""
from collections import deque
import hmac
from pathlib import Path
import secrets
import time

SECRET_FILE = Path(__file__).resolve().parent / "config" / "online_secret.yaml"


def read_secret(path):
    """The session key from the file, or None when there is no file. Only reads, never writes the file.

    An old `password_hash` key (the shared password of the first version) is ignored: each user has a PIN now.
    """
    import yaml

    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ValueError("The online secret file is not valid YAML.") from error
    key = data.get("secret_key") if isinstance(data, dict) else None
    if not isinstance(key, str) or not key:
        raise ValueError("The online secret file has no secret_key.")
    return {"secret_key": key}


def new_session_key():
    """A session key that lives until the dashboard stops, for a start without a secret file."""
    return secrets.token_hex(32)


def prompt_pin(ask):
    first = ask("New 8-digit PIN: ")
    if ask("Repeat the PIN: ") != first:
        raise ValueError("The two PINs did not match. Nothing was changed.")
    return first


def new_csrf_token():
    return secrets.token_urlsafe(32)


def tokens_match(expected, given):
    if not isinstance(expected, str) or not isinstance(given, str) or not expected:
        return False
    return hmac.compare_digest(expected.encode(), given.encode())


class LoginLimiter:
    """In-memory sign-in failures: a per-client limit and a total limit in a sliding window."""

    def __init__(self, per_client=5, total=20, window_s=300, clock=time.monotonic):
        self.per_client, self.total, self.window_s, self.clock = per_client, total, window_s, clock
        self.failures = {}
        self.name_failures = {}
        self.all_failures = deque()

    def _trim(self, times, now):
        while times and times[0] <= now - self.window_s:
            times.popleft()

    def wait_s(self, client, name=None):
        """Seconds until this client (or this user name) may try again; 0 when it may try now."""
        now = self.clock()
        times = self.failures.get(client, deque())
        self._trim(times, now)
        self._trim(self.all_failures, now)
        waits = [0]
        if len(times) >= self.per_client:
            waits.append(times[0] + self.window_s - now)
        by_name = self.name_failures.get(name, deque()) if name else deque()
        self._trim(by_name, now)
        if len(by_name) >= self.per_client:
            waits.append(by_name[0] + self.window_s - now)
        if len(self.all_failures) >= self.total:
            waits.append(self.all_failures[0] + self.window_s - now)
        return max(waits)

    def failed(self, client, name=None):
        now = self.clock()
        for table in (self.failures, self.name_failures):
            if len(table) >= 1000:  # keep memory bounded: forget keys with no recent failure
                for key in [key for key, times in table.items() if not times or times[-1] <= now - self.window_s]:
                    del table[key]
        self.failures.setdefault(client, deque()).append(now)
        if name:  # also count per user name, so many clients cannot guess one PIN
            self.name_failures.setdefault(name, deque()).append(now)
        self.all_failures.append(now)

    def succeeded(self, client):
        # The per-name count stays: a right PIN must not give an attacker who guesses that name a fresh start.
        self.failures.pop(client, None)
