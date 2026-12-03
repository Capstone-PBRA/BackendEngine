"""Load City of Calgary open data (addresses, building outlines, heights) into PostGIS.

Usage (PowerShell; the database must be migrated first: alembic upgrade head):
    $env:PBRA_DATABASE_URL = "postgresql://pbra:pbra@localhost:5433/pbra"
    python scripts/load_opendata.py                  the default area (config/opendata.yaml)
    python scripts/load_opendata.py --area city      the whole city, roughly 5-10 minutes

Each run replaces the previous load of the same datasets, in one transaction:
if it fails partway, the data that was there before is untouched.
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.db.engine import make_engine  # noqa: E402
from api.opendata import Portal, load, load_config  # noqa: E402
from api.settings import secret  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--area", default=config.default_area, choices=sorted(config.areas),
                        help=f"area to load (default: {config.default_area}; 'city' = everything)")
    parser.add_argument("--page-size", type=int, default=10_000,
                        help="rows per request to the portal (default 10000, max 50000)")
    args = parser.parse_args(argv)

    area = config.area(args.area)
    engine = make_engine(secret("DATABASE_URL").require())
    started = time.monotonic()
    print(f"Loading area '{area.name}' from {config.portal}")
    try:
        report = load(engine, Portal(config.portal), config, area,
                      page_size=args.page_size, progress=print)
    finally:
        engine.dispose()

    print(f"\nDone in {time.monotonic() - started:.0f} s. Current open data:")
    for source in config.sources:
        key = source.key
        print(f"  {key:<13} {source.source_id}  version {report.versions[key]}  "
              f"stored {report.stored[key]:,}  skipped {report.skipped[key]:,}  "
              f"(dataset id {report.dataset_ids[key]})")
    print(f"  outlines with a height: {report.heights_matched:,}")
    print(f"  previous loads replaced: {report.previous_loads_removed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
