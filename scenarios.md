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
