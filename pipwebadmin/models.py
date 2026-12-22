"""Database models (SQLite via peewee)."""

import datetime
import hashlib
import logging
import secrets
import time

import peewee as pw

from .security import generate_password_hash

logger = logging.getLogger("pipwebadmin")

db = pw.DatabaseProxy()


class BaseModel(pw.Model):
    class Meta:
        database = db


class User(BaseModel):
    username = pw.CharField(unique=True)
    password_hash = pw.CharField()
    is_admin = pw.BooleanField(default=False)
    must_change_password = pw.BooleanField(default=False)
    created_at = pw.DateTimeField(default=datetime.datetime.now)


class Setting(BaseModel):
    key = pw.CharField(unique=True)
    value = pw.CharField()
    updated_at = pw.DateTimeField(default=datetime.datetime.now)


class LoginAttempt(BaseModel):
    """Failed login attempts, used for brute-force protection."""
    ip = pw.CharField(index=True)
    attempted_at = pw.IntegerField(index=True)


DEFAULT_SETTINGS = {
    "use_user_flag": "true",
    "last_pypi_update": "0",
    "last_versions_update": "0",
}


def _migrate():
    """Lightweight schema migrations for databases created by older versions."""
    columns = {c.name for c in db.get_columns("user")}
    if "must_change_password" not in columns:
        db.execute_sql('ALTER TABLE "user" ADD COLUMN "must_change_password" INTEGER NOT NULL DEFAULT 0')


def init_db(config):
    """Bind the database, create tables and the initial admin user."""
    config.ensure_data_dir()
    db.initialize(pw.SqliteDatabase(str(config.db_file), pragmas={"journal_mode": "wal", "busy_timeout": 5000}))
    with db.connection_context():
        db.create_tables([User, Setting, LoginAttempt], safe=True)
        _migrate()

        if User.select().count() == 0:
            password = config.admin_password
            generated = not password
            if generated:
                password = secrets.token_urlsafe(12)
                config.write_initial_password(password)
                logger.warning(
                    "Created initial admin user. The generated password was written to %s",
                    config.initial_password_file,
                )
            User.create(
                username="admin",
                password_hash=generate_password_hash(password),
                is_admin=True,
                must_change_password=generated,
            )

        for key, value in DEFAULT_SETTINGS.items():
            Setting.get_or_create(key=key, defaults={"value": value})


def ensure_demo_user(config):
    """Create/refresh the public demo account (demo mode only).

    The credentials are shown on the login page, so they are not secret.
    A cheap fingerprint avoids re-hashing the password on every CGI request.
    """
    marker = hashlib.sha256(
        "{}:{}".format(config.demo_username, config.demo_password).encode("utf-8")).hexdigest()
    with db.connection_context():
        user = User.get_or_none(User.username == config.demo_username)
        if user is not None and get_setting("demo_account") == marker:
            return
        if user is None:
            user = User(username=config.demo_username, is_admin=True)
        user.password_hash = generate_password_hash(config.demo_password)
        user.must_change_password = False
        user.save()
        set_setting("demo_account", marker)


def get_setting(key, default=None):
    try:
        return Setting.get(Setting.key == key).value
    except Setting.DoesNotExist:
        return default


def set_setting(key, value):
    updated = (Setting
               .update(value=str(value), updated_at=datetime.datetime.now())
               .where(Setting.key == key)
               .execute())
    if not updated:
        Setting.create(key=key, value=str(value))


# --------------------------------------------------------------------------
# Brute-force protection
# --------------------------------------------------------------------------

def is_login_locked(ip, max_attempts, window):
    since = int(time.time()) - window
    LoginAttempt.delete().where(LoginAttempt.attempted_at < since).execute()
    count = LoginAttempt.select().where((LoginAttempt.ip == ip) & (LoginAttempt.attempted_at >= since)).count()
    return count >= max_attempts


def record_failed_login(ip):
    LoginAttempt.create(ip=ip, attempted_at=int(time.time()))


def clear_failed_logins(ip):
    LoginAttempt.delete().where(LoginAttempt.ip == ip).execute()
