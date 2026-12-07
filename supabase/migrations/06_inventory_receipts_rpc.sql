CREATE FUNCTION public.inventory_receipts(p_run_id uuid)
RETURNS TABLE(sku text, due_on date, quantity bigint)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT l.sku, o.due_on, sum(l.quantity)
  FROM inventory.purchase_orders o
  JOIN inventory.po_lines l ON l.order_id = o.id
  WHERE o.run_id = p_run_id AND o.status = 'sent'
  GROUP BY l.sku, o.due_on
  ORDER BY o.due_on, l.sku;
$$;
REVOKE ALL ON FUNCTION public.inventory_receipts(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.inventory_receipts(uuid) TO service_role;
