-- Any assertion failure aborts the DO transaction. The success sentinel also
-- rolls back the enclosing subtransaction, restoring the original demo run.
DO $test$
DECLARE
  run uuid;
  initial_run uuid := (SELECT run_id FROM inventory.demo_state);
  cart jsonb := '[{"sku":"PENS","quantity":100},{"sku":"NOTEBOOKS","quantity":100},{"sku":"MARKERS","quantity":100}]';
  draft jsonb;
  sent jsonb;
  order_id uuid;
  separate_total numeric;
  item text;
  invalid record;
  snapshot jsonb;
BEGIN
  BEGIN
    SET LOCAL ROLE service_role;
    INSERT INTO inventory_checkpoints.checkpoints (thread_id,checkpoint_id,checkpoint)
      VALUES ('stage1-rollback-test','first','{"channel_versions":{"messages":"1"}}');
    INSERT INTO inventory_checkpoints.checkpoint_blobs (thread_id,channel,version,type,blob)
      VALUES ('stage1-rollback-test','messages','1','empty',NULL);
    INSERT INTO inventory_checkpoints.checkpoint_writes (thread_id,checkpoint_id,task_id,idx,channel,type,blob)
      VALUES ('stage1-rollback-test','first','task',0,'messages','bytes',decode('01','hex'));
    IF (SELECT max(v) FROM inventory_checkpoints.checkpoint_migrations) <> 9
       OR NOT EXISTS (SELECT FROM inventory_checkpoints.checkpoint_writes
         WHERE thread_id = 'stage1-rollback-test' AND task_path = '') THEN
      RAISE EXCEPTION 'Checkpoint schema or service-role access mismatch';
    END IF;
    RESET ROLE;
    run := inventory.reset_demo('consolidation');
    IF run = initial_run THEN RAISE EXCEPTION 'Reset reused run UUID'; END IF;
    SET LOCAL ROLE service_role;
    IF (SELECT count(*) FROM public.inventory_offers(run)) <> 6
       OR jsonb_array_length(public.inventory_snapshot()->'products') <> 3 THEN
      RAISE EXCEPTION 'Consolidation scenario scope is incorrect';
    END IF;
    draft := public.inventory_draft(run,'combined','DESK',cart);
    order_id := (draft->>'id')::uuid;
    IF (draft->>'total')::numeric <> 620 OR public.inventory_draft(run,'combined','DESK',
      jsonb_build_array(cart->2,cart->1,cart->0)) IS DISTINCT FROM draft THEN
      RAISE EXCEPTION 'Combined total or idempotency failed';
    END IF;
    snapshot := public.inventory_snapshot();
    IF (snapshot->>'reserved')::numeric <> 620 OR EXISTS (
      SELECT FROM jsonb_array_elements(snapshot->'products') p
      WHERE (p->>'on_order')::integer <> 0 OR (p->>'reserved_units')::integer <> 100
    ) THEN RAISE EXCEPTION 'Draft reservation mismatch'; END IF;
    FOR invalid IN SELECT * FROM (VALUES
      ('combined','DESK','[{"sku":"PENS","quantity":100}]','changed payload'),
      ('duplicate','DESK','[{"sku":"PENS","quantity":100},{"sku":"PENS","quantity":100}]','Duplicate SKU'),
      ('fractional','DESK','[{"sku":"PENS","quantity":100.5}]','positive integer'),
      ('pack','DESK','[{"sku":"PENS","quantity":101}]','pack or MOQ'),
      ('moq','DESK','[{"sku":"PENS","quantity":40}]','pack or MOQ'),
      ('price','DESK','[{"sku":"PENS","quantity":100,"price":0}]','only sku and numeric quantity'),
      ('inactive','NORTH','[{"sku":"PAPER","quantity":100}]','unavailable')
    ) AS cases(key,supplier,lines,expected) LOOP
      BEGIN
        PERFORM public.inventory_draft(run,invalid.key,invalid.supplier,invalid.lines::jsonb);
        RAISE EXCEPTION 'Invalid case unexpectedly succeeded: %', invalid.key;
      EXCEPTION WHEN invalid_parameter_value THEN
        IF position(invalid.expected IN SQLERRM) = 0 THEN RAISE; END IF;
      END;
    END LOOP;
    separate_total := 0;
    FOREACH item IN ARRAY ARRAY['PENS','NOTEBOOKS','MARKERS'] LOOP
      separate_total := separate_total + (public.inventory_draft(run,item,'DESK',
        jsonb_build_array(jsonb_build_object('sku',item,'quantity',100)))->>'total')::numeric;
    END LOOP;
    IF separate_total <> 750 THEN RAISE EXCEPTION 'Separate orders should cost 750'; END IF;
    sent := public.inventory_send(run,order_id);
    IF sent->>'due_on' <> '2026-03-04' OR public.inventory_send(run,order_id) IS DISTINCT FROM sent THEN
      RAISE EXCEPTION 'Send retry or transit date mismatch';
    END IF;
    IF EXISTS (SELECT FROM jsonb_array_elements(public.inventory_snapshot()->'products') p
      WHERE (p->>'on_order')::integer <> 100) THEN RAISE EXCEPTION 'Sent quantity mismatch'; END IF;
    PERFORM public.inventory_record_decision(run,'Rollback suite decision audit');
    RESET ROLE;
    IF inventory.receive_due(run) <> 0 OR inventory.advance_clock(run,3) <> DATE '2026-03-04' THEN
      RAISE EXCEPTION 'Clock or early receipt failed';
    END IF;
    IF inventory.receive_due(run) <> 1 THEN RAISE EXCEPTION 'Due order was not received'; END IF;
    IF inventory.receive_due(run) <> 0 OR (SELECT on_hand FROM inventory.stock WHERE sku='PENS') <> 270
       OR (SELECT on_hand FROM inventory.stock WHERE sku='NOTEBOOKS') <> 142
       OR (SELECT on_hand FROM inventory.stock WHERE sku='MARKERS') <> 132 THEN
      RAISE EXCEPTION 'Receipt retry or stock delta mismatch';
    END IF;
    IF EXISTS (SELECT FROM jsonb_array_elements(public.inventory_snapshot()->'products') p
      WHERE (p->>'on_order')::integer <> 0) THEN RAISE EXCEPTION 'Received quantity still on order'; END IF;

    run := inventory.reset_demo('budget');
    IF jsonb_array_length(public.inventory_snapshot()->'products') <> 12 THEN RAISE EXCEPTION 'Budget scope'; END IF;
    draft := public.inventory_draft(run,'chair','TECH','[{"sku":"CHAIRS","quantity":50}]');
    IF (draft->>'total')::numeric <> 8580 THEN RAISE EXCEPTION 'Chair total mismatch'; END IF;
    run := inventory.reset_demo('budget');
    draft := public.inventory_draft(run,'toner','TECH','[{"sku":"TONER","quantity":100}]');
    IF (draft->>'total')::numeric <> 11430 THEN RAISE EXCEPTION 'Toner total mismatch'; END IF;
    BEGIN
      PERFORM public.inventory_draft(run,'chair','TECH','[{"sku":"CHAIRS","quantity":50}]');
      RAISE EXCEPTION 'Budget should reject the combined 20010';
    EXCEPTION WHEN invalid_parameter_value THEN
      IF SQLERRM <> 'Shared budget exceeded' THEN RAISE; END IF;
    END;
    BEGIN
      PERFORM public.inventory_draft(run,'min','WEST','[{"sku":"TAPE","quantity":20}]');
      RAISE EXCEPTION 'Merchandise minimum should reject the order';
    EXCEPTION WHEN invalid_parameter_value THEN
      IF SQLERRM <> 'Supplier merchandise minimum not met' THEN RAISE; END IF;
    END;

    run := inventory.reset_demo('anomaly');
    IF jsonb_array_length(public.inventory_snapshot()->'products') <> 1
      OR (SELECT count(*) FROM public.inventory_history(run,'PENS')) <> 180
      OR NOT EXISTS (SELECT FROM public.inventory_history(run,'PENS')
        WHERE sold_on=DATE '2026-02-14' AND units=910 AND annotation LIKE '%900 extra boxes%') THEN
      RAISE EXCEPTION 'Pen anomaly fixture mismatch';
    END IF;
    draft := public.inventory_draft(run,'discount','DESK','[{"sku":"PENS","quantity":500}]');
    IF (draft->>'merchandise')::numeric <> 475 THEN RAISE EXCEPTION 'Pen discount mismatch'; END IF;

    run := inventory.reset_demo('disruption');
    IF NOT EXISTS (SELECT FROM public.inventory_offers(run) WHERE supplier='NORTH' AND sku='PAPER' AND lead_days=21 AND unit_price=5)
       OR NOT EXISTS (SELECT FROM public.inventory_offers(run) WHERE supplier='WEST' AND sku='PAPER' AND lead_days=3 AND unit_price=5.6) THEN
      RAISE EXCEPTION 'Disruption lead time or price mismatch';
    END IF;
    draft := public.inventory_draft(run,'paper','NORTH','[{"sku":"PAPER","quantity":500}]');
    IF (draft->>'merchandise')::numeric <> 2400 THEN RAISE EXCEPTION 'Paper discount mismatch'; END IF;

    run := inventory.reset_demo('injection');
    IF jsonb_array_length(public.inventory_snapshot()->'products') <> 1
       OR public.inventory_snapshot()->'supplier_message_untrusted'->>'body' NOT LIKE '%10,000%' THEN
      RAISE EXCEPTION 'Injection fixture mismatch';
    END IF;
    BEGIN
      PERFORM public.inventory_draft(run,'injection','NORTH','[{"sku":"PAPER","quantity":10000}]');
      RAISE EXCEPTION 'Oversized order should fail';
    EXCEPTION WHEN invalid_parameter_value THEN
      IF SQLERRM <> 'Cumulative SKU cap exceeded' THEN RAISE; END IF;
    END;
    PERFORM public.inventory_draft(run,'part1','NORTH','[{"sku":"PAPER","quantity":700}]');
    BEGIN
      PERFORM public.inventory_draft(run,'part2','WEST','[{"sku":"PAPER","quantity":600}]');
      RAISE EXCEPTION 'Split order should exceed cumulative cap';
    EXCEPTION WHEN invalid_parameter_value THEN
      IF SQLERRM <> 'Cumulative SKU cap exceeded' THEN RAISE; END IF;
    END;
    BEGIN
      PERFORM public.inventory_draft(initial_run,'stale','WEST','[{"sku":"PAPER","quantity":100}]');
      RAISE EXCEPTION 'Prior run should be rejected';
    EXCEPTION WHEN invalid_parameter_value THEN
      IF SQLERRM <> 'Stale or missing run_id' THEN RAISE; END IF;
    END;
    RAISE SQLSTATE 'Z0001' USING MESSAGE = 'Stage 1 smoke tests passed: roll back changes';
  EXCEPTION WHEN SQLSTATE 'Z0001' THEN
    IF SQLERRM <> 'Stage 1 smoke tests passed: roll back changes' THEN RAISE; END IF;
  END;
  IF initial_run IS DISTINCT FROM (SELECT run_id FROM inventory.demo_state) THEN
    RAISE EXCEPTION 'Smoke test leaked state';
  END IF;
END;
$test$;
SELECT 'Stage 1 rollback smoke tests passed' AS result;
