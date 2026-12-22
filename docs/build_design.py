"""Fill docs/design.html from the prompts that really run: python3 docs/build_design.py"""
import html
import sys
from pathlib import Path

here = Path(__file__).parent
sys.path.insert(0, str(here.parent / "brain"))
from context import COMPACT_PROMPT  # noqa: E402
from prompt import PERSONA_AND_API  # noqa: E402

page = (here / "design.template.html").read_text()
for key, text in {"PROMPT": html.escape(PERSONA_AND_API.strip()), "COMPACT": html.escape(COMPACT_PROMPT.strip()),
                  "PTOK": "about 3,200"}.items():  # 3,231 by the gateway's count, 2026-12-22
    page = page.replace(f"@@{key}@@", text)
(here / "design.html").write_text(page)
print("docs/design.html", len(page))
