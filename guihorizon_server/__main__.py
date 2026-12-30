"""Launch the same local task server as the guihorizon serve command."""

import sys


def main() -> int:
    from guihorizon.cli import main as dispatch

    return dispatch(["serve", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
