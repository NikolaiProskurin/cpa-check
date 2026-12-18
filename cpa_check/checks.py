"""Deterministic checks for CPA Check. The model never does arithmetic; it calls these.

Every result carries citations in the form file:row (row 1 is the CSV header) so the final memo can
point at the exact evidence, and so the verifier can reject figures no check produced.
"""
import csv
import json
from pathlib import Path

MONEY_TOLERANCE = 0.01
FX_ROUNDING_TOLERANCE = 0.05
REQUESTABLE = {
    "full_spend_export": "spend_export",
    "export_in_account_timezone": "spend_export",
    "fx_rate": "fx_rate",
    "events_same_window": "ad_events",
}


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8") as handle:
        return [dict(row, _row=index) for index, row in enumerate(csv.DictReader(handle), start=2)]


def money(value):
    return round(float(value) + 1e-9, 2)


class Evidence:
    """The files the agent may read. Requests from the data owner can replace or add files."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.files = {
            "account_report": self.folder / "account_report.json",
            "spend_export": self.folder / "spend_export.csv",
            "ad_events": self.folder / "ad_events.csv",
            "shop_orders": self.folder / "shop_orders.csv",
        }
        self.fx = None

    def name(self, key):
        return self.files[key].name

    def report(self):
        return json.loads(self.files["account_report"].read_text())

    def provide(self, kind):
        """Return the file the owner hands over for this request, or None if they have none."""
        offered = self.folder / "owner_can_provide" / kind
        found = sorted(offered.glob("*")) if offered.exists() else []
        if not found:
            return None
        path = found[0]
        if kind == "fx_rate":
            self.fx = json.loads(path.read_text())
        else:
            self.files[REQUESTABLE[kind]] = path
        return path.name


def describe_files(evidence):
    report = evidence.report()
    spend = read_csv(evidence.files["spend_export"])
    events = read_csv(evidence.files["ad_events"])
    orders = read_csv(evidence.files["shop_orders"])
    return {
        "account_report": {"file": evidence.name("account_report"), **report},
        "spend_export": {
            "file": evidence.name("spend_export"), "rows": len(spend),
            "first_date": min(row["date"] for row in spend), "last_date": max(row["date"] for row in spend),
            "currencies": sorted({row["currency"] for row in spend}),
            "timezones": sorted({row["timezone"] for row in spend}),
        },
        "ad_events": {"file": evidence.name("ad_events"), "rows": len(events),
                      "attribution_windows": sorted({row["attribution"] for row in events})},
        "shop_orders": {"file": evidence.name("shop_orders"), "rows": len(orders),
                        "statuses": {status: sum(1 for o in orders if o["financial_status"] == status)
                                     for status in sorted({o["financial_status"] for o in orders})}},
        "fx_rate_known": evidence.fx is not None,
    }


def compare_spend(evidence):
    report = evidence.report()
    spend = read_csv(evidence.files["spend_export"])
    name = evidence.name("spend_export")
    issues = []
    timezones = {row["timezone"] for row in spend}
    if timezones != {report["timezone"]}:
        issues.append({"issue": "timezone_mismatch", "report_timezone": report["timezone"],
                       "export_timezones": sorted(timezones),
                       "meaning": "Days are cut at a different midnight, so daily totals cannot be compared",
                       "next_request": "export_in_account_timezone"})
    currencies = {row["currency"] for row in spend}
    rate = 1.0
    if currencies != {report["currency"]}:
        if evidence.fx and currencies == {evidence.fx["from"]} and evidence.fx["to"] == report["currency"]:
            rate = evidence.fx["rate"]
        else:
            issues.append({"issue": "currency_mismatch", "report_currency": report["currency"],
                           "export_currencies": sorted(currencies),
                           "meaning": "Amounts are in a different currency and no rate was supplied",
                           "next_request": "fx_rate"})
    export_total = money(sum(float(row["spend"]) for row in spend) * rate)
    covered = sorted({row["date"] for row in spend})
    expected_days = [f"2026-12-{day:02d}" for day in range(int(report["period_start"][-2:]), int(report["period_end"][-2:]) + 1)]
    missing_days = [day for day in expected_days if day not in covered]
    gap = money(report["spend_total"] - export_total)
    tolerance = FX_ROUNDING_TOLERANCE if rate != 1.0 else MONEY_TOLERANCE
    if missing_days and not any(i["issue"] == "timezone_mismatch" for i in issues):
        issues.append({"issue": "partial_export", "missing_days": missing_days, "gap_usd": gap,
                       "meaning": "The export does not cover the whole reporting period",
                       "next_request": "full_spend_export"})
    elif abs(gap) > tolerance and not issues:
        issues.append({"issue": "unexplained_gap", "gap_usd": gap, "next_request": "full_spend_export"})
    return {
        "report_spend_usd": report["spend_total"],
        "export_spend_usd": export_total,
        "converted_with_rate": rate if rate != 1.0 else None,
        "gap_usd": gap,
        "reconciled": not issues and abs(gap) <= tolerance,
        "issues": issues,
        "citations": [f"{evidence.name('account_report')}:spend_total"] + [f"{name}:{row['_row']}" for row in spend],
    }


def match_events_to_paid_orders(evidence):
    report = evidence.report()
    events = read_csv(evidence.files["ad_events"])
    orders = {row["order_id"]: row for row in read_csv(evidence.files["shop_orders"])}
    events_name, orders_name = evidence.name("ad_events"), evidence.name("shop_orders")
    windows = {row["attribution"] for row in events}
    per_event, counts = [], {}
    for event in events:
        order = orders.get(event["order_ref"])
        status = order["financial_status"] if order else "order_not_found"
        counts[status] = counts.get(status, 0) + 1
        per_event.append({"event_id": event["event_id"], "order_ref": event["order_ref"], "shop_status": status,
                          "citations": [f"{events_name}:{event['_row']}"] + ([f"{orders_name}:{order['_row']}"] if order else [])})
    unattributed_paid = [o for o in orders.values()
                         if o["financial_status"] == "paid" and o["order_id"] not in {e["order_ref"] for e in events}]
    issues = []
    if windows != {report["attribution"]}:
        issues.append({"issue": "attribution_mismatch", "report_window": report["attribution"],
                       "events_windows": sorted(windows), "report_purchases": report["purchases_reported"],
                       "events_in_file": len(events),
                       "meaning": "The events were exported with a different attribution window than the report",
                       "next_request": "events_same_window"})
    return {
        "attributed_events": len(events),
        "paid_matches": counts.get("paid", 0),
        "status_counts": counts,
        "paid_orders_in_shop": sum(1 for o in orders.values() if o["financial_status"] == "paid"),
        "paid_orders_not_claimed_by_ads": len(unattributed_paid),
        "issues": issues,
        "events": per_event,
    }


def compute_cpa(evidence):
    """Refuses unless spend reconciles and the attribution windows agree."""
    spend = compare_spend(evidence)
    matches = match_events_to_paid_orders(evidence)
    report = evidence.report()
    blockers = spend["issues"] + matches["issues"]
    if blockers or not spend["reconciled"]:
        return {"computed": False, "reason": "inputs not reconciled", "blockers": [b["issue"] for b in blockers]}
    platform_cpa = money(report["spend_total"] / report["purchases_reported"])
    if matches["paid_matches"] == 0:
        return {"computed": False, "reason": "zero_paid_orders", "platform_cpa_usd": platform_cpa,
                "meaning": "None of the attributed events became a paid order, so a paid CPA does not exist"}
    paid_cpa = money(report["spend_total"] / matches["paid_matches"])
    return {
        "computed": True,
        "spend_usd": report["spend_total"],
        "platform_purchases": report["purchases_reported"],
        "platform_cpa_usd": platform_cpa,
        "paid_matches": matches["paid_matches"],
        "paid_cpa_usd": paid_cpa,
        "difference_usd": money(paid_cpa - platform_cpa),
        "platform_cpa_holds": abs(paid_cpa - platform_cpa) <= MONEY_TOLERANCE,
    }


def expected_verdict(cpa):
    if not cpa["computed"]:
        return "cannot_confirm" if cpa["reason"] == "zero_paid_orders" else "needs_data"
    return "confirmed" if cpa["platform_cpa_holds"] else "not_confirmed"

