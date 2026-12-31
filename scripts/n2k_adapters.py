"""List the CAN adapters plugged in, and which ``--adapter`` name uses each.

Opens nothing on any bus. PEAK adapters show their device ID, whether they
do CAN FD and whether another program has them open; candleLight adapters
(the WeAct) their gs_usb index; other known CAN adapters are named with
"not supported here", and on Windows with their driver state.

    python scripts\\n2k_adapters.py
    python scripts\\n2k_adapters.py --quick     # skip the search for other adapters (about 2 s)
"""

from __future__ import annotations

import argparse

from n2k_tools.adapters import find_gs_usb, find_other, find_pcan, problem
from n2k_tools.bench import ADAPTERS


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--quick", action="store_true",
                    help="PEAK and candleLight only, without the search for other adapters")
    args = ap.parse_args()

    pcan, gs_usb = find_pcan(), find_gs_usb()
    sections = [("PEAK", pcan), ("candleLight", gs_usb)]
    if not args.quick:
        sections.append(("Other CAN adapters (these tools can't use them)", find_other()))

    for title, found in sections:
        print(f"{title}:")
        for f in found:
            print(f"  {f.line()}")
        if not found:
            print("  none")

    print("\n--adapter names:")
    for name, a in ADAPTERS.items():
        why = problem(name, pcan=pcan, gs_usb=gs_usb)
        state = "ready" if why is None else why.split(". ", 1)[0]
        print(f"  {name:<8} {state}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
