import stat

import pytest

from online_auth import (SECRET_FILE, LoginLimiter, new_csrf_token, prompt_pin, read_secret, tokens_match)


def test_only_the_session_key_is_read_and_an_old_password_hash_is_ignored(tmp_path):
    path = tmp_path / "online_secret.yaml"
    path.write_text("password_hash: old\nsecret_key: abcdef\n")
    assert read_secret(path) == {"secret_key": "abcdef"}


def test_missing_secret_file_reads_as_none(tmp_path):
    assert read_secret(tmp_path / "absent.yaml") is None


@pytest.mark.parametrize("text", ["- a list\n", "password_hash: x\n", "{secret_key: ''}\n", "a: [\n"])
def test_malformed_secret_file_is_refused(tmp_path, text):
    path = tmp_path / "online_secret.yaml"
    path.write_text(text)
    with pytest.raises(ValueError):
        read_secret(path)


def test_prompt_asks_twice_and_requires_a_match():
    answers = iter(["12345678", "12345678"])
    assert prompt_pin(lambda prompt: next(answers)) == "12345678"
    answers = iter(["12345678", "87654321"])
    with pytest.raises(ValueError, match="did not match"):
        prompt_pin(lambda prompt: next(answers))


def test_online_secret_never_written_by_the_code(tmp_path):
    """The real file keeps its bytes and its time, also after the user and sign-in code ran."""
    import os
    from pathlib import Path
    from users import UserStore
    real = Path(SECRET_FILE)
    before = (real.read_bytes(), os.stat(real).st_mtime_ns) if real.exists() else None
    read_secret(real) if real.exists() else None
    store = UserStore(tmp_path / "users.yaml")
    store.add("anna", "admin", "12345678")
    store.reset_pin("anna", "87654321")
    store.check("anna", "87654321")
    after = (real.read_bytes(), os.stat(real).st_mtime_ns) if real.exists() else None
    assert before == after


def test_users_file_is_ignored_by_git():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    assert "/src/config/online_users.yaml" in (root / ".gitignore").read_text().split()


def test_limiter_counts_failures_per_user_name():
    limiter = LoginLimiter(clock=lambda: 0.0)
    for index in range(5):
        limiter.failed(f"client {index}", "anna")
    assert limiter.wait_s("new client", "anna") > 0
    assert limiter.wait_s("new client", "bert") == 0
    limiter.succeeded("client 0")
    assert limiter.wait_s("new client", "anna") > 0


def test_secret_file_is_ignored_by_git():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    assert "/src/config/online_secret.yaml" in (root / ".gitignore").read_text().split()


def test_limiter_blocks_a_client_after_five_failures_for_five_minutes():
    now = [1000.0]
    limiter = LoginLimiter(clock=lambda: now[0])
    for _ in range(5):
        assert limiter.wait_s("a") == 0
        limiter.failed("a")
    assert 0 < limiter.wait_s("a") <= 300
    assert limiter.wait_s("b") == 0
    now[0] += 301
    assert limiter.wait_s("a") == 0


def test_limiter_success_clears_the_client_and_total_cap_applies():
    limiter = LoginLimiter(clock=lambda: 0.0)
    for _ in range(4):
        limiter.failed("a")
    limiter.succeeded("a")
    assert limiter.wait_s("a") == 0
    for index in range(20):
        limiter.failed(f"client {index}")
    assert limiter.wait_s("fresh client") > 0


def test_csrf_tokens_are_random_and_compared_safely():
    first, second = new_csrf_token(), new_csrf_token()
    assert first != second and len(first) >= 32
    assert tokens_match(first, first)
    assert not tokens_match(first, second)
    assert not tokens_match(first, None) and not tokens_match(None, None) and not tokens_match("", "")
