#!/usr/bin/env python3
"""Stand-in agent for testing experiment mode: behaves like fake_claude.py, and if the prompt contains
'SLOPPY' it writes a wrong count() so the check fails. No model involved."""

import runpy
import sys
from pathlib import Path

if any("SLOPPY" in a for a in sys.argv):
    cwd = Path.cwd()
    sys.argv = [a.replace("SLOPPY ", "") for a in sys.argv]
    runpy.run_path(str(Path(__file__).with_name("fake_claude.py")), run_name="__main__")
    f = cwd / "inventory.py"
    f.write_text(f.read_text().replace("return sum(i.qty for i in self.items.values())", "return len(self.items)"))
else:
    runpy.run_path(str(Path(__file__).with_name("fake_claude.py")), run_name="__main__")
