"""Run the standalone text-to-SQL example."""

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from .agent import TextToSqlAgent
from .database import MAX_ROWS, ReadOnlyDatabase
from .planners import DemoPlanner, OpenAIPlanner
from .policy import QueryRejected
from .sample import DEMO_EXPOSURE, create_sample_database


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", help="natural-language question for the commerce database")
    parser.add_argument("--database", type=Path, help="existing SQLite file with the demo schema")
    parser.add_argument("--max-rows", type=int, default=25, metavar="1–100")
    parser.add_argument("--provider", choices=("offline", "openai"), default="offline")
    parser.add_argument("--model", default="gpt-4o-mini", help="model name for --provider openai")
    args = parser.parse_args(argv)
    if not 1 <= args.max_rows <= MAX_ROWS:
        parser.error("--max-rows must be between 1 and 100")
    api_key = os.getenv("OPENAI_API_KEY") if args.provider == "openai" else None
    if args.provider == "openai" and not api_key:
        parser.error("--provider openai requires OPENAI_API_KEY")

    try:
        with TemporaryDirectory(prefix="text-to-sql-") as directory:
            path = args.database
            if path is None:
                path = Path(directory) / "commerce.sqlite"
                create_sample_database(path)
            database = ReadOnlyDatabase(path, DEMO_EXPOSURE, max_rows=args.max_rows)
            if api_key:
                with httpx.Client() as client:
                    planner = OpenAIPlanner(client, api_key, args.model)
                    answer = TextToSqlAgent(database, planner).ask(args.question)
            else:
                answer = TextToSqlAgent(database, DemoPlanner()).ask(args.question)
    except QueryRejected as exc:
        print(f"Query rejected: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(asdict(answer), indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
