"""Wrappers around pip and PyPI, plus local caches.

pip is always executed as ``[python, "-m", "pip", ...]`` without a shell and
every user supplied value is validated (see :mod:`pipwebadmin.security`)
before being passed as an argument.
"""

import json
import logging
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

from .security import normalize_name, parse_requirement, validate_package_name

logger = logging.getLogger("pipwebadmin")

USER_AGENT = "PipWebAdmin (+https://github.com/monou-jp/PipWebAdmin-OSS)"


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _version_class():
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:  # pragma: no cover - depends on environment
        try:
            from pip._vendor.packaging.version import InvalidVersion, Version
        except ImportError:
            return None, None
    return Version, InvalidVersion


def is_newer_version(latest, installed):
    """True if *latest* is a newer version than *installed*."""
    if not latest or not installed or latest == installed:
        return False
    Version, InvalidVersion = _version_class()
    if Version is None:
        return latest != installed
    try:
        return Version(latest) > Version(installed)
    except InvalidVersion:
        return latest != installed


def sort_versions(versions, include_prereleases=False):
    Version, InvalidVersion = _version_class()
    if Version is None:
        return list(versions)
    parsed = []
    for v in versions:
        try:
            pv = Version(v)
        except InvalidVersion:
            continue
        if pv.is_prerelease and not include_prereleases:
            continue
        parsed.append((pv, v))
    parsed.sort(reverse=True)
    return [v for _, v in parsed]


def python_supported(requires_python):
    """True/False when the running interpreter satisfies *requires_python*, None if unknown."""
    if not requires_python:
        return None
    try:
        from packaging.specifiers import InvalidSpecifier, SpecifierSet
    except ImportError:  # pragma: no cover - depends on environment
        try:
            from pip._vendor.packaging.specifiers import InvalidSpecifier, SpecifierSet
        except ImportError:
            return None
    try:
        return SpecifierSet(requires_python).contains(platform.python_version(), prereleases=True)
    except InvalidSpecifier:
        return None


def in_virtualenv():
    return getattr(sys, "base_prefix", sys.prefix) != sys.prefix or hasattr(sys, "real_prefix")


def read_json(path, default):
    try:
        with open(str(path), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json_atomic(path, data):
    """Write JSON atomically so concurrent CGI processes never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, str(path))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _summarize_output(text, limit=300):
    """Return the most informative last line of pip output."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    for line in reversed(lines):
        if line.startswith(("Successfully", "Requirement already")):
            return line[:limit]
    return lines[-1][:limit]


class PipResult:
    def __init__(self, ok, message, output=""):
        self.ok = ok
        self.message = message
        self.output = output

    def __iter__(self):  # allows ``ok, message = result``
        return iter((self.ok, self.message))


# --------------------------------------------------------------------------
# Real pip manager
# --------------------------------------------------------------------------

class PipManager:
    demo = False

    def __init__(self, config, use_user_flag=True):
        self.config = config
        self.python = sys.executable
        self.use_user_flag = use_user_flag

    # -- low level -------------------------------------------------------

    @property
    def use_user(self):
        """``--user`` cannot be used inside a virtual environment."""
        return self.use_user_flag and not in_virtualenv()

    def _run(self, args, timeout):
        env = dict(os.environ)
        env.update({
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_INPUT": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        return subprocess.run(
            [self.python, "-m", "pip"] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )

    def _modify(self, args, label, name, timeout=None):
        """Run an install/uninstall command and build a PipResult."""
        try:
            result = self._run(args, timeout or self.config.pip_timeout)
        except subprocess.TimeoutExpired:
            logger.error("%s timed out: %s", label, name)
            return PipResult(False, "{} の{}がタイムアウトしました（{}秒）。".format(name, label, timeout or self.config.pip_timeout))
        except OSError as e:
            logger.error("%s failed to start for %s: %s", label, name, e)
            return PipResult(False, "pip を実行できませんでした: {}".format(e))
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode == 0:
            summary = _summarize_output(result.stdout)
            message = "{} の{}に成功しました。".format(name, label)
            if summary:
                message += " " + summary
            return PipResult(True, message, output)
        return PipResult(False, "{} の{}に失敗しました。".format(name, label), output)

    # -- environment -----------------------------------------------------

    def pip_version(self):
        try:
            result = self._run(["--version"], 30)
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout.strip() if result.returncode == 0 else None

    def install_pip(self):
        path = self.config.data_dir / "get-pip.py"
        try:
            req = urllib.request.Request("https://bootstrap.pypa.io/get-pip.py", headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as resp:
                path.write_bytes(resp.read())
            cmd = [self.python, str(path)]
            if self.use_user:
                cmd.append("--user")
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    universal_newlines=True, timeout=self.config.pip_timeout)
        except Exception as e:  # network errors, timeouts, ...
            logger.error("Error installing pip: %s", e)
            return PipResult(False, "pipのインストール中にエラーが発生しました: {}".format(e))
        finally:
            try:
                path.unlink()
            except OSError:
                pass
        if result.returncode == 0:
            logger.info("Successfully installed pip")
            return PipResult(True, "pipのインストールに成功しました。", result.stdout)
        logger.error("Failed to install pip: %s", result.stderr)
        return PipResult(False, "pipのインストールに失敗しました。", result.stdout + result.stderr)

    # -- queries ---------------------------------------------------------

    def list_packages(self):
        """Return ``(ok, packages_or_error)``; each package has name/version."""
        args = ["list", "--format=json"]
        if self.use_user:
            args.append("--user")
        try:
            result = self._run(args, self.config.pip_query_timeout)
        except (OSError, subprocess.SubprocessError) as e:
            logger.error("Error getting package list: %s", e)
            return False, "パッケージリスト取得中にエラーが発生しました: {}".format(e)
        if result.returncode != 0:
            logger.error("Failed to get package list: %s", result.stderr)
            return False, "パッケージリストの取得に失敗しました: {}".format(result.stderr.strip())
        try:
            packages = json.loads(result.stdout)
        except ValueError:
            return False, "pip list の出力を解析できませんでした。"
        packages.sort(key=lambda p: p["name"].lower())
        return True, packages

    def show(self, name):
        """``pip show``; returns ``(ok, dict_or_error)``."""
        if not validate_package_name(name):
            return False, "無効なパッケージ名です。"
        try:
            result = self._run(["show", name], self.config.pip_query_timeout)
        except (OSError, subprocess.SubprocessError) as e:
            return False, "{} の詳細情報取得中にエラーが発生しました: {}".format(name, e)
        if result.returncode != 0 or not result.stdout.strip():
            return False, "{} はインストールされていません。".format(name)
        details = {}
        for line in result.stdout.splitlines():
            if ": " in line:
                key, value = line.split(": ", 1)
                details[key.strip()] = value.strip()
            elif line.endswith(":"):
                details[line[:-1].strip()] = ""
        return True, details

    def freeze(self):
        args = ["freeze"]
        if self.use_user:
            args.append("--user")
        try:
            result = self._run(args, self.config.pip_query_timeout)
        except (OSError, subprocess.SubprocessError) as e:
            return False, str(e)
        if result.returncode != 0:
            return False, result.stderr
        return True, result.stdout

    def fetch_versions(self, name):
        """Available versions, newest first (stable releases only)."""
        if not validate_package_name(name):
            return False, "無効なパッケージ名です。"
        try:
            result = self._run(["index", "versions", name], self.config.pip_query_timeout)
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    if "Available versions:" in line:
                        versions = [v.strip() for v in line.split(":", 1)[1].split(",") if v.strip()]
                        return True, versions
        except (OSError, subprocess.SubprocessError) as e:
            logger.info("pip index versions failed for %s: %s", name, e)
        # Fallback for old pip versions without ``pip index``: PyPI JSON API.
        info = self.pypi_info(name)
        if info and info.get("releases"):
            versions = sort_versions(info["releases"])
            if versions:
                return True, versions
        return False, "{} のバージョン情報が見つかりませんでした。".format(name)

    def pypi_info(self, name):
        """Metadata from the PyPI JSON API, or None."""
        if not validate_package_name(name):
            return None
        url = self.config.pypi_json_url.format(name=urllib.parse.quote(name))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            logger.info("PyPI JSON lookup failed for %s: %s", name, e)
            return None
        info = data.get("info") or {}
        releases = [v for v, files in (data.get("releases") or {}).items() if files]
        return {
            "name": info.get("name") or name,
            "version": info.get("version"),
            "summary": info.get("summary"),
            "home_page": info.get("home_page") or (info.get("project_urls") or {}).get("Homepage"),
            "author": info.get("author") or info.get("author_email"),
            "license": info.get("license_expression") or info.get("license"),
            "requires_python": info.get("requires_python"),
            "package_url": info.get("package_url"),
            "releases": releases,
        }

    def fetch_pypi_index(self):
        """Download all project names from the configured simple index."""
        req = urllib.request.Request(self.config.pypi_simple_url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.pypi.simple.v1+json, text/html;q=0.1",
        })
        with urllib.request.urlopen(req, timeout=120) as resp:
            content_type = resp.headers.get("Content-Type", "")
            body = resp.read().decode("utf-8")
        if "json" in content_type:
            return [p["name"] for p in json.loads(body).get("projects", [])]
        return re.findall(r"<a[^>]*>([^<]+)</a>", body)

    # -- modifications ---------------------------------------------------

    def install(self, spec):
        parsed = parse_requirement(spec)
        if not parsed:
            return PipResult(False, "無効なパッケージ指定です。パッケージ名とバージョン指定（例: requests==2.31.0）のみ使用できます。")
        spec, _ = parsed
        args = ["install"]
        if self.use_user:
            args.append("--user")
        return self._modify(args + ["--", spec], "インストール", spec)

    def upgrade(self, name):
        if not validate_package_name(name):
            return PipResult(False, "無効なパッケージ名です。")
        args = ["install", "--upgrade"]
        if self.use_user:
            args.append("--user")
        return self._modify(args + ["--", name], "アップデート", name)

    def uninstall(self, name):
        if not validate_package_name(name):
            return PipResult(False, "無効なパッケージ名です。")
        if normalize_name(name) in self.config.protected_packages:
            return PipResult(False, "{} は PipWebAdmin の動作に必要なため削除できません。".format(name))
        return self._modify(["uninstall", "-y", "--", name], "削除", name)


# --------------------------------------------------------------------------
# Demo mode
# --------------------------------------------------------------------------

DEMO_PACKAGES = [
    ("bottle", "0.12.25", "0.13.4", "Fast and simple WSGI-framework for small web-applications."),
    ("django", "4.2.1", "5.2.4", "A high-level Python web framework."),
    ("flask", "3.1.0", "3.1.0", "A simple framework for building complex web applications."),
    ("itsdangerous", "2.2.0", "2.2.0", "Safely pass data to untrusted environments and back."),
    ("jinja2", "3.1.6", "3.1.6", "A very fast and expressive template engine."),
    ("matplotlib", "3.7.1", "3.10.3", "Python plotting package"),
    ("numpy", "2.2.0", "2.2.0", "Fundamental package for array computing in Python"),
    ("pandas", "2.0.1", "2.3.1", "Powerful data structures for data analysis."),
    ("peewee", "3.18.1", "3.18.1", "a little orm"),
    ("requests", "2.28.2", "2.32.4", "Python HTTP for Humans."),
]


DEMO_REQUIRES = {
    "flask": ["itsdangerous", "jinja2"],
    "pandas": ["numpy"],
    "matplotlib": ["numpy"],
}


class DemoPipManager(PipManager):
    """Returns sample data and never runs pip."""

    demo = True

    def _find(self, name):
        for pkg in DEMO_PACKAGES:
            if normalize_name(pkg[0]) == normalize_name(name):
                return pkg
        return None

    def pip_version(self):
        return "pip 25.1 (demo)"

    def install_pip(self):
        return PipResult(False, "デモモードではpipのインストールはできません。")

    def list_packages(self):
        return True, [{"name": n, "version": v} for n, v, _, _ in DEMO_PACKAGES]

    def show(self, name):
        pkg = self._find(name)
        if not pkg:
            return False, "{} はインストールされていません。".format(name)
        return True, {
            "Name": pkg[0], "Version": pkg[1], "Summary": pkg[3],
            "Home-page": "https://pypi.org/project/{}/".format(pkg[0]),
            "License": "(demo)", "Location": "/home/demo/.local/lib/python3/site-packages",
            "Requires": ", ".join(DEMO_REQUIRES.get(pkg[0], [])),
            "Required-by": ", ".join(sorted(n for n, reqs in DEMO_REQUIRES.items() if pkg[0] in reqs)),
        }

    def freeze(self):
        return True, "".join("{}=={}\n".format(n, v) for n, v, _, _ in DEMO_PACKAGES)

    def fetch_versions(self, name):
        if not validate_package_name(name):
            return False, "無効なパッケージ名です。"
        pkg = self._find(name)
        latest = pkg[2] if pkg else "1.0.0"
        major = latest.split(".")[0]
        return True, [latest, "{}.0.1".format(major), "{}.0.0".format(major)] + ([pkg[1]] if pkg and pkg[1] != latest else [])

    def pypi_info(self, name):
        if not validate_package_name(name):
            return None
        return {"name": name, "version": "1.0.0", "summary": "Demo package for demonstration purposes.",
                "home_page": "https://example.com/", "author": "Demo", "license": "MIT",
                "requires_python": ">=3.8", "package_url": None, "releases": ["1.0.0"]}

    def fetch_pypi_index(self):
        names = [p[0] for p in DEMO_PACKAGES] + [
            "beautifulsoup4", "celery", "fastapi", "pillow", "pymongo", "pytest", "redis",
            "scikit-learn", "scipy", "seaborn", "sqlalchemy", "uvicorn",
        ]
        return sorted(set(names))

    def install(self, spec):
        return PipResult(False, "デモモードではパッケージのインストールはできません。")

    def upgrade(self, name):
        return PipResult(False, "デモモードではパッケージの更新はできません。")

    def uninstall(self, name):
        return PipResult(False, "デモモードではパッケージの削除はできません。")


# --------------------------------------------------------------------------
# Caches
# --------------------------------------------------------------------------

class VersionCache:
    """Per-package list of available versions, stored in versions.json."""

    def __init__(self, config, pip):
        self.config = config
        self.pip = pip
        self.path = config.versions_cache
        self._data = None

    @property
    def data(self):
        if self._data is None:
            data = read_json(self.path, {})
            self._data = data if isinstance(data, dict) else {}
        return self._data

    def get_fresh(self, name):
        """Cached entry if it is still valid, otherwise None."""
        entry = self.data.get(name)
        if not entry or not entry.get("versions"):
            return None
        if int(time.time()) - int(entry.get("updated_at", 0)) >= self.config.cache_expiry:
            return None
        return entry

    def get_versions(self, name, refresh=False):
        """Return ``(ok, versions_or_error, from_cache)``."""
        if not refresh:
            entry = self.get_fresh(name)
            if entry:
                return True, entry["versions"], True
        ok, versions = self.pip.fetch_versions(name)
        if ok and versions and not self.pip.demo:
            self.store(name, versions)
        return ok, versions, False

    def store(self, name, versions):
        # Re-read before writing to reduce lost updates from concurrent requests.
        data = read_json(self.path, {})
        if not isinstance(data, dict):
            data = {}
        data[name] = {"latest_version": versions[0], "versions": versions, "updated_at": int(time.time())}
        write_json_atomic(self.path, data)
        self._data = data

    def clear(self):
        self._data = {}
        try:
            self.path.unlink()
        except OSError:
            pass

    def stats(self):
        exists = self.path.exists()
        return {"exists": exists, "count": len(self.data) if exists else 0}


class PackageIndexCache:
    """All project names on PyPI, used for autocompletion."""

    def __init__(self, config, pip):
        self.config = config
        self.pip = pip
        self.path = config.packages_cache

    def is_fresh(self, last_update):
        return self.path.exists() and int(time.time()) - int(last_update or 0) < self.config.cache_expiry

    def refresh(self):
        try:
            names = self.pip.fetch_pypi_index()
        except Exception as e:
            logger.error("Error updating PyPI cache: %s", e)
            return False, "PyPIキャッシュの更新中にエラーが発生しました: {}".format(e)
        if not self.pip.demo:
            write_json_atomic(self.path, names)
        logger.info("Updated PyPI cache with %d packages", len(names))
        return True, "PyPIキャッシュを更新しました（{}パッケージ）。".format(len(names))

    def names(self):
        if self.pip.demo:
            return self.pip.fetch_pypi_index()
        data = read_json(self.path, [])
        return data if isinstance(data, list) else []

    def search(self, term, limit=30):
        term = (term or "").strip().lower()
        if len(term) < 2:
            return []
        exact, prefix, contains = [], [], []
        for name in self.names():
            lower = name.lower()
            if lower == term:
                exact.append(name)
            elif lower.startswith(term):
                prefix.append(name)
            elif term in lower and len(contains) < limit:
                contains.append(name)
        prefix.sort(key=len)
        return (exact + prefix + contains)[:limit]
