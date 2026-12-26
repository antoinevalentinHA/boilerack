"""Enables `python -m boilerack`. No logic of its own.

The script installed by the package runs `sys.exit(main())` by itself; here, this
module has to turn the result into an exit code. Both paths call the same function
and must remain indistinguishable.
"""

from boilerack.cli import main

raise SystemExit(main())
