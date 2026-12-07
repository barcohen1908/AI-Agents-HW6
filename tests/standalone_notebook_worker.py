"""Run only the notebook's application cells with no repository imports or network."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

for name in ("inventory_tools", "inventory_agent", "inventory_scenarios", "notebook_admin", "checkpoints"):
    assert importlib.util.find_spec(name) is None, name

notebook = json.loads(Path("Inventory_Agent_Colab.ipynb").read_text(encoding="utf-8"))
application = ModuleType("inline_inventory_exercise")
sys.modules[application.__name__] = application
code_ids = {"calculations", "service-code", "persistence-code", "operator-code", "graph-code", "scenarios-code"}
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
        assert len(tools) == 13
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
assert any(isinstance(m, ToolMessage) and "before placing" in m.content for m in messages)
assert any(isinstance(m, ToolMessage) and "exact scenario:supplier" in m.content for m in messages)
assert any("Tool call valid-draft" in line for line in transcript)
assert any("Tool result valid-draft" in line for line in transcript)
assert any("Agent: Simulated order sent." == line for line in transcript)
restored, pending = application.read_conversation(graph, thread, emit=lambda _: None)
assert restored == messages and not pending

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
