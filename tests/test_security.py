import pytest

from pipwebadmin.security import (
    SessionManager, check_password_hash, generate_password_hash, parse_requirement,
    validate_new_password, validate_package_name,
)


def test_password_hash_roundtrip():
    hashed = generate_password_hash("s3cret-password")
    assert hashed.startswith("pbkdf2:sha256:")
    assert check_password_hash(hashed, "s3cret-password")
    assert not check_password_hash(hashed, "wrong")


def test_legacy_hash_format_still_verifies():
    # Hashes created by v1.2 used 100000 iterations.
    legacy = generate_password_hash("admin", salt="abcd", iterations=100000)
    assert legacy.startswith("pbkdf2:sha256:100000$abcd$")
    assert check_password_hash(legacy, "admin")


@pytest.mark.parametrize("bad", ["", None, "garbage", "md5:x:1$a$b", "pbkdf2:sha256:x$a$b"])
def test_invalid_hashes_are_rejected(bad):
    assert not check_password_hash(bad, "admin")


@pytest.mark.parametrize("name", ["bottle", "Flask-Login", "peewee_orm", "numpy.core", "a", "zope.interface"])
def test_valid_package_names(name):
    assert validate_package_name(name)


@pytest.mark.parametrize("name", [
    "", "bottle; rm -rf /", "flask&ls", "pkg|cat", "numpy`id`", "pkg'--version",
    "-e.", "--index-url", "-rfoo", "../etc", "a b", "<script>", "pkg_", "x" * 300,
])
def test_invalid_package_names(name):
    assert not validate_package_name(name)


@pytest.mark.parametrize("spec,expected", [
    ("requests", "requests"),
    ("requests==2.31.0", "requests==2.31.0"),
    ("django >= 4.2, < 5", "django>=4.2,<5"),
    ("uvicorn[standard]>=0.20", "uvicorn[standard]>=0.20"),
    ("pkg~=1.4.2", "pkg~=1.4.2"),
])
def test_parse_requirement_accepts(spec, expected):
    assert parse_requirement(spec)[0] == expected


@pytest.mark.parametrize("spec", [
    "-e .", "--pre requests", "-r requirements.txt", "https://evil/x.whl", "pkg @ https://evil/x",
    "./local", "pkg; os_name=='nt'", "pkg==1.0 --index-url=http://evil", "pkg==", "==1.0",
])
def test_parse_requirement_rejects(spec):
    assert parse_requirement(spec) is None


def test_new_password_rules():
    assert validate_new_password("short", "short")
    assert validate_new_password("long-enough-1", "different-1")
    assert validate_new_password("same-password", "same-password", "same-password")
    assert validate_new_password("long-enough-1", "long-enough-1", "old") is None


def test_session_signature_is_verified():
    good = SessionManager("key-one")
    evil = SessionManager("key-two")
    cookie = evil.dump({"logged_in": True, "username": "admin"})
    assert good.load(cookie) == {}
    assert good.load(good.dump({"a": 1})) == {"a": 1}
    assert good.load("not-a-cookie") == {}
