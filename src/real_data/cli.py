"""Local-only RD entry: python -m src.real_data.cli preview|confirm.

stdout contains only anonymized summaries. The local staging directory, raw
source and account-alias file must remain on the user's Windows/NAS machine.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .onboarding import KINDS, LocalRDGate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PWOS local read-only real-data onboarding")
    parser.add_argument("--stage-root", required=True, help="private local staging directory")
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("preview")
    preview.add_argument("--source", required=True)
    preview.add_argument("--kind", required=True, choices=sorted(KINDS))
    preview.add_argument("--household-id", required=True)
    preview.add_argument("--account-aliases-file", required=True)
    confirm = commands.add_parser("confirm")
    confirm.add_argument("--stage-id", required=True)
    confirm.add_argument("--household-id", required=True)
    confirm.add_argument("--actor", required=True)
    confirm.add_argument("--reason", required=True)
    confirm.add_argument("--evidence", required=True)
    confirm.add_argument("--resolved-issue-id", action="append", default=[])
    confirm.add_argument("--yes", action="store_true", required=True)
    args = parser.parse_args(argv)
    gate = LocalRDGate(args.stage_root)
    try:
        if args.command == "preview":
            aliases = json.loads(Path(args.account_aliases_file).read_text(encoding="utf-8"))
            if not isinstance(aliases, list) or any(not isinstance(a, str) for a in aliases):
                raise ValueError("account aliases file must be a JSON string array")
            result = gate.preview(args.source, kind=args.kind, household_id=args.household_id,
                                  account_aliases=set(aliases))
        else:
            result = gate.confirm(args.stage_id, household_id=args.household_id, actor=args.actor,
                                  reason=args.reason, evidence=args.evidence,
                                  resolved_issue_ids=set(args.resolved_issue_id),
                                  explicit_confirmation=args.yes)
    except (ValueError, PermissionError, OSError, KeyError, json.JSONDecodeError):
        print(json.dumps({"status": "REVIEW_REQUIRED", "error": "LOCAL_RD_VALIDATION_FAILED"}))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
