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

COMMIT;

