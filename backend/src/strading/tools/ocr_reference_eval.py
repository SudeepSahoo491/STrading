"""Reference evaluation of the payment-screenshot OCR (owner, 2026-11-22).

    python -m strading.tools.ocr_reference_eval <dataset_dir> [--raw <raw_json_dir>]

The dataset lives OUTSIDE the repository (real payment screenshots are personal financial data
and are never committed): ``<dataset_dir>/screens/<pair>_<buyer|seller>_<app>.jpg`` and
``<dataset_dir>/ground_truth.json`` (values read by eye from the screenshots, never from OCR).

For every screenshot each field is compared with the ground truth; for every pair the buyer's and
the seller's readings are compared by transaction meaning (same UTR, amount, date and status; the
buyer's screen shows money sent, the seller's money received; payer and payee consistent). The
gate passes only at 100 %: any wrong, missing or ambiguous required field fails it. ``--raw``
re-uses saved engine output (``<stem>.json`` with ``rec_texts``, ``rec_scores``, ``rec_boxes``) to
iterate on the extraction without re-running the engine; the final run must use the engine.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from strading.media.upi_receipt import TextLine, UpiReceipt, read_receipt

REQUIRED = (
    "provider", "direction", "amount_paise", "utr", "date", "month_day", "time", "status",
    "payer_name", "payer_vpa", "payer_vpa_masked_tail", "payee_name", "payee_vpa",
    "payee_vpa_masked_tail",
)  # fmt: skip
NAME_FIELDS = {"payer_name", "payee_name"}


def _observed(receipt: UpiReceipt) -> dict[str, Any]:
    return {
        "provider": receipt.provider,
        "direction": receipt.direction,
        "amount_paise": receipt.amount_paise,
        "utr": receipt.utr,
        "date": None if receipt.txn_date is None else receipt.txn_date.isoformat(),
        "month_day": None
        if receipt.month_day is None
        else f"{receipt.month_day[0]:02d}-{receipt.month_day[1]:02d}",
        "time": None if receipt.txn_time is None else receipt.txn_time.strftime("%H:%M"),
        "status": receipt.status,
        "payer_name": receipt.payer.name,
        "payer_vpa": receipt.payer.vpa,
        "payer_vpa_masked_tail": receipt.payer.vpa_masked_tail,
        "payee_name": receipt.payee.name,
        "payee_vpa": receipt.payee.vpa,
        "payee_vpa_masked_tail": receipt.payee.vpa_masked_tail,
        "payer_account_last4": receipt.payer.account_last4,
        "payee_account_last4": receipt.payee.account_last4,
    }


def _same(field: str, expected: Any, got: Any) -> bool:
    if field in NAME_FIELDS and isinstance(expected, str) and isinstance(got, str):
        return " ".join(expected.split()).casefold() == " ".join(got.split()).casefold()
    return bool(expected == got)


def _lines_from_raw(raw: dict[str, Any]) -> list[TextLine]:
    return [
        TextLine(str(t), float(s), int(b[0]), int(b[1]), int(b[2]), int(b[3]))
        for t, s, b in zip(raw["rec_texts"], raw["rec_scores"], raw["rec_boxes"], strict=True)
    ]


async def _engine_lines(path: Path) -> tuple[list[TextLine], int, int]:
    from strading.media.ocr import PaddleOcrEngine  # noqa: PLC0415 - needs the OCR runtime

    engine = PaddleOcrEngine()
    with tempfile.TemporaryDirectory() as workdir:
        return await engine.recognise(path, Path(workdir))


def _size(path: Path) -> tuple[int, int]:
    from PIL import Image  # noqa: PLC0415 - worker-only dependency

    with Image.open(path) as image:
        return image.width, image.height


def evaluate(dataset: Path, raw_dir: Path | None) -> int:  # noqa: PLR0912 - one report
    truth = json.loads((dataset / "ground_truth.json").read_text(encoding="utf-8"))
    screens: dict[str, dict[str, Any]] = truth["screens"]
    extras: dict[str, dict[str, Any]] = truth.get("extras", {})
    observed: dict[str, dict[str, Any]] = {}
    ambiguities: dict[str, tuple[str, ...]] = {}
    failures: list[str] = []
    checked = correct = 0
    for stem in sorted(screens):
        image = dataset / "screens" / f"{stem}.jpg"
        if raw_dir is not None:
            lines = _lines_from_raw(json.loads((raw_dir / f"{stem}.json").read_text("utf-8")))
            width, height = _size(image)
        else:
            lines, width, height = asyncio.run(_engine_lines(image))
        receipt = read_receipt(lines, width, height)
        got = _observed(receipt)
        observed[stem], ambiguities[stem] = got, receipt.ambiguities
        _say(f"\n== {stem}  (ambiguities: {', '.join(receipt.ambiguities) or 'none'})")
        for field in REQUIRED:
            expected = screens[stem].get(field)
            ok = _same(field, expected, got[field])
            checked += 1
            correct += ok
            mark = "ok  " if ok else "FAIL"
            _say(f"  {mark} {field:24} expected={expected!r:32} got={got[field]!r}")
            if not ok:
                failures.append(f"{stem}.{field}: expected {expected!r}, got {got[field]!r}")
        for field, expected in extras.get(stem, {}).items():
            ok = got[field] in (None, expected)
            mark = "ok  " if ok else "FAIL"
            _say(f"  {mark} {field:24} expected={expected!r:32} got={got[field]!r} (extra)")
            if not ok:
                failures.append(
                    f"{stem}.{field}: WRONG value {got[field]!r} (expected {expected!r} or none)"
                )
        for field in ("payer_account_last4", "payee_account_last4"):
            if field not in extras.get(stem, {}) and got[field] is not None:
                failures.append(
                    f"{stem}.{field}: a value {got[field]!r} where the screen shows none"
                )

    _say("\n==== PAIRS (buyer = payer's screen, seller = payee's screen) ====")
    for pair in truth["pairs"]:
        name = pair["pair"]
        buyer = next(s for s in observed if s.startswith(f"{name}_buyer"))
        seller = next(s for s in observed if s.startswith(f"{name}_seller"))
        b, s = observed[buyer], observed[seller]
        checks = {
            "utr equal and correct": b["utr"] == s["utr"] == pair["utr"],
            "amount equal and correct": b["amount_paise"]
            == s["amount_paise"]
            == pair["amount_paise"],
            "month/day equal": b["month_day"] is not None and b["month_day"] == s["month_day"],
            "dates agree where a year is shown": b["date"] is None
            or s["date"] is None
            or b["date"] == s["date"],
            "times agree": b["time"] is not None and b["time"] == s["time"],
            "both successful": b["status"] == s["status"] == "SUCCESS",
            "buyer sent, seller received": b["direction"] == "SENT"
            and s["direction"] == "RECEIVED",
            "no ambiguity on either side": not ambiguities[buyer] and not ambiguities[seller],
            "payer names agree": not (b["payer_name"] and s["payer_name"])
            or _first_word(b["payer_name"]) == _first_word(s["payer_name"]),
            "payee names agree": not (b["payee_name"] and s["payee_name"])
            or _first_word(b["payee_name"]) == _first_word(s["payee_name"]),
        }
        verdict = all(checks.values())
        result = "PASS" if verdict else "FAIL"
        rupees = pair["amount_paise"] / 100
        _say(f"\n-- {name}: amount {rupees:.2f}  UTR {pair['utr']}  -> {result}")
        for label, ok in checks.items():
            _say(f"   {'ok  ' if ok else 'FAIL'} {label}")
            if not ok:
                failures.append(f"pair {name}: {label}")

    _say(f"\nField accuracy: {correct}/{checked} = {100 * correct / checked:.1f} %")
    if failures:
        _say(f"\nOCR ACCEPTANCE GATE: FAILED ({len(failures)} failed assertions)")
        for failure in failures:
            _say(f"  - {failure}")
        return 1
    _say("\nOCR ACCEPTANCE GATE: PASSED (100 % on this reference dataset only)")
    return 0


def _say(text: str = "") -> None:
    sys.stdout.write(text + "\n")


def _first_word(name: str) -> str:
    return name.split(maxsplit=1)[0].casefold()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--raw", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(evaluate(args.dataset, args.raw))


if __name__ == "__main__":
    main()
