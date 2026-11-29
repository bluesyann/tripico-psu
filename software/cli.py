"""Single entry point for the bundled TriPico PSU application.

The frozen executable has no Python interpreter to re-invoke, so the GUI
re-executes *itself* with the ``run-yaml`` sub-command when it needs to start
a characterization run in a separate process.

Usage:
    tripico-psu                       # launch the GUI (default)
    tripico-psu gui                   # launch the GUI explicitly
    tripico-psu run-yaml RECIPE [...] # run a YAML characterization
"""

from __future__ import annotations

import multiprocessing
import sys

USAGE = __doc__


def main(argv: list[str] | None = None) -> int:
    """Dispatch to the GUI or the YAML runner based on the first argument."""
    args = list(sys.argv[1:] if argv is None else argv)

    if args and args[0] in ("-h", "--help") and len(args) == 1:
        print(USAGE)
        return 0

    if args and args[0] == "run-yaml":
        import yaml_runner

        return yaml_runner.main(args[1:])

    if args and args[0] == "gui":
        args = args[1:]

    import gui_app

    return gui_app.main(args)


if __name__ == "__main__":
    # Required so that any multiprocessing use works in a frozen bundle.
    multiprocessing.freeze_support()
    raise SystemExit(main())
