#!/usr/local/bin/python3
# -*- coding: utf-8 -*-

import os
import sys
import json
import time
import logging
import subprocess
import datetime
import urllib.request
from pathlib import Path
import secrets
from functools import wraps

# Bottle framework
from bottle import Bottle, request, response, redirect, static_file, template, HTTPError
from bottle import default_app, run

# Session management
from itsdangerous import TimestampSigner, BadSignature

# Password hashing
import hashlib
import hmac

# Database ORM
import peewee as pw

# Template engine
import jinja2

# Constants
APP_NAME = "PipWebAdmin"
APP_VERSION = "1.0.0"
SECRET_KEY = "_strong_SECRET_KEY_STRING_"  # IMPORTANT: Change this to a unique random string for security!
INITIAL_ADMIN_PASSWORD = "admin"  # Default password for 'admin' user. Change this before first run!
DATA_DIR = Path(__file__).parent / "data"
LOG_FILE = DATA_DIR / "log.txt"
PACKAGES_CACHE = DATA_DIR / "packages.json"
VERSIONS_CACHE = DATA_DIR / "versions.json"  # Cache file for package versions
DB_FILE = DATA_DIR / "pip_manager.db"
CACHE_EXPIRY = 86400  # 1 day in seconds
DEMO_FLAG_FILE = Path(__file__).parent / "demo.flag"  # Path to demo mode flag file

# Global variable to track update progress
update_progress = {
    "running": False,
    "total": 0,
    "completed": 0,
    "current_package": "",
    "status": "idle",  # idle, running, completed, error
    "error": None
}

# Ensure data directory exists
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Configure logging
logging.basicConfig(
    filename=str(LOG_FILE),
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(APP_NAME)

# Database setup
db = pw.SqliteDatabase(str(DB_FILE))


def generate_password_hash(password, salt=None):
    """Generate a password hash using PBKDF2."""
    if salt is None:
        salt = secrets.token_hex(16)

    # Use PBKDF2-HMAC-SHA256
    hash_bytes = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt.encode('utf-8'),
        100000  # Iterations
    )

    # Format: method:iterations$salt$hash
    return f"pbkdf2:sha256:100000${salt}${hash_bytes.hex()}"


def check_password_hash(hash_str, password):
    """Verify a password against a hash."""
    try:
        if '$' not in hash_str:
            return False

        parts = hash_str.split('$')
        if len(parts) != 3:
            return False

        method_iter, salt, hash_hex = parts
        method, hash_name, iterations_str = method_iter.split(':')
        iterations = int(iterations_str)

        # Verify using the same parameters
        new_hash_bytes = hashlib.pbkdf2_hmac(
            hash_name,
            password.encode('utf-8'),
            salt.encode('utf-8'),
            iterations
        )

        return hmac.compare_digest(new_hash_bytes.hex(), hash_hex)
    except Exception as e:
        if 'logger' in globals():
            logger.error(f"Error checking password hash: {e}")
        return False


class BaseModel(pw.Model):
    class Meta:
        database = db

class User(BaseModel):
    username = pw.CharField(unique=True)
    password_hash = pw.CharField()
    is_admin = pw.BooleanField(default=False)
    created_at = pw.DateTimeField(default=datetime.datetime.now)

class Setting(BaseModel):
    key = pw.CharField(unique=True)
    value = pw.CharField()
    updated_at = pw.DateTimeField(default=datetime.datetime.now)

# Initialize database
def init_db():
    db.connect()
    db.create_tables([User, Setting], safe=True)
    
    # Create default admin user if not exists
    if User.select().where(User.username == 'admin').count() == 0:
        User.create(
            username='admin',
            password_hash=generate_password_hash(INITIAL_ADMIN_PASSWORD),
            is_admin=True
        )
    
    # Create default settings if not exist
    default_settings = {
        'use_user_flag': 'true',
        'last_pypi_update': '0',
        'last_versions_update': '0',  # New setting for version cache
    }
    
    for key, value in default_settings.items():
        Setting.get_or_create(key=key, defaults={'value': value})
    
    db.close()

# Session management
class SessionManager:
    def __init__(self, secret_key=None):
        if secret_key is None:
            secret_key = SECRET_KEY
        
        self.signer = TimestampSigner(secret_key)
        self.cookie_name = 'pip_manager_session'
    
    def get_session(self):
        cookie = request.get_cookie(self.cookie_name)
        if not cookie:
            return {}
        
        try:
            data = self.signer.unsign(cookie, max_age=86400).decode('utf-8')
            return json.loads(data)
        except (BadSignature, json.JSONDecodeError):
            return {}
    
    def set_session(self, data):
        session_data = json.dumps(data)
        signed_data = self.signer.sign(session_data.encode('utf-8'))
        # Convert bytes to string before setting cookie
        signed_data_str = signed_data.decode('utf-8')
        response.set_cookie(self.cookie_name, signed_data_str, path='/', httponly=True, samesite='Lax')
    
    def delete_session(self):
        response.delete_cookie(self.cookie_name, path='/')

# CSRF Protection
def generate_csrf_token():
    if 'csrf_token' not in request.session:
        request.session['csrf_token'] = secrets.token_hex(16)
        # Save the session to persist the CSRF token
        request.session_manager.set_session(request.session)
    return request.session['csrf_token']

def csrf_protect(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if request.method == 'POST':
            # Check for CSRF token in form data
            token = request.forms.get('csrf_token')
            
            # If not in form data, check in JSON request body
            if not token and request.json:
                token = request.json.get('csrf_token')

            # 修正後のコード
            if not token or token != request.session.get('csrf_token'):
                return jinja2_template('error.html', error='CSRF検証に失敗しました。')
        return func(*args, **kwargs)
    return wrapper

# Authentication
def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not request.session.get('logged_in'):
            return redirect('/login')
        return func(*args, **kwargs)
    return wrapper

# Demo mode check
def is_demo_mode():
    """Check if the application is running in demo mode."""
    return DEMO_FLAG_FILE.exists()

def validate_package_name(name):
    """Validate package name to prevent command injection."""
    import re
    # Allow alphanumeric, dot, hyphen, underscore
    if not re.match(r'^[a-zA-Z0-9\._\-]+$', name):
        return False
    return True

# Dummy data for demo mode
def get_dummy_packages():
    """Return dummy package data for demo mode."""
    return [
        {"name": "bottle", "version": "0.12.25", "update_available": True, "last_updated": "2023-05-15"},
        {"name": "jinja2", "version": "3.1.2", "update_available": False, "last_updated": "2023-06-20"},
        {"name": "peewee", "version": "3.16.0", "update_available": False, "last_updated": "2023-07-10"},
        {"name": "itsdangerous", "version": "2.1.2", "update_available": False, "last_updated": "2023-04-05"},
        {"name": "requests", "version": "2.28.2", "update_available": True, "last_updated": "2023-01-15"},
        {"name": "numpy", "version": "1.24.3", "update_available": False, "last_updated": "2023-03-18"},
        {"name": "pandas", "version": "2.0.1", "update_available": False, "last_updated": "2023-05-30"},
        {"name": "matplotlib", "version": "3.7.1", "update_available": False, "last_updated": "2023-02-10"},
        {"name": "flask", "version": "2.3.2", "update_available": False, "last_updated": "2023-04-25"},
        {"name": "django", "version": "4.2.1", "update_available": True, "last_updated": "2023-05-03"}
    ]

def get_dummy_package_details(package_name):
    """Return dummy package details for demo mode."""
    details = {
        "bottle": {
            "Name": "bottle",
            "Version": "0.12.25",
            "Summary": "Fast and simple WSGI-framework for small web-applications.",
            "Home-page": "https://bottlepy.org/",
            "Author": "Marcel Hellkamp",
            "Author-email": "marc@gsites.de",
            "License": "MIT",
            "Location": "/usr/local/lib/python3.7/site-packages",
            "Requires": "",
            "Required-by": ""
        },
        "jinja2": {
            "Name": "jinja2",
            "Version": "3.1.2",
            "Summary": "A very fast and expressive template engine.",
            "Home-page": "https://palletsprojects.com/p/jinja/",
            "Author": "Armin Ronacher",
            "Author-email": "armin.ronacher@active-4.com",
            "License": "BSD-3-Clause",
            "Location": "/usr/local/lib/python3.7/site-packages",
            "Requires": "MarkupSafe",
            "Required-by": "Flask"
        },
        "peewee": {
            "Name": "peewee",
            "Version": "3.16.0",
            "Summary": "A small, expressive orm -- supports postgresql, mysql and sqlite",
            "Home-page": "https://github.com/coleifer/peewee/",
            "Author": "Charles Leifer",
            "Author-email": "coleifer@gmail.com",
            "License": "MIT",
            "Location": "/usr/local/lib/python3.7/site-packages",
            "Requires": "",
            "Required-by": ""
        },
        "itsdangerous": {
            "Name": "itsdangerous",
            "Version": "2.1.2",
            "Summary": "Safely pass data to untrusted environments and back.",
            "Home-page": "https://palletsprojects.com/p/itsdangerous/",
            "Author": "Armin Ronacher",
            "Author-email": "armin.ronacher@active-4.com",
            "License": "BSD-3-Clause",
            "Location": "/usr/local/lib/python3.7/site-packages",
            "Requires": "",
            "Required-by": "Flask"
        }
    }

    # Return details for the requested package, or a generic one if not found
    if package_name in details:
        return details[package_name]
    else:
        return {
            "Name": package_name,
            "Version": "1.0.0",
            "Summary": "Demo package for demonstration purposes.",
            "Home-page": "https://example.com/",
            "Author": "Demo User",
            "Author-email": "demo@example.com",
            "License": "MIT",
            "Location": "/usr/local/lib/python3.7/site-packages",
            "Requires": "",
            "Required-by": ""
        }


def get_dummy_package_versions(package_name):
    """Return dummy package versions for demo mode."""
    versions = {
        "bottle": ["0.12.25", "0.12.24", "0.12.23", "0.12.22", "0.12.21"],
        "jinja2": ["3.1.2", "3.1.1", "3.1.0", "3.0.3", "3.0.2", "3.0.1", "3.0.0"],
        "peewee": ["3.16.0", "3.15.4", "3.15.3", "3.15.2", "3.15.1", "3.15.0"],
        "itsdangerous": ["2.1.2", "2.1.1", "2.1.0", "2.0.1", "2.0.0", "1.1.0"],
        "requests": ["2.28.2", "2.28.1", "2.28.0", "2.27.1", "2.27.0"],
        "numpy": ["1.24.3", "1.24.2", "1.24.1", "1.24.0", "1.23.5"],
        "pandas": ["2.0.1", "2.0.0", "1.5.3", "1.5.2", "1.5.1"],
        "matplotlib": ["3.7.1", "3.7.0", "3.6.3", "3.6.2", "3.6.1"],
        "flask": ["2.3.2", "2.3.1", "2.3.0", "2.2.3", "2.2.2"],
        "django": ["4.2.1", "4.2.0", "4.1.9", "4.1.8", "4.1.7"]
    }
    
    # Return versions for the requested package, or a generic list if not found
    if package_name in versions:
        return versions[package_name]
    else:
        return ["1.0.0", "0.9.9", "0.9.8", "0.9.7", "0.9.6"]

# Pip management functions
def check_pip_installed():
    """Check if pip is installed and install it if not."""
    # In demo mode, always return True
    if is_demo_mode():
        logger.info("Demo mode: Simulating pip is installed")
        return True
        
    try:
        result = subprocess.run(
            [sys.executable, '-m', 'pip', '--version'],
            capture_output=True,
            text=True,
            timeout=30
        )
        return result.returncode == 0
    except (subprocess.SubprocessError, FileNotFoundError):
        return False

def install_pip():
    """Download and install pip."""
    # In demo mode, return a dummy success response
    if is_demo_mode():
        logger.info("Demo mode: Simulating pip installation")
        return True, "デモモード: pipのインストールをシミュレートしました。"
        
    try:
        # Download get-pip.py
        get_pip_url = "https://bootstrap.pypa.io/get-pip.py"
        get_pip_path = DATA_DIR / "get-pip.py"
        
        urllib.request.urlretrieve(get_pip_url, get_pip_path)
        
        # Install pip
        result = subprocess.run(
            [sys.executable, str(get_pip_path)],
            capture_output=True,
            text=True,
            timeout=60
        )
        
        # Log the result
        if result.returncode == 0:
            logger.info("Successfully installed pip")
            return True, "pipのインストールに成功しました。"
        else:
            logger.error(f"Failed to install pip: {result.stderr}")
            return False, f"pipのインストールに失敗しました: {result.stderr}"
    
    except Exception as e:
        logger.error(f"Error installing pip: {str(e)}")
        return False, f"pipのインストール中にエラーが発生しました: {str(e)}"

def get_pip_list():
    """Get list of installed packages."""
    # In demo mode, return dummy package data
    if is_demo_mode():
        logger.info("Demo mode: Returning dummy package list")
        return True, get_dummy_packages()
    
    use_user = Setting.get(Setting.key == 'use_user_flag').value == 'true'
    
    cmd = [sys.executable, '-m', 'pip', 'list', '--format=json']
    if use_user:
        cmd.append('--user')
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60
        )
        
        if result.returncode == 0:
            packages = json.loads(result.stdout)
            
            # Get cached versions
            success, versions_cache, _ = get_cached_versions()
            if not success:
                versions_cache = {}
            
            # List of packages that need version updates
            packages_to_update = []
            
            # Add latest version information for each package
            for package in packages:
                package_name = package['name']
                
                # Check if we have cached version info for this package
                if package_name in versions_cache:
                    package_data = versions_cache[package_name]
                    # Check if cache entry is still valid
                    if 'updated_at' in package_data:
                        cache_age = int(time.time()) - package_data['updated_at']
                        if cache_age < CACHE_EXPIRY and package_data.get('versions'):
                            # Use cached version info
                            package['latest_version'] = package_data['latest_version']
                            if package['latest_version'] and package['latest_version'] != package['version']:
                                package['update_available'] = True
                            else:
                                package['update_available'] = False
                            continue
                
                # If we get here, we need to update this package's version info
                # For now, set to unknown and add to update list
                package['latest_version'] = "不明"
                package['update_available'] = False
                packages_to_update.append(package_name)
            
            # Store packages that need updates but don't start background thread
            # (Will be updated when user clicks the update button)
            if packages_to_update:
                logger.info(f"Found {len(packages_to_update)} packages that need version info updates")
            
            return True, packages
        else:
            logger.error(f"Failed to get package list: {result.stderr}")
            return False, f"パッケージリストの取得に失敗しました: {result.stderr}"
    
    except Exception as e:
        logger.error(f"Error getting package list: {str(e)}")
        return False, f"パッケージリスト取得中にエラーが発生しました: {str(e)}"

def install_package(package_name):
    """Install a package using pip."""
    if not validate_package_name(package_name):
        return False, "無効なパッケージ名です。"
    
    # In demo mode, return a dummy success response
    if is_demo_mode():
        logger.info(f"Demo mode: Simulating installation of {package_name}")
        return True, f"デモモード: {package_name} のインストールをシミュレートしました。"
    
    use_user = Setting.get(Setting.key == 'use_user_flag').value == 'true'
    
    cmd = [sys.executable, '-m', 'pip', 'install']
    if use_user:
        cmd.append('--user')
    cmd.append(package_name)
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60
        )
        
        # Log the operation
        log_message = f"Package installation: {package_name}, Result: {'Success' if result.returncode == 0 else 'Failed'}"
        logger.info(log_message)
        
        if result.returncode == 0:
            return True, f"{package_name} のインストールに成功しました。"
        else:
            return False, f"{package_name} のインストールに失敗しました: {result.stderr}"
    
    except subprocess.TimeoutExpired:
        logger.error(f"Timeout while installing {package_name}")
        return False, f"{package_name} のインストールがタイムアウトしました。"
    except Exception as e:
        logger.error(f"Error installing {package_name}: {str(e)}")
        return False, f"{package_name} のインストール中にエラーが発生しました: {str(e)}"

def uninstall_package(package_name):
    """Uninstall a package using pip."""
    if not validate_package_name(package_name):
        return False, "無効なパッケージ名です。"
    
    # In demo mode, return a dummy success response
    if is_demo_mode():
        logger.info(f"Demo mode: Simulating uninstallation of {package_name}")
        return True, f"デモモード: {package_name} の削除をシミュレートしました。"
    
    cmd = [sys.executable, '-m', 'pip', 'uninstall', '-y', package_name]
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60
        )
        
        # Log the operation
        log_message = f"Package uninstallation: {package_name}, Result: {'Success' if result.returncode == 0 else 'Failed'}"
        logger.info(log_message)
        
        if result.returncode == 0:
            return True, f"{package_name} の削除に成功しました。"
        else:
            return False, f"{package_name} の削除に失敗しました: {result.stderr}"
    
    except subprocess.TimeoutExpired:
        logger.error(f"Timeout while uninstalling {package_name}")
        return False, f"{package_name} の削除がタイムアウトしました。"
    except Exception as e:
        logger.error(f"Error uninstalling {package_name}: {str(e)}")
        return False, f"{package_name} の削除中にエラーが発生しました: {str(e)}"

def update_package(package_name):
    """Update a package using pip."""
    if not validate_package_name(package_name):
        return False, "無効なパッケージ名です。"
    
    # In demo mode, return a dummy success response
    if is_demo_mode():
        logger.info(f"Demo mode: Simulating update of {package_name}")
        return True, f"デモモード: {package_name} のアップデートをシミュレートしました。"
    
    use_user = Setting.get(Setting.key == 'use_user_flag').value == 'true'
    
    cmd = [sys.executable, '-m', 'pip', 'install', '--upgrade']
    if use_user:
        cmd.append('--user')
    cmd.append(package_name)
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60
        )
        
        # Log the operation
        log_message = f"Package update: {package_name}, Result: {'Success' if result.returncode == 0 else 'Failed'}"
        logger.info(log_message)
        
        if result.returncode == 0:
            return True, f"{package_name} のアップデートに成功しました。"
        else:
            return False, f"{package_name} のアップデートに失敗しました: {result.stderr}"
    
    except subprocess.TimeoutExpired:
        logger.error(f"Timeout while updating {package_name}")
        return False, f"{package_name} のアップデートがタイムアウトしました。"
    except Exception as e:
        logger.error(f"Error updating {package_name}: {str(e)}")
        return False, f"{package_name} のアップデート中にエラーが発生しました: {str(e)}"

def show_package_details(package_name):
    """Get detailed information about a package."""
    # In demo mode, return dummy package details
    if is_demo_mode():
        logger.info(f"Demo mode: Returning dummy details for {package_name}")
        return True, get_dummy_package_details(package_name)
    
    cmd = [sys.executable, '-m', 'pip', 'show', package_name]
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30
        )
        
        if result.returncode == 0:
            # Parse the output into a dictionary
            details = {}
            for line in result.stdout.strip().split('\n'):
                if ': ' in line:
                    key, value = line.split(': ', 1)
                    details[key] = value
            return True, details
        else:
            return False, f"{package_name} の詳細情報の取得に失敗しました: {result.stderr}"
    
    except Exception as e:
        logger.error(f"Error getting details for {package_name}: {str(e)}")
        return False, f"{package_name} の詳細情報取得中にエラーが発生しました: {str(e)}"

def get_package_versions(package_name, use_cache=True, update_cache=True):
    """Get available versions for a package.
    
    Args:
        package_name: The name of the package to get versions for
        use_cache: Whether to check the cache first (default: True)
        update_cache: Whether to update the cache with new data (default: True)
    
    Returns:
        (success, versions): A tuple with a boolean success flag and a list of versions
    """
    # In demo mode, return dummy package versions
    if is_demo_mode():
        logger.info(f"Demo mode: Returning dummy versions for {package_name}")
        return True, get_dummy_package_versions(package_name)
    
    # Check cache first if requested
    if use_cache:
        success, versions_cache, _ = get_cached_versions()
        if success and package_name in versions_cache:
            package_data = versions_cache[package_name]
            # Check if cache entry is still valid (less than CACHE_EXPIRY seconds old)
            if 'updated_at' in package_data:
                cache_age = int(time.time()) - package_data['updated_at']
                if cache_age < CACHE_EXPIRY:
                    logger.info(f"Using cached versions for {package_name} (age: {cache_age}s)")
                    return True, package_data['versions']
    
    # If we get here, we need to fetch from PyPI
    cmd = [sys.executable, '-m', 'pip', 'index', 'versions', package_name]
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30
        )
        
        if result.returncode == 0:
            # Parse the output to extract versions
            versions = []
            for line in result.stdout.strip().split('\n'):
                if 'Available versions:' in line:
                    versions_str = line.split('Available versions: ')[1]
                    versions = [v.strip() for v in versions_str.split(',')]
                    break
            
            # Update cache if requested
            if update_cache and versions:
                update_versions_cache(package_name, versions)
            
            return True, versions
        else:
            return False, f"{package_name} のバージョン情報の取得に失敗しました: {result.stderr}"
    
    except Exception as e:
        logger.error(f"Error getting versions for {package_name}: {str(e)}")
        return False, f"{package_name} のバージョン情報取得中にエラーが発生しました: {str(e)}"

def update_pypi_cache():
    """Update the PyPI package list cache."""
    # In demo mode, return a dummy success response
    if is_demo_mode():
        logger.info("Demo mode: Simulating PyPI cache update")
        return True, "デモモード: PyPIキャッシュの更新をシミュレートしました。"
    
    try:
        # Check if cache needs updating
        try:
            last_update = int(Setting.get(Setting.key == 'last_pypi_update').value)
            current_time = int(time.time())
            
            # If cache is still valid, return
            if current_time - last_update < CACHE_EXPIRY and PACKAGES_CACHE.exists():
                return True, "キャッシュは最新です。"
        except (pw.DoesNotExist, ValueError):
            pass  # Proceed with update if setting doesn't exist or is invalid
        
        # Fetch package list from PyPI
        url = "https://pypi.org/simple/"
        with urllib.request.urlopen(url, timeout=30) as response:
            html = response.read().decode('utf-8')
        
        # Extract package names
        import re
        package_names = re.findall(r'<a[^>]*>([^<]+)</a>', html)
        
        # Save to cache file
        with open(PACKAGES_CACHE, 'w', encoding='utf-8') as f:
            json.dump(package_names, f)
        
        # Update last update time
        setting = Setting.get(Setting.key == 'last_pypi_update')
        setting.value = str(int(time.time()))
        setting.save()
        
        logger.info(f"Updated PyPI cache with {len(package_names)} packages")
        return True, f"PyPIキャッシュを更新しました。{len(package_names)}個のパッケージが見つかりました。"
    
    except Exception as e:
        logger.error(f"Error updating PyPI cache: {str(e)}")
        return False, f"PyPIキャッシュの更新中にエラーが発生しました: {str(e)}"

def get_cached_packages():
    """Get the list of packages from cache."""
    # In demo mode, return a list of dummy package names
    if is_demo_mode():
        logger.info("Demo mode: Returning dummy package list for cache")
        # Extract package names from dummy packages
        package_names = [pkg["name"] for pkg in get_dummy_packages()]
        # Add some more common packages
        package_names.extend([
            "requests", "numpy", "pandas", "matplotlib", "flask", "django",
            "sqlalchemy", "pytest", "beautifulsoup4", "pillow", "tensorflow",
            "pytorch", "scikit-learn", "scipy", "seaborn", "fastapi", "uvicorn",
            "celery", "redis", "pymongo", "psycopg2", "mysql-connector-python"
        ])
        # Remove duplicates and sort
        package_names = sorted(list(set(package_names)))
        return package_names, "デモモード: ダミーパッケージリストを返しました。"
    
    try:
        if not PACKAGES_CACHE.exists():
            success, message = update_pypi_cache()
            if not success:
                return [], message
        
        with open(PACKAGES_CACHE, 'r', encoding='utf-8') as f:
            packages = json.load(f)
        
        return packages, "キャッシュからパッケージリストを読み込みました。"
    
    except Exception as e:
        logger.error(f"Error reading package cache: {str(e)}")
        return [], f"パッケージキャッシュの読み込み中にエラーが発生しました: {str(e)}"

def get_cached_versions():
    """Get package versions from cache."""
    # In demo mode, return dummy version data
    if is_demo_mode():
        logger.info("Demo mode: Returning dummy version cache")
        # Create dummy version data for common packages
        dummy_versions = {}
        for pkg in get_dummy_packages():
            dummy_versions[pkg["name"]] = {
                "latest_version": pkg.get("version", "1.0.0"),
                "versions": [pkg.get("version", "1.0.0"), "0.9.0", "0.8.0"]
            }
        return True, dummy_versions, "デモモード: ダミーバージョンキャッシュを返しました。"
    
    try:
        # If cache doesn't exist or is empty, return empty dict
        if not VERSIONS_CACHE.exists():
            return False, {}, "バージョンキャッシュが存在しません。"
        
        with open(VERSIONS_CACHE, 'r', encoding='utf-8') as f:
            versions = json.load(f)
        
        return True, versions, "キャッシュからバージョン情報を読み込みました。"
    
    except Exception as e:
        logger.error(f"Error reading versions cache: {str(e)}")
        return False, {}, f"バージョンキャッシュの読み込み中にエラーが発生しました: {str(e)}"

def update_versions_cache(package_name=None, versions=None):
    """Update the package versions cache.
    
    If package_name and versions are provided, update just that entry.
    Otherwise, don't update anything (this function is mainly for the API).
    """
    # In demo mode, return a dummy success response
    if is_demo_mode():
        logger.info("Demo mode: Simulating versions cache update")
        return True, "デモモード: バージョンキャッシュの更新をシミュレートしました。"
    
    try:
        # Load existing cache or create new one
        if VERSIONS_CACHE.exists():
            try:
                with open(VERSIONS_CACHE, 'r', encoding='utf-8') as f:
                    versions_cache = json.load(f)
            except json.JSONDecodeError:
                versions_cache = {}
        else:
            versions_cache = {}
        
        # If package_name and versions are provided, update that entry
        if package_name and versions:
            versions_cache[package_name] = {
                "latest_version": versions[0] if versions else None,
                "versions": versions,
                "updated_at": int(time.time())
            }
            
            # Save the updated cache
            with open(VERSIONS_CACHE, 'w', encoding='utf-8') as f:
                json.dump(versions_cache, f)
            
            # Update last update time
            setting = Setting.get(Setting.key == 'last_versions_update')
            setting.value = str(int(time.time()))
            setting.save()
            
            logger.info(f"Updated versions cache for {package_name}")
            return True, f"{package_name} のバージョンキャッシュを更新しました。"
        
        return True, "バージョンキャッシュは更新されませんでした。"
    
    except Exception as e:
        logger.error(f"Error updating versions cache: {str(e)}")
        return False, f"バージョンキャッシュの更新中にエラーが発生しました: {str(e)}"

# Initialize Bottle app
app = Bottle()

# Setup Jinja2 templates
template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'views')
jinja2_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(template_path),
    autoescape=True
)

def jinja2_template(template_name, **kwargs):
    """Render a Jinja2 template with the given context."""
    template = jinja2_env.get_template(template_name)
    
    # Add session and CSRF token to template context
    kwargs['session'] = request.session
    kwargs['csrf_token'] = generate_csrf_token()
    
    # Add demo mode status to template context
    kwargs['is_demo_mode'] = is_demo_mode()
    
    return template.render(**kwargs)

# Add session to request
@app.hook('before_request')
def setup_request():
    session_manager = SessionManager()
    request.session = session_manager.get_session()
    request.session_manager = session_manager
    
    # Add X-Robots-Tag header to prevent search engine indexing
    response.headers['X-Robots-Tag'] = 'noindex, nofollow'

# Routes
@app.route('/static/<filepath:path>')
def serve_static(filepath):
    """Serve static files."""
    static_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
    return static_file(filepath, root=static_dir)

@app.route('/')
@login_required
def index():
    """Main page with package listing."""
    # Check if pip is installed
    if not check_pip_installed():
        return jinja2_template('install_pip.html')
    
    # Get package list
    success, packages = get_pip_list()
    
    if not success:
        return jinja2_template('error.html', error=packages)
    
    # Update PyPI cache in background if needed
    try:
        last_update = int(Setting.get(Setting.key == 'last_pypi_update').value)
        current_time = int(time.time())
        
        if current_time - last_update > CACHE_EXPIRY:
            update_pypi_cache()
    except (pw.DoesNotExist, ValueError):
        update_pypi_cache()
    
    # Get Python and pip information
    python_info = {
        'version': sys.version,
        'path': sys.executable,
        'pip_version': None
    }
    
    # Get pip version
    try:
        result = subprocess.run(
            [sys.executable, '-m', 'pip', '--version'],
            capture_output=True,
            text=True,
            timeout=10
        )
        if result.returncode == 0:
            python_info['pip_version'] = result.stdout.strip()
    except Exception as e:
        logger.error(f"Error getting pip version: {str(e)}")
    
    # Get only updatable packages
    updatable_packages = [p for p in packages if p.get('update_available', False)]
    
    # Check if we should show only updatable packages
    show_updatable = request.query.get('show_updatable') == 'true'
    
    # If show_updatable is true, only show updatable packages
    display_packages = updatable_packages if show_updatable else packages
    
    return jinja2_template('index.html', packages=display_packages, python_info=python_info, 
                          updatable_packages=updatable_packages, show_updatable=show_updatable)

@app.route('/api/version')
def api_version():
    return {
        "version": APP_VERSION,
        "system": "PipWebAdmin-OSS",
        "status": "OK"
    }

@app.route('/login', method=['GET', 'POST'])
def login():
    """Login page."""
    error = None
    
    if request.method == 'POST':
        username = request.forms.get('username')
        password = request.forms.get('password')
        
        try:
            user = User.get(User.username == username)
            
            if check_password_hash(user.password_hash, password):
                # Set session
                request.session['logged_in'] = True
                request.session['username'] = username
                request.session['is_admin'] = user.is_admin
                
                # Save session
                request.session_manager.set_session(request.session)
                
                return redirect('/')
            else:
                error = "パスワードが正しくありません。"
        except User.DoesNotExist:
            error = "ユーザーが存在しません。"
    
    return jinja2_template('login.html', error=error)

@app.route('/logout')
def logout():
    """Logout and clear session."""
    request.session_manager.delete_session()
    return redirect('/login')

@app.route('/password_change', method=['GET', 'POST'])
@login_required
@csrf_protect
def password_change():
    """Password change page."""
    error = None
    success = None
    
    if request.method == 'POST':
        if is_demo_mode():
            return jinja2_template('error.html', error='デモモードではパスワードの変更はできません。')

        current_password = request.forms.get('current_password')
        new_password = request.forms.get('new_password')
        confirm_password = request.forms.get('confirm_password')
        
        # Validate CSRF token
        csrf_token = request.forms.get('csrf_token')
        if not csrf_token or csrf_token != request.session.get('csrf_token'):
            return jinja2_template('error.html', error='CSRF検証に失敗しました。')
        
        # Validate form data
        if not current_password or not new_password or not confirm_password:
            error = "すべてのフィールドを入力してください。"
        elif new_password != confirm_password:
            error = "新しいパスワードと確認用パスワードが一致しません。"
        else:
            try:
                # Get current user
                username = request.session.get('username')
                user = User.get(User.username == username)
                
                # Verify current password
                if not check_password_hash(user.password_hash, current_password):
                    error = "現在のパスワードが正しくありません。"
                else:
                    # Update password
                    user.password_hash = generate_password_hash(new_password)
                    user.save()
                    success = "パスワードが正常に変更されました。"
            except User.DoesNotExist:
                error = "ユーザーが見つかりません。"
            except Exception as e:
                logger.error(f"Error changing password: {str(e)}")
                error = f"パスワード変更中にエラーが発生しました: {str(e)}"
    
    return jinja2_template('password_change.html', error=error, success=success)

@app.route('/install_pip', method=['POST'])
@login_required
@csrf_protect
def install_pip_handler():
    """Handle pip installation."""
    if is_demo_mode():
        return jinja2_template('error.html', error='デモモードではpipのインストールはできません。')

    success, message = install_pip()
    
    if success:
        return redirect('/')
    else:
        return jinja2_template('error.html', error=message)

@app.route('/install', method=['GET', 'POST'])
@login_required
@csrf_protect
def install_package_page():
    """Package installation page."""
    if request.method == 'GET':
        # Get cached package list for autocomplete
        packages, _ = get_cached_packages()
        
        # Check if package_name is provided in query string (from version selection)
        package_name = request.query.get('package_name', '')
        
        return jinja2_template('install.html', packages=packages, package_name=package_name)
    
    elif request.method == 'POST':
        if is_demo_mode():
            return jinja2_template('error.html', error='デモモードではパッケージのインストールはできません。')

        package_name = request.forms.get('package_name')
        
        if not package_name:
            return jinja2_template('error.html', error="パッケージ名が指定されていません。")
        
        success, message = install_package(package_name)
        
        if success:
            return redirect('/')
        else:
            return jinja2_template('error.html', error=message)

@app.route('/uninstall/<package_name>', method=['POST'])
@login_required
@csrf_protect
def uninstall_package_handler(package_name):
    """Handle package uninstallation."""
    if is_demo_mode():
        return jinja2_template('error.html', error='デモモードではパッケージのアンインストールはできません。')

    success, message = uninstall_package(package_name)
    
    if success:
        return redirect('/')
    else:
        return jinja2_template('error.html', error=message)

@app.route('/update/<package_name>', method=['POST'])
@login_required
@csrf_protect
def update_package_handler(package_name):
    """Handle package update."""
    if is_demo_mode():
        return jinja2_template('error.html', error='デモモードではパッケージの更新はできません。')

    success, message = update_package(package_name)
    
    if success:
        return redirect('/')
    else:
        return jinja2_template('error.html', error=message)

@app.route('/details/<package_name>')
@login_required
def package_details(package_name):
    """Show package details for installed packages."""
    success, details = show_package_details(package_name)
    
    if not success:
        return jinja2_template('error.html', error=details)
    
    # Get available versions
    versions_success, versions = get_package_versions(package_name)
    
    if not versions_success:
        versions = []
    
    return jinja2_template('details.html', package_name=package_name, details=details, versions=versions, is_installed=True)

@app.route('/package_details')
@login_required
def uninstalled_package_details():
    """Show package details for uninstalled packages."""
    package_name = request.query.get('package_name')
    
    if not package_name:
        return jinja2_template('error.html', error="パッケージ名が指定されていません。")
    
    # Try to get package details
    success, details = show_package_details(package_name)
    
    # If package is already installed, redirect to the regular details page
    if success:
        return redirect(f'/details/{package_name}')
    
    # For uninstalled packages, we'll create a minimal details object
    details = {
        "Name": package_name,
        "Version": "未インストール",
        "Summary": "パッケージの詳細情報を取得できません。インストール後に詳細が表示されます。"
    }
    
    # Get available versions
    versions_success, versions = get_package_versions(package_name)
    
    if not versions_success:
        versions = []
    
    return jinja2_template('details.html', package_name=package_name, details=details, versions=versions, is_installed=False)

@app.route('/settings', method=['GET', 'POST'])
@login_required
@csrf_protect
def settings_page():
    """Settings page."""
    if request.method == 'GET':
        use_user_flag = Setting.get(Setting.key == 'use_user_flag').value == 'true'
        demo_mode = is_demo_mode()
        
        # Get cache status information
        try:
            # PyPI cache status
            last_pypi_update = int(Setting.get(Setting.key == 'last_pypi_update').value)
            pypi_cache_age = int(time.time()) - last_pypi_update
            pypi_cache_exists = PACKAGES_CACHE.exists()
            
            # Version cache status
            last_versions_update = int(Setting.get(Setting.key == 'last_versions_update').value)
            versions_cache_age = int(time.time()) - last_versions_update
            versions_cache_exists = VERSIONS_CACHE.exists()
            
            # Get version cache stats if it exists
            versions_cache_count = 0
            if versions_cache_exists:
                try:
                    with open(VERSIONS_CACHE, 'r', encoding='utf-8') as f:
                        versions_cache = json.load(f)
                        versions_cache_count = len(versions_cache)
                except:
                    versions_cache_exists = False
            
            cache_info = {
                'pypi': {
                    'exists': pypi_cache_exists,
                    'age': pypi_cache_age,
                    'age_hours': round(pypi_cache_age / 3600, 1),
                    'is_valid': pypi_cache_age < CACHE_EXPIRY and pypi_cache_exists
                },
                'versions': {
                    'exists': versions_cache_exists,
                    'age': versions_cache_age,
                    'age_hours': round(versions_cache_age / 3600, 1),
                    'is_valid': versions_cache_age < CACHE_EXPIRY and versions_cache_exists,
                    'count': versions_cache_count
                }
            }
        except Exception as e:
            logger.error(f"Error getting cache info: {str(e)}")
            cache_info = {
                'pypi': {'exists': False, 'age': 0, 'age_hours': 0, 'is_valid': False},
                'versions': {'exists': False, 'age': 0, 'age_hours': 0, 'is_valid': False, 'count': 0}
            }
        
        return jinja2_template('settings.html', 
                              use_user_flag=use_user_flag, 
                              demo_mode=demo_mode,
                              cache_info=cache_info,
                              cache_expiry_hours=round(CACHE_EXPIRY / 3600, 1))
    
    elif request.method == 'POST':
        if is_demo_mode():
            return jinja2_template('error.html', error='デモモードでは設定の変更はできません。')

        use_user_flag = request.forms.get('use_user_flag') == 'on'
        
        setting = Setting.get(Setting.key == 'use_user_flag')
        setting.value = 'true' if use_user_flag else 'false'
        setting.save()
        
        return redirect('/settings')

@app.route('/update_cache', method=['POST'])
@login_required
@csrf_protect
def update_cache_handler():
    """Handle cache updates."""
    if is_demo_mode():
        return jinja2_template('error.html', error='デモモードではキャッシュの更新はできません。')

    cache_type = request.forms.get('cache_type', 'pypi')
    
    if cache_type == 'pypi':
        success, message = update_pypi_cache()
    elif cache_type == 'versions':
        # For versions cache, we'll clear it to force refresh
        try:
            if VERSIONS_CACHE.exists():
                VERSIONS_CACHE.unlink()
            
            # Reset the last update time
            setting = Setting.get(Setting.key == 'last_versions_update')
            setting.value = '0'
            setting.save()
            
            success, message = True, "バージョンキャッシュをクリアしました。次回アクセス時に再構築されます。"
        except Exception as e:
            logger.error(f"Error clearing versions cache: {str(e)}")
            success, message = False, f"バージョンキャッシュのクリア中にエラーが発生しました: {str(e)}"
    elif cache_type == 'all':
        # Update both caches
        pypi_success, pypi_message = update_pypi_cache()
        
        # Clear versions cache
        try:
            if VERSIONS_CACHE.exists():
                VERSIONS_CACHE.unlink()
            
            # Reset the last update time
            setting = Setting.get(Setting.key == 'last_versions_update')
            setting.value = '0'
            setting.save()
            
            versions_success, versions_message = True, "バージョンキャッシュをクリアしました。"
        except Exception as e:
            logger.error(f"Error clearing versions cache: {str(e)}")
            versions_success, versions_message = False, f"バージョンキャッシュのクリア中にエラーが発生しました: {str(e)}"
        
        success = pypi_success and versions_success
        message = f"PyPIキャッシュ: {pypi_message}\nバージョンキャッシュ: {versions_message}"
    else:
        success, message = False, "不明なキャッシュタイプが指定されました。"
    
    if success:
        return redirect('/settings')
    else:
        return jinja2_template('error.html', error=message)

# API endpoints
@app.route('/api/package_versions', method=['GET'])
@login_required
def api_package_versions():
    """API endpoint to get updated package versions."""
    package_name = request.query.get('package_name')
    if not package_name:
        response.status = 400
        return {'error': 'パッケージ名が指定されていません。'}
    
    # Get version information from cache first
    success, versions_cache, _ = get_cached_versions()
    if success and package_name in versions_cache:
        package_data = versions_cache[package_name]
        # Check if cache entry is still valid
        if 'updated_at' in package_data:
            cache_age = int(time.time()) - package_data['updated_at']
            if cache_age < CACHE_EXPIRY:
                return {
                    'package_name': package_name,
                    'latest_version': package_data['latest_version'],
                    'versions': package_data['versions'],
                    'from_cache': True
                }
    
    # If we get here, we need to fetch from PyPI
    success, versions = get_package_versions(package_name, use_cache=False, update_cache=True)
    
    if success and versions:
        return {
            'package_name': package_name,
            'latest_version': versions[0],
            'versions': versions,
            'from_cache': False
        }
    else:
        response.status = 404
        return {'error': f"{package_name} のバージョン情報が見つかりませんでした。"}

@app.route('/api/start_update_check', method=['POST'])
@login_required
@csrf_protect
def api_start_update_check():
    """API endpoint to start the update check process."""
    if is_demo_mode():
        response.status = 403
        return {'error': 'デモモードではアップデートチェックは実行できません。'}

    global update_progress
    
    # If an update is already running, return an error
    if update_progress["running"]:
        response.status = 409  # Conflict
        return {'error': 'アップデートチェックは既に実行中です。'}
    
    # Get the list of installed packages
    success, packages = get_pip_list()
    if not success:
        response.status = 500
        return {'error': f'パッケージリストの取得に失敗しました: {packages}'}
    
    # Get the list of packages that need version updates
    packages_to_update = []
    for package in packages:
        package_name = package['name']
        # Check if we have cached version info for this package
        success, versions_cache, _ = get_cached_versions()
        if success and package_name in versions_cache:
            package_data = versions_cache[package_name]
            # Check if cache entry is still valid
            if 'updated_at' in package_data:
                cache_age = int(time.time()) - package_data['updated_at']
                if cache_age < CACHE_EXPIRY and package_data.get('versions'):
                    # Cache is valid, skip this package
                    continue
        
        # If we get here, we need to update this package's version info
        packages_to_update.append(package_name)
    
    # If there are no packages to update, return success
    if not packages_to_update:
        return {
            'status': 'completed',
            'message': 'すべてのパッケージは最新です。'
        }
    
    # Reset progress
    update_progress.update({
        "running": True,
        "total": len(packages_to_update),
        "completed": 0,
        "current_package": "",
        "status": "running",
        "error": None
    })
    
    # Start a background thread to update version info
    import threading
    def update_versions_background():
        global update_progress
        logger.info(f"Starting update check for {len(packages_to_update)} packages")
        
        try:
            for i, pkg_name in enumerate(packages_to_update):
                # Update progress
                update_progress["current_package"] = pkg_name
                update_progress["completed"] = i
                
                try:
                    # Get package versions
                    get_package_versions(pkg_name, use_cache=False, update_cache=True)
                except Exception as e:
                    logger.error(f"Error updating version for {pkg_name}: {str(e)}")
            
            # Update is complete
            update_progress.update({
                "running": False,
                "completed": len(packages_to_update),
                "current_package": "",
                "status": "completed"
            })
            logger.info("Update check completed successfully")
            
        except Exception as e:
            # Update failed
            update_progress.update({
                "running": False,
                "status": "error",
                "error": str(e)
            })
            logger.error(f"Update check failed: {str(e)}")
    
    # Start the background thread
    threading.Thread(target=update_versions_background, daemon=True).start()
    
    return {
        'status': 'started',
        'total': len(packages_to_update),
        'message': f'{len(packages_to_update)}個のパッケージのアップデートチェックを開始しました。'
    }

@app.route('/api/update_progress', method=['GET'])
@login_required
def api_update_progress():
    """API endpoint to get the current update progress."""
    global update_progress
    
    # Return the current progress
    return {
        'running': update_progress["running"],
        'total': update_progress["total"],
        'completed': update_progress["completed"],
        'current_package': update_progress["current_package"],
        'status': update_progress["status"],
        'error': update_progress["error"],
        'percent': int(update_progress["completed"] / max(update_progress["total"], 1) * 100) if update_progress["total"] > 0 else 0
    }

# Error handlers
@app.error(404)
def error_404(error):
    return jinja2_template('error.html', error="ページが見つかりません。")

@app.error(500)
def error_500(error):
    return jinja2_template('error.html', error="サーバーエラーが発生しました。")

# Initialize the application
def init_app():
    init_db()
    
    # Check data directory
    if not DATA_DIR.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
    
    # Update PyPI cache if needed
    try:
        last_update = int(Setting.get(Setting.key == 'last_pypi_update').value)
        current_time = int(time.time())
        
        if current_time - last_update > CACHE_EXPIRY or not PACKAGES_CACHE.exists():
            update_pypi_cache()
    except (pw.DoesNotExist, ValueError):
        update_pypi_cache()

# Main entry point
if __name__ == '__main__':
    init_app()
    if os.path.exists("dev.flag"):
        run(app, host='localhost', port=8080, debug=True, reloader=True)
    else:
        run(app, server="cgi")
