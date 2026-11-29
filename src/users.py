"""Online users: a name, a role and an 8-digit PIN stored as a hash in a file only the owner can read."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
from threading import RLock

from werkzeug.security import check_password_hash, generate_password_hash

USERS_FILE = Path(__file__).resolve().parent / "config" / "online_users.yaml"
ROLES = ("viewer", "nurse", "admin")
RANK = {role: number for number, role in enumerate(ROLES)}
NAME = re.compile(r"[a-z][a-z0-9_]{1,31}")
PIN = re.compile(r"[0-9]{8}")
HEADER = "# Online users: name, role and PIN hash. Written by dashboard.py. Do not commit.\n"


@dataclass(frozen=True)
class User:
    name: str
    role: str

    def can(self, role):
        """True when this user has at least the rights of `role`."""
        return RANK[self.role] >= RANK[role]


def normal_name(name):
    """The stored form of a user name: capital letters become small letters, so "Somaz" is "somaz"."""
    return name.strip().lower() if isinstance(name, str) else name


def validate_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("The user name has 2 to 32 characters: letters, digits and _, and it starts "
                         "with a letter. Capital letters are changed to small letters.")


def validate_pin(pin):
    if not isinstance(pin, str) or not PIN.fullmatch(pin):
        raise ValueError("The PIN is exactly 8 digits.")


def validate_role(role):
    if role not in ROLES:
        raise ValueError("The role is viewer, nurse or admin.")


class UserStore:
    """The user list in `path` (mode 600). It is read at each call, so a change made by the terminal applies at once."""

    def __init__(self, path=USERS_FILE):
        self.path = Path(path)
        self.lock = RLock()
        self.dummy = None  # a hash to check against for an unknown name, so the time does not tell

    def read(self):
        import yaml

        try:
            data = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except yaml.YAMLError as error:
            raise ValueError(f"The user file {self.path} is not valid YAML.") from error
        users = data.get("users") if isinstance(data, dict) else None
        if not isinstance(users, dict) or any(
                not isinstance(entry, dict) or entry.get("role") not in ROLES
                or not isinstance(entry.get("pin_hash"), str) for entry in users.values()):
            raise ValueError(f"The user file {self.path} is damaged.")
        return users

    def write(self, users):
        import yaml

        self.path.parent.mkdir(parents=True, exist_ok=True)  # a fresh clone has no src/config/ folder
        temporary = self.path.with_name(self.path.name + ".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as target:
            target.write(HEADER)
            yaml.safe_dump({"users": users}, target)
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.path)

    def list(self):
        return [User(name, entry["role"]) for name, entry in sorted(self.read().items())]

    def get(self, name):
        name = normal_name(name)
        entry = self.read().get(name) if isinstance(name, str) else None
        return User(name, entry["role"]) if entry else None

    def add(self, name, role, pin):
        name = normal_name(name)
        validate_name(name)
        validate_role(role)
        validate_pin(pin)
        with self.lock:
            users = self.read()
            if name in users:
                raise ValueError(f"The user {name} exists.")
            users[name] = {"role": role, "pin_hash": generate_password_hash(pin)}
            self.write(users)
        return User(name, role)

    def remove(self, name):
        name = normal_name(name)
        with self.lock:
            users = self.read()
            if name not in users:
                raise ValueError(f"There is no user {name}.")
            admins = [key for key, entry in users.items() if entry["role"] == "admin"]
            if users[name]["role"] == "admin" and admins == [name]:
                raise ValueError("The last admin cannot be removed.")
            del users[name]
            self.write(users)

    def reset_pin(self, name, pin):
        name = normal_name(name)
        validate_pin(pin)
        with self.lock:
            users = self.read()
            if name not in users:
                raise ValueError(f"There is no user {name}.")
            users[name]["pin_hash"] = generate_password_hash(pin)
            self.write(users)

    def check(self, name, pin):
        """The user when the PIN is right, otherwise None."""
        name = normal_name(name)
        entry = self.read().get(name) if isinstance(name, str) else None
        if entry is None:
            self.dummy = self.dummy or generate_password_hash("00000000")
            check_password_hash(self.dummy, pin if isinstance(pin, str) else "")
            return None
        if isinstance(pin, str) and PIN.fullmatch(pin) and check_password_hash(entry["pin_hash"], pin):
            return User(name, entry["role"])
        return None
