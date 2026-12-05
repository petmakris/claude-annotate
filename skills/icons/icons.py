#!/usr/bin/env python3
"""icons: the shared icon library's program. `python3 icons.py --help` lists the verbs (skills/icons/cli.py)."""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from skills.icons.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
