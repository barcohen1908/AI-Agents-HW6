CREATE FUNCTION public.inventory_snapshot()
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT jsonb_build_object(
    'run_id', d.run_id, 'scenario', d.scenario, 'date', d.simulated_date,
    'deadline', d.deadline, 'currency', d.currency, 'budget', d.budget,
    'reserved', coalesce((SELECT sum(o.total) FROM inventory.purchase_orders o WHERE o.run_id = d.run_id),0),
    'supplier_message_untrusted', (SELECT to_jsonb(m) FROM inventory.supplier_messages m WHERE m.scenario = d.scenario),
    'products', coalesce((
      SELECT jsonb_agg(jsonb_build_object(
        'sku', products.sku, 'name', products.name, 'unit', products.unit, 'daily_demand', products.daily_demand,
        'cap', products.cumulative_cap, 'on_hand', products.on_hand, 'safety_stock', products.safety_stock,
        'reserved_units', products.reserved_units, 'on_order', products.on_order
      ) ORDER BY products.sku)
      FROM (
        SELECT p.sku, p.name, p.unit, p.daily_demand, p.cumulative_cap, s.on_hand, s.safety_stock,
          coalesce(sum(l.quantity),0) AS reserved_units,
          coalesce(sum(l.quantity) FILTER (WHERE o.status = 'sent'),0) AS on_order
        FROM inventory.products p
        JOIN inventory.stock s USING (sku)
        LEFT JOIN (inventory.po_lines l JOIN inventory.purchase_orders o
          ON o.id = l.order_id) ON l.sku = p.sku AND o.run_id = d.run_id
        WHERE p.active AND inventory.active_in_scenario(d.scenario,p.sku)
        GROUP BY p.sku, s.sku
      ) AS products
    ), '[]'::jsonb)
  )
  FROM inventory.demo_state d WHERE d.singleton;
$$;

CREATE FUNCTION public.inventory_history(p_run_id uuid, p_sku text)
RETURNS TABLE(sold_on date, units integer, annotation text)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT h.sold_on, h.units, h.annotation
  FROM inventory.demo_state d JOIN inventory.products p
    ON p.active AND inventory.active_in_scenario(d.scenario,p.sku)
  JOIN inventory.sales_history h ON h.sku = p.sku
  WHERE d.run_id = p_run_id AND p.sku = p_sku ORDER BY h.sold_on;
$$;

CREATE FUNCTION public.inventory_offers(p_run_id uuid)
RETURNS TABLE(sku text, supplier text, supplier_name text, unit_price numeric, lead_days integer,
  pack integer, moq integer, order_fee numeric, shipping_fee numeric, free_shipping_at numeric,
  minimum_merchandise numeric, price_breaks jsonb)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT sp.sku, sp.supplier, s.name, sp.unit_price,
    CASE WHEN d.scenario = 'disruption' AND sp.supplier = 'NORTH' AND sp.sku = 'PAPER' THEN 21 ELSE sp.lead_days END,
    sp.pack, sp.moq, s.order_fee, s.shipping_fee, s.free_shipping_at, s.minimum_merchandise,
    coalesce((SELECT jsonb_agg(jsonb_build_object('min_quantity',b.min_quantity,'unit_price',b.unit_price)
      ORDER BY b.min_quantity) FROM inventory.price_breaks b
      WHERE (b.supplier,b.sku) = (sp.supplier,sp.sku)), '[]'::jsonb)
  FROM inventory.demo_state d
  JOIN inventory.products p ON p.active AND inventory.active_in_scenario(d.scenario,p.sku)
  JOIN inventory.supplier_products sp USING (sku)
  JOIN inventory.suppliers s ON s.code = sp.supplier
  WHERE d.run_id = p_run_id ORDER BY sp.sku, sp.supplier;
$$;

CREATE FUNCTION public.inventory_draft(
  p_run_id uuid, p_key text, p_supplier text, p_lines jsonb
) RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE
  state inventory.demo_state;
  saved inventory.purchase_orders;
  supplier_terms inventory.suppliers;
  line jsonb;
  requested jsonb := '{}'::jsonb;
  priced jsonb := '[]'::jsonb;
  sku_code text;
  units integer;
  qty numeric;
  offer record;
  consumed bigint;
  unit_cost numeric;
  merchandise_cost numeric := 0;
  shipping_cost numeric;
  reserved numeric;
BEGIN
  -- Updating the singleton serializes reservations and prevents stale snapshots at higher isolation.
  UPDATE inventory.demo_state SET revision = revision + 1 WHERE singleton AND run_id = p_run_id
    RETURNING * INTO state;
  IF NOT FOUND THEN RAISE EXCEPTION 'Stale or missing run_id' USING ERRCODE = '22023'; END IF;
  IF p_key IS NULL OR length(btrim(p_key)) = 0 OR length(p_key) > 128
     OR p_lines IS NULL OR jsonb_typeof(p_lines) <> 'array' THEN
    RAISE EXCEPTION 'An idempotency key and a line array are required' USING ERRCODE = '22023';
  END IF;
  IF jsonb_array_length(p_lines) NOT BETWEEN 1 AND 12 THEN
    RAISE EXCEPTION 'Expected 1 to 12 lines' USING ERRCODE = '22023';
  END IF;

  FOR line IN SELECT value FROM jsonb_array_elements(p_lines) LOOP
    IF jsonb_typeof(line) <> 'object' THEN
      RAISE EXCEPTION 'Each line must be an object' USING ERRCODE = '22023';
    END IF;
    IF jsonb_typeof(line->'sku') IS DISTINCT FROM 'string'
       OR jsonb_typeof(line->'quantity') IS DISTINCT FROM 'number'
       OR line - 'sku' - 'quantity' <> '{}'::jsonb THEN
      RAISE EXCEPTION 'Each line must contain only sku and numeric quantity' USING ERRCODE = '22023';
    END IF;
    sku_code := line->>'sku';
    qty := (line->>'quantity')::numeric;
    IF qty <> trunc(qty) OR qty NOT BETWEEN 1 AND 2147483647 THEN
      RAISE EXCEPTION 'Quantity must be a positive integer' USING ERRCODE = '22023';
    END IF;
    IF requested ? sku_code THEN
      RAISE EXCEPTION 'Duplicate SKU in order' USING ERRCODE = '22023';
    END IF;
    requested := requested || jsonb_build_object(sku_code, qty::integer);
  END LOOP;

  SELECT * INTO saved FROM inventory.purchase_orders WHERE run_id = p_run_id AND idempotency_key = p_key;
  IF FOUND THEN
    IF saved.supplier IS DISTINCT FROM p_supplier OR requested IS DISTINCT FROM (
      SELECT jsonb_object_agg(l.sku,l.quantity) FROM inventory.po_lines l WHERE l.order_id = saved.id
    ) THEN
      RAISE EXCEPTION 'Idempotency key reused with changed payload' USING ERRCODE = '22023';
    END IF;
    RETURN to_jsonb(saved) - 'idempotency_key';
  END IF;

  SELECT * INTO supplier_terms FROM inventory.suppliers WHERE code = p_supplier;
  IF NOT FOUND THEN RAISE EXCEPTION 'Unknown supplier' USING ERRCODE = '22023'; END IF;
  FOR sku_code, units IN SELECT key, value::integer FROM jsonb_each_text(requested) ORDER BY key LOOP
    SELECT sp.*, p.cumulative_cap INTO offer
    FROM inventory.supplier_products sp JOIN inventory.products p USING (sku)
    WHERE sp.supplier = p_supplier AND sp.sku = sku_code AND p.active
      AND inventory.active_in_scenario(state.scenario,p.sku);
    IF NOT FOUND THEN RAISE EXCEPTION 'SKU is unavailable for this supplier or scenario' USING ERRCODE = '22023'; END IF;
    IF units < offer.moq OR units % offer.pack <> 0 THEN
      RAISE EXCEPTION 'Quantity violates pack or MOQ' USING ERRCODE = '22023';
    END IF;
    SELECT coalesce(sum(l.quantity),0) INTO consumed
      FROM inventory.po_lines l JOIN inventory.purchase_orders o ON o.id = l.order_id
      WHERE o.run_id = p_run_id AND l.sku = sku_code;
    IF consumed + units > offer.cumulative_cap THEN
      RAISE EXCEPTION 'Cumulative SKU cap exceeded' USING ERRCODE = '22023';
    END IF;
    SELECT coalesce((
      SELECT b.unit_price FROM inventory.price_breaks b WHERE b.supplier = p_supplier
        AND b.sku = sku_code AND b.min_quantity <= units ORDER BY b.min_quantity DESC LIMIT 1
    ),offer.unit_price) INTO unit_cost;
    merchandise_cost := merchandise_cost + units * unit_cost;
    priced := priced || jsonb_build_array(jsonb_build_object(
      'sku',sku_code, 'quantity',units, 'unit_price',unit_cost,
      'lead_days',CASE WHEN state.scenario = 'disruption' AND p_supplier = 'NORTH' AND sku_code = 'PAPER'
        THEN 21 ELSE offer.lead_days END));
  END LOOP;

  IF merchandise_cost < supplier_terms.minimum_merchandise THEN
    RAISE EXCEPTION 'Supplier merchandise minimum not met' USING ERRCODE = '22023';
  END IF;
  shipping_cost := CASE WHEN merchandise_cost < supplier_terms.free_shipping_at THEN supplier_terms.shipping_fee ELSE 0 END;
  SELECT coalesce(sum(total),0) INTO reserved FROM inventory.purchase_orders WHERE run_id = p_run_id;
  IF reserved + merchandise_cost + supplier_terms.order_fee + shipping_cost > state.budget THEN
    RAISE EXCEPTION 'Shared budget exceeded' USING ERRCODE = '22023';
  END IF;

  INSERT INTO inventory.purchase_orders(run_id,supplier,idempotency_key,merchandise,order_fee,shipping,drafted_on)
    VALUES (p_run_id,p_supplier,p_key,merchandise_cost,supplier_terms.order_fee,shipping_cost,state.simulated_date)
    RETURNING * INTO saved;
  INSERT INTO inventory.po_lines(order_id,supplier,sku,quantity,unit_price,lead_days)
    SELECT saved.id,p_supplier,x.sku,x.quantity,x.unit_price,x.lead_days
    FROM jsonb_to_recordset(priced) AS x(sku text,quantity integer,unit_price numeric,lead_days integer);
  RETURN to_jsonb(saved) - 'idempotency_key';
END;
$$;

CREATE FUNCTION public.inventory_send(p_run_id uuid, p_order_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE as_of date; saved inventory.purchase_orders;
BEGIN
  UPDATE inventory.demo_state SET revision = revision + 1 WHERE singleton AND run_id = p_run_id
    RETURNING simulated_date INTO as_of;
  IF NOT FOUND THEN RAISE EXCEPTION 'Stale or missing run_id' USING ERRCODE = '22023'; END IF;
  SELECT * INTO saved FROM inventory.purchase_orders WHERE run_id = p_run_id AND id = p_order_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'Unknown order for this run' USING ERRCODE = '22023'; END IF;
  IF saved.status = 'draft' THEN
    UPDATE inventory.purchase_orders SET status = 'sent', sent_on = as_of,
      due_on = as_of + (SELECT max(l.lead_days) FROM inventory.po_lines l WHERE l.order_id = p_order_id)
      WHERE id = p_order_id RETURNING * INTO saved;
  END IF;
  RETURN to_jsonb(saved) - 'idempotency_key';
END;
$$;

CREATE FUNCTION public.inventory_record_decision(p_run_id uuid, p_rationale text)
RETURNS uuid LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE decision_id uuid;
BEGIN
  INSERT INTO inventory.agent_decisions(run_id,decided_on,rationale)
    SELECT run_id,simulated_date,p_rationale FROM inventory.demo_state WHERE run_id = p_run_id
    RETURNING id INTO decision_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'Stale or missing run_id' USING ERRCODE = '22023'; END IF;
  RETURN decision_id;
END;
$$;

REVOKE ALL ON FUNCTION public.inventory_snapshot(), public.inventory_history(uuid,text),
  public.inventory_offers(uuid), public.inventory_draft(uuid,text,text,jsonb),
  public.inventory_send(uuid,uuid), public.inventory_record_decision(uuid,text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.inventory_snapshot(), public.inventory_history(uuid,text),
  public.inventory_offers(uuid), public.inventory_draft(uuid,text,text,jsonb),
  public.inventory_send(uuid,uuid), public.inventory_record_decision(uuid,text) TO service_role;
