"""Password hashing, signed-cookie sessions and input validation."""

import hashlib
import hmac
import json
import re
import secrets

from itsdangerous import BadSignature, URLSafeTimedSerializer

PBKDF2_ITERATIONS = 600000
MIN_PASSWORD_LENGTH = 8


# --------------------------------------------------------------------------
# Passwords
# --------------------------------------------------------------------------

def generate_password_hash(password, salt=None, iterations=PBKDF2_ITERATIONS):
    """Hash a password with PBKDF2-HMAC-SHA256.

    Format: ``pbkdf2:sha256:<iterations>$<salt>$<hex digest>``
    (compatible with hashes created by PipWebAdmin <= 1.2).
    """
    if salt is None:
        salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return "pbkdf2:sha256:{}${}${}".format(iterations, salt, digest.hex())


def check_password_hash(hash_str, password):
    """Verify a password against a hash created by :func:`generate_password_hash`."""
    if not hash_str or password is None:
        return False
    try:
        method_iter, salt, hash_hex = hash_str.split("$")
        method, hash_name, iterations = method_iter.split(":")
        if method != "pbkdf2" or hash_name not in ("sha256", "sha512"):
            return False
        digest = hashlib.pbkdf2_hmac(hash_name, password.encode("utf-8"), salt.encode("utf-8"), int(iterations))
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def password_fingerprint(password_hash):
    """Short value stored in the session; changes whenever the password changes.

    This invalidates all existing sessions after a password change.
    """
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]


def validate_new_password(new_password, confirm_password, current_password=None):
    """Return an error message, or None when the new password is acceptable."""
    if not new_password or not confirm_password:
        return "すべてのフィールドを入力してください。"
    if new_password != confirm_password:
        return "新しいパスワードと確認用パスワードが一致しません。"
    if len(new_password) < MIN_PASSWORD_LENGTH:
        return "パスワードは{}文字以上で設定してください。".format(MIN_PASSWORD_LENGTH)
    if current_password is not None and new_password == current_password:
        return "新しいパスワードは現在のパスワードと異なるものを設定してください。"
    return None


# --------------------------------------------------------------------------
# Sessions (signed cookies)
# --------------------------------------------------------------------------

class SessionManager:
    """Stateless session stored in a signed, timestamped cookie."""

    cookie_name = "pipwebadmin_session"

    def __init__(self, secret_key, max_age=86400, secure=False):
        self.serializer = URLSafeTimedSerializer(secret_key, salt="pipwebadmin-session")
        self.max_age = max_age
        self.secure = secure

    def load(self, cookie_value):
        if not cookie_value:
            return {}
        try:
            data = self.serializer.loads(cookie_value, max_age=self.max_age)
        except (BadSignature, ValueError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def dump(self, data):
        return self.serializer.dumps(data)

    def save(self, response, data):
        response.set_cookie(
            self.cookie_name,
            self.dump(data),
            path="/",
            httponly=True,
            samesite="Lax",
            secure=self.secure,
            max_age=self.max_age,
        )

    def delete(self, response):
        response.delete_cookie(self.cookie_name, path="/")


def tokens_equal(a, b):
    if not a or not b:
        return False
    return hmac.compare_digest(str(a), str(b))


# --------------------------------------------------------------------------
# Package name / requirement validation
# --------------------------------------------------------------------------

# PEP 508 project name: starts and ends with an alphanumeric character.
_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_NAME_RE = re.compile(r"^{}$".format(_NAME))
_EXTRAS = r"\[{0}(?:,{0})*\]".format(_NAME)
_VERSION = r"[A-Za-z0-9.*+!_-]+"
_SPEC = r"(?:===|==|!=|<=|>=|~=|<|>){}".format(_VERSION)
_REQUIREMENT_RE = re.compile(r"^({0})({1})?((?:{2})(?:,{2})*)?$".format(_NAME, _EXTRAS, _SPEC))

MAX_NAME_LENGTH = 200


def validate_package_name(name):
    """True if *name* is a syntactically valid package (project) name.

    Rejects anything that could be interpreted by pip as an option, a path or a URL.
    """
    if not name or not isinstance(name, str) or len(name) > MAX_NAME_LENGTH:
        return False
    return bool(_NAME_RE.match(name))


def parse_requirement(spec):
    """Validate an install specification like ``requests``, ``requests==2.31.0``
    or ``uvicorn[standard]>=0.20,<1``.

    Returns ``(normalized_spec, package_name)`` or ``None`` when invalid.
    Options, URLs, local paths and environment markers are rejected.
    """
    if not spec or not isinstance(spec, str):
        return None
    normalized = re.sub(r"\s+", "", spec)
    if len(normalized) > MAX_NAME_LENGTH:
        return None
    match = _REQUIREMENT_RE.match(normalized)
    if not match:
        return None
    return normalized, match.group(1)


def normalize_name(name):
    """PEP 503 normalized form, used for comparisons."""
    return re.sub(r"[-_.]+", "-", name).lower()
