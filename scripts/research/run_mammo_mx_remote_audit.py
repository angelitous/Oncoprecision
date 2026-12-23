"""Executable shim for the installed remote Mammo-MX audit command."""
from oncoprecision.datasets.remote_audit_cli import main


if __name__ == "__main__":
    raise SystemExit(main())
