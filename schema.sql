BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 3704fe124115

CREATE TABLE departments (
    id SERIAL NOT NULL, 
    name VARCHAR(120) NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (name)
);

CREATE TABLE inventory_items (
    id SERIAL NOT NULL, 
    sku VARCHAR(50), 
    name VARCHAR(180) NOT NULL, 
    unit VARCHAR(30), 
    quantity_on_hand INTEGER, 
    reorder_level INTEGER, 
    unit_cost NUMERIC(12, 2), 
    is_active BOOLEAN, 
    PRIMARY KEY (id), 
    UNIQUE (sku)
);

CREATE TABLE vehicles (
    id SERIAL NOT NULL, 
    plate_number VARCHAR(30) NOT NULL, 
    vehicle_name VARCHAR(120), 
    vehicle_type VARCHAR(80), 
    capacity INTEGER, 
    is_active BOOLEAN, 
    PRIMARY KEY (id), 
    UNIQUE (plate_number)
);

CREATE TABLE approval_rules (
    id SERIAL NOT NULL, 
    request_type VARCHAR(30) NOT NULL, 
    department_id INTEGER, 
    stage INTEGER NOT NULL, 
    approver_role VARCHAR(60) NOT NULL, 
    approver_email VARCHAR(180), 
    is_active BOOLEAN, 
    PRIMARY KEY (id), 
    FOREIGN KEY(department_id) REFERENCES departments (id)
);

CREATE TABLE users (
    id SERIAL NOT NULL, 
    employee_no VARCHAR(50), 
    name VARCHAR(150) NOT NULL, 
    email VARCHAR(180) NOT NULL, 
    password_hash VARCHAR(255), 
    microsoft_oid VARCHAR(150), 
    department_id INTEGER, 
    role VARCHAR(30), 
    is_active BOOLEAN, 
    created_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(department_id) REFERENCES departments (id), 
    UNIQUE (email), 
    UNIQUE (employee_no), 
    UNIQUE (microsoft_oid)
);

CREATE TABLE requests (
    id SERIAL NOT NULL, 
    reference_no VARCHAR(40) NOT NULL, 
    request_type VARCHAR(30) NOT NULL, 
    title VARCHAR(200) NOT NULL, 
    description TEXT, 
    requester_id INTEGER NOT NULL, 
    department_id INTEGER, 
    status VARCHAR(40), 
    priority VARCHAR(20), 
    power_automate_run_id VARCHAR(200), 
    workflow_status VARCHAR(30), 
    created_at TIMESTAMP WITH TIME ZONE, 
    updated_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(department_id) REFERENCES departments (id), 
    FOREIGN KEY(requester_id) REFERENCES users (id), 
    UNIQUE (reference_no)
);

CREATE TABLE activity_logs (
    id SERIAL NOT NULL, 
    request_id INTEGER, 
    user_id INTEGER, 
    action VARCHAR(100) NOT NULL, 
    details TEXT, 
    created_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE approval_history (
    id SERIAL NOT NULL, 
    request_id INTEGER NOT NULL, 
    stage INTEGER NOT NULL, 
    approver_name VARCHAR(150), 
    approver_email VARCHAR(180), 
    decision VARCHAR(30) NOT NULL, 
    comments TEXT, 
    decided_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id)
);

CREATE TABLE notifications (
    id SERIAL NOT NULL, 
    user_id INTEGER, 
    request_id INTEGER, 
    message VARCHAR(500) NOT NULL, 
    is_read BOOLEAN, 
    created_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE request_attachments (
    id SERIAL NOT NULL, 
    request_id INTEGER NOT NULL, 
    original_filename VARCHAR(255), 
    stored_filename VARCHAR(255) NOT NULL, 
    content_type VARCHAR(100), 
    uploaded_by INTEGER, 
    uploaded_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    FOREIGN KEY(uploaded_by) REFERENCES users (id)
);

CREATE TABLE supplies_request_details (
    id SERIAL NOT NULL, 
    request_id INTEGER, 
    required_date DATE NOT NULL, 
    justification TEXT, 
    PRIMARY KEY (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    UNIQUE (request_id)
);

CREATE TABLE travel_request_details (
    id SERIAL NOT NULL, 
    request_id INTEGER, 
    destination VARCHAR(250) NOT NULL, 
    purpose TEXT NOT NULL, 
    departure_date DATE NOT NULL, 
    return_date DATE NOT NULL, 
    transportation VARCHAR(100), 
    accommodation BOOLEAN, 
    estimated_cost NUMERIC(12, 2), 
    PRIMARY KEY (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    UNIQUE (request_id)
);

CREATE TABLE vehicle_request_details (
    id SERIAL NOT NULL, 
    request_id INTEGER, 
    destination VARCHAR(250) NOT NULL, 
    purpose TEXT NOT NULL, 
    departure_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    return_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    passengers INTEGER NOT NULL, 
    vehicle_type VARCHAR(80), 
    driver_required BOOLEAN, 
    PRIMARY KEY (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    UNIQUE (request_id)
);

CREATE TABLE supplies_request_items (
    id SERIAL NOT NULL, 
    supplies_request_id INTEGER NOT NULL, 
    inventory_item_id INTEGER, 
    item_name VARCHAR(180) NOT NULL, 
    quantity INTEGER NOT NULL, 
    unit VARCHAR(30), 
    PRIMARY KEY (id), 
    FOREIGN KEY(inventory_item_id) REFERENCES inventory_items (id), 
    FOREIGN KEY(supplies_request_id) REFERENCES supplies_request_details (id)
);

INSERT INTO alembic_version (version_num) VALUES ('3704fe124115') RETURNING alembic_version.version_num;

-- Running upgrade 3704fe124115 -> c531b29a42ef

ALTER TABLE vehicle_request_details ADD COLUMN vehicle_id INTEGER;

ALTER TABLE vehicle_request_details ADD CONSTRAINT fk_vehicle_request_vehicle FOREIGN KEY(vehicle_id) REFERENCES vehicles (id);

CREATE INDEX ix_vehicle_request_details_vehicle_id ON vehicle_request_details (vehicle_id);

ALTER TABLE inventory_items ADD COLUMN reserved_quantity INTEGER DEFAULT '0' NOT NULL;

ALTER TABLE inventory_items ADD CONSTRAINT ck_inventory_reserved CHECK (reserved_quantity >= 0 AND reserved_quantity <= quantity_on_hand);

ALTER TABLE supplies_request_details ADD COLUMN holds_stock BOOLEAN DEFAULT false NOT NULL;

UPDATE alembic_version SET version_num='c531b29a42ef' WHERE alembic_version.version_num = '3704fe124115';

-- Running upgrade c531b29a42ef -> 791ec7e24013

CREATE TABLE vehicle_maintenance_windows (
    id SERIAL NOT NULL, 
    vehicle_id INTEGER NOT NULL, 
    start TIMESTAMP WITH TIME ZONE NOT NULL, 
    "end" TIMESTAMP WITH TIME ZONE NOT NULL, 
    reason VARCHAR(300) NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);

CREATE INDEX ix_vehicle_maintenance_windows_vehicle_id ON vehicle_maintenance_windows (vehicle_id);

CREATE TABLE direct_messages (
    id SERIAL NOT NULL, 
    sender_id INTEGER NOT NULL, 
    recipient_id INTEGER NOT NULL, 
    body TEXT NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    read_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(recipient_id) REFERENCES users (id), 
    FOREIGN KEY(sender_id) REFERENCES users (id)
);

CREATE INDEX ix_direct_messages_recipient_id ON direct_messages (recipient_id);

CREATE INDEX ix_direct_messages_sender_id ON direct_messages (sender_id);

CREATE TABLE request_review_steps (
    id SERIAL NOT NULL, 
    request_id INTEGER NOT NULL, 
    stage INTEGER NOT NULL, 
    duty VARCHAR(60) NOT NULL, 
    email VARCHAR(180), 
    department_id INTEGER, 
    state VARCHAR(20) NOT NULL, 
    waiting_since TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    FOREIGN KEY(department_id) REFERENCES departments (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    UNIQUE (request_id, stage)
);

CREATE INDEX ix_request_review_steps_request_id ON request_review_steps (request_id);

CREATE TABLE request_handovers (
    id SERIAL NOT NULL, 
    request_id INTEGER NOT NULL, 
    actor_id INTEGER NOT NULL, 
    kind VARCHAR(20) NOT NULL, 
    person VARCHAR(150) NOT NULL, 
    line_id INTEGER, 
    quantity INTEGER, 
    mileage INTEGER, 
    condition VARCHAR(500), 
    occurred_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(actor_id) REFERENCES users (id), 
    FOREIGN KEY(line_id) REFERENCES supplies_request_items (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id)
);

CREATE INDEX ix_request_handovers_request_id ON request_handovers (request_id);

ALTER TABLE approval_rules ADD COLUMN minimum_cost NUMERIC(12, 2) DEFAULT '0' NOT NULL;

ALTER TABLE users ADD COLUMN session_version INTEGER DEFAULT '1' NOT NULL;

ALTER TABLE users ADD COLUMN duty VARCHAR(30);

UPDATE alembic_version SET version_num='791ec7e24013' WHERE alembic_version.version_num = 'c531b29a42ef';

-- Running upgrade 791ec7e24013 -> 9bb47a6d315c

CREATE TABLE fleet_drivers (
    id SERIAL NOT NULL, 
    name VARCHAR(150) NOT NULL, 
    employee_no VARCHAR(50) NOT NULL, 
    is_active BOOLEAN NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (employee_no)
);

CREATE TABLE service_targets (
    kind VARCHAR(30) NOT NULL, 
    hours INTEGER NOT NULL, 
    PRIMARY KEY (kind)
);

CREATE TABLE cost_centers (
    id SERIAL NOT NULL, 
    code VARCHAR(40) NOT NULL, 
    name VARCHAR(120) NOT NULL, 
    department_id INTEGER, 
    PRIMARY KEY (id), 
    FOREIGN KEY(department_id) REFERENCES departments (id), 
    UNIQUE (code)
);

CREATE INDEX ix_cost_centers_department_id ON cost_centers (department_id);

CREATE TABLE annual_budgets (
    id SERIAL NOT NULL, 
    cost_center_id INTEGER NOT NULL, 
    year INTEGER NOT NULL, 
    "limit" NUMERIC(14, 2) NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(cost_center_id) REFERENCES cost_centers (id), 
    UNIQUE (cost_center_id, year)
);

CREATE TABLE fleet_service_records (
    id SERIAL NOT NULL, 
    vehicle_id INTEGER NOT NULL, 
    actor_id INTEGER NOT NULL, 
    service_date DATE NOT NULL, 
    category VARCHAR(40) NOT NULL, 
    odometer INTEGER NOT NULL, 
    details VARCHAR(500) NOT NULL, 
    next_date DATE, 
    next_odometer INTEGER, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    CONSTRAINT fleet_service_next_date CHECK (next_date IS NULL OR next_date > service_date), 
    CONSTRAINT fleet_service_next_odometer CHECK (next_odometer IS NULL OR next_odometer > odometer), 
    CONSTRAINT fleet_service_odometer_positive CHECK (odometer >= 0), 
    FOREIGN KEY(actor_id) REFERENCES users (id), 
    FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);

CREATE INDEX ix_fleet_service_records_vehicle_id ON fleet_service_records (vehicle_id);

CREATE TABLE review_delegations (
    id SERIAL NOT NULL, 
    primary_id INTEGER NOT NULL, 
    backup_id INTEGER NOT NULL, 
    starts_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    ends_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    reason VARCHAR(300) NOT NULL, 
    revoked_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    CONSTRAINT review_delegation_distinct_users CHECK (primary_id <> backup_id), 
    CONSTRAINT review_delegation_valid_period CHECK (starts_at < ends_at), 
    FOREIGN KEY(backup_id) REFERENCES users (id), 
    FOREIGN KEY(primary_id) REFERENCES users (id)
);

CREATE INDEX ix_review_delegations_backup_id ON review_delegations (backup_id);

CREATE INDEX ix_review_delegations_primary_id ON review_delegations (primary_id);

CREATE TABLE stock_purchase_orders (
    id SERIAL NOT NULL, 
    reference VARCHAR(60) NOT NULL, 
    supplier VARCHAR(150) NOT NULL, 
    status VARCHAR(20) NOT NULL, 
    expected_on DATE, 
    notes VARCHAR(500), 
    creator_id INTEGER NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(creator_id) REFERENCES users (id), 
    UNIQUE (reference)
);

CREATE TABLE fleet_driver_dispatches (
    request_id INTEGER NOT NULL, 
    driver_id INTEGER NOT NULL, 
    assigned_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    assigned_by_id INTEGER NOT NULL, 
    PRIMARY KEY (request_id), 
    FOREIGN KEY(assigned_by_id) REFERENCES users (id), 
    FOREIGN KEY(driver_id) REFERENCES fleet_drivers (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id)
);

CREATE INDEX ix_fleet_driver_dispatches_driver_id ON fleet_driver_dispatches (driver_id);

CREATE TABLE fleet_incidents (
    id SERIAL NOT NULL, 
    vehicle_id INTEGER NOT NULL, 
    request_id INTEGER, 
    reporter_id INTEGER NOT NULL, 
    category VARCHAR(30) NOT NULL, 
    summary VARCHAR(160) NOT NULL, 
    details VARCHAR(1000) NOT NULL, 
    occurred_on DATE NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    resolved_at TIMESTAMP WITH TIME ZONE, 
    resolution VARCHAR(500), 
    PRIMARY KEY (id), 
    FOREIGN KEY(reporter_id) REFERENCES users (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    FOREIGN KEY(vehicle_id) REFERENCES vehicles (id)
);

CREATE INDEX ix_fleet_incidents_request_id ON fleet_incidents (request_id);

CREATE INDEX ix_fleet_incidents_vehicle_id ON fleet_incidents (vehicle_id);

CREATE TABLE request_comments (
    id SERIAL NOT NULL, 
    request_id INTEGER NOT NULL, 
    author_id INTEGER NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    body TEXT NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(author_id) REFERENCES users (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id) ON DELETE CASCADE
);

CREATE INDEX ix_request_comments_request_id ON request_comments (request_id);

CREATE TABLE stock_movements (
    id SERIAL NOT NULL, 
    inventory_id INTEGER NOT NULL, 
    supply_request_id INTEGER, 
    order_id INTEGER, 
    actor_id INTEGER, 
    kind VARCHAR(30) NOT NULL, 
    on_hand_before INTEGER NOT NULL, 
    on_hand_after INTEGER NOT NULL, 
    reserved_before INTEGER NOT NULL, 
    reserved_after INTEGER NOT NULL, 
    reason VARCHAR(500) NOT NULL, 
    occurred_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(actor_id) REFERENCES users (id), 
    FOREIGN KEY(inventory_id) REFERENCES inventory_items (id), 
    FOREIGN KEY(order_id) REFERENCES stock_purchase_orders (id), 
    FOREIGN KEY(supply_request_id) REFERENCES requests (id)
);

CREATE INDEX ix_stock_movements_inventory_id ON stock_movements (inventory_id);

CREATE INDEX ix_stock_movements_order_id ON stock_movements (order_id);

CREATE INDEX ix_stock_movements_supply_request_id ON stock_movements (supply_request_id);

CREATE TABLE stock_purchase_lines (
    id SERIAL NOT NULL, 
    order_id INTEGER NOT NULL, 
    inventory_id INTEGER NOT NULL, 
    unit VARCHAR(30) NOT NULL, 
    quantity INTEGER NOT NULL, 
    received INTEGER NOT NULL, 
    PRIMARY KEY (id), 
    CONSTRAINT ck_stock_purchase_received CHECK (quantity > 0 AND received >= 0 AND received <= quantity), 
    FOREIGN KEY(inventory_id) REFERENCES inventory_items (id), 
    FOREIGN KEY(order_id) REFERENCES stock_purchase_orders (id), 
    CONSTRAINT uq_stock_purchase_item UNIQUE (order_id, inventory_id)
);

CREATE INDEX ix_stock_purchase_lines_inventory_id ON stock_purchase_lines (inventory_id);

CREATE INDEX ix_stock_purchase_lines_order_id ON stock_purchase_lines (order_id);

CREATE TABLE travel_settlements (
    id SERIAL NOT NULL, 
    request_id INTEGER NOT NULL, 
    status VARCHAR(24) NOT NULL, 
    total NUMERIC(14, 2) NOT NULL, 
    notes VARCHAR(1000), 
    review_note VARCHAR(1000), 
    payment_reference VARCHAR(100), 
    reviewed_by_id INTEGER, 
    paid_by_id INTEGER, 
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(paid_by_id) REFERENCES users (id), 
    FOREIGN KEY(request_id) REFERENCES requests (id), 
    FOREIGN KEY(reviewed_by_id) REFERENCES users (id), 
    UNIQUE (request_id)
);

CREATE TABLE review_coverage_state (
    step_id INTEGER NOT NULL, 
    assignee_id INTEGER, 
    escalated_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (step_id), 
    FOREIGN KEY(assignee_id) REFERENCES users (id), 
    FOREIGN KEY(step_id) REFERENCES request_review_steps (id) ON DELETE CASCADE
);

CREATE TABLE travel_expenses (
    id SERIAL NOT NULL, 
    settlement_id INTEGER NOT NULL, 
    expense_date DATE NOT NULL, 
    category VARCHAR(30) NOT NULL, 
    description VARCHAR(250) NOT NULL, 
    amount NUMERIC(12, 2) NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(settlement_id) REFERENCES travel_settlements (id)
);

CREATE INDEX ix_travel_expenses_settlement_id ON travel_expenses (settlement_id);

ALTER TABLE requests ADD COLUMN assignee_id INTEGER;

ALTER TABLE requests ADD COLUMN due_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE requests ADD COLUMN cost_center_id INTEGER;

ALTER TABLE requests ADD COLUMN budget_year INTEGER;

ALTER TABLE requests ADD COLUMN planned_cost NUMERIC(14, 2);

ALTER TABLE requests ADD COLUMN finance_required BOOLEAN DEFAULT false NOT NULL;

CREATE INDEX ix_requests_assignee_id ON requests (assignee_id);

CREATE INDEX ix_requests_cost_center_id ON requests (cost_center_id);

CREATE INDEX ix_requests_due_at ON requests (due_at);

ALTER TABLE requests ADD CONSTRAINT fk_requests_cost_center FOREIGN KEY(cost_center_id) REFERENCES cost_centers (id);

ALTER TABLE requests ADD CONSTRAINT fk_requests_assignee FOREIGN KEY(assignee_id) REFERENCES users (id);

UPDATE requests SET due_at = created_at + CASE request_type
                WHEN 'travel' THEN INTERVAL '120 hours' ELSE INTERVAL '72 hours' END
            WHERE created_at IS NOT NULL AND due_at IS NULL;

ALTER TABLE supplies_request_items ADD COLUMN unit_cost NUMERIC(12, 2);

UPDATE alembic_version SET version_num='9bb47a6d315c' WHERE alembic_version.version_num = '791ec7e24013';

-- Running upgrade 9bb47a6d315c -> 3e41c8bf7260

CREATE TABLE employees (
    employee_id VARCHAR(100) NOT NULL, 
    full_name VARCHAR(180) NOT NULL, 
    work_email VARCHAR(254), 
    department VARCHAR(120), 
    job_title VARCHAR(150), 
    supervisor_employee_id VARCHAR(100), 
    supervisor_name VARCHAR(180), 
    employment_status VARCHAR(40) NOT NULL, 
    source_updated_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (employee_id), 
    CONSTRAINT ck_employees_employee_id CHECK (length(trim(employee_id)) > 0), 
    CONSTRAINT ck_employees_full_name CHECK (length(trim(full_name)) > 0), 
    CONSTRAINT ck_employees_status CHECK (length(trim(employment_status)) > 0)
);

CREATE INDEX ix_employees_department ON employees (department);

CREATE INDEX ix_employees_employment_status ON employees (employment_status);

UPDATE alembic_version SET version_num='3e41c8bf7260' WHERE alembic_version.version_num = '9bb47a6d315c';

-- Running upgrade 3e41c8bf7260 -> 2a93ea27ed51

CREATE TABLE custom_columns (
    id SERIAL NOT NULL,
    collection VARCHAR(40) NOT NULL,
    label VARCHAR(80) NOT NULL,
    label_key VARCHAR(240) NOT NULL,
    kind VARCHAR(24) NOT NULL,
    choices JSON NOT NULL,
    active BOOLEAN DEFAULT true NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (collection, label_key)
);

CREATE TABLE inventory_units (
    id SERIAL NOT NULL,
    code VARCHAR(30) NOT NULL,
    label VARCHAR(60) NOT NULL,
    is_active BOOLEAN DEFAULT true NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (code)
);

CREATE TABLE custom_values (
    column_id INTEGER NOT NULL,
    record_key VARCHAR(120) NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (column_id, record_key),
    FOREIGN KEY(column_id) REFERENCES custom_columns (id)
);

CREATE TABLE custom_column_views (
    user_id INTEGER NOT NULL,
    collection VARCHAR(40) NOT NULL,
    order_ids JSON NOT NULL,
    hidden_ids JSON NOT NULL,
    PRIMARY KEY (user_id, collection),
    FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE vehicle_closeouts (
    request_id INTEGER NOT NULL,
    return_handover_id INTEGER NOT NULL,
    notes VARCHAR(1000),
    maintenance_required BOOLEAN DEFAULT false NOT NULL,
    PRIMARY KEY (request_id),
    FOREIGN KEY(request_id) REFERENCES requests (id),
    FOREIGN KEY(return_handover_id) REFERENCES request_handovers (id),
    UNIQUE (return_handover_id)
);

CREATE TABLE vehicle_maintenance_holds (
    id SERIAL NOT NULL,
    vehicle_id INTEGER NOT NULL,
    closeout_id INTEGER NOT NULL,
    opened_at TIMESTAMP WITH TIME ZONE NOT NULL,
    cleared_at TIMESTAMP WITH TIME ZONE,
    cleared_by_id INTEGER,
    cleared_reason VARCHAR(500),
    PRIMARY KEY (id),
    FOREIGN KEY(cleared_by_id) REFERENCES users (id),
    FOREIGN KEY(closeout_id) REFERENCES vehicle_closeouts (request_id),
    FOREIGN KEY(vehicle_id) REFERENCES vehicles (id),
    UNIQUE (closeout_id)
);

CREATE INDEX ix_vehicle_maintenance_holds_vehicle_id ON vehicle_maintenance_holds (vehicle_id);

CREATE UNIQUE INDEX uq_fleet_open_maintenance_hold ON vehicle_maintenance_holds (vehicle_id) WHERE cleared_at IS NULL;

CREATE TABLE vehicle_return_expenses (
    id SERIAL NOT NULL,
    closeout_id INTEGER NOT NULL,
    category VARCHAR(24) NOT NULL,
    description VARCHAR(250) NOT NULL,
    amount NUMERIC(12, 2) NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT vehicle_return_expense_nonnegative CHECK (amount >= 0),
    FOREIGN KEY(closeout_id) REFERENCES vehicle_closeouts (request_id)
);

CREATE INDEX ix_vehicle_return_expenses_closeout_id ON vehicle_return_expenses (closeout_id);

CREATE TABLE vehicle_return_issues (
    id SERIAL NOT NULL,
    closeout_id INTEGER NOT NULL,
    kind VARCHAR(24) NOT NULL,
    description VARCHAR(500) NOT NULL,
    estimate NUMERIC(12, 2),
    PRIMARY KEY (id),
    CONSTRAINT vehicle_return_issue_nonnegative CHECK (estimate IS NULL OR estimate >= 0),
    FOREIGN KEY(closeout_id) REFERENCES vehicle_closeouts (request_id)
);

CREATE INDEX ix_vehicle_return_issues_closeout_id ON vehicle_return_issues (closeout_id);

ALTER TABLE inventory_items ADD COLUMN additional_details VARCHAR(1000);

INSERT INTO inventory_units (code, label) VALUES ('pcs', 'Pc/s');

INSERT INTO inventory_units (code, label) VALUES ('box', 'Box/es');

INSERT INTO inventory_units (code, label) VALUES ('packs', 'Pack/s');

INSERT INTO inventory_units (code, label) VALUES ('roll', 'Roll/s');

INSERT INTO inventory_units (code, label) VALUES ('unit', 'Unit/s');

INSERT INTO inventory_units (code, label) VALUES ('user', 'User/s');

INSERT INTO inventory_units (code, label) VALUES ('gal', 'Gal/s');

INSERT INTO inventory_units (code, label) VALUES ('ltr', 'Ltr/s');

INSERT INTO inventory_units (code, label) VALUES ('pail', 'Pail/s');

INSERT INTO inventory_units (code, label) VALUES ('bundle', 'Bundle/s');

INSERT INTO inventory_units (code, label) VALUES ('meter', 'Meter/s');

INSERT INTO inventory_units (code, label) VALUES ('ream', 'Ream/s');

INSERT INTO inventory_units (code, label) VALUES ('yard', 'Yard/s');

INSERT INTO inventory_units (code, label) VALUES ('lot', 'Lot/s');

INSERT INTO inventory_units (code, label) SELECT min(trim(inventory_items.unit)) AS min_1, min(trim(inventory_items.unit)) AS min_2
FROM inventory_items
WHERE trim(inventory_items.unit) != '' AND (lower(trim(inventory_items.unit)) NOT IN ('box', 'box/es', 'boxes', 'bundle', 'bundle/s', 'bundles', 'gal', 'gal/s', 'gallon', 'gallons', 'gals', 'l', 'liter', 'liters', 'litre', 'litres', 'lot', 'lot/s', 'lots', 'ltr', 'ltr/s', 'ltrs', 'm', 'meter', 'meter/s', 'meters', 'metre', 'metres', 'pack', 'pack/s', 'packs', 'pail', 'pail/s', 'pails', 'pc', 'pc/s', 'pcs', 'piece', 'pieces', 'ream', 'ream/s', 'reams', 'roll', 'roll/s', 'rolls', 'unit', 'unit/s', 'units', 'user', 'user/s', 'users', 'yard', 'yard/s', 'yards', 'yd', 'yds')) GROUP BY lower(trim(inventory_items.unit));

UPDATE alembic_version SET version_num='2a93ea27ed51' WHERE alembic_version.version_num = '3e41c8bf7260';

-- Running upgrade 2a93ea27ed51 -> 89a2cf37f013

CREATE TABLE event_templates (
    id SERIAL NOT NULL,
    name VARCHAR(100) NOT NULL,
    purpose VARCHAR(1000) NOT NULL,
    venue VARCHAR(160),
    setup_minutes INTEGER DEFAULT '0' NOT NULL,
    teardown_minutes INTEGER DEFAULT '0' NOT NULL,
    task_titles JSON NOT NULL,
    active BOOLEAN DEFAULT true NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (name)
);

CREATE TABLE managed_events (
    id SERIAL NOT NULL,
    reference_no VARCHAR(40) NOT NULL,
    name VARCHAR(180) NOT NULL,
    purpose VARCHAR(2000) NOT NULL,
    venue VARCHAR(160) NOT NULL,
    venue_key VARCHAR(480) NOT NULL,
    starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
    ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
    blocking_starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
    blocking_ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
    setup_minutes INTEGER DEFAULT '0' NOT NULL,
    teardown_minutes INTEGER DEFAULT '0' NOT NULL,
    expected_attendance INTEGER NOT NULL,
    requester_id INTEGER NOT NULL,
    department_id INTEGER NOT NULL,
    department_approver_id INTEGER NOT NULL,
    department_reviewed_by_id INTEGER,
    assignee_id INTEGER,
    template_id INTEGER,
    cost_center_id INTEGER,
    budget_estimate NUMERIC(14, 2) DEFAULT '0' NOT NULL,
    budget_approved NUMERIC(14, 2),
    actual_cost NUMERIC(14, 2),
    visibility VARCHAR(12) NOT NULL,
    status VARCHAR(24) NOT NULL,
    due_at TIMESTAMP WITH TIME ZONE,
    override_reason VARCHAR(1000),
    approved_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_managed_events_status CHECK (status IN ('Pending Department', 'Pending Admin', 'Revision Requested', 'Approved', 'Rejected', 'Cancelled', 'Closed')),
    CONSTRAINT ck_managed_events_visibility CHECK (visibility IN ('Company', 'Private')),
    CONSTRAINT ck_managed_events_blocking_time CHECK (blocking_starts_at <= starts_at AND blocking_ends_at >= ends_at),
    CONSTRAINT ck_managed_events_cost CHECK (budget_estimate >= 0 AND budget_approved >= 0 AND actual_cost >= 0),
    CONSTRAINT ck_managed_events_capacity CHECK (setup_minutes >= 0 AND teardown_minutes >= 0 AND expected_attendance > 0),
    CONSTRAINT ck_managed_events_time CHECK (starts_at < ends_at),
    FOREIGN KEY(assignee_id) REFERENCES users (id),
    FOREIGN KEY(cost_center_id) REFERENCES cost_centers (id),
    FOREIGN KEY(department_approver_id) REFERENCES users (id),
    FOREIGN KEY(department_id) REFERENCES departments (id),
    FOREIGN KEY(department_reviewed_by_id) REFERENCES users (id),
    FOREIGN KEY(requester_id) REFERENCES users (id),
    FOREIGN KEY(template_id) REFERENCES event_templates (id),
    UNIQUE (reference_no)
);

CREATE INDEX ix_managed_events_assignee_id ON managed_events (assignee_id);

CREATE INDEX ix_managed_events_cost_center_id ON managed_events (cost_center_id);

CREATE INDEX ix_managed_events_department_approver_id ON managed_events (department_approver_id);

CREATE INDEX ix_managed_events_department_id ON managed_events (department_id);

CREATE INDEX ix_managed_events_requester_id ON managed_events (requester_id);

CREATE INDEX ix_managed_events_starts_at ON managed_events (starts_at);

CREATE INDEX ix_managed_events_status ON managed_events (status);

CREATE INDEX ix_managed_events_venue_window ON managed_events (venue_key, status, blocking_starts_at, blocking_ends_at);

CREATE TABLE event_history (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    actor_id INTEGER NOT NULL,
    action VARCHAR(50) NOT NULL,
    details VARCHAR(2000),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(actor_id) REFERENCES users (id),
    FOREIGN KEY(event_id) REFERENCES managed_events (id)
);

CREATE INDEX ix_event_history_event_id ON event_history (event_id);

CREATE TABLE event_inventory_lines (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    inventory_id INTEGER,
    description VARCHAR(180) NOT NULL,
    unit VARCHAR(30),
    quantity INTEGER NOT NULL,
    essential BOOLEAN NOT NULL,
    reusable BOOLEAN NOT NULL,
    active BOOLEAN NOT NULL,
    catalog_requested BOOLEAN NOT NULL,
    reserved INTEGER NOT NULL,
    issued INTEGER NOT NULL,
    returned INTEGER NOT NULL,
    written_off INTEGER NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_event_inventory_quantities CHECK (quantity > 0 AND reserved >= 0 AND issued >= 0 AND reserved + issued <= quantity AND returned >= 0 AND written_off >= 0 AND returned + written_off <= issued),
    FOREIGN KEY(event_id) REFERENCES managed_events (id),
    FOREIGN KEY(inventory_id) REFERENCES inventory_items (id)
);

CREATE INDEX ix_event_inventory_lines_event_id ON event_inventory_lines (event_id);

CREATE INDEX ix_event_inventory_lines_inventory_id ON event_inventory_lines (inventory_id);

CREATE TABLE event_tasks (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    title VARCHAR(160) NOT NULL,
    assignee_id INTEGER,
    due_at TIMESTAMP WITH TIME ZONE,
    completed_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(assignee_id) REFERENCES users (id),
    FOREIGN KEY(event_id) REFERENCES managed_events (id)
);

CREATE INDEX ix_event_tasks_event_id ON event_tasks (event_id);

CREATE TABLE event_wishlist (
    id SERIAL NOT NULL,
    line_id INTEGER NOT NULL,
    purchase_order_id INTEGER,
    quantity INTEGER NOT NULL,
    status VARCHAR(24) NOT NULL,
    expected_on DATE,
    note VARCHAR(500),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(line_id) REFERENCES event_inventory_lines (id),
    FOREIGN KEY(purchase_order_id) REFERENCES stock_purchase_orders (id),
    UNIQUE (line_id)
);

ALTER TABLE notifications ADD COLUMN event_id INTEGER;

ALTER TABLE notifications ADD CONSTRAINT fk_notification_event FOREIGN KEY(event_id) REFERENCES managed_events (id);

UPDATE alembic_version SET version_num='89a2cf37f013' WHERE alembic_version.version_num = '2a93ea27ed51';

-- Running upgrade 89a2cf37f013 -> c0b519f4e628

CREATE TABLE venues (
    id SERIAL NOT NULL,
    name VARCHAR(180) NOT NULL,
    name_key VARCHAR(480) NOT NULL,
    address VARCHAR(500) NOT NULL,
    map_url VARCHAR(500),
    kind VARCHAR(12) NOT NULL,
    capacity INTEGER NOT NULL,
    setup_minutes INTEGER DEFAULT '0' NOT NULL,
    teardown_minutes INTEGER DEFAULT '0' NOT NULL,
    opens_at TIME WITHOUT TIME ZONE,
    closes_at TIME WITHOUT TIME ZONE,
    accessibility VARCHAR(500),
    parking_and_loading VARCHAR(500),
    contact_name VARCHAR(150),
    contact_email VARCHAR(180),
    contact_phone VARCHAR(60),
    payment_method VARCHAR(30) NOT NULL,
    payment_terms VARCHAR(500),
    payment_account BYTEA,
    rental_fee NUMERIC(14, 2) DEFAULT '0' NOT NULL,
    deposit NUMERIC(14, 2) DEFAULT '0' NOT NULL,
    balance_terms VARCHAR(500),
    cancellation_terms VARCHAR(500),
    active BOOLEAN DEFAULT true NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_venues_kind CHECK (kind IN ('Internal', 'External')),
    CONSTRAINT ck_venues_hours CHECK ((opens_at IS NULL AND closes_at IS NULL) OR (opens_at IS NOT NULL AND closes_at IS NOT NULL AND opens_at < closes_at)),
    CONSTRAINT ck_venues_capacity CHECK (capacity > 0),
    CONSTRAINT ck_venues_rental CHECK (rental_fee >= 0 AND deposit >= 0),
    CONSTRAINT ck_venues_buffers CHECK (setup_minutes >= 0 AND teardown_minutes >= 0),
    UNIQUE (name_key)
);

CREATE TABLE venue_spaces (
    id SERIAL NOT NULL,
    venue_id INTEGER NOT NULL,
    name VARCHAR(180) NOT NULL,
    name_key VARCHAR(480) NOT NULL,
    capacity INTEGER NOT NULL,
    layout VARCHAR(500),
    active BOOLEAN DEFAULT true NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_venue_spaces_capacity CHECK (capacity > 0),
    FOREIGN KEY(venue_id) REFERENCES venues (id),
    CONSTRAINT uq_venue_spaces_name UNIQUE (venue_id, name_key)
);

CREATE INDEX ix_venue_spaces_venue_id ON venue_spaces (venue_id);

CREATE TABLE venue_blackouts (
    id SERIAL NOT NULL,
    venue_id INTEGER NOT NULL,
    space_id INTEGER,
    starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
    ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
    reason VARCHAR(500) NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_venue_blackouts_window CHECK (starts_at < ends_at),
    FOREIGN KEY(space_id) REFERENCES venue_spaces (id),
    FOREIGN KEY(venue_id) REFERENCES venues (id)
);

CREATE INDEX ix_venue_blackouts_space_id ON venue_blackouts (space_id);

CREATE INDEX ix_venue_blackouts_venue_id ON venue_blackouts (venue_id);

CREATE TABLE venue_resources (
    id SERIAL NOT NULL,
    venue_id INTEGER NOT NULL,
    space_id INTEGER,
    inventory_id INTEGER,
    name VARCHAR(180) NOT NULL,
    quantity INTEGER NOT NULL,
    unit VARCHAR(30) NOT NULL,
    included BOOLEAN DEFAULT true NOT NULL,
    requires_confirmation BOOLEAN DEFAULT false NOT NULL,
    extra_fee NUMERIC(14, 2) DEFAULT '0' NOT NULL,
    active BOOLEAN DEFAULT true NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_venue_resources_fee CHECK (extra_fee >= 0),
    CONSTRAINT ck_venue_resources_quantity CHECK (quantity > 0),
    FOREIGN KEY(inventory_id) REFERENCES inventory_items (id),
    FOREIGN KEY(space_id) REFERENCES venue_spaces (id),
    FOREIGN KEY(venue_id) REFERENCES venues (id)
);

CREATE INDEX ix_venue_resources_inventory_id ON venue_resources (inventory_id);

CREATE INDEX ix_venue_resources_space_id ON venue_resources (space_id);

CREATE INDEX ix_venue_resources_venue_id ON venue_resources (venue_id);

CREATE TABLE venue_suggestions (
    id SERIAL NOT NULL,
    requester_id INTEGER NOT NULL,
    reviewed_by_id INTEGER,
    venue_id INTEGER,
    name VARCHAR(180) NOT NULL,
    address VARCHAR(500) NOT NULL,
    kind VARCHAR(12) NOT NULL,
    note VARCHAR(1000),
    decision_note VARCHAR(500),
    status VARCHAR(24) DEFAULT 'Submitted' NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    reviewed_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT ck_venue_suggestions_status CHECK (status IN ('Submitted', 'Registered', 'Declined')),
    FOREIGN KEY(requester_id) REFERENCES users (id),
    FOREIGN KEY(reviewed_by_id) REFERENCES users (id),
    FOREIGN KEY(venue_id) REFERENCES venues (id)
);

CREATE INDEX ix_venue_suggestions_requester_id ON venue_suggestions (requester_id);

CREATE INDEX ix_venue_suggestions_status ON venue_suggestions (status);

CREATE TABLE event_venue_needs (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    inventory_id INTEGER NOT NULL,
    description VARCHAR(180) NOT NULL,
    unit VARCHAR(30) NOT NULL,
    requested_quantity INTEGER NOT NULL,
    venue_limit INTEGER NOT NULL,
    confirmed_quantity INTEGER,
    shared_confirmed_quantity INTEGER,
    essential BOOLEAN NOT NULL,
    reusable BOOLEAN NOT NULL,
    includes_paid_items BOOLEAN NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_event_venue_need_quantities CHECK (requested_quantity > 0 AND venue_limit > 0 AND venue_limit <= requested_quantity AND (confirmed_quantity IS NULL OR (confirmed_quantity >= 0 AND confirmed_quantity <= venue_limit))),
    CONSTRAINT ck_event_venue_need_shared_quantities CHECK (shared_confirmed_quantity IS NULL OR (shared_confirmed_quantity >= 0 AND shared_confirmed_quantity <= confirmed_quantity)),
    FOREIGN KEY(event_id) REFERENCES managed_events (id),
    FOREIGN KEY(inventory_id) REFERENCES inventory_items (id),
    UNIQUE (event_id, inventory_id)
);

CREATE INDEX ix_event_venue_needs_event_id ON event_venue_needs (event_id);

ALTER TABLE managed_events ADD COLUMN venue_id INTEGER;

ALTER TABLE managed_events ADD COLUMN venue_space_id INTEGER;

ALTER TABLE managed_events ADD COLUMN venue_address VARCHAR(500);

ALTER TABLE managed_events ADD COLUMN venue_kind VARCHAR(12);

ALTER TABLE managed_events ADD COLUMN venue_confirmed_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE managed_events ADD COLUMN venue_confirmation_note VARCHAR(500);

ALTER TABLE managed_events ALTER COLUMN venue TYPE VARCHAR(363);

CREATE INDEX ix_managed_events_venue_id ON managed_events (venue_id);

CREATE INDEX ix_managed_events_venue_space_id ON managed_events (venue_space_id);

ALTER TABLE managed_events ADD CONSTRAINT fk_managed_event_venue FOREIGN KEY(venue_id) REFERENCES venues (id);

ALTER TABLE managed_events ADD CONSTRAINT fk_managed_event_venue_space FOREIGN KEY(venue_space_id) REFERENCES venue_spaces (id);

UPDATE alembic_version SET version_num='c0b519f4e628' WHERE alembic_version.version_num = '89a2cf37f013';

-- Running upgrade c0b519f4e628 -> 84c6d2ea7194

CREATE TABLE event_attendees (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    user_id INTEGER,
    guest_name VARCHAR(150),
    organization VARCHAR(150),
    status VARCHAR(16) NOT NULL,
    checkin_code VARCHAR(16) NOT NULL,
    requested_at TIMESTAMP WITH TIME ZONE NOT NULL,
    checked_in_at TIMESTAMP WITH TIME ZONE,
    checked_in_by_id INTEGER,
    checkin_method VARCHAR(12),
    PRIMARY KEY (id),
    CONSTRAINT ck_event_attendee_checkin CHECK (checked_in_at IS NULL OR status = 'Confirmed'),
    CONSTRAINT ck_event_attendee_checkin_method CHECK (checkin_method IS NULL OR checkin_method IN ('QR', 'Roster', 'Correction')),
    CONSTRAINT ck_event_attendee_status CHECK (status IN ('Invited', 'Confirmed', 'Waitlisted', 'Cancelled')),
    CONSTRAINT ck_event_attendee_identity CHECK ((user_id IS NULL AND guest_name IS NOT NULL) OR (user_id IS NOT NULL AND guest_name IS NULL)),
    FOREIGN KEY(checked_in_by_id) REFERENCES users (id),
    FOREIGN KEY(event_id) REFERENCES managed_events (id),
    FOREIGN KEY(user_id) REFERENCES users (id),
    UNIQUE (event_id, checkin_code),
    UNIQUE (event_id, user_id)
);

CREATE INDEX ix_event_attendee_status ON event_attendees (event_id, status);

CREATE INDEX ix_event_attendees_event_id ON event_attendees (event_id);

CREATE TABLE event_budget_versions (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    number INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL,
    total NUMERIC(14, 2) NOT NULL,
    change_reason VARCHAR(1000),
    review_note VARCHAR(1000),
    creator_id INTEGER NOT NULL,
    submitted_by_id INTEGER,
    reviewed_by_id INTEGER,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    submitted_at TIMESTAMP WITH TIME ZONE,
    reviewed_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT ck_event_budget_version_status CHECK (status IN ('Draft', 'Submitted', 'Returned', 'Approved', 'Withdrawn')),
    CONSTRAINT ck_event_budget_version_total CHECK (number > 0 AND total >= 0),
    FOREIGN KEY(creator_id) REFERENCES users (id),
    FOREIGN KEY(event_id) REFERENCES managed_events (id),
    FOREIGN KEY(reviewed_by_id) REFERENCES users (id),
    FOREIGN KEY(submitted_by_id) REFERENCES users (id),
    CONSTRAINT uq_event_budget_number UNIQUE (event_id, number)
);

CREATE INDEX ix_event_budget_versions_event_id ON event_budget_versions (event_id);

CREATE TABLE event_registration (
    event_id INTEGER NOT NULL,
    mode VARCHAR(24) NOT NULL,
    capacity INTEGER NOT NULL,
    deadline_at TIMESTAMP WITH TIME ZONE NOT NULL,
    accepting BOOLEAN DEFAULT true NOT NULL,
    allow_external BOOLEAN DEFAULT false NOT NULL,
    finalized_at TIMESTAMP WITH TIME ZONE,
    finalized_by_id INTEGER,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (event_id),
    CONSTRAINT ck_event_registration_mode CHECK (mode IN ('Open employees', 'Invite only')),
    CONSTRAINT ck_event_registration_capacity CHECK (capacity > 0),
    FOREIGN KEY(event_id) REFERENCES managed_events (id),
    FOREIGN KEY(finalized_by_id) REFERENCES users (id)
);

CREATE TABLE event_attendance_log (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    attendee_id INTEGER,
    actor_id INTEGER,
    action VARCHAR(50) NOT NULL,
    note VARCHAR(500),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(actor_id) REFERENCES users (id),
    FOREIGN KEY(attendee_id) REFERENCES event_attendees (id),
    FOREIGN KEY(event_id) REFERENCES managed_events (id)
);

CREATE INDEX ix_event_attendance_log_event_id ON event_attendance_log (event_id);

CREATE TABLE event_budget_lines (
    id SERIAL NOT NULL,
    version_id INTEGER NOT NULL,
    phase VARCHAR(16) NOT NULL,
    category VARCHAR(40) NOT NULL,
    description VARCHAR(250) NOT NULL,
    cost_center_id INTEGER,
    quantity NUMERIC(12, 3) NOT NULL,
    unit_cost NUMERIC(14, 2) NOT NULL,
    amount NUMERIC(14, 2) NOT NULL,
    needed_on DATE,
    PRIMARY KEY (id),
    CONSTRAINT ck_event_budget_line_amount CHECK (quantity > 0 AND unit_cost >= 0 AND amount >= 0),
    FOREIGN KEY(cost_center_id) REFERENCES cost_centers (id),
    FOREIGN KEY(version_id) REFERENCES event_budget_versions (id)
);

CREATE INDEX ix_event_budget_lines_cost_center_id ON event_budget_lines (cost_center_id);

CREATE INDEX ix_event_budget_lines_version_id ON event_budget_lines (version_id);

CREATE TABLE event_invites (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    attendee_id INTEGER,
    token_hash VARCHAR(64) NOT NULL,
    label VARCHAR(100) NOT NULL,
    created_by_id INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    revoked_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(attendee_id) REFERENCES event_attendees (id),
    FOREIGN KEY(created_by_id) REFERENCES users (id),
    FOREIGN KEY(event_id) REFERENCES managed_events (id),
    UNIQUE (attendee_id),
    UNIQUE (token_hash)
);

CREATE INDEX ix_event_invites_event_id ON event_invites (event_id);

CREATE TABLE event_expenses (
    id SERIAL NOT NULL,
    event_id INTEGER NOT NULL,
    phase VARCHAR(16) NOT NULL,
    category VARCHAR(40) NOT NULL,
    description VARCHAR(250) NOT NULL,
    status VARCHAR(16) NOT NULL,
    budget_line_id INTEGER,
    cost_center_id INTEGER,
    source_type VARCHAR(20) NOT NULL,
    purchase_order_id INTEGER,
    inventory_line_id INTEGER,
    venue_id INTEGER,
    vendor VARCHAR(180),
    reference VARCHAR(120),
    invoice_key VARCHAR(500),
    incurred_on DATE NOT NULL,
    quantity NUMERIC(12, 3) NOT NULL,
    unit_cost NUMERIC(14, 2) NOT NULL,
    amount NUMERIC(14, 2) NOT NULL,
    committed_amount NUMERIC(14, 2) NOT NULL,
    deposit_paid NUMERIC(14, 2) NOT NULL,
    deposit_reference VARCHAR(120),
    variance_reason VARCHAR(1000),
    review_note VARCHAR(1000),
    payment_reference VARCHAR(120),
    paid_on DATE,
    creator_id INTEGER NOT NULL,
    submitted_by_id INTEGER,
    reviewed_by_id INTEGER,
    paid_by_id INTEGER,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    submitted_at TIMESTAMP WITH TIME ZONE,
    reviewed_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT ck_event_expense_status CHECK (status IN ('Draft', 'Committed', 'Submitted', 'Returned', 'Verified', 'Paid', 'Voided')),
    CONSTRAINT ck_event_expense_amounts CHECK (quantity > 0 AND unit_cost >= 0 AND amount > 0 AND committed_amount >= 0 AND deposit_paid >= 0 AND deposit_paid <= amount),
    FOREIGN KEY(budget_line_id) REFERENCES event_budget_lines (id),
    FOREIGN KEY(cost_center_id) REFERENCES cost_centers (id),
    FOREIGN KEY(creator_id) REFERENCES users (id),
    FOREIGN KEY(event_id) REFERENCES managed_events (id),
    FOREIGN KEY(inventory_line_id) REFERENCES event_inventory_lines (id),
    FOREIGN KEY(paid_by_id) REFERENCES users (id),
    FOREIGN KEY(purchase_order_id) REFERENCES stock_purchase_orders (id),
    FOREIGN KEY(reviewed_by_id) REFERENCES users (id),
    FOREIGN KEY(submitted_by_id) REFERENCES users (id),
    FOREIGN KEY(venue_id) REFERENCES venues (id),
    CONSTRAINT uq_event_expense_invoice UNIQUE (event_id, invoice_key)
);

CREATE INDEX ix_event_expenses_budget_line_id ON event_expenses (budget_line_id);

CREATE INDEX ix_event_expenses_cost_center_id ON event_expenses (cost_center_id);

CREATE INDEX ix_event_expenses_event_id ON event_expenses (event_id);

CREATE INDEX ix_event_expenses_status ON event_expenses (status);

CREATE TABLE event_expense_receipts (
    id SERIAL NOT NULL,
    expense_id INTEGER NOT NULL,
    uploaded_by_id INTEGER NOT NULL,
    original_filename VARCHAR(255) NOT NULL,
    stored_filename VARCHAR(255) NOT NULL,
    byte_size INTEGER NOT NULL,
    content_type VARCHAR(120) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_event_expense_receipt_size CHECK (byte_size > 0),
    FOREIGN KEY(expense_id) REFERENCES event_expenses (id),
    FOREIGN KEY(uploaded_by_id) REFERENCES users (id),
    UNIQUE (stored_filename)
);

CREATE INDEX ix_event_expense_receipts_expense_id ON event_expense_receipts (expense_id);

UPDATE alembic_version SET version_num='84c6d2ea7194' WHERE alembic_version.version_num = 'c0b519f4e628';

COMMIT;

