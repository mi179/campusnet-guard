"""Run the local GUI with structured portal events and no captured console log."""

import sys
from pathlib import Path


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from cyber_lobster import gui, portal_trace

    portal_trace.enable(Path(sys.argv[1]))
    return gui.main()


if __name__ == "__main__":
    raise SystemExit(main())
