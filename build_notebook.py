"""Generate the standalone Colab notebook from the local application sources."""

import argparse
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NOTEBOOK = ROOT / "Inventory_Agent_Colab.ipynb"
LOCAL_MODULES = {"inventory_tools", "inventory_agent", "inventory_scenarios", "checkpoints", "notebook_admin", "inventory_ui"}


def inline(filename):
    return "".join(line for line in (ROOT / filename).read_text(encoding="utf-8").splitlines(keepends=True)
                   if not line.rstrip().endswith("# notebook-inline"))


def notebook():
    cells = []

    def markdown(cell_id, source):
        cells.append({"id": cell_id, "cell_type": "markdown", "metadata": {},
                      "source": source.strip().splitlines(keepends=True)})

    def code(cell_id, source):
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in LOCAL_MODULES:
                raise ValueError(f"Repository import in {cell_id}: {node.module}")
            if isinstance(node, ast.Import) and any(alias.name in LOCAL_MODULES for alias in node.names):
                raise ValueError(f"Repository import in {cell_id}")
        cells.append({"id": cell_id, "cell_type": "code", "metadata": {}, "execution_count": None,
                      "outputs": [], "source": source.strip().splitlines(keepends=True)})

    markdown("intro", """
# Homework 5 | Inventory agent

Run the setup and application cells first. The exercise uses the Stage 1–3 migrations
in your selected Supabase project and a Python 3.12 runtime. All purchasing and delivery
are simulated. The agent uses OpenAI and your Supabase project. The optional browser
interface in Colab also uses a password-protected Gradio share link.

The Supabase client targets the dedicated `inventory_api` schema. The project's
Data API must expose that schema alone. Homework 6 features use migrations
10 through 12.

Grant this notebook access to these Colab Secrets: `OPENAI_API_KEY`, `OPENAI_MODEL`,
`SUPABASE_URL`, `SUPABASE_KEY`, and `SUPABASE_DB_URI`. Use your project's service-role
API key and SSL session-pooler database URI on port 5432. Add `sslmode=require` or
stronger to the URI. The database identity needs access to the checkpoint tables
and, for the separate operator cells, permission to call the private demo functions.
Choose an OpenAI model available to your account that supports Responses function
calling. The capability probe is a small live model call.

The action cells are opt-in. Use one notebook per project at a time. Reset the demo
before each scenario and keep its printed thread
ID if you want to continue after restarting the runtime.
""")
    pins = [line for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")]
    code("install", "import subprocess\nimport sys\n\nPINNED_PACKAGES = "
         + json.dumps(pins, indent=4)
         + '\nsubprocess.run([sys.executable, "-m", "pip", "install", "-q", *PINNED_PACKAGES], check=True)\n')

    tools_code = inline("inventory_tools.py")
    calculations, service_code = tools_code.split("\nclass InventoryService:", 1)
    markdown("calculations-title", "## Deterministic calculations and input schemas")
    code("calculations", calculations)
    markdown("service-title", "## Supabase service and 14 typed tools")
    code("service-code", "class InventoryService:" + service_code)
    markdown("persistence-title", "## Checkpoint connection and private operator helpers")
    code("persistence-code", inline("checkpoints.py"))
    code("operator-code", inline("notebook_admin.py"))
    markdown("graph-title", "## Agent instructions, graph and turn policy")
    code("graph-code", inline("inventory_agent.py"))
    markdown("scenarios-title", "## Scenario prompts and acceptance checks")
    code("scenarios-code", inline("inventory_scenarios.py"))
    markdown("ui-title", "## Gradio manager interface")
    code("ui-code", inline("inventory_ui.py"))

    markdown("connect-title", """
## Open the graph session

This cell validates the settings, checks the existing checkpoint schema, and probes
the configured model. Keep these connections open while you work. The graph records
assistant messages and tool results in PostgreSQL.
""")
    code("connect", """
from contextlib import ExitStack
from google.colab import userdata


def colab_secret(name):
    try:
        value = userdata.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError
        return value.strip()
    except Exception:
        raise RuntimeError(f"Set {name} in Colab Secrets and grant this notebook access.") from None


if globals().get("connections") is not None:
    if globals().get("inventory_demo") is not None:
        inventory_demo.close()
        inventory_demo = None
    connections.close()
connections = None
supabase_url = colab_secret("SUPABASE_URL")
supabase_key = colab_secret("SUPABASE_KEY")
database_uri = colab_secret("SUPABASE_DB_URI")
openai_key = colab_secret("OPENAI_API_KEY")
model_name = colab_secret("OPENAI_MODEL")
emit = safe_output(supabase_key, database_uri, openai_key)
validate_pooler_secrets(supabase_url, database_uri)
with ExitStack() as opening:
    service = InventoryService.from_config(supabase_url, supabase_key)
    opening.callback(service.close)
    service.list_inventory()
    saver = opening.enter_context(open_checkpointer(database_uri))
    model = create_validated_model(openai_key, model_name, service)
    opening.callback(model.root_client.close)
    graph = build_inventory_graph(service, model, saver)
    connections = opening.pop_all()

emit("Supabase, checkpoint version, and OpenAI tool calling verified.")
""")
    markdown("ui-launch-title", """
## Launch the Homework 6 browser interface

After opening the graph session, grant this notebook access to an
`INVENTORY_UI_PASSWORD` Colab Secret. Run the cell below and open the Gradio link.
Sign in as `manager`. Keep the link and password private. Reloading that link
restores the current conversation while the Gradio server is running.
""")
    code("ui-launch", """
if globals().get("inventory_demo") is not None:
    inventory_demo.close()
ui_password = _config_value("INVENTORY_UI_PASSWORD")
inventory_demo = build_inventory_ui(
    graph, service, database_uri, secrets=(supabase_key, openai_key, ui_password)
)
launch_inventory_ui(inventory_demo, colab_password=ui_password)
""")
    markdown("reset-title", """
## Reset one scenario

Set `RESET_DEMO = True` to reset the selected Homework 5 fixtures. The reset removes
the demo's current orders and changes its run UUID. This cell generates a unique
thread ID. Set `SUPPLIER_MESSAGE_SEED` to an integer to replay a given message
sequence with migration 11. Leave it unset to use the default seed.
Skip reset when reopening an existing conversation.
""")
    code("reset", """
SCENARIO = "disruption"  # disruption, anomaly, consolidation, budget, or injection
SUPPLIER_MESSAGE_SEED = None
RESET_DEMO = False

if RESET_DEMO:
    RESET_DEMO = False
    run_id = str(reset_scenario(SCENARIO, supplier_message_seed=SUPPLIER_MESSAGE_SEED, dsn=database_uri))
    thread_id = new_thread_id(run_id)
    fresh_scenario_thread = thread_id
    reset_baseline = service.list_inventory()
    north_before = north_paper_master_lead(dsn=database_uri) if SCENARIO == "disruption" else None
    emit(f"Scenario {SCENARIO} reset. Save this thread ID: {thread_id}")
""")
    markdown("run-title", "## Run the selected scenario and trace the turn")
    code("run", """
RUN_SCENARIO = False

if RUN_SCENARIO:
    RUN_SCENARIO = False
    allow_orders, scenario_prompt = SCENARIOS[SCENARIO]
    if service.list_inventory()["scenario"] != SCENARIO:
        raise ValueError("Select the active scenario or reset it explicitly first.")
    prior_messages, pending = read_conversation(graph, thread_id, emit=lambda _: None)
    if prior_messages or pending or thread_id != globals().get("fresh_scenario_thread"):
        raise ValueError("Reset the demo and use a fresh thread for a scenario. Use the follow-up cell to continue.")
    try:
        messages = run_turn(graph, service, thread_id, scenario_prompt, allow_orders=allow_orders, emit=emit)
    except TurnUnconfirmed as error:
        emit(str(error))
""")
    markdown("outcome-title", """
## Inspect the outcome

This cell reads the stored trace and current orders without making a model call. Use
it after a timeout or interrupted turn before considering another write. A draft or
send may have committed even if its tool response was lost.
""")
    code("outcomes", """
CHECK_OUTCOMES = False

if CHECK_OUTCOMES:
    CHECK_OUTCOMES = False
    messages, pending = read_conversation(graph, thread_id, emit=emit)
    inventory = service.list_inventory()
    emit(json.dumps(inventory["orders"], indent=2))
    emit(f"Pending graph nodes: {list(pending)}")
    if messages and not pending and thread_id.split(":")[1] == inventory["run_id"]:
        before = globals().get("north_before")
        leads = ((before, north_paper_master_lead(dsn=database_uri))
                 if before is not None and inventory["scenario"] == "disruption" else None)
        for label, passed in check_scenario(service, inventory["scenario"], messages, north_master_leads=leads).items():
            emit(f"{'PASS' if passed else 'CHECK'} | {label}")
        emit(f"Discussion: {DISCUSSION[inventory['scenario']]}")
""")
    markdown("resume-title", """
## Reopen a thread after a runtime restart

Rerun setup through **Open the graph session**, then paste the printed thread ID
here. Skip the reset cell. The previous messages should appear without a new model
call. A thread from a prior scenario run is still readable. New turns require the
current run.
""")
    code("reopen", """
SAVED_THREAD_ID = ""

if SAVED_THREAD_ID.strip():
    thread_id = SAVED_THREAD_ID.strip()
    messages, pending = read_conversation(graph, thread_id, emit=emit)
    emit(f"{len(messages)} stored messages; pending nodes: {list(pending)}")
    if not messages:
        emit("No messages were found for this thread ID.")
""")
    markdown("followup-title", "## Follow up in the same thread")
    code("followup", """
FOLLOW_UP = ""
FOLLOW_UP_REQUESTS_REPLENISHMENT = False

if FOLLOW_UP.strip():
    follow_up, FOLLOW_UP = FOLLOW_UP, ""
    try:
        messages = run_turn(graph, service, thread_id, follow_up,
                            allow_orders=FOLLOW_UP_REQUESTS_REPLENISHMENT, emit=emit)
    except TurnUnconfirmed as error:
        emit(str(error))
""")
    markdown("clock-title", """
## Advance the clock and simulate sales

Migration 10 is required. Each elapsed day receives due orders before processing
sales. The destination day opens with its deliveries and its sales are still pending.
If a clock result is unconfirmed, inspect the date before running the cell again.
For the disruption demonstration, a sent West order of 180 paper units and a
three-day advance produce 278 on hand and zero on order after 62 units sold.
The manual receipt cell below can reconcile overdue orders. After a successful
advance it should return zero and leave stock unchanged.
""")
    code("clock", """
ADVANCE_DAYS = 0

if ADVANCE_DAYS:
    days, ADVANCE_DAYS = ADVANCE_DAYS, 0
    before = service.list_inventory()
    new_date = advance_clock(before["run_id"], days, expected_date=before["date"], dsn=database_uri)
    emit(f"Simulated clock is now {new_date}.")
""")
    code("receive", """
RECEIVE_ORDERS = False

if RECEIVE_ORDERS:
    RECEIVE_ORDERS = False
    before_receipt = service.list_inventory()
    current_run = before_receipt["run_id"]
    received = receive_due(current_run, dsn=database_uri)
    after_receipt = service.list_inventory()
    emit(f"Orders received: {received}")
    old_stock = {p["sku"]: (p["on_hand"], p["on_order"]) for p in before_receipt["products"]}
    for product in after_receipt["products"]:
        before = old_stock[product["sku"]]
        after = (product["on_hand"], product["on_order"])
        if before != after:
            emit(f"{product['sku']} (on hand, on order): {before} → {after}")
""")
    markdown("close-title", "## Close connections")
    code("close", """
CLOSE_CONNECTIONS = False

if CLOSE_CONNECTIONS and connections is not None:
    CLOSE_CONNECTIONS = False
    if globals().get("inventory_demo") is not None:
        inventory_demo.close()
        inventory_demo = None
    connections.close()
    connections = None
    emit("Connections closed. Your thread remains in PostgreSQL.")
""")
    return {
        "nbformat": 4, "nbformat_minor": 5,
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                     "language_info": {"name": "python", "version": "3.12"},
                     "colab": {"name": NOTEBOOK.name, "provenance": []}},
        "cells": cells,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = json.dumps(notebook(), ensure_ascii=False, indent=1) + "\n"
    if args.check:
        if not NOTEBOOK.exists() or NOTEBOOK.read_text(encoding="utf-8") != rendered:
            raise SystemExit("The notebook differs from the generated source.")
        print("Notebook matches source. All code cells parsed.")
    else:
        NOTEBOOK.write_text(rendered, encoding="utf-8")
