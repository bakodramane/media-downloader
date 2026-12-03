from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from launcher import create_app_icon


def main() -> None:
    out_dir = ROOT / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)
    ico_path = out_dir / "icon.ico"
    base = create_app_icon(256)
    base.save(
        ico_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    print(f"Generated {ico_path}")


if __name__ == "__main__":
    main()
