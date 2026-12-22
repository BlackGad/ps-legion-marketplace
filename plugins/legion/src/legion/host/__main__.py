import argparse
from pathlib import Path

from legion.core._service_contract import CHECK, SERVICE_COMMANDS
from legion.host._container import execute


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m legion.host")
    parser.add_argument("command", choices=("run", "run-managed", *SERVICE_COMMANDS, CHECK))
    parser.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    result = execute(args.command, args.home)
    print(result.message)
    return result.code


if __name__ == "__main__":
    raise SystemExit(main())
