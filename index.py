#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PipWebAdmin entry point.

* CGI (shared hosting): place this file on the server and make it executable.
  It is detected automatically through the ``GATEWAY_INTERFACE`` variable.
* Local / development server::

      python index.py                       # http://127.0.0.1:8080
      python index.py --host 0.0.0.0 --port 9000
      python index.py --debug               # auto reload + debug output
      python index.py --reset-password      # forgot the admin password

* Any WSGI server (gunicorn, waitress, mod_wsgi, Passenger)::

      gunicorn "index:application"

Copyright (c) 2026, 門王 (https://monou.jp) - AGPL-3.0
"""

import argparse
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _ROOT)
# Libraries uploaded with ``pip install --target lib`` (hosts without SSH access).
if os.path.isdir(os.path.join(_ROOT, "lib")):
    sys.path.insert(1, os.path.join(_ROOT, "lib"))

from pipwebadmin import __version__, create_app  # noqa: E402

_application = None


def application(environ, start_response):
    """WSGI entry point (created lazily so importing this module is cheap)."""
    global _application
    if _application is None:
        _application = create_app()
    return _application(environ, start_response)


def run_cgi():
    from bottle import run
    run(create_app(), server="cgi", quiet=True)


def reset_password(username):
    """Generate a new random password; the user must change it at next login."""
    import secrets
    from pipwebadmin.config import Config
    from pipwebadmin.models import User, db, init_db
    from pipwebadmin.security import generate_password_hash

    config = Config()
    init_db(config)
    with db.connection_context():
        user = User.get_or_none(User.username == username)
        if user is None:
            print("User not found: {}".format(username), file=sys.stderr)
            return 1
        password = secrets.token_urlsafe(12)
        user.password_hash = generate_password_hash(password)
        user.must_change_password = True
        user.save()
    print("New password for '{}': {}".format(username, password))
    print("You will be asked to change it at the next login.")
    return 0


def run_server(argv=None):
    from bottle import run
    from pipwebadmin.config import Config

    parser = argparse.ArgumentParser(description="PipWebAdmin {} development server".format(__version__))
    parser.add_argument("--host", default=os.environ.get("PIPWEBADMIN_HOST", "127.0.0.1"),
                        help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PIPWEBADMIN_PORT", "8080")),
                        help="port (default: 8080)")
    parser.add_argument("--debug", action="store_true",
                        help="enable debug mode and auto reload (never use in production)")
    parser.add_argument("--server", default="wsgiref",
                        help="bottle server adapter, e.g. wsgiref, waitress, cheroot (default: wsgiref)")
    parser.add_argument("--reset-password", metavar="USERNAME", nargs="?", const="admin",
                        help="set a new random password for USERNAME (default: admin) and exit")
    args = parser.parse_args(argv)

    if args.reset_password:
        return reset_password(args.reset_password)

    debug = args.debug or os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dev.flag"))
    config = Config()
    app = create_app(config)

    # Only the reloader's child process should print the banner.
    if not debug or os.environ.get("BOTTLE_CHILD"):
        print("PipWebAdmin {} - http://{}:{}/".format(__version__, args.host, args.port))
        if config.initial_password_file.exists():
            print("Initial admin password: see {}".format(config.initial_password_file))
        if config.demo_mode:
            print("Demo mode is enabled.")
    run(app, host=args.host, port=args.port, server=args.server, debug=debug, reloader=debug, quiet=not debug)


if __name__ == "__main__":
    if os.environ.get("GATEWAY_INTERFACE"):
        run_cgi()
    else:
        sys.exit(run_server())
