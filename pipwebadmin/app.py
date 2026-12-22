"""Bottle application: routes, authentication and rendering."""

import functools
import logging
import platform
import posixpath
import re
import secrets
import sys
import time
from collections import deque

import jinja2
from bottle import Bottle, HTTPResponse, request, response, static_file
from bottle import redirect as bottle_redirect

from . import APP_NAME, __version__
from .config import Config
from .models import (
    User, clear_failed_logins, db, ensure_demo_user, get_setting, init_db, is_login_locked,
    record_failed_login, set_setting,
)
from .pip_ops import (
    DemoPipManager, PackageIndexCache, PipManager, PipResult, VersionCache,
    in_virtualenv, is_newer_version, python_supported,
)
from .security import (
    MIN_PASSWORD_LENGTH, SessionManager, check_password_hash, generate_password_hash,
    normalize_name, parse_requirement, password_fingerprint, tokens_equal,
    validate_new_password, validate_package_name,
)

logger = logging.getLogger("pipwebadmin")

# Every asset is served locally, so the policy can be fully same-origin.
SECURITY_HEADERS = [
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
    ("X-Robots-Tag", "noindex, nofollow"),
    ("Content-Security-Policy",
     "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
     "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; "
     "base-uri 'none'; object-src 'none'"),
]

LOG_LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:,\d+)? - (\w+) - (.*)$")


def _setup_logging(config):
    for handler in list(logger.handlers):
        if getattr(handler, "_pipwebadmin", False):
            logger.removeHandler(handler)
            handler.close()
    handler = logging.FileHandler(str(config.log_file), encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
    handler._pipwebadmin = True
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def time_ago(timestamp):
    """Human friendly Japanese relative time."""
    try:
        timestamp = int(timestamp or 0)
    except (TypeError, ValueError):
        timestamp = 0
    if timestamp <= 0:
        return None
    seconds = max(0, int(time.time()) - timestamp)
    if seconds < 60:
        return "たった今"
    if seconds < 3600:
        return "{}分前".format(seconds // 60)
    if seconds < 86400:
        return "{}時間前".format(seconds // 3600)
    return "{}日前".format(seconds // 86400)


def _split_list(value):
    return [item.strip() for item in (value or "").split(",") if item.strip()]


class PipWebAdminApp:
    """WSGI wrapper: database connection per request and security headers."""

    def __init__(self, bottle_app, config):
        self.bottle_app = bottle_app
        self.config = config

    def __call__(self, environ, start_response):
        def _start_response(status, headers, exc_info=None):
            names = {name.lower() for name, _ in headers}
            for name, value in SECURITY_HEADERS:
                if name.lower() not in names:
                    headers.append((name, value))
            return start_response(status, headers, exc_info)

        db.connect(reuse_if_open=True)
        try:
            return self.bottle_app(environ, _start_response)
        finally:
            if not db.is_closed():
                db.close()


DEMO_HIDDEN = "（デモモードでは非表示）"

DEMO_LOG_ENTRIES = [
    {"time": "2026-01-01 10:05:12", "level": "INFO",
     "message": "Package installation: requests, Result: Success, User: demo, IP: 192.0.2.10"},
    {"time": "2026-01-01 10:03:40", "level": "WARNING",
     "message": "Failed login for user 'admin' from IP 198.51.100.7"},
    {"time": "2026-01-01 10:02:18", "level": "INFO",
     "message": "Package update: numpy, Result: Success, User: demo, IP: 192.0.2.10"},
    {"time": "2026-01-01 10:00:01", "level": "INFO", "message": "Login: demo, IP: 192.0.2.10"},
]


def create_app(config=None):
    """Create the WSGI application."""
    config = config or Config()
    config.ensure_data_dir()
    _setup_logging(config)
    init_db(config)
    if config.demo_mode:
        ensure_demo_user(config)
    config.secret_key  # generate and persist the session key on first start

    app = Bottle()
    jinja = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(config.views_dir)),
        autoescape=jinja2.select_autoescape(["html"]),
    )
    jinja.filters["ago"] = time_ago

    # ------------------------------------------------------------------
    # Request helpers
    # ------------------------------------------------------------------

    def base_path():
        return request.environ.get("SCRIPT_NAME", "").rstrip("/")

    def url(path="/"):
        return base_path() + path

    def static_url(path):
        script = base_path()
        # Under CGI the script name ends with index.py / index.cgi;
        # static files are served directly from the directory next to it.
        if script.endswith((".py", ".cgi")):
            # rstrip: at the document root dirname() returns "/", which would
            # otherwise produce a protocol-relative "//static/..." URL.
            script = posixpath.dirname(script).rstrip("/")
        path = path.lstrip("/")
        # Cache busting: the file's modification time changes whenever it is updated.
        try:
            version = int((config.static_dir / path).stat().st_mtime)
        except OSError:
            version = __version__
        return "{}/static/{}?v={}".format(script, path, version)

    def redirect(path):
        bottle_redirect(url(path))

    def client_ip():
        # Do not trust X-Forwarded-For: it can be forged to bypass rate limiting.
        return request.environ.get("REMOTE_ADDR") or "unknown"

    def session_manager():
        if config.cookie_secure in ("true", "1", "yes", "on"):
            secure = True
        elif config.cookie_secure == "auto":
            secure = request.urlparts.scheme == "https"
        else:
            secure = False
        return SessionManager(config.secret_key, max_age=config.session_lifetime, secure=secure)

    def get_session():
        if "pwa.session" not in request.environ:
            request.environ["pwa.session"] = session_manager().load(request.get_cookie(SessionManager.cookie_name))
        return request.environ["pwa.session"]

    def save_session(data=None):
        if data is not None:
            request.environ["pwa.session"] = data
        session_manager().save(response, get_session())

    def csrf_token():
        session = get_session()
        if not session.get("csrf_token"):
            session["csrf_token"] = secrets.token_hex(32)
            save_session()
        return session["csrf_token"]

    def flash(message, category="success"):
        session = get_session()
        session.setdefault("flash", []).append([category, message[:500]])
        save_session()

    def pop_flashes():
        session = get_session()
        messages = session.pop("flash", None)
        if messages:
            save_session()
        return messages or []

    def current_user():
        """The logged-in user, or None. Invalidates stale sessions."""
        if "pwa.user" in request.environ:
            return request.environ["pwa.user"]
        user = None
        session = get_session()
        if session.get("logged_in"):
            try:
                candidate = User.get(User.username == session.get("username"))
                if tokens_equal(session.get("auth"), password_fingerprint(candidate.password_hash)):
                    user = candidate
            except User.DoesNotExist:
                pass
            if user is None:
                save_session({"csrf_token": session.get("csrf_token")})
        request.environ["pwa.user"] = user
        return user

    def get_pip():
        if config.demo_mode:
            return DemoPipManager(config)
        return PipManager(config, use_user_flag=get_setting("use_user_flag", "true") == "true")

    def install_target(pip):
        if in_virtualenv():
            return "仮想環境（venv）"
        if pip.use_user:
            return "ユーザー領域（--user）"
        return "Python 環境全体"

    def render(template_name, **context):
        tpl = jinja.get_template(template_name)
        context.update(
            app_name=APP_NAME,
            app_version=__version__,
            url=url,
            static_url=static_url,
            csrf_token=csrf_token(),
            current_user=current_user(),
            is_demo_mode=config.demo_mode,
            flashes=pop_flashes(),
            request_path=request.path,
        )
        return tpl.render(**context)

    def error_page(message, status=400, output=None):
        response.status = status
        return render("error.html", error=message, output=output)

    def json_error(message, status, **extra):
        body = {"ok": False, "error": message, "message": message}
        body.update(extra)
        return HTTPResponse(body, status=status)

    def audit(action, target, ok):
        user = current_user()
        logger.info("%s: %s, Result: %s, User: %s, IP: %s", action, target, "Success" if ok else "Failed",
                    user.username if user else "-", client_ip())

    # ------------------------------------------------------------------
    # Decorators
    # ------------------------------------------------------------------

    def login_required(func=None, api=False):
        if func is None:
            return functools.partial(login_required, api=api)

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                if api:
                    return json_error("ログインの有効期限が切れました。再度ログインしてください。", 401)
                redirect("/login")
            # In demo mode passwords cannot be changed, so never force it.
            if (user.must_change_password and not config.demo_mode
                    and request.path != "/password_change"):
                if api:
                    return json_error("パスワードの変更が必要です。", 403)
                redirect("/password_change")
            return func(*args, **kwargs)
        return wrapper

    def csrf_protect(func=None, api=False):
        if func is None:
            return functools.partial(csrf_protect, api=api)

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if request.method == "POST":
                token = request.headers.get("X-CSRF-Token") or request.forms.getunicode("csrf_token")
                if not tokens_equal(token, get_session().get("csrf_token")):
                    message = "CSRF検証に失敗しました。ページを再読み込みしてからもう一度お試しください。"
                    if api:
                        return json_error(message, 403)
                    return error_page(message, 403)
            return func(*args, **kwargs)
        return wrapper

    def form(name, default=""):
        value = request.forms.getunicode(name)
        return value if value is not None else default

    def json_body():
        try:
            data = request.json
        except Exception:
            data = None
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------
    # Package operations shared by HTML forms and the JSON API
    # ------------------------------------------------------------------

    def op_install(spec):
        spec = (spec or "").strip()
        if not spec:
            return PipResult(False, "パッケージ名が指定されていません。"), None, 400
        parsed = parse_requirement(spec)
        if not parsed:
            return PipResult(False,
                             "無効なパッケージ指定です: {}。パッケージ名と任意のバージョン指定"
                             "（例: requests, requests==2.31.0, uvicorn[standard]>=0.20）のみ使用できます。"
                             .format(spec)), None, 400
        if config.demo_mode:
            return PipResult(False, "デモモードではパッケージのインストールはできません。"), parsed[1], 403
        result = get_pip().install(parsed[0])
        audit("Package installation", parsed[0], result.ok)
        return result, parsed[1], 200 if result.ok else 422

    def op_upgrade(name):
        if not validate_package_name(name):
            return PipResult(False, "無効なパッケージ名です。"), 400
        if config.demo_mode:
            return PipResult(False, "デモモードではパッケージの更新はできません。"), 403
        result = get_pip().upgrade(name)
        audit("Package update", name, result.ok)
        return result, 200 if result.ok else 422

    def op_uninstall(name):
        if not validate_package_name(name):
            return PipResult(False, "無効なパッケージ名です。"), 400
        if normalize_name(name) in config.protected_packages:
            return PipResult(False, "{} は PipWebAdmin の動作に必要なため削除できません。".format(name)), 400
        if config.demo_mode:
            return PipResult(False, "デモモードではパッケージの削除はできません。"), 403
        result = get_pip().uninstall(name)
        audit("Package uninstallation", name, result.ok)
        return result, 200 if result.ok else 422

    def installed_version(pip, name):
        ok, details = pip.show(name)
        return details.get("Version") if ok else None

    def op_json(result, status, **extra):
        body = {"ok": result.ok, "message": result.message, "output": result.output}
        body.update(extra)
        if result.ok:
            return body
        body["error"] = result.message
        return HTTPResponse(body, status=status)

    # ------------------------------------------------------------------
    # Static files & public endpoints
    # ------------------------------------------------------------------

    @app.route("/static/<filepath:path>")
    def serve_static(filepath):
        return static_file(filepath, root=str(config.static_dir))

    @app.route("/robots.txt")
    def robots():
        return static_file("robots.txt", root=str(config.static_dir))

    @app.route("/api/version")
    def api_version():
        return {"version": __version__, "system": "PipWebAdmin-OSS", "status": "OK"}

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    @app.route("/login", method=["GET", "POST"])
    def login():
        if current_user() is not None:
            redirect("/")
        error = None
        username = ""
        if request.method == "POST":
            ip = client_ip()
            username = form("username").strip()
            password = form("password")
            if not tokens_equal(form("csrf_token"), get_session().get("csrf_token")):
                error = "セッションの有効期限が切れました。もう一度ログインしてください。"
            elif is_login_locked(ip, config.login_max_attempts, config.login_lockout_seconds):
                logger.warning("Login blocked (too many attempts) for IP %s", ip)
                error = "ログイン試行回数が上限に達しました。{}分後に再度お試しください。".format(
                    max(1, config.login_lockout_seconds // 60))
            else:
                user = User.get_or_none(User.username == username)
                if user is not None and check_password_hash(user.password_hash, password):
                    clear_failed_logins(ip)
                    if (len(password) < MIN_PASSWORD_LENGTH and not user.must_change_password
                            and not config.demo_mode):
                        # Weak legacy password (e.g. the old default "admin").
                        user.must_change_password = True
                        user.save()
                    # Start a fresh session (prevents session fixation).
                    save_session({
                        "logged_in": True,
                        "username": user.username,
                        "auth": password_fingerprint(user.password_hash),
                        "csrf_token": secrets.token_hex(32),
                        "login_at": int(time.time()),
                    })
                    request.environ["pwa.user"] = user
                    logger.info("Login: %s, IP: %s", user.username, ip)
                    must_change = user.must_change_password and not config.demo_mode
                    redirect("/password_change" if must_change else "/")
                record_failed_login(ip)
                logger.warning("Failed login for user '%s' from IP %s", username[:50], ip)
                error = "ユーザー名またはパスワードが正しくありません。"
            response.status = 401
        demo_mode = config.demo_mode
        return render("login.html", error=error, username=username,
                      initial_password_file=not demo_mode and config.initial_password_file.exists(),
                      demo_username=config.demo_username if demo_mode else None,
                      demo_password=config.demo_password if demo_mode else None)

    @app.route("/logout", method=["GET", "POST"])
    def logout():
        if request.method == "POST":
            if not tokens_equal(form("csrf_token"), get_session().get("csrf_token")):
                return error_page("CSRF検証に失敗しました。", 403)
            session_manager().delete(response)
            redirect("/login")
        # GET: ask for confirmation instead of logging out (CSRF-safe).
        if current_user() is None:
            redirect("/login")
        return render("logout.html")

    @app.route("/password_change", method=["GET", "POST"])
    @login_required
    @csrf_protect
    def password_change():
        user = current_user()
        error = None
        if request.method == "POST":
            if config.demo_mode:
                return error_page("デモモードではパスワードの変更はできません。", 403)
            current = form("current_password")
            new = form("new_password")
            confirm = form("confirm_password")
            if not check_password_hash(user.password_hash, current):
                error = "現在のパスワードが正しくありません。"
            else:
                error = validate_new_password(new, confirm, current)
            if not error:
                user.password_hash = generate_password_hash(new)
                user.must_change_password = False
                user.save()
                try:
                    config.initial_password_file.unlink()
                except OSError:
                    pass
                session = get_session()
                session["auth"] = password_fingerprint(user.password_hash)
                save_session()
                audit("Password change", user.username, True)
                flash("パスワードを変更しました。")
                redirect("/")
            response.status = 400
        return render("password_change.html", error=error, must_change=user.must_change_password,
                      min_length=MIN_PASSWORD_LENGTH)

    # ------------------------------------------------------------------
    # Packages (dashboard)
    # ------------------------------------------------------------------

    @app.route("/")
    @login_required
    def index():
        pip = get_pip()
        pip_version = pip.pip_version()
        if pip_version is None:
            return render("install_pip.html")

        ok, packages = pip.list_packages()
        if not ok:
            return error_page(packages, 500)

        cache = VersionCache(config, pip)
        for package in packages:
            if pip.demo:
                ok_v, versions = pip.fetch_versions(package["name"])
                entry = {"latest_version": versions[0]} if ok_v else None
            else:
                entry = cache.get_fresh(package["name"])
            package["latest_version"] = entry["latest_version"] if entry else None
            package["update_available"] = bool(entry) and is_newer_version(entry["latest_version"], package["version"])
            package["protected"] = normalize_name(package["name"]) in config.protected_packages

        pip_short = pip_version.split(" from ")[0].replace("pip ", "")
        env = {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "executable": sys.executable,
            "pip": pip_short,
            "pip_full": pip_version,
            "target": install_target(pip),
        }
        return render("index.html",
                      packages=packages,
                      total_count=len(packages),
                      updatable_count=sum(1 for p in packages if p["update_available"]),
                      unknown_count=sum(1 for p in packages if not p["latest_version"]),
                      last_check=get_setting("last_versions_update", "0"),
                      env=env,
                      initial_filter="updatable" if request.query.get("show_updatable") == "true" else "all")

    @app.route("/install_pip", method=["POST"])
    @login_required
    @csrf_protect
    def install_pip_handler():
        result = get_pip().install_pip()
        audit("pip installation", "pip", result.ok)
        if not result.ok:
            return error_page(result.message, 500, result.output)
        flash(result.message)
        redirect("/")

    # Form based endpoints (work without JavaScript).

    @app.route("/install", method=["GET", "POST"])
    @login_required
    @csrf_protect
    def install_package_page():
        if request.method == "GET":
            name = request.query.getunicode("name") or request.query.getunicode("package_name") or ""
            return render("install.html", initial_query=name.strip()[:200])
        result, _, status = op_install(form("package_name"))
        if not result.ok:
            return error_page(result.message, status, result.output)
        flash(result.message)
        redirect("/")

    @app.route("/uninstall/<package_name>", method=["POST"])
    @login_required
    @csrf_protect
    def uninstall_package_handler(package_name):
        result, status = op_uninstall(package_name)
        if not result.ok:
            return error_page(result.message, status, result.output)
        flash(result.message)
        redirect("/")

    @app.route("/update/<package_name>", method=["POST"])
    @login_required
    @csrf_protect
    def update_package_handler(package_name):
        result, status = op_upgrade(package_name)
        if not result.ok:
            return error_page(result.message, status, result.output)
        flash(result.message)
        redirect("/")

    @app.route("/details/<package_name>")
    @login_required
    def package_details(package_name):
        if not validate_package_name(package_name):
            return error_page("無効なパッケージ名です。")
        pip = get_pip()
        ok, details = pip.show(package_name)
        if not ok:
            # Not installed: show the PyPI preview on the install page.
            bottle_redirect(url("/install") + "?name=" + package_name)
        ok_v, versions, _ = VersionCache(config, pip).get_versions(package_name)
        versions = versions if ok_v else []
        latest = versions[0] if versions else None
        name = details.get("Name", package_name)
        return render("details.html",
                      package_name=name,
                      details=details,
                      version=details.get("Version", ""),
                      latest=latest,
                      update_available=is_newer_version(latest, details.get("Version")),
                      versions=versions,
                      requires=_split_list(details.get("Requires")),
                      required_by=_split_list(details.get("Required-by")),
                      protected=normalize_name(name) in config.protected_packages,
                      extra_details=[(k, details[k]) for k in ("Author", "Author-email", "License", "Location")
                                     if details.get(k)])

    @app.route("/package_details")
    @login_required
    def uninstalled_package_details():
        # Kept for backwards compatibility with old links.
        name = request.query.getunicode("package_name") or ""
        bottle_redirect(url("/install") + "?name=" + re.sub(r"[^A-Za-z0-9._\-\[\]=<>!~,]", "", name))

    @app.route("/export/requirements.txt")
    @login_required
    def export_requirements():
        ok, output = get_pip().freeze()
        if not ok:
            return error_page("requirements.txt の生成に失敗しました。", 500, output)
        response.content_type = "text/plain; charset=utf-8"
        response.set_header("Content-Disposition", 'attachment; filename="requirements.txt"')
        return output

    # ------------------------------------------------------------------
    # Settings, caches, logs
    # ------------------------------------------------------------------

    def cache_info(pip):
        info = {}
        for key, setting, exists, count in (
            ("pypi", "last_pypi_update", config.packages_cache.exists(), None),
            ("versions", "last_versions_update", config.versions_cache.exists(),
             VersionCache(config, pip).stats()["count"]),
        ):
            updated = get_setting(setting, "0")
            try:
                age = int(time.time()) - int(updated)
            except ValueError:
                age = config.cache_expiry
            info[key] = {
                "exists": exists,
                "updated": updated,
                "is_valid": exists and age < config.cache_expiry,
                "count": count,
            }
        return info

    @app.route("/settings", method=["GET", "POST"])
    @login_required
    @csrf_protect
    def settings_page():
        if request.method == "POST":
            if config.demo_mode:
                return error_page("デモモードでは設定の変更はできません。", 403)
            use_user = form("use_user_flag") == "on"
            set_setting("use_user_flag", "true" if use_user else "false")
            audit("Settings change", "use_user_flag={}".format(use_user), True)
            flash("設定を保存しました。")
            redirect("/settings")

        pip = get_pip()
        return render("settings.html",
                      use_user_flag=get_setting("use_user_flag", "true") == "true",
                      in_virtualenv=in_virtualenv(),
                      install_target=install_target(pip),
                      demo_mode=config.demo_mode,
                      cache_info=cache_info(pip),
                      cache_expiry_hours=round(config.cache_expiry / 3600, 1),
                      pip_timeout=config.pip_timeout,
                      protected_packages=sorted(config.protected_packages),
                      data_dir=DEMO_HIDDEN if config.demo_mode else str(config.data_dir),
                      python_executable=DEMO_HIDDEN if config.demo_mode else sys.executable,
                      python_version=sys.version)

    @app.route("/update_cache", method=["POST"])
    @login_required
    @csrf_protect
    def update_cache_handler():
        if config.demo_mode:
            return error_page("デモモードではキャッシュの更新はできません。", 403)
        cache_type = form("cache_type", "pypi")
        if cache_type not in ("pypi", "versions", "all"):
            return error_page("不明なキャッシュタイプが指定されました。")
        pip = get_pip()
        messages = []
        if cache_type in ("pypi", "all"):
            ok, message = PackageIndexCache(config, pip).refresh()
            if not ok:
                return error_page(message, 502)
            set_setting("last_pypi_update", int(time.time()))
            messages.append(message)
        if cache_type in ("versions", "all"):
            VersionCache(config, pip).clear()
            set_setting("last_versions_update", 0)
            messages.append("バージョン情報のキャッシュをクリアしました。")
        audit("Cache update", cache_type, True)
        flash(" ".join(messages))
        redirect("/settings")

    @app.route("/logs")
    @login_required
    def logs_page():
        entries = []
        if config.demo_mode:
            # The real log contains visitors' IP addresses: never show it publicly.
            return render("logs.html", entries=DEMO_LOG_ENTRIES)
        if config.log_file.exists():
            with open(str(config.log_file), "r", encoding="utf-8", errors="replace") as f:
                lines = list(deque(f, maxlen=500))
            for line in reversed(lines):
                line = line.rstrip("\n")
                if not line:
                    continue
                match = LOG_LINE_RE.match(line)
                if match:
                    entries.append({"time": match.group(1), "level": match.group(2), "message": match.group(3)})
                elif entries:
                    entries[-1]["message"] += "\n" + line
                else:
                    entries.append({"time": "", "level": "INFO", "message": line})
        return render("logs.html", entries=entries)

    # ------------------------------------------------------------------
    # JSON API (used by the front-end)
    # ------------------------------------------------------------------

    @app.route("/api/package_versions")
    @login_required(api=True)
    def api_package_versions():
        name = request.query.getunicode("package_name") or ""
        if not validate_package_name(name):
            return json_error("無効なパッケージ名です。", 400)
        refresh = request.query.get("refresh") == "1"
        pip = get_pip()
        ok, versions, from_cache = VersionCache(config, pip).get_versions(name, refresh=refresh)
        if not ok or not versions:
            return json_error("{} のバージョン情報が見つかりませんでした。".format(name), 404)
        if not from_cache and not pip.demo:
            set_setting("last_versions_update", int(time.time()))
        installed = request.query.getunicode("installed") or ""
        return {
            "package_name": name,
            "latest_version": versions[0],
            "versions": versions[:100],
            "from_cache": from_cache,
            "update_available": is_newer_version(versions[0], installed) if installed else None,
        }

    @app.route("/api/package_info")
    @login_required(api=True)
    def api_package_info():
        """Everything the install page needs to preview a package."""
        name = (request.query.getunicode("name") or "").strip()
        parsed = parse_requirement(name)
        if not parsed:
            return json_error("無効なパッケージ名です。", 400)
        name = parsed[1]
        pip = get_pip()
        ok_show, details = pip.show(name)
        info = pip.pypi_info(name)
        ok_v, versions, _ = VersionCache(config, pip).get_versions(name)
        if not info and not ok_v and not ok_show:
            return json_error("「{}」というパッケージは見つかりませんでした。".format(name), 404)
        info = info or {}
        installed = details.get("Version") if ok_show else None
        latest = (versions[0] if ok_v and versions else None) or info.get("version")
        return {
            "name": (details.get("Name") if ok_show else None) or info.get("name") or name,
            "summary": info.get("summary") or (details.get("Summary") if ok_show else "") or "",
            "latest_version": latest,
            "versions": versions[:100] if ok_v else [],
            "installed_version": installed,
            "update_available": is_newer_version(latest, installed) if installed else False,
            "home_page": info.get("home_page") or (details.get("Home-page") if ok_show else None),
            "license": info.get("license"),
            "requires_python": info.get("requires_python"),
            "python_supported": python_supported(info.get("requires_python")),
            "python_version": platform.python_version(),
            "author": info.get("author"),
            "pypi_url": "https://pypi.org/project/{}/".format(name),
        }

    @app.route("/api/search")
    @login_required(api=True)
    def api_search():
        term = request.query.getunicode("q") or ""
        pip = get_pip()
        index_cache = PackageIndexCache(config, pip)
        if not pip.demo and not index_cache.is_fresh(get_setting("last_pypi_update", "0")):
            ok, _ = index_cache.refresh()
            if ok:
                set_setting("last_pypi_update", int(time.time()))
        return {"results": index_cache.search(term)}

    @app.route("/api/install", method=["POST"])
    @login_required(api=True)
    @csrf_protect(api=True)
    def api_install():
        result, name, status = op_install(json_body().get("spec") or form("spec"))
        version = installed_version(get_pip(), name) if result.ok else None
        return op_json(result, status, name=name, version=version)

    @app.route("/api/upgrade/<package_name>", method=["POST"])
    @login_required(api=True)
    @csrf_protect(api=True)
    def api_upgrade(package_name):
        result, status = op_upgrade(package_name)
        version = installed_version(get_pip(), package_name) if result.ok else None
        return op_json(result, status, name=package_name, version=version)

    @app.route("/api/uninstall/<package_name>", method=["POST"])
    @login_required(api=True)
    @csrf_protect(api=True)
    def api_uninstall(package_name):
        result, status = op_uninstall(package_name)
        return op_json(result, status, name=package_name)

    @app.route("/api/dependents/<package_name>")
    @login_required(api=True)
    def api_dependents(package_name):
        """Packages that depend on *package_name* (shown before uninstalling)."""
        if not validate_package_name(package_name):
            return json_error("無効なパッケージ名です。", 400)
        ok, details = get_pip().show(package_name)
        return {"name": package_name, "required_by": _split_list(details.get("Required-by")) if ok else []}

    # ------------------------------------------------------------------
    # Errors
    # ------------------------------------------------------------------

    def _safe_error(message):
        try:
            return render("error.html", error=message, output=None)
        except Exception:  # never fail inside an error handler
            logger.exception("Error while rendering error page")
            return "<h1>{}</h1>".format(message)

    @app.error(404)
    def error_404(error):
        return _safe_error("ページが見つかりません。")

    @app.error(405)
    def error_405(error):
        return _safe_error("許可されていないメソッドです。")

    @app.error(500)
    def error_500(error):
        logger.error("Internal error: %s", getattr(error, "exception", error))
        return _safe_error("サーバーエラーが発生しました。")

    return PipWebAdminApp(app, config)
