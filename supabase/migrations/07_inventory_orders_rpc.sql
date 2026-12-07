CREATE FUNCTION public.inventory_orders(p_run_id uuid)
RETURNS TABLE(id uuid, supplier text, idempotency_key text, status text, total numeric,
  drafted_on date, sent_on date, due_on date, received_on date, lines jsonb)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT o.id, o.supplier, o.idempotency_key, o.status, o.total, o.drafted_on,
    o.sent_on, o.due_on, o.received_on,
    (SELECT jsonb_agg(jsonb_build_object('sku', l.sku, 'quantity', l.quantity) ORDER BY l.sku)
      FROM inventory.po_lines l WHERE l.order_id = o.id)
  FROM inventory.purchase_orders o
  WHERE o.run_id = p_run_id
  ORDER BY o.drafted_on, o.supplier, o.id;
$$;
REVOKE ALL ON FUNCTION public.inventory_orders(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.inventory_orders(uuid) TO service_role;
