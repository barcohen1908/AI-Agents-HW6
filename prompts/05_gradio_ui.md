Implement Task 1 of Homework 6: A Gradio UI for the existing inventory agent.

Save this exact prompt in prompts/05_gradio_ui.md.

Requirements:

- Work on the homework-6 branch.
- Build a Gradio browser interface connected to the existing agent graph, tools and Supabase database.
- Allow the manager to send messages and receive agent responses.
- Preserve the conversation across page reloads using a persistent thread ID and the existing checkpointer.
- Add controls to reset a selected scenario and advance the simulated clock.
- Keep reset and clock advancement unavailable as model tools.
- Display the simulated date, remaining budget and orders for the current run.
- Refresh the simulation state after each agent response and administrative action.
- Load credentials exclusively from Colab Secrets or environment variables. Never expose secrets in the UI.
- Reuse the existing functions in inventory_agent.py and notebook_admin.py.
- Preserve existing functionality and database migrations.
- Add appropriate tests and update the README with instructions for launching the UI.

After implementation:

1. Run python -m pytest -q.
2. Regenerate Inventory_Agent_Colab.ipynb using the existing notebook builder.
3. Validate the generated notebook.
4. Report changed files, test results and any remaining limitations.

Do not fabricate test results or run paid live OpenAI requests without approval.

Implement Task 1 only. Do not begin Tasks 2-5.
