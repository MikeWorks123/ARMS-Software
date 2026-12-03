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

COMMIT;

