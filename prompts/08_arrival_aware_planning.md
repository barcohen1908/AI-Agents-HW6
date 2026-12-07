Implement Task 4 of Homework 6: Orders count from the day they arrive.

Save this exact prompt in prompts/08_arrival_aware_planning.md.

Work on the homework-6 branch and preserve Tasks 1-3.

Requirements:

- Update reorder_point and plan_orders in inventory_tools.py so sent purchase orders contribute to available stock only from their expected arrival dates.
- Reuse the existing project_stockout logic where appropriate.
- Account for daily demand and delivery timing when evaluating stock shortages and deadline coverage.
- Do not allow late deliveries to hide earlier stock shortages.
- Orders arriving after the planning deadline must not count toward coverage before that deadline.
- Report any unavoidable shortages before a new delivery can arrive.
- Preserve existing budget, quantity, MOQ, pack size, supplier and pricing constraints.
- Keep calculations deterministic and preserve existing behavior when there are no outstanding orders.
- Do not claim that the planning heuristic guarantees a global optimum.
- If database changes are necessary, create a new migration without modifying earlier migrations.

Required acceptance tests from the assignment:

1. Paper with 80 reams on hand and a sent order of 200 reams arriving on March 12:
   - Paper runs out on March 5.
   - reorder_point with a 3-day lead time must report that paper is below its reorder point.
2. Paper with 160 reams on hand, a sent order of 200 reams arriving on March 12, and $300 of remaining budget:
   - plan_orders must warn that the proposed quantity covers less than the deadline needs.
3. The same warning must appear when the outstanding order arrives after March 15.
4. With no outstanding orders, the disruption scenario with North's reported delay must still propose 520 reams from West at a total cost of $2,937.
5. All earlier tests must continue to pass.

After implementation:

- Run python -m pytest -q using a separate disposable PostgreSQL database for integration tests.
- Regenerate Inventory_Agent_Colab.ipynb.
- Validate the generated notebook.
- Update README.md and scenarios.md with relevant implementation decisions and actual test results.
- Report changed files, acceptance test results and remaining limitations.

Do not expose credentials, fabricate test results, apply migrations to live Supabase or run paid OpenAI requests without approval.

Implement Task 4 only. Do not begin Task 5.
