#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow `import catcam...` when invoked from backend/scripts/.
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from catcam.config.export import write_config_export


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export Cat Cam settings and the camera registry to one JSON file."
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=Path("catcam-config.json"),
        help="Backup path (default: catcam-config.json)",
    )
    args = parser.parse_args()
    output = write_config_export(args.output)
    print(f"Exported Cat Cam configuration to {output}")


if __name__ == "__main__":
    main()
