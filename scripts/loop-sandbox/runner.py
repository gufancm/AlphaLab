"""Container-only entry point. Read the generated module and anonymous matrices over stdin."""

import json
import signal
import sys
from types import ModuleType

import pandas as pd


def main() -> None:
    signal.alarm(25)
    job = json.load(sys.stdin)
    module = ModuleType("candidate")
    exec(compile(job["source"], "candidate.py", "exec"), module.__dict__)
    prices = pd.DataFrame(json.loads(job["prices"]), dtype=float)
    active = pd.DataFrame(json.loads(job["active"]), dtype=bool)
    print(module.signal(prices, active).to_json(orient="values", double_precision=15))


if __name__ == "__main__":
    main()
