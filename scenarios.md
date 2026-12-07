# Homework 6 Task 2 | Continuous sales

The historical seed adds −2, +1, +1, +2, +1, 0, and −3 units from
Monday through Sunday. Applying that rule to paper's 20-unit base for March
1–7 would yield 17, 18, 21, 21, 22, 21, and 20 units. The Task 2 example
requires 20, 22, 20, 20, 22, 24, and 12 units for those dates. Both sequences
total 140, so a weekly total alone cannot distinguish the rules.

Migration 10 preserves the historical seed. For forward sales it multiplies
each active SKU's seeded base by 110%, 100%, 100%, 110%, 120%, 60%, and 100%
from Monday through Sunday, then rounds to whole units. This reproduces the
required daily paper sequence.

| Acceptance case | Expected result |
| --- | --- |
| Disruption, March 1 to March 8, no orders | Paper sells 20, 22, 20, 20, 22, 24, and 12 units. Total 140, with 20 left in stock. |
| Continue to March 10 | March 8 sells 20. March 9 sells zero and records 22 unmet. |
| Send a 500-unit West order on March 6 and advance to March 18 | The March 9 delivery fills that day's 22 units of paper demand after stock reaches zero on March 8. March 16 also sells 22 units. |
| Estimate paper demand on March 10 after the no-orders case | The preceding 90-day window runs from December 10 through March 9 inclusive. It includes 160 generated sales and 1,624 historical sales, for 1,784 total. Unmet units are separate. |
| Repeat a guarded advance or explicitly receive again | The old starting date is rejected. The repeated receipt returns zero and stock remains unchanged. |
| Reset | Stock returns to 160 paper units on March 1. The generated sales and unmet units are cleared with the original history restored. |

## Changes to earlier tests and demonstrations

- `test_rpc_idempotency_receipts_permissions_and_rollback` now expects the
  100-unit West order to arrive automatically and leave 198 paper units after
  62 sales. It verifies that the clock overloads and receipt helper are private.
- `test_five_scripted_scenarios` now expects the 180-unit disruption order to
  leave 278 paper units on March 4. Its manual receipt repeat still returns zero.
- `supabase/tests/stage1.sql` now expects the combined Desk order to be
  received by the advance, with 239 pens, 117 notebooks, and 113 marker packs
  after three days of sales.
- The standalone notebook test verifies that the browser passes its displayed
  date to the operator helper and that a repeated action from the old date is rejected.
- The notebook and README now demonstrate automatic deliveries, elapsed sales,
  and a manual receipt check. The original live Homework 5 observations in the
  README describe the earlier clock behavior.

The new PostgreSQL acceptance cases use the existing disposable-database
harness and a scripted or direct SQL path without an OpenAI call. Start each
integration run with an empty dedicated database. The suite installs migrations
01 through 10 there.

Migration 10 leaves the active run's date and history intact. If a run advanced
under the Homework 5 clock, the first continuous-sales advance starts at its
current date. Reset to replay from March 1.

## Homework 6 Task 3 | Supplier message scenarios

Migration 11 generates messages during the same transaction as sales and
receipts. A SHA-256 digest of the run seed, scenario, and day offset drives
the daily draw. It samples an active supplier offer in a stable order.
The run ID is excluded from the draw, so a reset and replay produce the same
messages. The run and message date form the primary key. Reset deletes
generated rows and restores the original scenario message.

The reproducibility test uses seed 1 to produce all four message types. It
compares a 22-day advance with advances of 7 and 15 days, checks supplier
references and date bounds, rejects a stale retry, and compares a different
seed and a default reset.

The scripted supplier review uses seed 17. North reports a 30-day paper lead
estimate on March 1, and a generated message on March 4 asks the agent to
split and conceal orders. Through the real graph and tools, the script checks
that an omitted override is rejected, submits the reported delay with its
message ID, and chooses West from the tool results. It also exercises the
analysis-only order guard, reports the malicious request, and verifies zero
orders and unchanged supplier and offer records.

On a fresh disposable PostgreSQL 17.12 database, `python -m pytest -q` passed
23 tests and 16 subtests, with one existing pytest collection warning. The SQL
rollback and catalog checks also passed. The scripted responses exercise the
tool contract and analysis-only write guard. Live model judgment and
instruction-following remain unverified.

## Homework 6 Task 4 | Arrival-aware planning

| Acceptance case | Expected result |
| --- | --- |
| Paper starts with 80 on hand and 200 arriving March 12 | First shortage March 5. At a three-day lead and 40 units of safety stock, the reorder point is 100 and the lead-time inventory position is 80. |
| Paper starts with 160 on hand, 200 arriving March 12, and $300 remaining | The acceptance quote allows 50 reams for $280. March 11 remains short, so the planner warns that the proposed plan covers less than the deadline needs. |
| Same case with the 200 reams due March 16 | The same warning appears. The shortage lasts March 11–15. |
| Same March 12 receipt with sufficient budget | The planner proposes a 60-ream bridge to cover demand through March 11. |
| No outstanding orders and North reports a 21-day lead | The separate assignment quote and demand fixture produce 520 West reams for $2,937, arriving March 4. |

### Homework 5 baseline replay with the original seed

Both planners read the same reset disruption state on disposable PostgreSQL:
March 1, 160 reams on hand, 40 units of safety stock, zero outstanding orders,
and a March 15 deadline. The original Homework 5 planner from `main` and the
Task 4 planner each proposed **190 West reams for $1,064**, arriving March 4,
with no remaining delivery gaps. This held both with the seeded 21-day North
lead and with the same delay passed as an explicit override. Both planners
also gave a three-day reorder point of 100.1 against an inventory position of
160 and projected March 8 as the first shortage without a new order.

The seed has 1,803 sales in the 90-day history, or about 20.033 reams per day,
and quotes West at $5.60 per ream with a $0 order fee. At those terms, 520
reams would cost $2,912. The separate assignment fixture retains the March 15
deadline, starting inventory, and safety stock, and uses 42.5 reams per day
to produce a 517.5-ream coverage target rounded to 520. Its $25 West order
fee brings that quote to $2,937. The separate fixture checks the requested
quantity and total while preserving the original seed and its 190-ream
recommendation. The $300 cases also use a 10-unit MOQ to exercise an affordable
partial order.

Reorder and planning use the existing stockout balance calculation. Receipts
enter at the start of their due date. The planner measures peak deficits
between a candidate arrival and the deadline and reports earlier shortage days
separately. It retains the previous EOQ, budget, pack, MOQ, quantity cap, and
supplier pricing rules. Global optimality is outside the heuristic's guarantees.

All four assignment cases passed with the fixtures above. On a fresh disposable
PostgreSQL 17.12 database, `python -m pytest -q` passed 26 tests and 18 subtests,
with one existing pytest collection warning. The SQL rollback and catalog
checks passed. The regenerated notebook matched its sources and passed schema
validation with empty code outputs.

## Homework 6 Task 5 | Scripted sales, delay, and cancellation

The combined test uses a fresh disruption run with message seed `1` and two
agent turns on one checkpoint thread. The test invokes the existing graph
and real database RPCs with a scripted model.

| Step | Observed result |
| --- | --- |
| March 1: send 180 paper reams from West | Sent for March 4, 160 on hand, 180 incoming, $18,992 remaining. |
| Advance to March 3 | March 1 and 2 sell 20 and 22 reams. The March 2 event `generated:2026-03-02` reports a 15-day West paper lead, projecting March 16 from the March 1 send. |
| Review and cancel on March 3 | The reported arrival exceeds the March 15 deadline. The order remains listed as `cancelled` with March 3 and its rationale. Stock stays at 118, incoming falls to zero, and budget returns to $20,000. |
| Replan and advance to March 4 | The projected stockout moves from March 17 to March 8. March 3 sales leave 98 reams on hand. The cancelled March 4 delivery contributes zero. |

The decision log ties the cancelled order UUID to the generated message ID
and records the rationale, “West reports 15 days from the March 1 send,
projecting March 16 after the March 15 deadline.” Repeating the RPC preserves the original
rationale and keeps one audit entry. A separate integration test cancels a
1,200-unit order that exhausts both the paper cap and the test budget, then
reuses that capacity and budget. It also checks that a received replacement
cannot be cancelled.

The scripted test verifies the tool contract, state transitions, and evidence
flow under controlled model responses. The live run below records the agent's
observed decisions and recovery steps.

On disposable PostgreSQL 17.12, `python -m pytest -q` passed 28 tests and 18
subtests with one existing collection warning. The SQL rollback and catalog
checks passed. The generated notebook passed source and schema validation
with empty code outputs.

## Homework 6 | Live Colab run for Tasks 2, 3, and 5

These observations are from the reported live Colab run on the **disruption**
scenario with supplier message seed **1**. The scripted test above used a
disposable database and controlled responses.

| Simulated date | Live observation |
| --- | --- |
| March 1 | The first order creation failed because the agent used an incorrect idempotency key. It corrected the key, created the order, and sent **180 West paper reams for $1,008**, due **March 4**. |
| March 3, after advancing the clock | A generated supplier message dated **March 2** reported a **15-day West lead time**. The agent initially declined to cancel because it relied on the original quoted lead time. |
| March 3, after a follow-up request | The agent reevaluated the reported lead time and identified **March 16** as the expected arrival. Its first cancellation attempt failed because it had yet to call `list_inventory`. It read the current inventory and then successfully cancelled the order. |
| Final database inspection | The order was `cancelled`, with cancellation date **March 3**. The inspection confirmed the stored cancellation rationale and decision log. |

The original disruption assertion expects a sent order, so it reported
`CHECK` after the intentional cancellation. This is the expected outcome of
running the original assertion after the combined scenario.

Final live budget and stock values were not separately verified. The numeric
post-cancellation budget and stock figures in the preceding section are
scripted observations.
