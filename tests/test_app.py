import sqlite3

from conftest import ADMIN_PASSWORD, FakePip, csrf_from, login

from pipwebadmin.security import SessionManager


# --------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------

def test_pages_require_login(client):
    for path in ["/", "/install", "/settings", "/logs", "/details/requests", "/export/requirements.txt"]:
        res = client.get(path, status=302)
        assert res.location.endswith("/login")


def test_api_requires_login(client):
    res = client.get("/api/search?q=req", status=401)
    assert "error" in res.json


def test_login_and_dashboard(logged_in):
    res = logged_in.get("/")
    assert "requests" in res.text
    assert "pip 99.0 (fake)" in res.text


def test_wrong_password_gives_generic_message(client):
    res = login(client, password="wrong", status=401)
    assert "ユーザー名またはパスワードが正しくありません" in res.text
    res = login(client, username="nobody", password="wrong", status=401)
    assert "ユーザー名またはパスワードが正しくありません" in res.text


def test_login_requires_csrf_token(client):
    client.get("/login")
    res = client.post("/login", {"username": "admin", "password": ADMIN_PASSWORD}, status=401)
    assert "セッション" in res.text


def test_login_rate_limit(make_app):
    test_app, _ = make_app(login_max_attempts=3)
    for _ in range(3):
        login(test_app, password="wrong", status=401)
    res = login(test_app, status=401)  # correct password, but locked
    assert "上限" in res.text


def test_forged_session_cookie_is_rejected(client):
    forged = SessionManager("_strong_SECRET_KEY_STRING_").dump({"logged_in": True, "username": "admin"})
    client.set_cookie(SessionManager.cookie_name, forged)
    client.get("/", status=302)


def test_logout_requires_post(logged_in):
    res = logged_in.get("/logout")
    assert "ログアウトしますか" in res.text
    logged_in.get("/", status=200)
    logged_in.post("/logout", {"csrf_token": csrf_from(res)}, status=302)
    logged_in.get("/", status=302)


# --------------------------------------------------------------------------
# Initial password & password change
# --------------------------------------------------------------------------

def test_generated_initial_password_forces_change(make_app):
    test_app, config = make_app(admin_password="")
    assert config.initial_password_file.exists()
    password = [line.split(": ", 1)[1] for line in config.initial_password_file.read_text(encoding="utf-8").splitlines()
                if line.startswith("password: ")][0]

    res = login(test_app, password=password, status=302)
    assert res.location.endswith("/password_change")
    assert test_app.get("/", status=302).location.endswith("/password_change")

    page = test_app.get("/password_change")
    res = test_app.post("/password_change", {
        "csrf_token": csrf_from(page), "current_password": password,
        "new_password": "a-new-secure-pass", "confirm_password": "a-new-secure-pass",
    }, status=302)
    assert not config.initial_password_file.exists()
    test_app.get("/", status=200)


def test_weak_legacy_password_forces_change(make_app):
    test_app, _ = make_app(admin_password="admin")
    res = login(test_app, password="admin", status=302)
    assert res.location.endswith("/password_change")


def test_password_change_invalidates_other_sessions(make_app):
    first, config = make_app()
    login(first)
    second = type(first)(first.app)  # independent cookie jar, same application
    login(second)

    page = first.get("/password_change")
    first.post("/password_change", {
        "csrf_token": csrf_from(page), "current_password": ADMIN_PASSWORD,
        "new_password": "changed-password-1", "confirm_password": "changed-password-1",
    }, status=302)
    first.get("/", status=200)      # the session that changed the password stays valid
    second.get("/", status=302)     # other sessions are logged out


def test_password_change_validation(logged_in):
    page = logged_in.get("/password_change")
    res = logged_in.post("/password_change", {
        "csrf_token": csrf_from(page), "current_password": ADMIN_PASSWORD,
        "new_password": "short", "confirm_password": "short",
    }, status=400)
    assert "8文字以上" in res.text


# --------------------------------------------------------------------------
# Package operations
# --------------------------------------------------------------------------

def test_install_with_version_spec(logged_in):
    page = logged_in.get("/install")
    res = logged_in.post("/install", {"csrf_token": csrf_from(page), "package_name": "requests==2.31.0"}, status=302)
    assert FakePip.calls[-1][-2:] == ["--", "requests==2.31.0"]
    assert "成功" in res.follow().text  # flash message


def test_install_rejects_options_and_urls(logged_in):
    page = logged_in.get("/install")
    for spec in ["-e .", "--index-url=http://evil requests", "https://evil/x.whl", "requests; id"]:
        logged_in.post("/install", {"csrf_token": csrf_from(page), "package_name": spec}, status=400)
    assert FakePip.calls == []


def test_post_without_csrf_is_rejected(logged_in):
    logged_in.post("/install", {"package_name": "requests"}, status=403)
    logged_in.post("/uninstall/requests", {}, status=403)
    logged_in.post("/settings", {"use_user_flag": "on"}, status=403)
    assert FakePip.calls == []


def test_update_and_uninstall(logged_in):
    page = logged_in.get("/")
    token = csrf_from(page)
    logged_in.post("/update/requests", {"csrf_token": token}, status=302)
    assert FakePip.calls[-1][:2] == ["install", "--upgrade"]
    logged_in.post("/uninstall/requests", {"csrf_token": token}, status=302)
    assert FakePip.calls[-1] == ["uninstall", "-y", "--", "requests"]


def test_protected_package_cannot_be_uninstalled(logged_in):
    page = logged_in.get("/")
    res = logged_in.post("/uninstall/bottle", {"csrf_token": csrf_from(page)}, status=400)
    assert "削除できません" in res.text
    assert FakePip.calls == []


def test_invalid_package_name_in_url(logged_in):
    logged_in.get("/details/%3Cscript%3Ealert(1)", status=400)
    page = logged_in.get("/")
    logged_in.post("/update/-e.", {"csrf_token": csrf_from(page)}, status=400)


def test_details_pages(logged_in):
    res = logged_in.get("/details/requests")
    assert "3.0.0" in res.text and "使用中" in res.text and "更新可能" in res.text
    res = logged_in.get("/details/django", status=302)  # not installed -> install page preview
    assert "/install?name=django" in res.location
    assert 'value="django"' in res.follow().text


def test_api_package_versions(logged_in):
    data = logged_in.get("/api/package_versions?package_name=requests&installed=2.0.0").json
    assert data["latest_version"] == "3.0.0"
    assert data["update_available"] is True
    logged_in.get("/api/package_versions?package_name=-e.", status=400)


def test_api_search(logged_in):
    data = logged_in.get("/api/search?q=requ").json
    assert data["results"][0] == "requests"


def test_export_requirements(logged_in):
    res = logged_in.get("/export/requirements.txt")
    assert res.text == "requests==2.0.0\n"
    assert "attachment" in res.headers["Content-Disposition"]


# --------------------------------------------------------------------------
# Settings, logs, misc
# --------------------------------------------------------------------------

def test_settings_save(logged_in):
    page = logged_in.get("/settings")
    assert "checked" in page.text
    logged_in.post("/settings", {"csrf_token": csrf_from(page)}, status=302)  # switch unchecked
    assert "checked" not in logged_in.get("/settings").text


def test_logs_page_shows_operations(logged_in):
    page = logged_in.get("/install")
    logged_in.post("/install", {"csrf_token": csrf_from(page), "package_name": "requests"})
    res = logged_in.get("/logs")
    assert "Package installation: requests" in res.text


def test_security_headers(client):
    res = client.get("/login")
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in res.headers["Content-Security-Policy"]
    cookie = [v for k, v in res.headerlist if k == "Set-Cookie"][0]
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower()


def test_urls_under_cgi_script_path(make_app):
    test_app, _ = make_app()
    test_app.extra_environ = {"SCRIPT_NAME": "/tools/index.py"}
    res = test_app.get("/login")
    assert 'action="/tools/index.py/login"' in res.text
    assert 'href="/tools/static/css/app.css' in res.text


def test_urls_under_cgi_at_document_root(make_app):
    test_app, _ = make_app()
    test_app.extra_environ = {"SCRIPT_NAME": "/index.py"}
    res = test_app.get("/login")
    assert 'action="/index.py/login"' in res.text
    assert 'href="/static/css/app.css' in res.text
    assert 'src="/static/js/app.js' in res.text
    assert '"//' not in res.text


def test_data_dir_is_protected(make_app):
    _, config = make_app()
    assert "denied" in (config.data_dir / ".htaccess").read_text(encoding="utf-8")
    assert config.secret_key_file.exists()


def test_api_version_is_public(client):
    assert client.get("/api/version").json["status"] == "OK"


def test_demo_mode_blocks_changes(make_app):
    test_app, _ = make_app(demo_mode="true")
    login(test_app)
    res = test_app.get("/")
    assert "デモモード" in res.text and "django" in res.text
    page = test_app.get("/install")
    test_app.post("/install", {"csrf_token": csrf_from(page), "package_name": "requests"}, status=403)
    test_app.post("/settings", {"csrf_token": csrf_from(page), "use_user_flag": "on"}, status=403)


def test_legacy_database_is_migrated(make_app, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    conn = sqlite3.connect(str(data / "pip_manager.db"))
    conn.execute('CREATE TABLE "user" (id INTEGER PRIMARY KEY, username VARCHAR(255) UNIQUE, '
                 'password_hash VARCHAR(255), is_admin INTEGER, created_at DATETIME)')
    from pipwebadmin.security import generate_password_hash
    conn.execute('INSERT INTO "user" (username, password_hash, is_admin, created_at) VALUES (?, ?, 1, "2026-01-01")',
                 ("admin", generate_password_hash("admin", iterations=100000)))
    conn.commit()
    conn.close()

    test_app, _ = make_app(admin_password="")
    res = login(test_app, password="admin", status=302)
    assert res.location.endswith("/password_change")


# --------------------------------------------------------------------------
# JSON API used by the UI
# --------------------------------------------------------------------------

def _api_headers(test_app):
    page = test_app.get("/install")
    return {"X-CSRF-Token": csrf_from(page)}


def test_api_install_upgrade_uninstall(logged_in):
    headers = _api_headers(logged_in)
    res = logged_in.post_json("/api/install", {"spec": "requests==2.31.0"}, headers=headers)
    assert res.json["ok"] is True and res.json["name"] == "requests" and res.json["version"] == "2.0.0"
    assert FakePip.calls[-1][-2:] == ["--", "requests==2.31.0"]

    res = logged_in.post_json("/api/upgrade/requests", {}, headers=headers)
    assert res.json["ok"] is True
    res = logged_in.post_json("/api/uninstall/requests", {}, headers=headers)
    assert res.json["ok"] is True
    assert FakePip.calls[-1] == ["uninstall", "-y", "--", "requests"]


def test_api_operations_require_csrf(logged_in):
    logged_in.post_json("/api/install", {"spec": "requests"}, status=403)
    logged_in.post_json("/api/uninstall/requests", {}, status=403)
    assert FakePip.calls == []


def test_api_operations_require_login(make_app):
    test_app, _ = make_app()
    res = test_app.post_json("/api/install", {"spec": "requests"}, status=401)
    assert res.json["ok"] is False


def test_api_rejects_invalid_input(logged_in):
    headers = _api_headers(logged_in)
    res = logged_in.post_json("/api/install", {"spec": "-e ."}, headers=headers, status=400)
    assert res.json["ok"] is False
    logged_in.post_json("/api/uninstall/bottle", {}, headers=headers, status=400)
    logged_in.post_json("/api/upgrade/-rfoo", {}, headers=headers, status=400)
    assert FakePip.calls == []


def test_api_package_info(logged_in):
    data = logged_in.get("/api/package_info?name=requests").json
    assert data["installed_version"] == "2.0.0"
    assert data["latest_version"] == "3.0.0"
    assert data["update_available"] is True
    data = logged_in.get("/api/package_info?name=django").json
    assert data["installed_version"] is None
    assert data["summary"] == "<b>fake</b>"  # rendered with textContent by the browser
    logged_in.get("/api/package_info?name=-e.", status=400)


def test_api_dependents(logged_in):
    assert logged_in.get("/api/dependents/requests").json["required_by"] == []


def test_all_pages_render_without_inline_scripts(logged_in):
    for path in ["/", "/install", "/install?name=requests", "/settings", "/logs", "/password_change",
                 "/details/requests", "/logout"]:
        res = logged_in.get(path)
        assert "<script>" not in res.text  # no inline scripts (CSP)
        assert "onclick=" not in res.text and "onsubmit=" not in res.text
        assert "style=" not in res.text


def test_demo_login_is_shown_and_works(make_app):
    test_app, _ = make_app(demo_mode="true")
    page = test_app.get("/login")
    assert "<code>demo</code>" in page.text
    assert "initial_admin_password" not in page.text
    res = login(test_app, "demo", "demo")
    # Short password, but no forced (and impossible) password change in demo mode.
    assert res.headers["Location"].endswith("/")
    assert test_app.get("/").status_int == 200


def test_demo_mode_hides_real_logs_and_paths(make_app):
    test_app, config = make_app(demo_mode="true")
    login(test_app, "demo", "demo")
    config.log_file.write_text("2026-01-01 00:00:00,000 - INFO - Login: x, IP: 203.0.113.99\n", encoding="utf-8")
    assert "203.0.113.99" not in test_app.get("/logs").text
    settings = test_app.get("/settings").text
    assert str(config.data_dir) not in settings


def test_demo_password_follows_config(make_app):
    make_app(demo_mode="true")
    test_app, _ = make_app(demo_mode="true", demo_password="other-pass")
    assert login(test_app, "demo", "demo").status_int == 401
    assert login(test_app, "demo", "other-pass").status_int in (302, 303)


def test_demo_mode_pages_render(make_app):
    test_app, _ = make_app(demo_mode="true")
    login(test_app)
    for path in ["/", "/details/flask", "/install?name=flask", "/settings", "/logs"]:
        test_app.get(path)
    assert "flask" in test_app.get("/details/jinja2").text  # required-by
    test_app.post_json("/api/install", {"spec": "requests"}, headers=_api_headers(test_app), status=403)
