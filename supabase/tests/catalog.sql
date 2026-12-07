-- Catalog and fixture checks. This script reads metadata and the Homework 5 fixtures.
SELECT jsonb_build_object(
  'suppliers', (SELECT count(*) FROM inventory.suppliers),
  'active_skus', (SELECT count(*) FROM inventory.products WHERE active),
  'offers', (SELECT count(*) FROM inventory.supplier_products),
  'dual_sourced_skus', (SELECT count(*) FROM (
    SELECT sku FROM inventory.supplier_products GROUP BY sku HAVING count(*) = 2
  ) offers),
  'price_breaks', (SELECT count(*) FROM inventory.price_breaks),
  'stock_rows', (SELECT count(*) FROM inventory.stock),
  'daily_sales', (SELECT count(*) FROM inventory.sales_history),
  'skus_with_180_days', (SELECT count(*) FROM (
    SELECT sku FROM inventory.sales_history GROUP BY sku HAVING count(*) = 180
  ) daily),
  'messages', (SELECT count(*) FROM inventory.supplier_messages),
  'orders', (SELECT count(*) FROM inventory.purchase_orders),
  'po_lines', (SELECT count(*) FROM inventory.po_lines),
  'decisions', (SELECT count(*) FROM inventory.agent_decisions),
  'simulated_date', (SELECT simulated_date FROM inventory.demo_state),
  'deadline', (SELECT deadline FROM inventory.demo_state),
  'currency', (SELECT currency FROM inventory.demo_state),
  'budget', (SELECT budget FROM inventory.demo_state),
  'checkpoint_versions', (SELECT array_agg(v ORDER BY v) FROM inventory_checkpoints.checkpoint_migrations),
  'homework_4_checkpoint_tables', (SELECT array_agg(c.relname ORDER BY c.relname)
    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname IN
      ('checkpoint_blobs','checkpoint_migrations','checkpoint_writes','checkpoints'))
) AS fixtures;

WITH demo_tables AS (
  SELECT c.oid, c.relrowsecurity, n.nspname
  FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname IN ('inventory','inventory_checkpoints') AND c.relkind = 'r'
), demo_functions AS (
  SELECT p.oid, p.prosecdef, n.nspname
  FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
  WHERE n.nspname = 'inventory' OR (n.nspname = 'public' AND p.proname LIKE 'inventory\_%')
)
SELECT jsonb_build_object(
  'tables', (SELECT count(*) FROM demo_tables),
  'rls_tables', (SELECT count(*) FROM demo_tables WHERE relrowsecurity),
  'anon_or_authenticated_table_grants', (SELECT count(*) FROM demo_tables t
    WHERE EXISTS (SELECT FROM (VALUES ('anon'),('authenticated')) roles(role_name)
      WHERE has_table_privilege(roles.role_name,t.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
         OR has_any_column_privilege(roles.role_name,t.oid,'SELECT,INSERT,UPDATE,REFERENCES'))),
  'anon_or_authenticated_function_grants', (SELECT count(*) FROM demo_functions
    WHERE has_function_privilege('anon',oid,'EXECUTE') OR has_function_privilege('authenticated',oid,'EXECUTE')),
  'anon_or_authenticated_schema_grants', (SELECT count(*) FROM pg_catalog.pg_namespace n
    WHERE n.nspname IN ('inventory','inventory_checkpoints') AND
    (has_schema_privilege('anon',n.oid,'USAGE,CREATE') OR has_schema_privilege('authenticated',n.oid,'USAGE,CREATE'))),
  'service_role_public_invoker_rpcs', (SELECT count(*) FROM demo_functions
    WHERE nspname='public' AND NOT prosecdef AND has_function_privilege('service_role',oid,'EXECUTE')),
  'service_role_operator_functions', (SELECT count(*) FROM demo_functions
    WHERE nspname='inventory' AND oid::regprocedure::text NOT LIKE '%active_in_scenario%'
      AND has_function_privilege('service_role',oid,'EXECUTE')),
  'valid_indexes', (SELECT jsonb_object_agg(nspname,index_count) FROM (
    SELECT t.nspname, count(*) AS index_count FROM demo_tables t
    JOIN pg_catalog.pg_index i ON t.oid = i.indrelid WHERE i.indisvalid GROUP BY t.nspname
  ) indexes),
  'invalid_indexes', (SELECT count(*) FROM demo_tables t
    JOIN pg_catalog.pg_index i ON t.oid = i.indrelid WHERE NOT i.indisvalid)
) AS security_and_indexes;
