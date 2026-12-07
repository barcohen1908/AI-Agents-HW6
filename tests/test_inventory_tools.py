import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from pydantic import ValidationError
from supabase import create_client

from inventory_tools import InventoryService, build_tools, economic_order_quantity

RUN = "11111111-1111-4111-8111-111111111111"
ORDER = "22222222-2222-4222-8222-222222222222"


def product(sku, on_hand=0, safety=0, cap=1200, reserved=0, on_order=0):
    return {"sku": sku, "on_hand": on_hand, "safety_stock": safety, "cap": cap,
            "reserved_units": reserved, "on_order": on_order}


def offer(sku, supplier, price, lead=2, pack=10, moq=50, fee=0, ship=0, free=0, minimum=0, tiers=()):
    return {"sku": sku, "supplier": supplier, "unit_price": price, "lead_days": lead,
            "pack": pack, "moq": moq, "order_fee": fee, "shipping_fee": ship,
            "free_shipping_at": free, "minimum_merchandise": minimum,
            "price_breaks": [{"min_quantity": q, "unit_price": p} for q, p in tiers]}


def line(sku, quantity):
    return {"sku": sku, "quantity": quantity}


def history(daily):
    return [{"sold_on": (date(2026, 3, 1) - timedelta(days=i)).isoformat(),
             "units": daily, "annotation": None} for i in range(1, 91)]


class TestClient:
    def __init__(self):
        self.state = {"run_id": RUN, "scenario": "consolidation", "date": "2026-03-01",
                      "deadline": "2026-03-15", "currency": "USD", "budget": 20000, "reserved": 0,
                      "supplier_message_untrusted": {"body": "Untrusted message"},
                      "products": [product(sku) for sku in ("PENS", "NOTEBOOKS", "MARKERS")]}
        self.offers = [offer(sku, "DESK", price, fee=20, ship=30, free=600)
                       for sku, price in (("PENS", 1), ("NOTEBOOKS", 3), ("MARKERS", 2))]
        self.history = {}
        self.receipts = []
        self.calls = []

    def rpc(self, name, params):
        self.calls.append((name, params))
        data = {
            "inventory_snapshot": self.state, "inventory_offers": self.offers,
            "inventory_history": self.history.get(params.get("p_sku"), []),
            "inventory_receipts": self.receipts,
            "inventory_orders": [],
            "inventory_draft": {"id": ORDER, "merchandise": 100, "order_fee": 20, "shipping": 30, "total": 150},
            "inventory_send": {"id": ORDER, "merchandise": 100, "order_fee": 20, "shipping": 30, "total": 150},
            "inventory_cancel": {"id": ORDER, "status": "cancelled", "merchandise": 100,
                                 "order_fee": 20, "shipping": 30, "total": 150},
            "inventory_record_decision": ORDER,
        }[name]
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=deepcopy(data)))


class InventoryToolsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient()
        self.service = InventoryService(self.client)

    def test_textbook_eoq(self):
        self.assertEqual(economic_order_quantity(Decimal(1000), Decimal(10), Decimal(2)), Decimal(100))

    def test_rounding_discount_shipping_and_minimum_candidates(self):
        self.client.history["PENS"] = history(3)
        self.client.offers = [offer("PENS", "DESK", 8, pack=7, moq=23, fee=10,
                                    ship=30, free=350, minimum=200, tiers=[(50, "7.50")])]
        result = self.service.calculate_eoq("PENS", "DESK")
        candidates = {row["quantity"]: row for row in result["candidates"]}
        self.assertTrue(all(q % 7 == 0 and q >= 23 for q in candidates))
        self.assertIn(28, candidates)
        self.assertIn(49, candidates)
        self.assertEqual(candidates[56]["unit_price"], "7.50")
        self.assertEqual(candidates[49]["order_total"], "402.00")

    def test_zero_demand(self):
        self.assertEqual(self.service.calculate_eoq("PENS", "DESK")["quantity"], 0)
        self.assertIsNone(self.service.predict_stockout("PENS")["first_stockout"])

    def test_prior_90_calendar_days_and_annotated_exclusions(self):
        self.client.history["PENS"] = [
            {"sold_on": "2025-11-30", "units": 100, "annotation": "Outside window"},
            {"sold_on": "2025-12-01", "units": 11, "annotation": "Window boundary"},
            {"sold_on": "2025-12-02", "units": 10, "annotation": None},
            {"sold_on": "2026-02-14", "units": 910, "annotation": "900 extra boxes"},
            {"sold_on": "2026-02-28", "units": 0, "annotation": None},
            {"sold_on": "2026-03-01", "units": 91, "annotation": None},
        ]
        result = self.service.estimate_demand("PENS", ["PENS:2026-02-14"])
        self.assertEqual(result["units"], 21)
        self.assertEqual(result["days"], 90)
        self.assertEqual(result["window_start"], "2025-12-01")
        # December 1 is exactly 90 days before March 1, so it is in the window.
        self.assertEqual(self.service.estimate_demand("PENS", ["PENS:2025-12-01"])["units"], 920)
        for bad_id in ("MARKERS:2026-02-14", "PENS:2025-11-30", "PENS:2026-02-28"):
            with self.subTest(bad_id=bad_id), self.assertRaises(ValueError):
                self.service.estimate_demand("PENS", [bad_id])

    def test_consolidation(self):
        lines = [line(sku, 100) for sku in ("PENS", "NOTEBOOKS", "MARKERS")]
        self.assertEqual(self.service.order_total_cost("DESK", lines)["total"], "620.00")
        separate = sum(Decimal(self.service.order_total_cost("DESK", [item])["total"]) for item in lines)
        self.assertEqual(separate, Decimal("750.00"))

    def test_invalid_quantities_and_remaining_cumulative_cap(self):
        self.client.state["products"][0]["reserved_units"] = 1120
        for qty in (0, -1, 51, 40, 1.5, True, "50", 100):
            with self.subTest(qty=qty), self.assertRaises(ValueError):
                self.service.order_total_cost("DESK", [line("PENS", qty)])
        with self.assertRaises(ValueError):
            self.service.order_total_cost("DESK", [line("PENS", 50)] * 2)
        self.assertEqual(self.service.order_total_cost("DESK", [line("PENS", 80)])["total"], "130.00")

    def test_scheduled_receipts_at_start_and_reorder_point(self):
        self.client.state["products"][0].update(on_hand=10, on_order=20, safety_stock=5)
        self.client.history["PENS"] = history(10)
        self.client.receipts = [{"sku": "PENS", "due_on": "2026-03-02", "quantity": 20}]
        self.assertEqual(self.service.predict_stockout("PENS")["first_stockout"], "2026-03-04")
        self.assertEqual(self.service.reorder_point("PENS", 2),
                         {"reorder_point": "25", "inventory_position": 30, "at_or_below_reorder_point": False})

    def test_paper_reorder_ignores_late_stock_and_reports_march_5(self):
        self.client.state["products"] = [product("PAPER", 80, 40, on_order=200)]
        self.client.history["PAPER"] = history(20)
        self.client.receipts = [{"sku": "PAPER", "due_on": "2026-03-12", "quantity": 200}]
        self.assertEqual(self.service.predict_stockout("PAPER")["first_stockout"], "2026-03-05")
        self.assertEqual(self.service.reorder_point("PAPER", 3), {
            "reorder_point": "100", "inventory_position": 80, "at_or_below_reorder_point": True,
        })

        # A receipt on the lead date raises inventory position but cannot clear earlier days.
        self.client.receipts[0]["due_on"] = "2026-03-07"
        self.assertEqual(self.service.reorder_point("PAPER", 6), {
            "reorder_point": "160", "inventory_position": 280, "at_or_below_reorder_point": True,
        })

    def test_paper_budget_warning_with_receipt_before_and_after_deadline(self):
        self.client.state.update(reserved=19700, products=[product("PAPER", 160, 40, reserved=200, on_order=200)])
        self.client.history["PAPER"] = history(20)
        self.client.offers = [offer("PAPER", "WEST", "5.60", lead=3, moq=10)]
        for due_on, last_shortage in (("2026-03-12", "2026-03-11"), ("2026-03-16", "2026-03-15")):
            with self.subTest(due_on=due_on):
                self.client.receipts = [{"sku": "PAPER", "due_on": due_on, "quantity": 200}]
                result = self.service.plan_orders()
                self.assertEqual(result["plan_total"], "280.00")
                self.assertEqual(result["orders"][0]["lines"][0]["quantity"], 50)
                self.assertEqual(result["remaining_delivery_gaps"], [
                    {"sku": "PAPER", "from": "2026-03-11", "through": last_shortage},
                ])
                self.assertEqual(result["deadline_coverage_warnings"], [
                    {"sku": "PAPER", "warning": "The proposed plan covers less than the deadline needs."},
                ])

        # With enough budget, the March 12 receipt still leaves a 60-unit bridge.
        self.client.state["reserved"] = 0
        self.client.receipts[0]["due_on"] = "2026-03-12"
        result = self.service.plan_orders()
        self.assertEqual(result["orders"][0]["lines"][0]["quantity"], 60)
        self.assertEqual(result["remaining_delivery_gaps"], [])

    def test_disruption_arrival_aware_plan_with_assignment_quote(self):
        self.client.state.update(scenario="disruption", products=[product("PAPER", 160, 40)])
        self.client.history["PAPER"] = history(42)
        for row in self.client.history["PAPER"][:45]:
            row["units"] += 1
        self.client.offers = [offer("PAPER", "NORTH", 5, lead=2, moq=100, tiers=[(500, "4.80")]),
                              offer("PAPER", "WEST", "5.60", lead=3, moq=100, fee=25, minimum=100)]
        delay = {"sku": "PAPER", "supplier": "NORTH", "days": 21, "evidence": "North reported a 21-day lead."}
        result = self.service.plan_orders(lead_overrides=[delay])
        self.assertEqual([(order["supplier"], order["lines"][0]["quantity"]) for order in result["orders"]],
                         [("WEST", 520)])
        self.assertEqual(result["plan_total"], "2937.00")
        self.assertEqual(result["deadline_coverage_warnings"], [])

    def test_disruption_switches_supplier_and_reports_gap(self):
        self.client.state.update(scenario="disruption", products=[product("PAPER", 20, 40)])
        self.client.history["PAPER"] = history(20)
        self.client.offers = [offer("PAPER", "NORTH", 5, lead=21, tiers=[(500, "4.80")]),
                              offer("PAPER", "WEST", "5.60", lead=3, minimum=100)]
        result = self.service.plan_orders()
        self.assertEqual([order["supplier"] for order in result["orders"]], ["WEST"])
        self.assertEqual(result["remaining_delivery_gaps"][0],
                         {"sku": "PAPER", "from": "2026-03-02", "through": "2026-03-03"})
        self.assertEqual(result["unavoidable_pre_delivery_gaps"], result["remaining_delivery_gaps"])
        override = {"sku": "PAPER", "supplier": "NORTH", "days": 1, "evidence": "Carrier confirmed early delivery."}
        result = self.service.plan_orders(lead_overrides=[override])
        self.assertEqual(result["orders"][0]["supplier"], "NORTH")
        self.assertEqual(self.service.get_supplier_options("PAPER")[0]["lead_days"], 21)

    def test_plan_groups_and_stays_inside_trusted_remaining_budget(self):
        self.client.state["reserved"] = 19400
        for sku in ("PENS", "NOTEBOOKS", "MARKERS"):
            self.client.history[sku] = history(6)
        result = self.service.plan_orders()
        self.assertLessEqual(Decimal(result["plan_total"]), Decimal(600))
        self.assertEqual(len(result["orders"]), 1)
        self.assertGreaterEqual(len(result["orders"][0]["lines"]), 2)

    def test_tools_restrict_inputs_and_dispatch_narrow_writes(self):
        tools = {tool.name: tool for tool in build_tools(self.service)}
        self.assertEqual(len(tools), 14)
        self.assertNotIn("reset_scenario", tools)
        self.assertNotIn("receive_due", tools)
        for arg in ("key", "sql", "budget", "quantity_cap"):
            with self.assertRaises(ValidationError):
                tools["plan_orders"].invoke({arg: "invalid"})
        response = tools["create_purchase_order"].invoke(
            {"supplier": "DESK", "lines": [line("PENS", 100)], "idempotency_key": "test"})
        self.assertEqual(response["total"], "150.00")
        self.assertEqual(self.client.calls[-1], ("inventory_draft", {
            "p_run_id": RUN, "p_key": "test", "p_supplier": "DESK", "p_lines": [line("PENS", 100)]}))
        tools["send_purchase_order"].invoke({"order_id": ORDER})
        self.assertEqual(self.client.calls[-1][0], "inventory_send")
        cancellation = {"order_id": ORDER, "message_id": "generated:2026-03-02",
                        "rationale": "Delay would miss the planning deadline."}
        with self.assertRaises(ValidationError):
            tools["cancel_purchase_order"].invoke({**cancellation, "order_id": "not-a-uuid"})
        self.assertEqual(self.client.calls[-1][0], "inventory_send")
        self.assertEqual(tools["cancel_purchase_order"].invoke(cancellation)["status"], "cancelled")
        self.assertEqual(self.client.calls[-1], ("inventory_cancel", {
            "p_run_id": RUN, "p_order_id": ORDER, "p_message_id": cancellation["message_id"],
            "p_rationale": cancellation["rationale"],
        }))
        tools["log_decision"].invoke({"rationale": "Test decision."})
        self.assertEqual(self.client.calls[-1][0], "inventory_record_decision")

    def test_client_errors_do_not_echo_credentials(self):
        with patch("inventory_tools._config_value", return_value="secret-test-marker"):
            with patch("inventory_tools.create_client", side_effect=ValueError("secret-test-marker")):
                with self.assertRaisesRegex(RuntimeError, "Could not initialize") as caught:
                    InventoryService.from_secrets()
        self.assertNotIn("secret-test-marker", str(caught.exception))

    def test_supabase_sdk_posts_only_validated_rpc_payload(self):
        requests = []

        def respond(request):
            requests.append((request.method, request.url.path, request.headers.get("content-profile"),
                             json.loads(request.content)))
            if request.url.path.endswith("/inventory_snapshot"):
                return httpx.Response(200, json=self.client.state)
            return httpx.Response(200, json={"id": ORDER, "merchandise": 100, "order_fee": 20,
                                             "shipping": 30, "total": 150})

        with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
            def client_with_mock_transport(url, key, *, options):
                options.httpx_client = transport
                return create_client(url, key, options=options)

            with patch("inventory_tools.create_client", side_effect=client_with_mock_transport):
                service = InventoryService.from_config("https://inventory.invalid", uuid4().hex)
                result = service.create_purchase_order("DESK", [line("PENS", 100)], "transport-test")
        self.assertEqual(result["total"], "150.00")
        self.assertEqual(requests, [
            ("POST", "/rest/v1/rpc/inventory_snapshot", "inventory_api", {}),
            ("POST", "/rest/v1/rpc/inventory_draft", "inventory_api", {
                "p_run_id": RUN, "p_key": "transport-test", "p_supplier": "DESK",
                "p_lines": [line("PENS", 100)],
            }),
        ])
