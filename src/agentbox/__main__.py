import sys

# The hook path must stay light: import only the collector, never the CLI or report code.
if sys.argv[1:2] == ["hook"]:
    from .collector import main as _hook_main

    raise SystemExit(_hook_main(sys.argv[2:]))

from .cli import main

raise SystemExit(main())
