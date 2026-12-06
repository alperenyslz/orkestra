#!/usr/bin/env python3
"""Backward-compat shim: _ork_agy_acct.py <args> == _ork_accounts.py agy <args>."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ork_accounts; _ork_accounts.main(["agy"] + (sys.argv[1:] or ["list"]))
