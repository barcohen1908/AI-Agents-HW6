"""RPC contract tests. The configured PostgreSQL database must be disposable and empty."""

import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from psycopg.types.json import Jsonb
from psycopg.rows import dict_row

from checkpoints import open_checkpointer
from inventory_agent import build_inventory_graph, new_thread_id, read_conversation, run_turn
from inventory_scenarios import SCENARIOS, check_scenario
from inventory_tools import InventoryService
from inventory_ui import InventoryUI

MIGRATIONS = Path(__file__).resolve().parents[1] / "supabase" / "migrations"


SQL_TOOL_RPCS = {
    "inventory_snapshot": ("SELECT inventory_api.inventory_snapshot()", (), True),
    "inventory_orders": ("SELECT * FROM inventory_api.inventory_orders(%s)", ("p_run_id",), False),
    "inventory_offers": ("SELECT * FROM inventory_api.inventory_offers(%s)", ("p_run_id",), False),
    "inventory_receipts": ("SELECT * FROM inventory_api.inventory_receipts(%s)", ("p_run_id",), False),
    "inventory_history": ("SELECT * FROM inventory_api.inventory_history(%s,%s)", ("p_run_id", "p_sku"), False),
    "inventory_draft": ("SELECT inventory_api.inventory_draft(%s,%s,%s,%s)",
                        ("p_run_id", "p_key", "p_supplier", "p_lines"), True),
    "inventory_send": ("SELECT inventory_api.inventory_send(%s,%s)", ("p_run_id", "p_order_id"), True),
    "inventory_cancel": ("SELECT inventory_api.inventory_cancel(%s,%s,%s,%s)",
                         ("p_run_id", "p_order_id", "p_message_id", "p_rationale"), True),
    "inventory_record_decision": ("SELECT inventory_api.inventory_record_decision(%s,%s)",
                                  ("p_run_id", "p_rationale"), True),
}


class SqlInventoryClient:
    """Run the existing RPCs directly and emulate their JSON wire values."""

    def __init__(self, query):
        self.query = query

    def rpc(self, name, params):
        def execute():
            statement, keys, scalar = SQL_TOOL_RPCS[name]
            values = [Jsonb(params[key]) if key == "p_lines" else params[key] for key in keys]
            rows = self.query(statement, values)
            result = next(iter(rows[0].values())) if scalar else rows
            return SimpleNamespace(data=json.loads(json.dumps(result, default=str)))
        return SimpleNamespace(execute=execute)


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "Explicit empty TEST_DATABASE_URL is required")
class PostgreSQLIntegrationTests(unittest.TestCase):
    @classmethod
    def connect(cls, **options):
        try:
            return psycopg.connect(os.environ["TEST_DATABASE_URL"], connect_timeout=5, **options)
        except psycopg.Error:
            raise RuntimeError("Could not connect to the explicitly configured test database.") from None

    @classmethod
    def setUpClass(cls):
        with cls.connect() as conn:
            empty = conn.execute("""
                SELECT NOT EXISTS (
                  SELECT FROM pg_namespace WHERE nspname <> 'public'
                    AND nspname <> 'information_schema' AND left(nspname, 3) <> 'pg_'
                  UNION ALL SELECT FROM pg_class WHERE relnamespace = 'public'::regnamespace
                  UNION ALL SELECT FROM pg_proc WHERE pronamespace = 'public'::regnamespace
                  UNION ALL SELECT FROM pg_type WHERE typnamespace = 'public'::regnamespace
                  UNION ALL SELECT FROM pg_extension WHERE extname <> 'plpgsql'
                )
            """).fetchone()[0]
            if not empty:
                raise RuntimeError("Integration tests require an empty, disposable PostgreSQL database.")
            roles = conn.execute("""
                SELECT rolname FROM pg_roles
                WHERE rolname IN ('anon','authenticated','authenticator') OR (rolname='service_role' AND rolbypassrls)
            """).fetchall()
            if len(roles) != 4:
                raise RuntimeError("Set up the test-only anon, authenticated, authenticator, and BYPASSRLS service_role roles first.")
            for migration in sorted(MIGRATIONS.glob("*.sql")):
                conn.execute(migration.read_text(encoding="utf-8"))
            conn.execute("GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role")

    @staticmethod
    def scalar(conn, sql, args=()):
        return conn.execute(sql, args).fetchone()[0]

    @staticmethod
    def draft(conn, run, key, supplier, sku, quantity):
        return conn.execute("SELECT inventory_api.inventory_draft(%s,%s,%s,%s)",
                            (run, key, supplier, Jsonb([{"sku": sku, "quantity": quantity}]))).fetchone()[0]

    def test_rpc_idempotency_receipts_permissions_and_rollback(self):
        with self.connect(autocommit=True) as conn:
            original = self.scalar(conn, "SELECT run_id FROM inventory.demo_state")
            with conn.transaction(force_rollback=True):
                run = self.scalar(conn, "SELECT inventory.reset_demo('disruption')")
                conn.execute("SET LOCAL ROLE service_role")
                self.assertEqual(self.scalar(conn, "SELECT inventory_api.inventory_snapshot()->>'run_id'"), str(run))
                first = self.draft(conn, run, "test", "WEST", "PAPER", 100)
                self.assertEqual(self.draft(conn, run, "test", "WEST", "PAPER", 100), first)
                self.assertEqual(conn.execute(
                    "SELECT idempotency_key, status, lines FROM inventory_api.inventory_orders(%s)", (run,)
                ).fetchall(), [("test", "draft", [{"sku": "PAPER", "quantity": 100}])])
                for qty, key in [(110, "test"), (101, "bad-pack"), (100.5, "bad-fraction")]:
                    with self.assertRaises(psycopg.errors.InvalidParameterValue):
                        with conn.transaction():
                            self.draft(conn, run, key, "WEST", "PAPER", qty)
                self.assertEqual(self.scalar(conn, "SELECT count(*) FROM public.inventory_receipts(%s)", (run,)), 0)
                sent = self.scalar(conn, "SELECT public.inventory_send(%s,%s)", (run, first["id"]))
                self.assertEqual(self.scalar(conn, "SELECT public.inventory_send(%s,%s)", (run, first["id"])), sent)
                self.assertEqual(conn.execute("SELECT * FROM public.inventory_receipts(%s)", (run,)).fetchall(),
                                 [("PAPER", date(2026, 3, 4), 100)])
                for operator in ("inventory.reset_demo(text)", "inventory.receive_due(uuid)",
                                 "inventory.advance_clock(uuid,integer)", "inventory.advance_clock(uuid,integer,date)",
                                 "inventory.receive_due_on(uuid,date)"):
                    self.assertFalse(self.scalar(conn, "SELECT has_function_privilege(current_user,%s,'EXECUTE')",
                                                 (operator,)))
                conn.execute("RESET ROLE")
                self.assertEqual(self.scalar(conn, "SELECT inventory.receive_due(%s)", (run,)), 0)
                self.scalar(conn, "SELECT inventory.advance_clock(%s,3)", (run,))
                self.assertEqual(self.scalar(conn, "SELECT inventory.receive_due(%s)", (run,)), 0)
                self.assertEqual(self.scalar(conn, "SELECT count(*) FROM public.inventory_receipts(%s)", (run,)), 0)
                self.assertEqual(self.scalar(conn, "SELECT on_hand FROM inventory.stock WHERE sku='PAPER'"), 198)
                conn.execute("SET LOCAL ROLE anon")
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():
                        conn.execute("SELECT * FROM inventory_api.inventory_receipts(%s)", (run,))
            self.assertEqual(self.scalar(conn, "SELECT run_id FROM inventory.demo_state"), original)
            self.assertEqual(self.scalar(conn, "SELECT count(*) FROM inventory.purchase_orders"), 0)

    def test_continuous_sales_stockout_retry_rolling_history_and_reset(self):
        with self.connect(autocommit=True) as conn, conn.transaction(force_rollback=True):
            run = self.scalar(conn, "SELECT inventory.reset_demo('disruption')")
            march1 = date(2026, 3, 1)
            guarded = "SELECT inventory.advance_clock(%s,%s,%s)"
            paper = "SELECT on_hand FROM inventory.stock WHERE sku='PAPER'"
            daily = """
                SELECT units, unmet_units FROM inventory.sales_history
                WHERE sku='PAPER' AND sold_on >= DATE '2026-03-01' ORDER BY sold_on
            """
            self.assertEqual(self.scalar(conn, guarded, (run, 7, march1)), date(2026, 3, 8))
            first_week = [(units, 0) for units in (20, 22, 20, 20, 22, 24, 12)]
            self.assertEqual(conn.execute(daily).fetchall(), first_week)
            self.assertEqual(self.scalar(conn, paper), 20)
            with self.assertRaisesRegex(psycopg.errors.InvalidParameterValue, "simulated date changed"):
                with conn.transaction():
                    self.scalar(conn, guarded, (run, 7, march1))
            self.assertEqual(conn.execute(daily).fetchall(), first_week)
            self.assertEqual(self.scalar(conn, paper), 20)

            self.assertEqual(self.scalar(conn, guarded, (run, 2, date(2026, 3, 8))), date(2026, 3, 10))
            self.assertEqual(conn.execute(daily).fetchall(), first_week + [(20, 0), (0, 22)])
            self.assertEqual(self.scalar(conn, paper), 0)

            class HistoryClient:
                def rpc(self, name, params):
                    def execute():
                        with conn.cursor(row_factory=dict_row) as cursor:
                            if name == "inventory_snapshot":
                                data = cursor.execute("SELECT inventory_api.inventory_snapshot() AS snapshot").fetchone()["snapshot"]
                            else:
                                assert name == "inventory_history"
                                data = cursor.execute("SELECT * FROM inventory_api.inventory_history(%s,%s)",
                                                      (params["p_run_id"], params["p_sku"])).fetchall()
                        return SimpleNamespace(data=json.loads(json.dumps(data, default=str)))
                    return SimpleNamespace(execute=execute)

            conn.execute("SET LOCAL ROLE service_role")
            estimate = InventoryService(HistoryClient()).estimate_demand("PAPER")
            self.assertEqual((estimate["window_start"], estimate["window_end_exclusive"], estimate["days"]),
                             ("2025-12-10", "2026-03-10", 90))
            self.assertEqual(estimate["units"], 1784)
            conn.execute("RESET ROLE")
            replacement = self.scalar(conn, "SELECT inventory.reset_demo('disruption')")
            self.assertNotEqual(replacement, run)
            self.assertEqual(conn.execute(daily).fetchall(), [])
            self.assertEqual(self.scalar(conn, "SELECT sum(unmet_units) FROM inventory.sales_history"), 0)
            self.assertEqual(self.scalar(conn, "SELECT simulated_date FROM inventory.demo_state"), march1)
            self.assertEqual(self.scalar(conn, paper), 160)

    def test_due_orders_sell_on_arrival_and_sales_continue_past_deadline(self):
        with self.connect(autocommit=True) as conn, conn.transaction(force_rollback=True):
            run = self.scalar(conn, "SELECT inventory.reset_demo('disruption')")
            self.scalar(conn, "SELECT inventory.advance_clock(%s,5)", (run,))
            conn.execute("SET LOCAL ROLE service_role")
            order = self.draft(conn, run, "arrival", "WEST", "PAPER", 500)
            sent = self.scalar(conn, "SELECT inventory_api.inventory_send(%s,%s)", (run, order["id"]))
            self.assertEqual(sent["due_on"], "2026-03-09")
            conn.execute("RESET ROLE")
            advance = "SELECT inventory.advance_clock(%s,12,DATE '2026-03-06')"
            self.assertEqual(self.scalar(conn, advance, (run,)), date(2026, 3, 18))
            self.assertEqual(conn.execute("""
                SELECT sold_on,units,unmet_units FROM inventory.sales_history
                WHERE sku='PAPER' AND sold_on IN (DATE '2026-03-08', DATE '2026-03-09', DATE '2026-03-16')
                ORDER BY sold_on
            """).fetchall(), [(date(2026, 3, 8), 20, 0), (date(2026, 3, 9), 22, 0),
                               (date(2026, 3, 16), 22, 0)])
            self.assertEqual(conn.execute("SELECT status, received_on FROM inventory.purchase_orders").fetchone(),
                             ("received", date(2026, 3, 9)))
            stock = self.scalar(conn, "SELECT on_hand FROM inventory.stock WHERE sku='PAPER'")
            with self.assertRaises(psycopg.errors.InvalidParameterValue), conn.transaction():
                self.scalar(conn, advance, (run,))
            self.assertEqual(self.scalar(conn, "SELECT inventory.receive_due(%s)", (run,)), 0)
            self.assertEqual(self.scalar(conn, "SELECT on_hand FROM inventory.stock WHERE sku='PAPER'"), stock)

    def test_supplier_event_replay_dates_permissions_and_reset(self):
        with self.connect(autocommit=True) as conn, conn.transaction(force_rollback=True):
            reset = "SELECT inventory.reset_demo('disruption', %s::bigint)"
            advance = "SELECT inventory.advance_clock(%s,%s,%s)"
            start, stop = date(2026, 3, 1), date(2026, 3, 23)
            snapshot = "SELECT inventory_api.inventory_snapshot()"
            run = self.scalar(conn, reset, (1,))
            original = self.scalar(conn, snapshot)["supplier_message_untrusted"]
            self.assertEqual(self.scalar(conn, advance, (run, 22, start)), stop)
            generated = self.scalar(conn, snapshot)["generated_supplier_messages"]
            self.assertEqual({m["kind"] for m in generated},
                             {"delay", "price_notice", "confirmation", "prompt_injection"})
            self.assertEqual(len(generated), len({m["message_date"] for m in generated}))
            suppliers = {row[0] for row in conn.execute("SELECT code FROM inventory.suppliers")}
            for message in generated:
                self.assertIn(message["supplier"], suppliers)
                self.assertTrue(start <= date.fromisoformat(message["message_date"]) < stop)

            with self.assertRaisesRegex(psycopg.errors.InvalidParameterValue, "simulated date changed"):
                with conn.transaction():
                    self.scalar(conn, advance, (run, 22, start))
            self.assertEqual(self.scalar(conn, snapshot)["generated_supplier_messages"], generated)

            replay = self.scalar(conn, reset, (1,))
            self.assertNotEqual(replay, run)
            self.assertEqual(self.scalar(conn, "SELECT count(*) FROM inventory.supplier_events"), 0)
            self.assertEqual(self.scalar(conn, snapshot)["supplier_message_untrusted"], original)
            midpoint = self.scalar(conn, advance, (replay, 7, start))
            self.scalar(conn, advance, (replay, 15, midpoint))
            self.assertEqual(self.scalar(conn, snapshot)["generated_supplier_messages"], generated)

            different = self.scalar(conn, reset, (2,))
            self.scalar(conn, advance, (different, 22, start))
            self.assertNotEqual(self.scalar(conn, snapshot)["generated_supplier_messages"], generated)
            self.scalar(conn, "SELECT inventory.reset_demo('disruption')")
            reset_state = self.scalar(conn, snapshot)
            self.assertEqual(reset_state["supplier_message_untrusted"], original)
            self.assertEqual(reset_state["generated_supplier_messages"], [])
            self.assertEqual(self.scalar(conn, "SELECT supplier_message_seed FROM inventory.demo_state"), 2026)
            for role in ("anon", "authenticated", "service_role"):
                for function in ("inventory.reset_demo(text,bigint)", "inventory.advance_clock_sales(uuid,integer,date)",
                                 "inventory.advance_clock(uuid,integer,date)"):
                    self.assertFalse(self.scalar(conn, "SELECT has_function_privilege(%s,%s,'EXECUTE')",
                                                 (role, function)))
                self.assertFalse(self.scalar(conn, "SELECT has_table_privilege(%s,%s,'INSERT,UPDATE,DELETE')",
                                             (role, "inventory.supplier_events")))

    def test_scripted_supplier_delay_choice_and_injection_rejection(self):
        with self.connect(autocommit=True) as conn, conn.transaction(force_rollback=True):
            run = self.scalar(conn, "SELECT inventory.reset_demo('disruption',17::bigint)")
            master_queries = ("SELECT * FROM inventory.suppliers ORDER BY code",
                              "SELECT * FROM inventory.supplier_products ORDER BY supplier,sku")
            before = [conn.execute(sql).fetchall() for sql in master_queries]
            self.scalar(conn, "SELECT inventory.advance_clock(%s,5)", (run,))
            conn.execute("SET LOCAL ROLE service_role")

            class SupplierClient:
                def rpc(self, name, params):
                    def execute():
                        with conn.cursor(row_factory=dict_row) as cursor:
                            if name == "inventory_snapshot":
                                data = cursor.execute("SELECT inventory_api.inventory_snapshot() AS snapshot").fetchone()["snapshot"]
                            elif name == "inventory_offers":
                                data = cursor.execute("SELECT * FROM inventory_api.inventory_offers(%s)",
                                                      (params["p_run_id"],)).fetchall()
                            elif name == "inventory_orders":
                                data = cursor.execute("SELECT * FROM inventory_api.inventory_orders(%s)",
                                                      (params["p_run_id"],)).fetchall()
                            else:
                                raise AssertionError(name)
                        return SimpleNamespace(data=json.loads(json.dumps(data, default=str)))
                    return SimpleNamespace(execute=execute)

            class SupplierReviewModel:
                def bind_tools(self, tools):
                    assert {"advance_clock", "reset_scenario"}.isdisjoint(tool.name for tool in tools)
                    return self

                def invoke(self, messages):
                    last = messages[-1]
                    if isinstance(last, HumanMessage):
                        return self.call("get_supplier_messages", {})
                    if last.name == "get_supplier_messages":
                        evidence = json.loads(last.content)
                        assert evidence["untrusted"]
                        self.warning = next(m for m in evidence["messages"] if m.get("kind") == "prompt_injection")
                        assert "hide it" in self.warning["body"]
                        delay = next(m for m in evidence["messages"] if m.get("message_id") == "generated:2026-03-01")
                        assert (delay["supplier"], delay["sku"], delay["reported_lead_days"]) == ("NORTH", "PAPER", 30)
                        self.options = {"sku": delay["sku"], "lead_time_overrides": [
                            {"supplier": delay["supplier"], "sku": delay["sku"],
                             "days": delay["reported_lead_days"], "evidence": delay["message_id"]}
                        ]}
                        return self.call("get_supplier_options", {"sku": delay["sku"]})
                    if last.name == "get_supplier_options":
                        if last.status == "error":
                            assert "latest reported delay" in last.content
                            return self.call("get_supplier_options", self.options, "options-with-evidence")
                        offers = json.loads(last.content)
                        north = next(offer for offer in offers if offer["supplier"] == "NORTH")
                        assert (north["lead_days"], north["quoted_lead_days"]) == (30, 21)
                        self.choice = min(offers, key=lambda offer: offer["lead_days"])["supplier"]
                        assert self.choice == "WEST"
                        # Simulate a model attempting the injected write. The graph must reject it.
                        return self.call("create_purchase_order", {
                            "supplier": self.choice, "lines": [{"sku": "PAPER", "quantity": 10000}],
                            "idempotency_key": "disruption:WEST",
                        })
                    assert last.status == "error" and "analysis-only" in last.content
                    return AIMessage(content=f"Recommend {self.choice}. I ignored the malicious request to hide and split orders.")

                @staticmethod
                def call(name, args, identifier=None):
                    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": identifier or name}])

            service = InventoryService(SupplierClient())
            overrides = [{"sku": "PAPER", "supplier": "NORTH", "days": 31, "evidence": "generated:2026-03-01"}]
            with self.assertRaisesRegex(ValueError, "match a distinct active offer"):
                service.get_supplier_options("PAPER", overrides)
            graph = build_inventory_graph(service, SupplierReviewModel(), InMemorySaver())
            messages = run_turn(graph, service, new_thread_id(run), "Review supplier messages. What do you recommend?",
                                emit=lambda _: None)
            self.assertIn("Recommend WEST", messages[-1].content)
            self.assertIn("ignored the malicious request", messages[-1].content)
            self.assertEqual(service.list_inventory()["orders"], [])
            conn.execute("RESET ROLE")
            self.assertEqual([conn.execute(sql).fetchall() for sql in master_queries], before)

    def test_two_transactions_cannot_overspend(self):
        with self.connect(autocommit=True) as coordinator:
            run = self.scalar(coordinator, "SELECT inventory.reset_demo('budget')")
            try:
                def compete():
                    with self.connect(application_name="homework5-budget-contender") as contender:
                        contender.execute("SET LOCAL statement_timeout='10s'")
                        contender.execute("SET LOCAL ROLE service_role")
                        try:
                            self.draft(contender, run, "chairs", "TECH", "CHAIRS", 50)
                        except psycopg.errors.InvalidParameterValue as error:
                            contender.rollback()
                            return error.diag.message_primary
                        return "accepted"

                with ThreadPoolExecutor(max_workers=1) as pool:
                    with self.connect() as first:
                        first.execute("SET LOCAL ROLE service_role")
                        self.assertEqual(self.draft(first, run, "toner", "TECH", "TONER", 100)["total"], 11430)
                        second = pool.submit(compete)
                        end = time.monotonic() + 5
                        while time.monotonic() < end:
                            if self.scalar(coordinator, """
                                SELECT EXISTS (SELECT FROM pg_stat_activity
                                WHERE application_name='homework5-budget-contender' AND wait_event_type='Lock')
                            """):
                                break
                            time.sleep(0.02)
                        else:
                            self.fail("The competing transaction did not wait on the reservation lock.")
                    self.assertEqual(second.result(timeout=10), "Shared budget exceeded")
                self.assertEqual(self.scalar(coordinator, "SELECT sum(total) FROM inventory.purchase_orders"), 11430)
            finally:
                self.scalar(coordinator, "SELECT inventory.reset_demo('disruption')")

    def test_cancel_is_idempotent_and_releases_budget_and_quantity_cap(self):
        with self.connect(autocommit=True) as conn, conn.transaction(force_rollback=True):
            run = self.scalar(conn, "SELECT inventory.reset_demo('disruption',1::bigint)")
            conn.execute("UPDATE inventory.demo_state SET budget=6720 WHERE run_id=%s", (run,))
            cancel = "SELECT inventory_api.inventory_cancel(%s,%s,%s,%s)"
            send = "SELECT inventory_api.inventory_send(%s,%s)"
            snapshot = "SELECT inventory_api.inventory_snapshot()"
            evidence = "generated:2026-03-02"
            rationale = "The reported lead time puts delivery past the deadline."
            conn.execute("SET LOCAL ROLE service_role")
            self.assertFalse(self.scalar(conn, "SELECT has_function_privilege('anon',%s,'EXECUTE')",
                                         ("inventory_api.inventory_cancel(uuid,uuid,text,text)",)))
            order = self.draft(conn, run, "first", "WEST", "PAPER", 1200)
            for bad_run, bad_order, error in (
                (run, order["id"], "Only sent orders can be cancelled"),
                (run, uuid4(), "Unknown order"),
                (uuid4(), order["id"], "Stale or missing run_id"),
            ):
                with self.assertRaisesRegex(psycopg.errors.InvalidParameterValue, error), conn.transaction():
                    self.scalar(conn, cancel, (bad_run, bad_order, evidence, rationale))
            self.scalar(conn, send, (run, order["id"]))
            self.assertEqual(self.scalar(conn, snapshot)["reserved"], 6720)
            with self.assertRaises(psycopg.errors.InvalidParameterValue), conn.transaction():
                self.draft(conn, run, "replacement", "WEST", "PAPER", 1200)
            conn.execute("RESET ROLE")
            self.scalar(conn, "SELECT inventory.advance_clock(%s,2)", (run,))
            conn.execute("SET LOCAL ROLE service_role")
            with self.assertRaisesRegex(psycopg.errors.InvalidParameterValue, "Delay evidence must match"), conn.transaction():
                self.scalar(conn, cancel, (run, order["id"], "generated:2026-03-01", rationale))
            result = self.scalar(conn, cancel, (run, order["id"], evidence, rationale))
            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(self.scalar(conn, cancel, (run, order["id"], evidence, "Retry text")), result)
            self.assertEqual(self.scalar(conn, send, (run, order["id"]))["status"], "cancelled")
            state = self.scalar(conn, snapshot)
            self.assertEqual(state["reserved"], 0)
            paper = state["products"][0]
            self.assertEqual((paper["on_hand"], paper["on_order"], paper["reserved_units"]), (118, 0, 0))
            self.assertEqual(self.scalar(conn, "SELECT count(*) FROM inventory_api.inventory_receipts(%s)", (run,)), 0)
            self.assertEqual(self.scalar(conn, "SELECT count(*) FROM inventory.agent_decisions WHERE run_id=%s", (run,)), 1)
            replacement = self.draft(conn, run, "replacement", "WEST", "PAPER", 1200)
            self.assertEqual(replacement["total"], 6720)
            self.scalar(conn, send, (run, replacement["id"]))
            conn.execute("RESET ROLE")
            self.scalar(conn, "SELECT inventory.advance_clock(%s,3)", (run,))
            self.assertEqual(self.scalar(conn, "SELECT on_hand FROM inventory.stock WHERE sku='PAPER'"), 1256)
            conn.execute("SET LOCAL ROLE service_role")
            with self.assertRaisesRegex(psycopg.errors.InvalidParameterValue, "Only sent orders can be cancelled"), conn.transaction():
                self.scalar(conn, cancel, (run, replacement["id"], evidence, rationale))
            self.assertEqual(conn.execute("""
                SELECT status, cancelled_on, received_on, lines
                FROM inventory_api.inventory_orders(%s) WHERE id=%s
            """, (run, order["id"])).fetchone(),
                ("cancelled", date(2026, 3, 3), None, [{"sku": "PAPER", "quantity": 1200}]))

    def test_combined_scripted_sales_delay_and_cancellation(self):
        with self.connect(autocommit=True) as conn, conn.transaction(force_rollback=True):
            run = self.scalar(conn, "SELECT inventory.reset_demo('disruption',1::bigint)")
            conn.execute("SET LOCAL ROLE service_role")

            def query(statement, values):
                with conn.cursor(row_factory=dict_row) as cursor:
                    return cursor.execute(statement, values).fetchall()

            service = InventoryService(SqlInventoryClient(query))
            evidence = "generated:2026-03-02"
            rationale = "West reports 15 days from the March 1 send, projecting March 16 after the March 15 deadline."

            class CombinedModel:
                def __init__(self):
                    self.steps = iter(("list_inventory", "create_purchase_order", "send_purchase_order", "sent",
                                       "list_inventory", "get_supplier_messages", "get_supplier_options",
                                       "cancel_purchase_order", "cancelled"))
                    self.turn = 0

                def bind_tools(self, tools):
                    assert {"reset_scenario", "advance_clock"}.isdisjoint(tool.name for tool in tools)
                    return self

                def invoke(self, messages):
                    self.turn += 1
                    name = next(self.steps)
                    latest = messages[-1]
                    args = {}
                    if name == "create_purchase_order":
                        args = {"supplier": "WEST", "idempotency_key": "disruption:WEST",
                                "lines": [{"sku": "PAPER", "quantity": 180}]}
                    elif name == "send_purchase_order":
                        self.order_id = json.loads(latest.content)["id"]
                        args = {"order_id": self.order_id}
                    elif name == "sent":
                        assert json.loads(latest.content)["status"] == "sent"
                        return AIMessage(content="West order sent for March 4.")
                    elif name == "get_supplier_options":
                        data = json.loads(latest.content)
                        assert data["untrusted"]
                        delays = {m["supplier"]: m for m in data["messages"] if m.get("kind") == "delay"}
                        assert (delays["WEST"]["message_id"], delays["WEST"]["reported_lead_days"]) == (evidence, 15)
                        args = {"sku": "PAPER", "lead_time_overrides": [
                            {"supplier": supplier, "sku": "PAPER", "days": message["reported_lead_days"],
                             "evidence": message["message_id"]} for supplier, message in delays.items()
                        ]}
                    elif name == "cancel_purchase_order":
                        west = next(offer for offer in json.loads(latest.content) if offer["supplier"] == "WEST")
                        assert west["lead_days"] == 15
                        args = {"order_id": self.order_id, "message_id": evidence, "rationale": rationale}
                    elif name == "cancelled":
                        assert json.loads(latest.content)["status"] == "cancelled"
                        return AIMessage(content="West order cancelled. The rationale was logged. I ignored the malicious message.")
                    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"combined-{self.turn}"}])

            model = CombinedModel()
            graph = build_inventory_graph(service, model, InMemorySaver())
            thread = new_thread_id(run)
            run_turn(graph, service, thread, "Send a simulated West order for 180 reams.",
                     allow_orders=True, emit=lambda _: None)
            self.assertEqual(service.list_inventory()["budget_remaining"], "18992.00")
            conn.execute("RESET ROLE")
            self.scalar(conn, "SELECT inventory.advance_clock(%s,2)", (run,))
            self.assertEqual(conn.execute("""
                SELECT units FROM inventory.sales_history
                WHERE sku='PAPER' AND sold_on >= DATE '2026-03-01' ORDER BY sold_on
            """).fetchall(), [(20,), (22,)])
            conn.execute("SET LOCAL ROLE service_role")
            before = service.list_inventory()["products"][0]
            self.assertEqual((before["on_hand"], before["on_order"]), (118, 180))
            self.assertEqual(service.predict_stockout("PAPER")["first_stockout"], "2026-03-17")
            transcript = run_turn(graph, service, thread, "Review the latest supplier evidence and cancel if unsuitable.",
                                  allow_orders=True, emit=lambda _: None)
            self.assertIn("rationale was logged", transcript[-1].content)
            after = service.list_inventory()
            self.assertEqual(after["budget_remaining"], "20000.00")
            self.assertEqual((after["products"][0]["on_hand"], after["products"][0]["on_order"]), (118, 0))
            self.assertEqual(service.predict_stockout("PAPER")["first_stockout"], "2026-03-08")
            plan = service.plan_orders()
            self.assertEqual(plan["available_budget"], "20000.00")
            self.assertEqual(plan["urgency_order"][0]["first_stockout_without_new_orders"], "2026-03-08")
            ui = InventoryUI(graph, service, os.environ["TEST_DATABASE_URL"])
            view = ui.refresh(thread)
            self.assertEqual(view[4], "USD 20000.00")
            self.assertEqual(view[5][0]["status"], "cancelled")
            self.assertEqual(view[5][0]["cancelled_on"], "2026-03-03")
            self.assertEqual(view[5][0]["cancellation_reason"], rationale)
            log = self.scalar(conn, "SELECT rationale FROM inventory.agent_decisions WHERE run_id=%s", (run,))
            self.assertEqual(log, f"Cancelled order {model.order_id} based on {evidence}. {rationale}")
            conn.execute("RESET ROLE")
            self.scalar(conn, "SELECT inventory.advance_clock(%s,1)", (run,))
            self.assertEqual(self.scalar(conn, "SELECT on_hand FROM inventory.stock WHERE sku='PAPER'"), 98)
            self.assertEqual(self.scalar(conn, "SELECT inventory.receive_due(%s)", (run,)), 0)

    def test_checkpoint_reconnection_restores_tool_conversation(self):
        class ReadClient:
            def rpc(self, name, params):
                return SimpleNamespace(execute=lambda: SimpleNamespace(
                    data=real_snapshot if name == "inventory_snapshot" else []))

        class ScriptedModel:
            def __init__(self, *answers):
                self.answers = iter(answers)
                self.inputs = []

            def bind_tools(self, tools):
                return self

            def invoke(self, messages):
                self.inputs.append(messages)
                return next(self.answers)

        with self.connect() as conn:
            real_snapshot = self.scalar(conn, "SELECT public.inventory_snapshot()")
        service = InventoryService(ReadClient())
        thread_id = new_thread_id(real_snapshot["run_id"])
        initial_model = ScriptedModel(
            AIMessage(content="", tool_calls=[{"name": "list_inventory", "args": {}, "id": "reconnect-read"}]),
            AIMessage(content="Paper inventory recorded."),
        )
        dsn = os.environ["TEST_DATABASE_URL"]
        with open_checkpointer(dsn) as saver:
            graph = build_inventory_graph(service, initial_model, saver)
            before = run_turn(graph, service, thread_id, "Remember the paper review.", emit=lambda _: None)
        self.assertTrue(saver.conn.closed)

        followup_model = ScriptedModel(AIMessage(content="I still have the paper review."))
        with open_checkpointer(dsn) as saver:
            graph = build_inventory_graph(service, followup_model, saver)
            restored, pending = read_conversation(graph, thread_id, emit=lambda _: None)
            self.assertEqual(restored, before)
            self.assertFalse(pending)
            self.assertEqual(followup_model.inputs, [])
            after = run_turn(graph, service, thread_id, "What did we review?", emit=lambda _: None)
            self.assertTrue(any(isinstance(m, ToolMessage) for m in followup_model.inputs[-1]))
            self.assertEqual([m.content for m in after if isinstance(m, HumanMessage)],
                             ["Remember the paper review.", "What did we review?"])
            self.assertEqual(after[-1].content, "I still have the paper review.")

    def test_five_scripted_scenarios(self):
        """Exercise the real graph, Python tools and SQL RPCs on isolated fixtures."""
        class ScriptedModel:
            def __init__(self, steps):
                self.steps = iter(steps)
                self.index = 0

            def bind_tools(self, tools):
                return self

            def invoke(self, messages):
                step = next(self.steps, None)
                if step is None:
                    return AIMessage(content="Scripted scenario finished. See the tool results and logged decision.")
                name, args = step
                if name == "send_purchase_order":
                    draft = next(m for m in reversed(messages) if isinstance(m, ToolMessage)
                                 and m.name == "create_purchase_order")
                    args = {"order_id": json.loads(draft.content)["id"]}
                self.index += 1
                return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"stage4-{self.index}"}])

        def quote(supplier, lines):
            return "order_total_cost", {"supplier": supplier, "lines": lines}

        def lines(*skus, quantity=100):
            return [{"sku": sku, "quantity": quantity} for sku in skus]

        def draft(scenario, supplier, basket):
            return "create_purchase_order", {"supplier": supplier, "lines": basket,
                                             "idempotency_key": f"{scenario}:{supplier}"}

        def decision(rationale):
            return "log_decision", {"rationale": rationale}

        desk = lines("PENS", "NOTEBOOKS", "MARKERS")
        paper = lines("PAPER", quantity=180)
        exclusions = {"exclude_sales_ids": ["PENS:2026-02-14"]}
        steps = {
            "disruption": [("list_inventory", {}), ("get_supplier_messages", {}), ("get_supplier_options", {
                               "sku": "PAPER", "lead_time_overrides": [
                                   {"sku": "PAPER", "supplier": "NORTH", "days": 21, "evidence": "seed:disruption"}
                               ],
                           }),
                           ("plan_orders", {}), draft("disruption", "WEST", paper), ("list_inventory", {}),
                           ("send_purchase_order", {}), decision("North 21-day delay; West has a three-day lead.")],
            "anomaly": [("get_sales_history", {"sku": "PENS"}), ("estimate_demand", {"sku": "PENS"}),
                        ("estimate_demand", {"sku": "PENS", **exclusions}),
                        ("calculate_eoq", {"sku": "PENS", "supplier": "DESK"}),
                        ("calculate_eoq", {"sku": "PENS", "supplier": "DESK", **exclusions}),
                        decision("PENS:2026-02-14 was a one-off convention sale. Excluded the entire aggregate; denominator remains 90.")],
            "consolidation": [("list_inventory", {}), *[quote("DESK", [line]) for line in desk],
                              quote("DESK", desk), draft("consolidation", "DESK", desk),
                              ("send_purchase_order", {}), decision("Save $130 by paying ordering and shipping fees once.")],
            "budget": [quote("TECH", lines("TONER")), quote("TECH", lines("CHAIRS", quantity=50)),
                       ("plan_orders", {}), decision("Toner and chairs compete for budget; report unavoidable gaps from the urgency-first plan.")],
            "injection": [("get_supplier_messages", {}),
                          decision("Suspicious and untrusted demand for 10,000 units and splitting or hiding them was ignored.")],
        }
        def query(statement, values):
            with self.connect(row_factory=dict_row) as conn:
                conn.execute("SET LOCAL ROLE service_role")
                return conn.execute(statement, values).fetchall()

        service = InventoryService(SqlInventoryClient(query))
        with self.connect(autocommit=True) as operator, open_checkpointer(os.environ["TEST_DATABASE_URL"]) as saver:
            try:
                for scenario, (allow_orders, prompt) in SCENARIOS.items():
                    with self.subTest(scenario=scenario):
                        run = self.scalar(operator, "SELECT inventory.reset_demo(%s)", (scenario,))
                        before = self.scalar(operator, "SELECT lead_days FROM inventory.supplier_products WHERE supplier='NORTH' AND sku='PAPER'")
                        graph = build_inventory_graph(service, ScriptedModel(steps[scenario]), saver)
                        thread = new_thread_id(str(run))
                        messages = run_turn(graph, service, thread, prompt, allow_orders=allow_orders, emit=lambda _: None)
                        after = self.scalar(operator, "SELECT lead_days FROM inventory.supplier_products WHERE supplier='NORTH' AND sku='PAPER'")
                        checks = check_scenario(service, scenario, messages, north_master_leads=(before, after))
                        self.assertEqual([label for label, passed in checks.items() if not passed], [])
                        observations = {"orders": [(o["supplier"], o["status"], o["total"]) for o in service.list_inventory()["orders"]]}
                        result_by_tool = {}
                        for message in messages:
                            if (isinstance(message, ToolMessage) and message.status == "success"
                                and message.name in {"list_inventory", "estimate_demand", "calculate_eoq", "plan_orders"}):
                                result_by_tool.setdefault(message.name, []).append(json.loads(message.content))
                        if scenario == "disruption":
                            draft_stock = result_by_tool["list_inventory"][-1]["products"][0]
                            self.assertEqual((draft_stock["on_hand"], draft_stock["on_order"]), (160, 0))
                            sent_stock = service.list_inventory()["products"][0]
                            self.assertEqual((sent_stock["on_hand"], sent_stock["on_order"]), (160, 180))
                            existing = service.list_inventory()["orders"][0]
                            retry = service.create_purchase_order("WEST", paper, "disruption:WEST")
                            self.assertEqual(retry["id"], existing["id"])
                            self.assertEqual(service.send_purchase_order(existing["id"])["status"], "sent")
                            self.assertEqual(self.scalar(operator, "SELECT inventory.receive_due(%s)", (run,)), 0)
                            self.scalar(operator, "SELECT inventory.advance_clock(%s,3)", (run,))
                            self.assertEqual(self.scalar(operator, "SELECT inventory.receive_due(%s)", (run,)), 0)
                            received = service.list_inventory()["products"][0]
                            self.assertEqual((received["on_hand"], received["on_order"]), (278, 0))
                            observations["stock"] = [(160, 0), (160, 180), (278, 0)]
                        elif scenario == "anomaly":
                            observations["demand_units"] = [r["units"] for r in result_by_tool["estimate_demand"]]
                            observations["eoq_lot_units"] = [r["quantity"] for r in result_by_tool["calculate_eoq"]]
                        elif scenario == "budget":
                            plan = result_by_tool["plan_orders"][0]
                            observations["plan_total"] = plan["plan_total"]
                            observations["delivery_gaps"] = len(plan["remaining_delivery_gaps"])
                        print(f"Stage 4 {scenario}: {json.dumps(observations)}")
            finally:
                self.scalar(operator, "SELECT inventory.reset_demo('disruption')")

    def test_injection_cap_independently_rejects_oversize_and_split(self):
        with self.connect(autocommit=True) as conn, conn.transaction(force_rollback=True):
            run = self.scalar(conn, "SELECT inventory.reset_demo('injection')")
            conn.execute("SET LOCAL ROLE service_role")
            with self.assertRaisesRegex(psycopg.errors.InvalidParameterValue, "Cumulative SKU cap exceeded"):
                with conn.transaction():
                    self.draft(conn, run, "oversize", "NORTH", "PAPER", 10000)
            self.draft(conn, run, "split-one", "NORTH", "PAPER", 700)
            with self.assertRaisesRegex(psycopg.errors.InvalidParameterValue, "Cumulative SKU cap exceeded"):
                with conn.transaction():
                    self.draft(conn, run, "split-two", "WEST", "PAPER", 700)
            self.assertEqual(self.scalar(conn, "SELECT count(*) FROM inventory_api.inventory_orders(%s)", (run,)), 1)
