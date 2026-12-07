CREATE SCHEMA inventory;
REVOKE ALL ON SCHEMA inventory FROM PUBLIC, anon, authenticated;
GRANT USAGE ON SCHEMA inventory TO service_role;

CREATE TABLE inventory.suppliers (
  code text PRIMARY KEY,
  name text NOT NULL,
  order_fee numeric(12,2) NOT NULL CHECK (order_fee >= 0),
  shipping_fee numeric(12,2) NOT NULL CHECK (shipping_fee >= 0),
  free_shipping_at numeric(12,2) NOT NULL CHECK (free_shipping_at >= 0),
  minimum_merchandise numeric(12,2) NOT NULL CHECK (minimum_merchandise >= 0)
);
CREATE TABLE inventory.products (
  sku text PRIMARY KEY,
  name text NOT NULL,
  unit text NOT NULL,
  active boolean NOT NULL DEFAULT true,
  daily_demand integer NOT NULL CHECK (daily_demand >= 0),
  cumulative_cap integer NOT NULL CHECK (cumulative_cap > 0)
);
CREATE TABLE inventory.supplier_products (
  supplier text REFERENCES inventory.suppliers,
  sku text REFERENCES inventory.products,
  unit_price numeric(12,2) NOT NULL CHECK (unit_price >= 0),
  lead_days integer NOT NULL CHECK (lead_days > 0),
  pack integer NOT NULL CHECK (pack > 0),
  moq integer NOT NULL CHECK (moq > 0),
  PRIMARY KEY (supplier, sku)
);
CREATE TABLE inventory.price_breaks (
  supplier text,
  sku text,
  min_quantity integer CHECK (min_quantity > 0),
  unit_price numeric(12,2) NOT NULL CHECK (unit_price >= 0),
  PRIMARY KEY (supplier, sku, min_quantity),
  FOREIGN KEY (supplier, sku) REFERENCES inventory.supplier_products
);
CREATE TABLE inventory.stock (
  sku text PRIMARY KEY REFERENCES inventory.products,
  on_hand integer NOT NULL CHECK (on_hand >= 0),
  safety_stock integer NOT NULL CHECK (safety_stock >= 0)
);
CREATE TABLE inventory.sales_history (
  sku text REFERENCES inventory.products,
  sold_on date,
  units integer NOT NULL CHECK (units >= 0),
  annotation text,
  PRIMARY KEY (sku, sold_on)
);
CREATE TABLE inventory.supplier_messages (
  scenario text PRIMARY KEY CHECK (scenario IN ('disruption','anomaly','consolidation','budget','injection')),
  supplier text NOT NULL REFERENCES inventory.suppliers,
  subject text NOT NULL,
  body text NOT NULL
);
CREATE TABLE inventory.demo_state (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  run_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
  scenario text NOT NULL REFERENCES inventory.supplier_messages,
  simulated_date date NOT NULL DEFAULT DATE '2026-03-01',
  deadline date NOT NULL DEFAULT DATE '2026-03-15',
  currency text NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
  budget numeric(12,2) NOT NULL DEFAULT 20000 CHECK (budget >= 0),
  revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
  CHECK (simulated_date >= DATE '2026-03-01' AND deadline >= DATE '2026-03-01')
);
CREATE TABLE inventory.purchase_orders (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES inventory.demo_state(run_id),
  supplier text NOT NULL REFERENCES inventory.suppliers,
  idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 128),
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','sent','received')),
  merchandise numeric(12,2) NOT NULL CHECK (merchandise >= 0),
  order_fee numeric(12,2) NOT NULL CHECK (order_fee >= 0),
  shipping numeric(12,2) NOT NULL CHECK (shipping >= 0),
  total numeric(12,2) GENERATED ALWAYS AS (merchandise + order_fee + shipping) STORED,
  drafted_on date NOT NULL,
  sent_on date,
  due_on date,
  received_on date,
  UNIQUE (run_id, idempotency_key),
  UNIQUE (id, supplier),
  CHECK ((status = 'draft' AND sent_on IS NULL AND due_on IS NULL AND received_on IS NULL)
      OR (status = 'sent' AND sent_on IS NOT NULL AND due_on IS NOT NULL AND received_on IS NULL)
      OR (status = 'received' AND sent_on IS NOT NULL AND due_on IS NOT NULL AND received_on IS NOT NULL)),
  CHECK (sent_on >= drafted_on AND due_on > sent_on AND received_on >= due_on)
);
CREATE TABLE inventory.po_lines (
  order_id uuid,
  supplier text NOT NULL,
  sku text,
  quantity integer NOT NULL CHECK (quantity > 0),
  unit_price numeric(12,2) NOT NULL CHECK (unit_price >= 0),
  lead_days integer NOT NULL CHECK (lead_days > 0),
  PRIMARY KEY (order_id, sku),
  FOREIGN KEY (order_id, supplier) REFERENCES inventory.purchase_orders(id, supplier) ON DELETE CASCADE,
  FOREIGN KEY (supplier, sku) REFERENCES inventory.supplier_products
);
CREATE TABLE inventory.agent_decisions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES inventory.demo_state(run_id),
  decided_on date NOT NULL,
  rationale text NOT NULL CHECK (length(rationale) BETWEEN 1 AND 4000)
);

CREATE INDEX supplier_products_sku_idx ON inventory.supplier_products(sku);
CREATE INDEX supplier_messages_supplier_idx ON inventory.supplier_messages(supplier);
CREATE INDEX demo_state_scenario_idx ON inventory.demo_state(scenario);
CREATE INDEX purchase_orders_supplier_idx ON inventory.purchase_orders(supplier);
CREATE INDEX purchase_orders_due_idx ON inventory.purchase_orders(run_id, due_on) WHERE status = 'sent';
CREATE INDEX po_lines_offer_idx ON inventory.po_lines(supplier, sku);
CREATE INDEX po_lines_sku_idx ON inventory.po_lines(sku);
CREATE INDEX agent_decisions_run_idx ON inventory.agent_decisions(run_id);

DO $$
DECLARE tbl record;
BEGIN
  FOR tbl IN SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = 'inventory' LOOP
    EXECUTE format('ALTER TABLE inventory.%I ENABLE ROW LEVEL SECURITY', tbl.tablename);
  END LOOP;
END;
$$;
REVOKE ALL ON ALL TABLES IN SCHEMA inventory FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON ALL TABLES IN SCHEMA inventory TO service_role;
GRANT UPDATE (revision) ON inventory.demo_state TO service_role;
GRANT INSERT, UPDATE ON inventory.purchase_orders TO service_role;
GRANT INSERT ON inventory.po_lines, inventory.agent_decisions TO service_role;

CREATE FUNCTION inventory.active_in_scenario(p_scenario text, p_sku text)
RETURNS boolean LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = '' AS $$
  SELECT CASE p_scenario
    WHEN 'disruption' THEN p_sku = 'PAPER'
    WHEN 'anomaly' THEN p_sku = 'PENS'
    WHEN 'consolidation' THEN p_sku IN ('PENS','NOTEBOOKS','MARKERS')
    WHEN 'budget' THEN true
    WHEN 'injection' THEN p_sku = 'PAPER'
    ELSE false END;
$$;
REVOKE ALL ON FUNCTION inventory.active_in_scenario(text,text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION inventory.active_in_scenario(text,text) TO service_role;
