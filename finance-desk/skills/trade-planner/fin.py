#!/usr/bin/env python3
"""Launcher for the finance-desk engine.

Finds the engine (the finskills/ package) next to this file, as in a
standalone skill uploaded to Claude, or at the plugin root two folders up,
as in the Claude Code plugin or an install.sh symlink.
"""
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
for root in (HERE, os.path.dirname(os.path.dirname(HERE))):
    if os.path.isfile(os.path.join(root, "finskills", "__init__.py")):
        sys.path.insert(0, root)
        break
else:
    sys.exit("finance-desk engine (finskills/) not found next to %s or at the plugin root" % __file__)

from finskills.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
