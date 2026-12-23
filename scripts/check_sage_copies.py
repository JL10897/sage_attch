"""Check this repository's copies of SAGE against a SAGE checkout at commit 989eb4c.

    python3 scripts/check_sage_copies.py <path to digitalhuman>/SAGE

Compares data/sage/<suite>/simulator_profile_withfirsttalk.jsonl byte for byte, and the
templates in sage_attach/sage_prompts.py with target_prompt and the two ``template`` strings
of <suite>/simulator_response.py. Exits non-zero on any difference.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sage_attach import sage_prompts  # noqa: E402
from sage_attach.scenes import SAGE_PROFILE_PATHS  # noqa: E402


def main(sage: Path) -> int:
    problems = []
    for suite, ours in SAGE_PROFILE_PATHS.items():
        if ours.read_bytes() != (sage / suite / "profile" / "simulator_profile_withfirsttalk.jsonl").read_bytes():
            problems.append(f"{ours.relative_to(ROOT)} differs from SAGE")
        source = (sage / suite / "simulator_response.py").read_text(encoding="utf-8")
        target = re.search(r"target_prompt = '''(.*?)'''", source, re.S).group(1)
        planning, reply = re.findall(r'    template = """(.*?)"""', source, re.S)
        for name, theirs, copied in (("target_prompt", target, sage_prompts.TARGET_PROMPT[suite]),
                                     ("planning template", planning, sage_prompts.PLANNING_TEMPLATE),
                                     ("reply template", reply, sage_prompts.REPLY_TEMPLATE)):
            if theirs != copied:
                problems.append(f"sage_prompts.py {name} differs from SAGE/{suite}/simulator_response.py")
    print("\n".join(problems) if problems else "all copies match SAGE")
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
