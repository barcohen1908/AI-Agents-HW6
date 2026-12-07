"""Run only the notebook's application cells with no repository imports or network."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

for name in ("inventory_tools", "inventory_agent", "inventory_scenarios", "notebook_admin", "checkpoints", "inventory_ui"):
    assert importlib.util.find_spec(name) is None, name

notebook = json.loads(Path("Inventory_Agent_Colab.ipynb").read_text(encoding="utf-8"))
application = ModuleType("inline_inventory_exercise")
sys.modules[application.__name__] = application
code_ids = {"calculations", "service-code", "persistence-code", "operator-code", "graph-code", "scenarios-code", "ui-code"}
for cell in notebook["cells"]:
    if cell["id"] in code_ids:
        exec(compile("".join(cell["source"]), cell["id"], "exec"), vars(application))

RUN = "11111111-1111-4111-8111-111111111111"
ORDER = "22222222-2222-4222-8222-222222222222"


class LocalRPC:
    def __init__(self):
        self.run = RUN
        self.orders = []
        self.writes = []
        self.drop_reply = False

    def rpc(self, name, params):
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=self.respond(name, params)))

    def respond(self, name, params):
        if name == "inventory_snapshot":
            return {"run_id": self.run, "scenario": "disruption", "date": "2026-03-01",
                    "deadline": "2026-03-15", "currency": "USD", "budget": 20000,
                    "reserved": 0, "products": []}
        if name == "inventory_orders":
            return list(self.orders)
        self.writes.append((name, params))
        if name == "inventory_draft":
            order = {"id": ORDER, "supplier": params["p_supplier"], "idempotency_key": params["p_key"],
                     "status": "draft", "merchandise": 500, "order_fee": 0, "shipping": 0, "total": 500}
            self.orders[:] = [order]
            if self.drop_reply:
                raise RuntimeError("simulated lost response")
            return order
        if name == "inventory_send":
            self.orders[0]["status"] = "sent"
            return self.orders[0]
        if name == "inventory_record_decision":
            return ORDER
        raise AssertionError(name)


def tool(name, args, identifier):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": identifier}])


class ScriptedModel:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.inputs = []

    def bind_tools(self, tools):
        assert len(tools) == 14
        assert {"reset_scenario", "advance_clock", "receive_due"}.isdisjoint(t.name for t in tools)
        return self

    def invoke(self, messages):
        self.inputs.append(messages)
        return next(self.responses)


backend = LocalRPC()
service = application.InventoryService(backend)
new_thread = application.new_thread_id
draft = {"supplier": "WEST", "lines": [{"sku": "PAPER", "quantity": 100}],
         "idempotency_key": "disruption:WEST"}
thread = new_thread(RUN)
transcript = []

model = ScriptedModel(
    tool("create_purchase_order", draft, "readonly"), AIMessage(content="Analysis finished."),
    tool("create_purchase_order", draft, "no-read"),
    tool("list_inventory", {}, "initial-read"),
    tool("create_purchase_order", {**draft, "idempotency_key": "split"}, "wrong-key"),
    tool("create_purchase_order", draft, "valid-draft"),
    tool("send_purchase_order", {"order_id": ORDER}, "send"),
    tool("log_decision", {"rationale": "Supplier delay evidence. No exclusions or overrides."}, "audit"),
    AIMessage(content="Simulated order sent."),
)
graph = application.build_inventory_graph(service, model, InMemorySaver())
analysis = application.run_turn(graph, service, thread, "Analyze only", emit=transcript.append)
assert not backend.writes
assert any(isinstance(m, ToolMessage) and "analysis-only" in m.content for m in analysis)
messages = application.run_turn(graph, service, thread, "Please replenish", allow_orders=True, emit=transcript.append)
assert [name for name, args in backend.writes] == ["inventory_draft", "inventory_send", "inventory_record_decision"]
assert [m.content for m in messages if isinstance(m, HumanMessage)] == ["Analyze only", "Please replenish"]
assert any(isinstance(m, ToolMessage) and "before changing an order" in m.content for m in messages)
assert any(isinstance(m, ToolMessage) and "exact scenario:supplier" in m.content for m in messages)
assert any("Tool call valid-draft" in line for line in transcript)
assert any("Tool result valid-draft" in line for line in transcript)
assert any("Agent: Simulated order sent." == line for line in transcript)
restored, pending = application.read_conversation(graph, thread, emit=lambda _: None)
assert restored == messages and not pending

dsn = "postgresql://manager:fake_password@localhost/inventory"
ui = application.InventoryUI(graph, service, dsn, secrets=("fake_key",))
loaded = ui.refresh(thread)
assert loaded[:1] == (thread,)
assert loaded[1] == [
    {"role": "user", "content": "Analyze only"},
    {"role": "assistant", "content": "Analysis finished."},
    {"role": "user", "content": "Please replenish"},
    {"role": "assistant", "content": "Simulated order sent."},
]
assert loaded[2:5] == ("disruption", "2026-03-01", "USD 20000.00")
assert loaded[5][0]["status"] == "sent"
assert len(model.inputs) == 9

demo = application.build_inventory_ui(graph, service, dsn)
assert sum(component["type"] == "browserstate" for component in demo.config["components"]) == 1
assert all(dep["api_visibility"] == "private" for dep in demo.config["dependencies"])

follow_up = ScriptedModel(AIMessage(content="Inventory ready. fake_password"))
ui_graph = application.build_inventory_graph(service, follow_up, InMemorySaver())
ui = application.InventoryUI(ui_graph, service, dsn, secrets=("fake_key",))
fresh = ui.refresh(None)[0]
sent = ui.send(fresh, "Review stock. fake_key", False)
assert sent[1] == [
    {"role": "user", "content": "Review stock. [redacted]"},
    {"role": "assistant", "content": "Inventory ready. [redacted]"},
]
assert ui.refresh(fresh)[1] == sent[1]
assert len(follow_up.inputs) == 1

with patch.object(application, "advance_clock") as advance:
    ui.advance(fresh, 1.5, "2026-03-01")
    advance.assert_not_called()
    advanced_inventory = service.list_inventory() | {"date": "2026-03-04"}
    with patch.object(service, "list_inventory", side_effect=[service.list_inventory(), advanced_inventory]):
        advanced = ui.advance(fresh, 3.0, "2026-03-01")
    advance.assert_called_once_with(RUN, 3, expected_date="2026-03-01", dsn=dsn)
    assert advanced[3] == "2026-03-04"
    assert advanced[1] == sent[1]
    with patch.object(service, "list_inventory", return_value=advanced_inventory):
        stale = ui.advance(fresh, 3.0, "2026-03-01")
    assert "Clock unchanged" in stale[6]
    assert advance.call_count == 1

with patch.object(application, "reset_scenario") as reset:
    ui.reset(fresh, "unknown")
    reset.assert_not_called()
    new_run = "44444444-4444-4444-8444-444444444444"
    reset_inventory = service.list_inventory() | {"run_id": new_run, "scenario": "budget", "orders": []}
    with patch.object(service, "list_inventory", return_value=reset_inventory):
        reset_view = ui.reset(fresh, "budget")
    reset.assert_called_once_with("budget", dsn=dsn)
    assert reset_view[0].split(":")[1] == new_run
    assert reset_view[1] == [] and reset_view[2] == "budget" and reset_view[5] == []

backend.run = "33333333-3333-4333-8333-333333333333"
try:
    application.run_turn(graph, service, thread, "This is an old thread", emit=transcript.append)
except ValueError as error:
    assert "earlier scenario run" in str(error)
else:
    raise AssertionError("Old thread accepted a writeable turn")

backend.drop_reply = True
backend.orders.clear()
reconcile = ScriptedModel(tool("list_inventory", {}, "before"), tool("create_purchase_order", draft, "lost"),
                          tool("list_inventory", {}, "after"), AIMessage(content="Draft found after recheck."))
graph = application.build_inventory_graph(service, reconcile, InMemorySaver())
messages = application.run_turn(graph, service, new_thread(backend.run), "Replenish",
                                allow_orders=True, emit=transcript.append)
assert any(isinstance(m, ToolMessage) and "Write outcome unconfirmed" in m.content for m in messages)
assert any(isinstance(m, ToolMessage) and m.tool_call_id == "after" and ORDER in m.content for m in messages)
print("Inline graph checks passed")
