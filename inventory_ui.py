"""Gradio interface for one manager and one shared inventory simulation."""

from contextlib import ExitStack

import gradio as gr
from langchain_core.messages import AIMessage, HumanMessage
from psycopg.conninfo import conninfo_to_dict

from checkpoints import open_checkpointer  # notebook-inline
from inventory_agent import build_inventory_graph, create_inventory_model, validate_pooler_secrets  # notebook-inline
from inventory_agent import new_thread_id, read_conversation, run_turn, thread_config  # notebook-inline
from inventory_scenarios import SCENARIOS  # notebook-inline
from inventory_tools import InventoryService, _config_value  # notebook-inline
from notebook_admin import advance_clock, reset_scenario  # notebook-inline


class InventoryUI:
    def __init__(self, graph, service, database_uri, *, secrets=()):
        self.graph = graph
        self.service = service
        self.database_uri = database_uri
        password = conninfo_to_dict(database_uri).get("password")
        self.secrets = sorted(filter(None, {database_uri, password, *secrets}), key=len, reverse=True)

    def redact(self, value):
        if isinstance(value, dict):
            return {self.redact(key): self.redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, str):
            for secret in self.secrets:
                value = value.replace(secret, "[redacted]")
        return value

    @staticmethod
    def belongs_to_run(thread_id, run_id):
        if not isinstance(thread_id, str):
            return False
        try:
            thread_config(thread_id)
        except ValueError:
            return False
        return thread_id.split(":")[1] == str(run_id)

    def refresh(self, thread_id, status=""):
        try:
            inventory = self.service.list_inventory()
        except Exception:
            return thread_id, gr.skip(), "", "", "", [], status + " Could not refresh the simulation."
        if not self.belongs_to_run(thread_id, inventory["run_id"]):
            if thread_id:
                status += " The active run changed. Started a new conversation."
            thread_id = new_thread_id(inventory["run_id"])

        try:
            messages, pending = read_conversation(self.graph, thread_id, emit=lambda _: None)
            chat = self.redact([
                {"role": "user" if isinstance(message, HumanMessage) else "assistant", "content": message.text}
                for message in messages if isinstance(message, (HumanMessage, AIMessage)) and message.text
            ])
            if pending:
                status += " A turn is incomplete. Review the current orders before taking further action."
        except Exception:
            chat = []
            status += " Could not load the stored conversation. Refresh to try again."

        return (
            thread_id, chat, self.redact(inventory["scenario"]), self.redact(inventory["date"]),
            self.redact(f'{inventory["currency"]} {inventory["budget_remaining"]}'),
            self.redact(inventory["orders"]), status.strip(),
        )

    def send(self, thread_id, prompt, allow_orders):
        if not isinstance(prompt, str) or not prompt.strip():
            return (*self.refresh(thread_id, "Enter a message."), gr.skip(), gr.skip())
        try:
            messages = run_turn(self.graph, self.service, thread_id, self.redact(prompt),
                                allow_orders=allow_orders, emit=lambda _: None)
        except Exception:
            status = "Message outcome unconfirmed. Review the conversation and orders before retrying."
            return (*self.refresh(thread_id, status), gr.skip(), False)
        has_reply = messages and isinstance(messages[-1], AIMessage) and messages[-1].text
        status = "" if has_reply else "The agent returned no text response."
        return (*self.refresh(thread_id, status), "", False)

    def reset(self, thread_id, scenario):
        if not isinstance(scenario, str) or scenario not in SCENARIOS:
            return self.refresh(thread_id, "Choose a scenario to reset.")
        try:
            reset_scenario(scenario, dsn=self.database_uri)
        except Exception:
            return self.refresh(thread_id, "Reset outcome unconfirmed. Check the active run before retrying.")
        return self.refresh(None, "Scenario reset. Started a new conversation.")

    def advance(self, thread_id, days, expected_date):
        if type(days) not in (int, float) or not 1 <= days <= 365 or days != int(days):
            return self.refresh(thread_id, "Enter 1 to 365 whole days.")
        try:
            current = self.service.list_inventory()
            if not self.belongs_to_run(thread_id, current["run_id"]) or current["date"] != expected_date:
                return self.refresh(thread_id, "Clock unchanged. Review the active run before advancing.")
            advance_clock(current["run_id"], int(days), expected_date=expected_date, dsn=self.database_uri)
        except Exception:
            return self.refresh(thread_id, "Clock outcome unconfirmed. Check the date before retrying.")
        return self.refresh(thread_id, "Clock advanced.")


def build_inventory_ui(graph, service, database_uri, *, secrets=()):
    ui = InventoryUI(graph, service, database_uri, secrets=secrets)
    with gr.Blocks(title="Inventory agent", analytics_enabled=False) as demo:
        thread = gr.BrowserState(None, storage_key="inventory_agent_thread")
        gr.Markdown("# Inventory agent")
        with gr.Row():
            with gr.Column(scale=3):
                chat = gr.Chatbot(label="Conversation", buttons=["copy"], render_markdown=False)
                prompt = gr.Textbox(label="Message", lines=2)
                allow_orders = gr.Checkbox(label="Allow simulated order writes for this message")
                send = gr.Button("Send", variant="primary")
            with gr.Column(scale=2):
                scenario = gr.Textbox(label="Active scenario", interactive=False)
                date = gr.Textbox(label="Simulated date", interactive=False)
                budget = gr.Textbox(label="Remaining budget", interactive=False)
                orders = gr.JSON(label="Orders for the active run, including cancellations")
                refresh = gr.Button("Refresh")
                with gr.Accordion("Simulation controls", open=False):
                    choice = gr.Dropdown(list(SCENARIOS), label="Scenario to reset")
                    gr.Markdown("Reset replaces the current run and removes its orders.")
                    reset = gr.Button("Reset scenario", variant="stop")
                    days = gr.Number(value=1, label="Days to advance", minimum=1, maximum=365)
                    advance = gr.Button("Advance clock")
        status = gr.Textbox(label="Status", interactive=False)
        outputs = [thread, chat, scenario, date, budget, orders, status]
        event = {"concurrency_id": "inventory", "concurrency_limit": 1, "api_visibility": "private"}
        demo.load(ui.refresh, thread, outputs, **event)
        refresh.click(ui.refresh, thread, outputs, **event)
        gr.on([send.click, prompt.submit], ui.send, [thread, prompt, allow_orders],
              [*outputs, prompt, allow_orders], **event)
        reset.click(ui.reset, [thread, choice], outputs, **event)
        advance.click(ui.advance, [thread, days, date], outputs, **event)
    return demo


def launch_inventory_ui(demo, *, colab_password=None):
    colab = colab_password is not None
    auth = ("manager", colab_password) if colab else None
    demo.queue().launch(server_name="127.0.0.1", share=colab, inline=False, auth=auth,
                        show_error=False, run_history=False, footer_links=[],
                        prevent_thread_lock=colab)


def main():
    url = _config_value("SUPABASE_URL")
    key = _config_value("SUPABASE_KEY")
    database_uri = _config_value("SUPABASE_DB_URI")
    openai_key = _config_value("OPENAI_API_KEY")
    model_name = _config_value("OPENAI_MODEL")
    validate_pooler_secrets(url, database_uri)
    with ExitStack() as connections:
        service = InventoryService.from_config(url, key)
        connections.callback(service.close)
        saver = connections.enter_context(open_checkpointer(database_uri))
        try:
            model = create_inventory_model(openai_key, model_name)
        except Exception:
            raise RuntimeError("Could not configure the OpenAI model. Check OPENAI_MODEL and OPENAI_API_KEY.") from None
        connections.callback(model.root_client.close)
        graph = build_inventory_graph(service, model, saver)
        launch_inventory_ui(build_inventory_ui(graph, service, database_uri, secrets=(key, openai_key)))


if __name__ == "__main__":  # notebook-inline
    main()  # notebook-inline
