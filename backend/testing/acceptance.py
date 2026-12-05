"""Trace the nine database/API acceptance criteria to mandatory pytest cases."""

import json
from pathlib import Path

CRITERIA = (
    ("A01", "Dos pagos de S/80 sobre S/100", ["test_two_payments_cannot_exceed_the_same_balance"], 2),
    ("A02", "Pagos simultáneos de S/40 y S/60", ["test_compatible_parallel_payments_both_succeed"], 1),
    ("A03", "Anulación concurrente del mismo pago", ["test_simultaneous_cancellations_restore_balance_only_once"], 1),
    ("A04", "Distintas órdenes de una misma serie", ["test_parallel_orders_in_same_series_get_different_numbers"], 2),
    ("A05", "Emisiones simultáneas sobre una orden", ["test_parallel_emissions_for_same_order_are_rejected_cleanly"], 2),
    ("A06", "Mismas series en A y B", ["test_invoice_series_and_numbers_are_independent_between_companies"], 1),
    ("A07", "Cuarenta consumos sobre stock diez", ["test_forty_unit_consumptions_accept_exactly_ten_without_partial_writes"], 1),
    ("A08", "Fallo antes del commit", ["test_failure_after_flushing_all_changes_still_rolls_back"], 4),
    ("A09", "Aislamiento, PDF y referencias", ["test_company_isolation_for_lists_references_finance_and_pdf",
         "test_isolation_across_api_database_pdf_and_qr"], 3),
)


def acceptance_manifest(directory: Path) -> dict:
    cases = json.loads((directory / "integration-cases.json").read_text(encoding="utf-8"))["cases"]
    criteria = []
    for identifier, title, selectors, expected in CRITERIA:
        selected = [case for case in cases if any("::" + selector in case["test"] for selector in selectors)]
        complete = all(any("::" + selector in case["test"] for case in selected) for selector in selectors)
        criteria.append({"id": identifier, "title": title,
            "passed": complete and len(selected) == expected and all(case["outcome"] == "passed" for case in selected),
            "expected_cases": expected, "cases": selected})
    result = {"passed": all(row["passed"] for row in criteria), "criteria": criteria,
              "environment_criterion": "A10 is verified by scripts/acceptance.ps1"}
    (directory / "acceptance.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
