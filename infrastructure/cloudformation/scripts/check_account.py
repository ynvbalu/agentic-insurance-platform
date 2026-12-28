"""Standalone read-only CloudFormation preflight."""
import _paths  # noqa: F401
from account_check import main

if __name__ == "__main__":
    raise SystemExit(main())
