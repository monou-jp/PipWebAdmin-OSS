"""Configuration loading.

Priority (highest first):
  1. Environment variables  ``PIPWEBADMIN_<KEY>``  (e.g. PIPWEBADMIN_SECRET_KEY)
  2. ``config.ini`` in the application root (section ``[pipwebadmin]``)
  3. Built-in defaults

Values that are not configured explicitly but must be secret
(the session secret key and the initial admin password) are generated
randomly on first start and stored inside the data directory.
"""

import configparser
import os
import secrets
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent

ENV_PREFIX = "PIPWEBADMIN_"

DEFAULTS = {
    "data_dir": "data",
    "secret_key": "",
    "admin_password": "",
    "demo_mode": "false",
    "demo_username": "demo",
    "demo_password": "demo",
    "pip_timeout": "300",
    "pip_query_timeout": "60",
    "cache_expiry": "86400",
    "session_lifetime": "86400",
    "cookie_secure": "auto",
    "login_max_attempts": "5",
    "login_lockout_seconds": "900",
    "pypi_simple_url": "https://pypi.org/simple/",
    "pypi_json_url": "https://pypi.org/pypi/{name}/json",
    "protected_packages": "",
}

# Packages PipWebAdmin itself needs. Uninstalling them would break the app.
CORE_PROTECTED_PACKAGES = {
    "pip", "setuptools", "bottle", "jinja2", "markupsafe", "peewee", "itsdangerous",
}

TRUE_VALUES = {"1", "true", "yes", "on"}


def _to_bool(value):
    return str(value).strip().lower() in TRUE_VALUES


def _write_secret_file(path, content):
    """Create a file only readable by the owner (best effort on Windows)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)


class Config:
    """Resolved application configuration."""

    def __init__(self, overrides=None, root=APP_ROOT, read_env=True, config_file=None):
        self.root = Path(root)
        values = dict(DEFAULTS)

        ini_path = Path(config_file) if config_file else self.root / "config.ini"
        if ini_path.exists():
            parser = configparser.ConfigParser(interpolation=None)
            parser.read(str(ini_path), encoding="utf-8")
            if parser.has_section("pipwebadmin"):
                for key, value in parser.items("pipwebadmin"):
                    if key in values:
                        values[key] = value

        if read_env:
            for key in DEFAULTS:
                env_value = os.environ.get(ENV_PREFIX + key.upper())
                if env_value is not None:
                    values[key] = env_value

        if overrides:
            for key, value in overrides.items():
                values[key] = str(value)

        data_dir = Path(values["data_dir"]).expanduser()
        if not data_dir.is_absolute():
            data_dir = self.root / data_dir
        self.data_dir = data_dir

        self.views_dir = self.root / "views"
        self.static_dir = self.root / "static"
        self.log_file = self.data_dir / "log.txt"
        self.db_file = self.data_dir / "pip_manager.db"
        self.packages_cache = self.data_dir / "packages.json"
        self.versions_cache = self.data_dir / "versions.json"
        self.secret_key_file = self.data_dir / "secret_key"
        self.initial_password_file = self.data_dir / "initial_admin_password.txt"
        self.demo_flag_file = self.root / "demo.flag"

        self._demo_mode = _to_bool(values["demo_mode"])
        self.demo_username = values["demo_username"].strip() or "demo"
        self.demo_password = values["demo_password"] or "demo"
        self.pip_timeout = int(values["pip_timeout"])
        self.pip_query_timeout = int(values["pip_query_timeout"])
        self.cache_expiry = int(values["cache_expiry"])
        self.session_lifetime = int(values["session_lifetime"])
        self.cookie_secure = values["cookie_secure"].strip().lower()
        self.login_max_attempts = int(values["login_max_attempts"])
        self.login_lockout_seconds = int(values["login_lockout_seconds"])
        self.pypi_simple_url = values["pypi_simple_url"]
        self.pypi_json_url = values["pypi_json_url"]
        self.admin_password = values["admin_password"]
        self._secret_key = values["secret_key"]

        extra = {p.strip().lower() for p in values["protected_packages"].split(",") if p.strip()}
        self.protected_packages = CORE_PROTECTED_PACKAGES | extra

    @property
    def demo_mode(self):
        return self._demo_mode or self.demo_flag_file.exists()

    def ensure_data_dir(self):
        """Create the data directory and deny web access to it."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        htaccess = self.data_dir / ".htaccess"
        if not htaccess.exists():
            htaccess.write_text(
                "# Deny all web access to the PipWebAdmin data directory.\n"
                "<IfModule mod_authz_core.c>\n"
                "    Require all denied\n"
                "</IfModule>\n"
                "<IfModule !mod_authz_core.c>\n"
                "    Order allow,deny\n"
                "    Deny from all\n"
                "</IfModule>\n",
                encoding="utf-8",
            )

    @property
    def secret_key(self):
        """Return the configured secret key, generating and persisting one if needed."""
        if self._secret_key:
            return self._secret_key
        if self.secret_key_file.exists():
            key = self.secret_key_file.read_text(encoding="utf-8").strip()
            if key:
                self._secret_key = key
                return key
        key = secrets.token_hex(32)
        _write_secret_file(self.secret_key_file, key + "\n")
        self._secret_key = key
        return key

    def write_initial_password(self, password):
        _write_secret_file(
            self.initial_password_file,
            "PipWebAdmin initial administrator account\n"
            "username: admin\n"
            "password: {}\n\n"
            "You will be asked to change this password on first login.\n"
            "This file is deleted automatically after the password is changed.\n".format(password),
        )
