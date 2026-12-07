סImplement Task 2 of Homework 6: Sales continue over time.

Save this exact prompt in prompts/06_continuous_sales.md.

Work on the homework-6 branch and preserve Task 1 functionality.

Requirements:

- Extend the existing clock advancement mechanism so daily sales follow the original seed's base amounts and weekday factors.
- Create a new SQL migration using the next available migration number. Do not edit existing migrations.
- Moving the clock from day A to day B processes sales for days A through B-1.
- Deliveries due on a given day must arrive before that day's sales.
- Record actual sales and unmet demand separately.
- Stock must never become negative.
- Sales must continue after March 15.
- Prevent duplicate sales and receipts when clock advancement is repeated.
- Ensure scenario reset restores the original simulation state, including clearing generated sales and unmet demand.
- Ensure estimate_demand uses the rolling 90-day history, including newly generated sales.
- Keep clock advancement and scenario reset outside the model's tools.
- Preserve the existing Gradio UI functionality.

Required acceptance tests:

- Moving from March 1 to March 8 without orders produces daily paper demand of 20, 22, 20, 20, 22, 24 and 12 units, totaling 140, leaving 20 units in stock.
- Moving to March 10 sells the remaining 20 units on March 8 and records 22 units of unmet demand on March 9.
- Deliveries can be sold on their arrival day.
- Sales continue beyond March 15.
- Demand estimation on March 10 includes the new sales within the preceding 90 days.

Update earlier tests and demonstrations that assume clock advancement does not generate sales. Document which tests changed and why in scenarios.md.

After implementation:

1. Run python -m pytest -q.
2. Regenerate Inventory_Agent_Colab.ipynb.
3. Validate the generated notebook.
4. Report changed files, migration details, test results and limitations.

Use a separate disposable database for integration tests. Never run destructive tests against the existing Supabase project.

Do not apply migrations to the live Supabase project, expose credentials, fabricate results or run paid OpenAI requests without approval.

Implement Task 2 only. Do not begin Tasks 3-5.
