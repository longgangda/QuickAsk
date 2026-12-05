# -*- coding: utf-8 -*-
"""无黑框桌面入口（供 pythonw.exe 直接双击或快捷方式运行）。"""

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
