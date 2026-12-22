"""Bottle application: routes, authentication and rendering."""

import functools
import logging
import posixpath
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
    User, clear_failed_logins, db, get_setting, init_db, is_login_locked,
    record_failed_login, set_setting,
)
from .pip_ops import (
    DemoPipManager, PackageIndexCache, PipManager, VersionCache, in_virtualenv,
    is_newer_version,
)
from .security import (
    SessionManager, check_password_hash, generate_password_hash, normalize_name,
    parse_requirement, password_fingerprint, tokens_equal, validate_new_password,
    validate_package_name,
)

logger = logging.getLogger("pipwebadmin")

SECURITY_HEADERS = [
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
    ("X-Robots-Tag", "noindex, nofollow"),
    ("Content-Security-Policy",
     "default-src 'self'; "
     "script-src 'self' https://cdn.jsdelivr.net; "
     "style-src 'self' https://cdn.jsdelivr.net; "
     "img-src 'self' data:; "
     "font-src 'self' https://cdn.jsdelivr.net; "
     "connect-src 'self'; "
     "frame-ancestors 'none'; form-action 'self'; base-uri 'none'; object-src 'none'"),
]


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


def create_app(config=None):
    """Create the WSGI application."""
    config = config or Config()
    config.ensure_data_dir()
    _setup_logging(config)
    init_db(config)
    config.secret_key  # generate and persist the session key on first start

    app = Bottle()
    jinja = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(config.views_dir)),
        autoescape=jinja2.select_autoescape(["html"]),
    )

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
            script = posixpath.dirname(script)
        return script + "/static/" + path.lstrip("/")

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

    def json_error(message, status):
        return HTTPResponse({"error": message}, status=status)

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
                    return json_error("ログインが必要です。", 401)
                redirect("/login")
            if user.must_change_password and request.path != "/password_change":
                if api:
                    return json_error("パスワードの変更が必要です。", 403)
                redirect("/password_change")
            return func(*args, **kwargs)
        return wrapper

    def csrf_protect(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if request.method == "POST":
                token = request.forms.getunicode("csrf_token") or request.headers.get("X-CSRF-Token")
                if not tokens_equal(token, get_session().get("csrf_token")):
                    return error_page("CSRF検証に失敗しました。ページを再読み込みしてからもう一度お試しください。", 403)
            return func(*args, **kwargs)
        return wrapper

    def form(name, default=""):
        value = request.forms.getunicode(name)
        return value if value is not None else default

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
                    if len(password) < 8 and not user.must_change_password:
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
                    redirect("/password_change" if user.must_change_password else "/")
                record_failed_login(ip)
                logger.warning("Failed login for user '%s' from IP %s", username[:50], ip)
                error = "ユーザー名またはパスワードが正しくありません。"
            response.status = 401 if error else 200
        return render("login.html", error=error,
                      initial_password_file=config.initial_password_file.exists())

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
        return render("password_change.html", error=error, must_change=user.must_change_password)

    # ------------------------------------------------------------------
    # Dashboard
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
            entry = cache.get_fresh(package["name"])
            if pip.demo:
                ok_v, versions = pip.fetch_versions(package["name"])
                entry = {"latest_version": versions[0]} if ok_v else None
            package["latest_version"] = entry["latest_version"] if entry else None
            package["update_available"] = bool(entry) and is_newer_version(entry["latest_version"], package["version"])
            package["protected"] = normalize_name(package["name"]) in config.protected_packages

        updatable = [p for p in packages if p["update_available"]]
        show_updatable = request.query.get("show_updatable") == "true"
        python_info = {
            "version": sys.version,
            "path": sys.executable,
            "pip_version": pip_version,
            "user_site": pip.use_user,
            "virtualenv": in_virtualenv(),
        }
        return render("index.html",
                      packages=updatable if show_updatable else packages,
                      total_count=len(packages),
                      updatable_count=len(updatable),
                      python_info=python_info,
                      show_updatable=show_updatable)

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

    # ------------------------------------------------------------------
    # Package operations
    # ------------------------------------------------------------------

    @app.route("/install", method=["GET", "POST"])
    @login_required
    @csrf_protect
    def install_package_page():
        if request.method == "GET":
            return render("install.html", package_name=request.query.getunicode("package_name", ""))

        spec = form("package_name").strip()
        if not spec:
            return error_page("パッケージ名が指定されていません。")
        if not parse_requirement(spec):
            return error_page(
                "無効なパッケージ指定です: {}。パッケージ名と任意のバージョン指定"
                "（例: requests, requests==2.31.0, uvicorn[standard]>=0.20）のみ使用できます。".format(spec))
        result = get_pip().install(spec)
        audit("Package installation", spec, result.ok)
        if not result.ok:
            return error_page(result.message, 500, result.output)
        flash(result.message)
        redirect("/")

    @app.route("/uninstall/<package_name>", method=["POST"])
    @login_required
    @csrf_protect
    def uninstall_package_handler(package_name):
        if not validate_package_name(package_name):
            return error_page("無効なパッケージ名です。")
        result = get_pip().uninstall(package_name)
        audit("Package uninstallation", package_name, result.ok)
        if not result.ok:
            return error_page(result.message, 500 if result.output else 400, result.output)
        flash(result.message)
        redirect("/")

    @app.route("/update/<package_name>", method=["POST"])
    @login_required
    @csrf_protect
    def update_package_handler(package_name):
        if not validate_package_name(package_name):
            return error_page("無効なパッケージ名です。")
        result = get_pip().upgrade(package_name)
        audit("Package update", package_name, result.ok)
        if not result.ok:
            return error_page(result.message, 500, result.output)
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
            bottle_redirect(url("/package_details") + "?package_name=" + package_name)
        ok_v, versions, _ = VersionCache(config, pip).get_versions(package_name)
        return render("details.html", package_name=package_name, details=details,
                      versions=versions if ok_v else [], is_installed=True,
                      protected=normalize_name(package_name) in config.protected_packages)

    @app.route("/package_details")
    @login_required
    def uninstalled_package_details():
        package_name = (request.query.getunicode("package_name") or "").strip()
        if not package_name:
            return error_page("パッケージ名が指定されていません。")
        parsed = parse_requirement(package_name)
        if not parsed:
            return error_page("無効なパッケージ名です。")
        package_name = parsed[1]
        pip = get_pip()
        ok, _ = pip.show(package_name)
        if ok:
            redirect("/details/" + package_name)
        info = pip.pypi_info(package_name)
        details = {"Name": package_name, "Version": "未インストール"}
        if info:
            details.update({
                "Name": info["name"],
                "Latest": info["version"] or "",
                "Summary": info["summary"] or "",
                "Home-page": info["home_page"] or "",
                "Author": info["author"] or "",
                "License": info["license"] or "",
                "Requires-Python": info["requires_python"] or "",
            })
            details = {k: v for k, v in details.items() if v}
        else:
            details["Summary"] = "PyPI からパッケージ情報を取得できませんでした。パッケージ名を確認してください。"
        ok_v, versions, _ = VersionCache(config, pip).get_versions(package_name)
        return render("details.html", package_name=package_name, details=details,
                      versions=versions if ok_v else [], is_installed=False, protected=False,
                      found=bool(info) or ok_v)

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
        now = int(time.time())
        info = {}
        for key, setting, exists, count in (
            ("pypi", "last_pypi_update", config.packages_cache.exists(), None),
            ("versions", "last_versions_update", config.versions_cache.exists(),
             VersionCache(config, pip).stats()["count"]),
        ):
            try:
                age = now - int(get_setting(setting, "0"))
            except ValueError:
                age = now
            info[key] = {
                "exists": exists,
                "age_hours": round(age / 3600, 1),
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
                      demo_mode=config.demo_mode,
                      cache_info=cache_info(pip),
                      cache_expiry_hours=round(config.cache_expiry / 3600, 1),
                      pip_timeout=config.pip_timeout,
                      protected_packages=sorted(config.protected_packages),
                      data_dir=str(config.data_dir))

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
            messages.append("バージョンキャッシュをクリアしました。")
        audit("Cache update", cache_type, True)
        flash(" ".join(messages))
        redirect("/settings")

    @app.route("/logs")
    @login_required
    def logs_page():
        lines = []
        if config.log_file.exists():
            with open(str(config.log_file), "r", encoding="utf-8", errors="replace") as f:
                lines = list(deque(f, maxlen=300))
        lines.reverse()
        return render("logs.html", lines=[line.rstrip("\n") for line in lines])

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
