"""Write the API contract (OpenAPI) to contract/openapi.json, straight from the code.

Usage:
    python scripts/export_openapi.py           write contract/openapi.json
    python scripts/export_openapi.py --check   exit 1 if the file is out of date (CI)

The frontend builds against the committed file (and the mock server serves it),
so it must always match what the API actually does. CI runs --check: a change
to an endpoint that isn't re-exported fails the build.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.main import create_app  # noqa: E402

CONTRACT = ROOT / "contract" / "openapi.json"


def render() -> str:
    # create_app() doesn't run the lifespan, so nothing heavy (weather) is loaded.
    return json.dumps(create_app().openapi(), indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if contract/openapi.json is out of date")
    args = parser.parse_args()

    spec = render()
    if args.check:
        current = CONTRACT.read_text(encoding="utf-8") if CONTRACT.exists() else ""
        if current != spec:
            print("contract/openapi.json is out of date: run  python scripts/export_openapi.py  and commit it")
            return 1
        print("contract/openapi.json is up to date")
        return 0

    CONTRACT.parent.mkdir(exist_ok=True)
    CONTRACT.write_text(spec, encoding="utf-8", newline="\n")
    paths = json.loads(spec)["paths"]
    print(f"wrote {CONTRACT.relative_to(ROOT)}: {sum(len(ops) for ops in paths.values())} operations")
    return 0


if __name__ == "__main__":
    sys.exit(main())
