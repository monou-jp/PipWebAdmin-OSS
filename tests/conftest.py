import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from webtest import TestApp  # noqa: E402

from pipwebadmin import app as app_module  # noqa: E402
from pipwebadmin.config import Config  # noqa: E402
from pipwebadmin.pip_ops import PipManager, PipResult  # noqa: E402

ADMIN_PASSWORD = "initial-pass-123"


class FakePip(PipManager):
    """Records calls instead of running pip."""

    calls = []

    def pip_version(self):
        return "pip 99.0 (fake)"

    def list_packages(self):
        return True, [{"name": "requests", "version": "2.0.0"}, {"name": "bottle", "version": "0.13.4"}]

    def show(self, name):
        if name.lower() in ("requests", "bottle"):
            return True, {"Name": name, "Version": "2.0.0", "Summary": "fake"}
        return False, "not installed"

    def fetch_versions(self, name):
        return True, ["3.0.0", "2.0.0"]

    def pypi_info(self, name):
        return {"name": name, "version": "3.0.0", "summary": "<b>fake</b>", "home_page": None,
                "author": None, "license": None, "requires_python": None, "package_url": None,
                "releases": ["3.0.0"]}

    def fetch_pypi_index(self):
        return ["requests", "requests-oauthlib", "django"]

    def freeze(self):
        return True, "requests==2.0.0\n"

    def _modify(self, args, label, name, timeout=None):
        FakePip.calls.append(list(args))
        return PipResult(True, "{} の{}に成功しました。".format(name, label))


@pytest.fixture
def make_app(tmp_path, monkeypatch):
    FakePip.calls = []
    monkeypatch.setattr(app_module, "PipManager", FakePip)

    def factory(**overrides):
        values = {"data_dir": str(tmp_path / "data"), "admin_password": ADMIN_PASSWORD}
        values.update(overrides)
        config = Config(overrides=values, read_env=False, config_file=str(tmp_path / "none.ini"))
        return TestApp(app_module.create_app(config)), config

    return factory


@pytest.fixture
def client(make_app):
    test_app, _ = make_app()
    return test_app


def csrf_from(response):
    match = re.search(r'name="csrf_token" value="([0-9a-f]+)"', response.text)
    assert match, "csrf token not found"
    return match.group(1)


def login(test_app, username="admin", password=ADMIN_PASSWORD, status="*"):
    page = test_app.get("/login")
    return test_app.post("/login", {"username": username, "password": password,
                                    "csrf_token": csrf_from(page)}, status=status)


@pytest.fixture
def logged_in(client):
    res = login(client)
    assert res.status_int in (302, 303)
    return client
