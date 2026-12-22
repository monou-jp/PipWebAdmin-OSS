"""PipWebAdmin - manage pip packages from a web browser.

Copyright (c) 2026, 門王 (https://monou.jp)
Licensed under the GNU Affero General Public License v3.0.
"""

APP_NAME = "PipWebAdmin"
__version__ = "1.3.1"

from .app import create_app  # noqa: E402

__all__ = ["APP_NAME", "__version__", "create_app"]
