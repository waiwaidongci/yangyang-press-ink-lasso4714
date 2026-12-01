-- Calibration coefficients of an approved run, reused to estimate density from
-- trial measurements without refitting. Kept beside the run report so the
-- published report shape stays stable.
CREATE TABLE run_calibrations (
    run_id uuid PRIMARY KEY REFERENCES runs(id),
    model jsonb NOT NULL CHECK (jsonb_typeof(model) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- One bucket of return ink shared by several mixing orders.
CREATE TABLE ink_buckets (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    capacity_ml numeric(12,3) NOT NULL CHECK (capacity_ml > 0),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ink_orders (
    id uuid PRIMARY KEY,
    bucket_id uuid NOT NULL REFERENCES ink_buckets(id),
    run_id uuid NOT NULL REFERENCES runs(id),
    name text NOT NULL,
    target_density numeric(8,5) NOT NULL CHECK (target_density BETWEEN 0 AND 5),
    tolerance numeric(8,5) NOT NULL DEFAULT 0.02 CHECK (tolerance > 0 AND tolerance <= 2),
    fulfilled_at timestamptz,
    fulfilled_pickup_id uuid,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (bucket_id, name),
    CHECK ((fulfilled_at IS NOT NULL) = (fulfilled_pickup_id IS NOT NULL))
);
CREATE TABLE ink_order_grades (
    id uuid PRIMARY KEY,
    order_id uuid NOT NULL REFERENCES ink_orders(id) ON DELETE CASCADE,
    label text NOT NULL,
    amount_ml numeric(12,3) NOT NULL CHECK (amount_ml > 0),
    predicted_density numeric(8,5) NOT NULL CHECK (predicted_density BETWEEN 0 AND 5),
    measurements jsonb NOT NULL CHECK (jsonb_typeof(measurements) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (order_id, label)
);
CREATE TABLE ink_pickups (
    id uuid PRIMARY KEY,
    bucket_id uuid NOT NULL REFERENCES ink_buckets(id),
    order_id uuid NOT NULL REFERENCES ink_orders(id),
    grade_id uuid NOT NULL REFERENCES ink_order_grades(id),
    reserved_ml numeric(12,3) NOT NULL CHECK (reserved_ml > 0),
    actual_ml numeric(12,3) NOT NULL DEFAULT 0 CHECK (actual_ml >= 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','received')),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    received_at timestamptz,
    CHECK (actual_ml <= reserved_ml),
    CHECK ((status = 'received') = (received_at IS NOT NULL))
);
-- A single order can hold at most one outstanding weighing claim.
CREATE UNIQUE INDEX ink_pickups_one_pending ON ink_pickups (order_id) WHERE status = 'pending';
CREATE INDEX ink_pickups_bucket ON ink_pickups (bucket_id, status);
CREATE TABLE ink_receipts (
    id uuid PRIMARY KEY,
    pickup_id uuid NOT NULL REFERENCES ink_pickups(id),
    receipt_key text NOT NULL,
    actual_ml numeric(12,3) NOT NULL CHECK (actual_ml >= 0),
    measurements jsonb NOT NULL CHECK (jsonb_typeof(measurements) = 'object'),
    predicted_density numeric(8,5) NOT NULL CHECK (predicted_density BETWEEN 0 AND 5),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (pickup_id, receipt_key)
);
