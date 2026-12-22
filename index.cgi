#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CGI entry point for hosts that only execute *.cgi files.

Identical to running index.py as CGI. Make it executable: chmod 755 index.cgi
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from index import run_cgi  # noqa: E402

run_cgi()
