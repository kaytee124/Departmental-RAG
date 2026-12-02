"""Stand-in for ``python -m pdf_convert`` in the benchmark tests.

It runs the real converter core with a slow fake engine, one page per batch, and
prints the same JSON summary as the command line tool. The benchmark harness can
therefore be killed and resumed against it in a few seconds.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import FakeEngine  # noqa: E402
from pdf_convert.convert import ConvertOptions, convert_pdf  # noqa: E402

SECONDS_PER_PAGE = 0.4


def main(argv: list[str]) -> int:
    pdf = Path(argv[0])
    cache = Path(argv[argv.index("--cache") + 1])
    options = ConvertOptions(cache_root=cache, batch_size=1, force="--force" in argv)
    engine = FakeEngine("slow", delay=SECONDS_PER_PAGE)
    result = convert_pdf(pdf, engine, None, options)
    print(json.dumps({"exit_code": 0, "model_load_seconds": 0.0, "files": [result.summary()]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
