#!/usr/bin/env python3
"""Puts web/index.html into the program, as src/page.blood. Run it after changing the page."""
from pathlib import Path

root = Path(__file__).parent.parent
html = (root / "web/index.html").read_text()
assert '"###' not in html
(root / "src/page.blood").write_text(
    '/// The dashboard. Made from `web/index.html` by `web/embed.py`; change it there.\nnamespace aorta.page\n\n'
    f'pub const INDEX: str = r###"{html}"###\n'
)
