"""Run a single screenshot prediction through either vision backend."""

import sys


def main() -> int:
    from guihorizon.cli import main as dispatch

    return dispatch(["predict", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
