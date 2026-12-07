-- Seed rows have no recorded shortfalls. Reset already deletes all history rows
-- before restoring the original fixtures and this column's default.
ALTER TABLE inventory.sales_history
  ADD COLUMN unmet_units integer NOT NULL DEFAULT 0 CHECK (unmet_units >= 0);

-- All callers hold the demo state row lock, as do reset and order writes.
CREATE FUNCTION inventory.receive_due_on(p_run_id uuid, p_date date)
RETURNS integer LANGUAGE sql SECURITY INVOKER SET search_path = '' AS $$
  WITH received AS (
    UPDATE inventory.purchase_orders SET status = 'received', received_on = p_date
    WHERE run_id = p_run_id AND status = 'sent' AND due_on <= p_date RETURNING id
  ), quantities AS (
    SELECT l.sku, sum(l.quantity) AS units
    FROM received AS r JOIN inventory.po_lines AS l ON l.order_id = r.id GROUP BY l.sku
  ), stocked AS (
    UPDATE inventory.stock AS s SET on_hand = s.on_hand + q.units
    FROM quantities AS q WHERE q.sku = s.sku
  )
  SELECT count(*)::integer FROM received;
$$;

CREATE OR REPLACE FUNCTION inventory.receive_due(p_run_id uuid)
RETURNS integer LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE as_of date;
BEGIN
  UPDATE inventory.demo_state SET revision = revision + 1 WHERE singleton AND run_id = p_run_id
    RETURNING simulated_date INTO as_of;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Stale or missing run_id' USING ERRCODE = '22023';
  END IF;
  RETURN inventory.receive_due_on(p_run_id, as_of);
END;
$$;

CREATE FUNCTION inventory.advance_clock(p_run_id uuid, p_days integer, p_expected_date date)
RETURNS date LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
  start_date date;
  sale_date date;
  target_date date;
  current_scenario text;
  weekday_factor numeric;
BEGIN
  IF p_days IS NULL OR p_days NOT BETWEEN 1 AND 365 THEN
    RAISE EXCEPTION 'Advance by 1 to 365 whole days' USING ERRCODE = '22023';
  END IF;
  SELECT simulated_date, scenario INTO start_date, current_scenario
  FROM inventory.demo_state WHERE singleton AND run_id = p_run_id FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Stale or missing run_id' USING ERRCODE = '22023';
  END IF;
  IF start_date IS DISTINCT FROM p_expected_date THEN
    RAISE EXCEPTION 'The simulated date changed; refresh before advancing' USING ERRCODE = '22023';
  END IF;

  target_date := start_date + p_days;
  FOR offset_days IN 0..p_days - 1 LOOP
    sale_date := start_date + offset_days;
    PERFORM inventory.receive_due_on(p_run_id, sale_date);
    -- ISO weekday order, Monday through Sunday. Use seeded base demand and
    -- the forward-sales pattern specified by the Homework 6 acceptance case.
    weekday_factor := (ARRAY[110,100,100,110,120,60,100])[extract(isodow FROM sale_date)::integer] / 100.0;
    WITH demand AS (
      SELECT p.sku, round(p.daily_demand * weekday_factor)::integer AS wanted, s.on_hand
      FROM inventory.products p JOIN inventory.stock s USING (sku)
      WHERE p.active AND inventory.active_in_scenario(current_scenario, p.sku)
    ), sold AS (
      INSERT INTO inventory.sales_history (sku, sold_on, units, unmet_units)
      SELECT sku, sale_date, least(wanted, on_hand), greatest(wanted - on_hand, 0)
      FROM demand
      RETURNING sku, units
    )
    UPDATE inventory.stock s SET on_hand = s.on_hand - sold.units
    FROM sold WHERE s.sku = sold.sku;
  END LOOP;

  -- Open the destination day with its deliveries, leaving its sales pending.
  PERFORM inventory.receive_due_on(p_run_id, target_date);
  UPDATE inventory.demo_state SET simulated_date = target_date, revision = revision + 1
  WHERE singleton AND run_id = p_run_id;
  RETURN target_date;
END;
$$;

-- Retain the original relative operator entry point for existing callers.
CREATE OR REPLACE FUNCTION inventory.advance_clock(p_run_id uuid, p_days integer)
RETURNS date LANGUAGE sql SECURITY INVOKER SET search_path = '' AS $$
  SELECT inventory.advance_clock(p_run_id, p_days, (
    SELECT simulated_date FROM inventory.demo_state WHERE singleton AND run_id = p_run_id
  ));
$$;

REVOKE ALL ON FUNCTION inventory.receive_due_on(uuid,date),
  inventory.advance_clock(uuid,integer,date), inventory.advance_clock(uuid,integer),
  inventory.receive_due(uuid) FROM PUBLIC, anon, authenticated, service_role;
