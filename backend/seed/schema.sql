-- Demo e-commerce schema (public) + app_meta schema.
-- Safe to re-run: demo tables are dropped and recreated. app_meta is kept.

DROP TABLE IF EXISTS payments CASCADE;
DROP TABLE IF EXISTS order_items CASCADE;
DROP TABLE IF EXISTS orders CASCADE;
DROP TABLE IF EXISTS products CASCADE;
DROP TABLE IF EXISTS customers CASCADE;

CREATE TABLE customers (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  email TEXT NOT NULL,
  city TEXT,
  signup_date DATE NOT NULL
);

CREATE TABLE products (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  category TEXT NOT NULL,
  price NUMERIC(10,2) NOT NULL
);

CREATE TABLE orders (
  id SERIAL PRIMARY KEY,
  customer_id INT REFERENCES customers(id),
  order_date DATE NOT NULL,
  status TEXT NOT NULL            -- placed, shipped, delivered, cancelled
);

CREATE TABLE order_items (
  id SERIAL PRIMARY KEY,
  order_id INT REFERENCES orders(id),
  product_id INT REFERENCES products(id),
  quantity INT NOT NULL,
  unit_price NUMERIC(10,2) NOT NULL
);

CREATE TABLE payments (
  id SERIAL PRIMARY KEY,
  order_id INT REFERENCES orders(id),
  amount NUMERIC(10,2) NOT NULL,
  method TEXT NOT NULL,           -- upi, card, cod, netbanking
  paid_at TIMESTAMP
);

-- Column and table comments become schema descriptions for the LLM.
COMMENT ON TABLE customers IS 'People who created an account. signup_date is the account creation date.';
COMMENT ON COLUMN customers.city IS 'Indian city name, for example Delhi, Mumbai, Bengaluru';
COMMENT ON COLUMN customers.signup_date IS 'Date the customer created the account';

COMMENT ON TABLE products IS 'Catalog of products. Revenue uses order_items.unit_price, not products.price.';
COMMENT ON COLUMN products.category IS 'One of: Electronics, Clothing, Books, Home, Sports, Beauty';
COMMENT ON COLUMN products.price IS 'Current list price in INR';

COMMENT ON TABLE orders IS 'One row per customer order. Cancelled orders are excluded from revenue.';
COMMENT ON COLUMN orders.status IS 'One of: placed, shipped, delivered, cancelled';
COMMENT ON COLUMN orders.order_date IS 'Date the order was placed';

COMMENT ON TABLE order_items IS 'Line items of an order, one row per product in the order.';
COMMENT ON COLUMN order_items.quantity IS 'Number of units purchased';
COMMENT ON COLUMN order_items.unit_price IS 'Price at time of purchase in INR';

COMMENT ON TABLE payments IS 'One row per payment attempt; paid_at is NULL if unpaid';
COMMENT ON COLUMN payments.method IS 'One of: upi, card, cod, netbanking';
COMMENT ON COLUMN payments.paid_at IS 'Timestamp of successful payment; NULL means unpaid';

-- Meta schema for logs, eval runs and feedback (writer role only).
CREATE SCHEMA IF NOT EXISTS app_meta;

CREATE TABLE IF NOT EXISTS app_meta.llm_calls (
  id BIGSERIAL PRIMARY KEY,
  ts TIMESTAMPTZ DEFAULT now(),
  run_id UUID,
  node TEXT,
  provider TEXT,
  model TEXT,
  prompt_tokens INT,
  completion_tokens INT,
  latency_ms INT,
  notional_cost_usd NUMERIC(10,6),
  ok BOOLEAN,
  error TEXT
);

CREATE TABLE IF NOT EXISTS app_meta.runs (
  run_id UUID PRIMARY KEY,
  ts TIMESTAMPTZ DEFAULT now(),
  question TEXT,
  final_sql TEXT,
  attempts INT,
  total_cost_usd NUMERIC(10,6),
  total_latency_ms INT,
  success BOOLEAN,
  mode TEXT,
  prompt_version TEXT
);

CREATE TABLE IF NOT EXISTS app_meta.feedback (
  id BIGSERIAL PRIMARY KEY,
  ts TIMESTAMPTZ DEFAULT now(),
  question TEXT,
  sql TEXT,
  rating INT,
  comment TEXT,
  mode TEXT
);
