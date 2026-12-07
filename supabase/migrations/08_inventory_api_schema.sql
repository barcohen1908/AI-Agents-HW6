CREATE SCHEMA inventory_api;
REVOKE ALL ON SCHEMA inventory_api FROM PUBLIC, anon, authenticated;
GRANT USAGE ON SCHEMA inventory_api TO service_role;

-- Keep the tested implementation in place. This schema contains only API entry points.
CREATE FUNCTION inventory_api.inventory_snapshot()
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT public.inventory_snapshot();
$$;

CREATE FUNCTION inventory_api.inventory_history(p_run_id uuid, p_sku text)
RETURNS TABLE(sold_on date, units integer, annotation text)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT * FROM public.inventory_history(p_run_id, p_sku);
$$;

CREATE FUNCTION inventory_api.inventory_offers(p_run_id uuid)
RETURNS TABLE(sku text, supplier text, supplier_name text, unit_price numeric, lead_days integer,
  pack integer, moq integer, order_fee numeric, shipping_fee numeric, free_shipping_at numeric,
  minimum_merchandise numeric, price_breaks jsonb)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT * FROM public.inventory_offers(p_run_id);
$$;

CREATE FUNCTION inventory_api.inventory_receipts(p_run_id uuid)
RETURNS TABLE(sku text, due_on date, quantity bigint)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT * FROM public.inventory_receipts(p_run_id);
$$;

CREATE FUNCTION inventory_api.inventory_orders(p_run_id uuid)
RETURNS TABLE(id uuid, supplier text, idempotency_key text, status text, total numeric,
  drafted_on date, sent_on date, due_on date, received_on date, lines jsonb)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT * FROM public.inventory_orders(p_run_id);
$$;

CREATE FUNCTION inventory_api.inventory_draft(p_run_id uuid, p_key text, p_supplier text, p_lines jsonb)
RETURNS jsonb LANGUAGE sql SECURITY INVOKER SET search_path = '' AS $$
  SELECT public.inventory_draft(p_run_id, p_key, p_supplier, p_lines);
$$;

CREATE FUNCTION inventory_api.inventory_send(p_run_id uuid, p_order_id uuid)
RETURNS jsonb LANGUAGE sql SECURITY INVOKER SET search_path = '' AS $$
  SELECT public.inventory_send(p_run_id, p_order_id);
$$;

CREATE FUNCTION inventory_api.inventory_record_decision(p_run_id uuid, p_rationale text)
RETURNS uuid LANGUAGE sql SECURITY INVOKER SET search_path = '' AS $$
  SELECT public.inventory_record_decision(p_run_id, p_rationale);
$$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA inventory_api FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA inventory_api TO service_role;
