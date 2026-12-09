"""Wrapper of `python -m unitropico_eval import-admin` (same options)."""

import sys

from unitropico_eval.cli import main

if __name__ == "__main__":
    sys.exit(main(["import-admin", *sys.argv[1:]]))
