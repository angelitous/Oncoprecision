"""Command-line entry point."""
import argparse
from oncoprecision import __version__


def main() -> int:
    parser = argparse.ArgumentParser(prog="oncoprecision")
    parser.add_argument("--version", action="version", version=f"OncoPrecision {__version__}")
    parser.parse_args()
    return 0
