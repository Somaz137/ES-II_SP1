import stat

import pytest

from users import UserStore, User


@pytest.fixture
def store(tmp_path):
    return UserStore(tmp_path / "online_users.yaml")


@pytest.mark.parametrize("pin", ["1234567", "123456789", "abcdefgh", "1234 678", "", "１２３４５６７８"])
def test_pin_must_be_8_digits(store, pin):
    with pytest.raises(ValueError, match="8 digits"):
        store.add("anna", "nurse", pin)
    assert store.list() == []


def test_pin_stored_as_hash_file_mode_600(store):
    store.add("anna", "nurse", "12345678")
    text = store.path.read_text()
    assert "12345678" not in text and "pin_hash" in text
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert store.check("anna", "12345678") == User("anna", "nurse")
    assert store.check("anna", "87654321") is None
    assert store.check("nobody", "12345678") is None


def test_cannot_remove_last_admin(store):
    store.add("sara", "admin", "11111111")
    store.add("anna", "nurse", "22222222")
    with pytest.raises(ValueError, match="last admin"):
        store.remove("sara")
    store.add("omar", "admin", "33333333")
    store.remove("sara")
    assert [user.name for user in store.list()] == ["anna", "omar"]


def test_reset_pin_and_bad_names_and_roles(store):
    store.add("anna", "viewer", "22222222")
    store.reset_pin("anna", "99999999")
    assert store.check("anna", "99999999") and not store.check("anna", "22222222")
    for name in ("", "A", "bad name", "../x", "1abc", "x" * 40):
        with pytest.raises(ValueError):
            store.add(name, "viewer", "12345678")
    with pytest.raises(ValueError, match="role"):
        store.add("bert", "root", "12345678")
    with pytest.raises(ValueError, match="exists"):
        store.add("anna", "viewer", "12345678")


def test_capital_letters_are_changed_to_small_letters(store):
    assert store.add("Somaz", "admin", "12345678") == User("somaz", "admin")
    assert [user.name for user in store.list()] == ["somaz"]
    assert store.check("SOMAZ", "12345678") == User("somaz", "admin")
    assert store.get("Somaz") == User("somaz", "admin")
    with pytest.raises(ValueError, match="exists"):
        store.add("somaz", "viewer", "12345678")
    store.add("Anna_2", "nurse", "22222222")
    store.reset_pin("ANNA_2", "33333333")
    assert store.check("anna_2", "33333333")
    store.remove("Anna_2")
    assert [user.name for user in store.list()] == ["somaz"]


def test_role_rights():
    assert User("a", "admin").can("nurse") and User("a", "nurse").can("nurse")
    assert not User("a", "viewer").can("nurse") and not User("a", "nurse").can("admin")


def test_damaged_file_is_refused(store):
    store.path.write_text("users: [1, 2]\n")
    with pytest.raises(ValueError, match="damaged"):
        store.list()


def test_write_creates_missing_config_folder(tmp_path):
    folder = tmp_path / "fresh_clone" / "config"
    fresh = UserStore(folder / "online_users.yaml")
    fresh.write({"ann": {"role": "admin", "pin_hash": "x"}})
    assert fresh.path.exists() and fresh.read()["ann"]["role"] == "admin"
    assert stat.S_IMODE(fresh.path.stat().st_mode) == 0o600
