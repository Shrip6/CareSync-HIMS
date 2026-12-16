CREATE DATABASE IF NOT EXISTS hims_db;
USE hims_db;

-- 1. USERS
CREATE TABLE users (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    username VARCHAR(60) NOT NULL UNIQUE,
    email VARCHAR(150) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('Admin','Reception','Doctor','Nurse','Billing','Lab')
        NOT NULL DEFAULT 'Reception',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 2. PATIENTS
CREATE TABLE patients (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    uhid VARCHAR(30) NOT NULL UNIQUE,
    full_name VARCHAR(150) NOT NULL,
    date_of_birth DATE,
    gender ENUM('Male','Female','Other','Prefer not to say') NOT NULL,
    phone VARCHAR(20) NOT NULL,
    address TEXT,
    emergency_contact_name VARCHAR(120),
    emergency_contact_phone VARCHAR(20),
    emergency_contact_relation VARCHAR(50),
    created_by BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,

    FOREIGN KEY (created_by) REFERENCES users(id)
        ON DELETE SET NULL,
    INDEX idx_patient_name (full_name),
    INDEX idx_patient_phone (phone)
) ENGINE=InnoDB;

-- 3. DOCTORS
CREATE TABLE doctors (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT UNIQUE,
    full_name VARCHAR(150) NOT NULL,
    department VARCHAR(100) NOT NULL,
    speciality VARCHAR(120) NOT NULL,
    phone VARCHAR(20),
    email VARCHAR(150),
    availability_notes TEXT,
    consultation_fee DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (user_id) REFERENCES users(id)
        ON DELETE SET NULL
) ENGINE=InnoDB;

-- 4. APPOINTMENTS
CREATE TABLE appointments (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    patient_id BIGINT NOT NULL,
    doctor_id BIGINT NOT NULL,
    department VARCHAR(100) NOT NULL,
    appointment_at DATETIME NOT NULL,
    reason TEXT,
    status ENUM('Booked','Confirmed','Checked-in','Completed','Cancelled')
        NOT NULL DEFAULT 'Booked',
    created_by BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    active_slot DATETIME GENERATED ALWAYS AS (
        CASE
            WHEN status IN ('Booked','Confirmed','Checked-in')
            THEN appointment_at
            ELSE NULL
        END
    ) STORED,

    FOREIGN KEY (patient_id) REFERENCES patients(id),
    FOREIGN KEY (doctor_id) REFERENCES doctors(id),
    FOREIGN KEY (created_by) REFERENCES users(id)
        ON DELETE SET NULL,

    UNIQUE KEY uq_doctor_active_slot (doctor_id, active_slot),
    INDEX idx_appointment_date (appointment_at),
    INDEX idx_appointment_status (status)
) ENGINE=InnoDB;

-- 5. CONSULTATIONS
CREATE TABLE consultations (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    appointment_id BIGINT NOT NULL UNIQUE,
    patient_id BIGINT NOT NULL,
    doctor_id BIGINT NOT NULL,
    symptoms TEXT,
    diagnosis TEXT NOT NULL,
    notes TEXT,
    advice TEXT,
    prescription JSON,
    consulted_at DATETIME DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (appointment_id) REFERENCES appointments(id),
    FOREIGN KEY (patient_id) REFERENCES patients(id),
    FOREIGN KEY (doctor_id) REFERENCES doctors(id)
) ENGINE=InnoDB;

-- 6. WARDS
CREATE TABLE wards (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    ward_name VARCHAR(100) NOT NULL UNIQUE,
    ward_type VARCHAR(80) NOT NULL,
    description TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- 7. BEDS
CREATE TABLE beds (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    ward_id BIGINT NOT NULL,
    bed_number VARCHAR(30) NOT NULL,
    bed_type VARCHAR(80) NOT NULL,
    status ENUM('Available','Occupied','Cleaning','Maintenance')
        NOT NULL DEFAULT 'Available',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (ward_id) REFERENCES wards(id),
    UNIQUE KEY uq_ward_bed (ward_id, bed_number),
    INDEX idx_bed_status (status)
) ENGINE=InnoDB;

-- 8. ADMISSIONS
CREATE TABLE admissions (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    patient_id BIGINT NOT NULL,
    doctor_id BIGINT NOT NULL,
    bed_id BIGINT,
    department VARCHAR(100) NOT NULL,
    admission_reason TEXT NOT NULL,
    admission_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status ENUM('Admitted','Discharged','Cancelled')
        NOT NULL DEFAULT 'Admitted',
    created_by BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    active_bed_id BIGINT GENERATED ALWAYS AS (
        CASE WHEN status = 'Admitted' THEN bed_id ELSE NULL END
    ) STORED,

    active_patient_id BIGINT GENERATED ALWAYS AS (
        CASE WHEN status = 'Admitted' THEN patient_id ELSE NULL END
    ) STORED,

    FOREIGN KEY (patient_id) REFERENCES patients(id),
    FOREIGN KEY (doctor_id) REFERENCES doctors(id),
    FOREIGN KEY (bed_id) REFERENCES beds(id),
    FOREIGN KEY (created_by) REFERENCES users(id)
        ON DELETE SET NULL,

    UNIQUE KEY uq_active_bed (active_bed_id),
    UNIQUE KEY uq_active_patient (active_patient_id),
    INDEX idx_admission_status (status)
) ENGINE=InnoDB;

-- 9. BILLS
CREATE TABLE bills (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    bill_number VARCHAR(40) NOT NULL UNIQUE,
    patient_id BIGINT NOT NULL,
    appointment_id BIGINT,
    admission_id BIGINT,
    bill_type ENUM('OPD','IPD','Other') NOT NULL,
    subtotal DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    discount DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    tax DECIMAL(12,2) NOT NULL DEFAULT 0.00,

    grand_total DECIMAL(12,2) GENERATED ALWAYS AS (
        subtotal - discount + tax
    ) STORED,

    paid_amount DECIMAL(12,2) NOT NULL DEFAULT 0.00,

    balance DECIMAL(12,2) GENERATED ALWAYS AS (
        grand_total - paid_amount
    ) STORED,

    payment_status VARCHAR(20) GENERATED ALWAYS AS (
        CASE
            WHEN paid_amount = 0 THEN 'Unpaid'
            WHEN paid_amount < (subtotal - discount + tax)
                THEN 'Partially Paid'
            ELSE 'Paid'
        END
    ) STORED,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (patient_id) REFERENCES patients(id),
    FOREIGN KEY (appointment_id) REFERENCES appointments(id),
    FOREIGN KEY (admission_id) REFERENCES admissions(id),

    CONSTRAINT chk_bill_reference CHECK (
        (bill_type = 'OPD' AND appointment_id IS NOT NULL
            AND admission_id IS NULL)
        OR
        (bill_type = 'IPD' AND admission_id IS NOT NULL
            AND appointment_id IS NULL)
        OR
        (bill_type = 'Other' AND appointment_id IS NULL
            AND admission_id IS NULL)
    ),

    CONSTRAINT chk_bill_amounts CHECK (
        subtotal >= 0 AND discount >= 0 AND tax >= 0
        AND discount <= subtotal
        AND paid_amount >= 0
        AND paid_amount <= subtotal - discount + tax
    ),

    INDEX idx_bill_patient (patient_id),
    INDEX idx_bill_status (payment_status)
) ENGINE=InnoDB;

-- 10. BILL ITEMS
CREATE TABLE bill_items (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    bill_id BIGINT NOT NULL,
    item_type ENUM('Consultation','Room','Procedure','Lab','Pharmacy','Other')
        NOT NULL,
    description VARCHAR(255) NOT NULL,
    quantity DECIMAL(10,2) NOT NULL DEFAULT 1.00,
    unit_price DECIMAL(12,2) NOT NULL,

    line_total DECIMAL(14,2) GENERATED ALWAYS AS (
        quantity * unit_price
    ) STORED,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (bill_id) REFERENCES bills(id),
    CONSTRAINT chk_bill_item_amount CHECK (
        quantity > 0 AND unit_price >= 0
    )
) ENGINE=InnoDB;

-- 11. PAYMENTS
CREATE TABLE payments (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    bill_id BIGINT NOT NULL,
    amount DECIMAL(12,2) NOT NULL,
    payment_mode ENUM('Cash','Card','UPI','Bank Transfer','Other')
        NOT NULL,
    reference VARCHAR(120),
    received_by BIGINT,
    paid_at DATETIME DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (bill_id) REFERENCES bills(id),
    FOREIGN KEY (received_by) REFERENCES users(id)
        ON DELETE SET NULL,

    CONSTRAINT chk_payment_amount CHECK (amount > 0),
    INDEX idx_payment_date (paid_at)
) ENGINE=InnoDB;

-- 12. DISCHARGES
CREATE TABLE discharges (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    admission_id BIGINT NOT NULL UNIQUE,
    patient_id BIGINT NOT NULL,
    discharge_at DATETIME,
    diagnosis TEXT NOT NULL,
    discharge_summary TEXT,
    advice TEXT,
    follow_up_date DATE,
    final_status ENUM('Draft','Completed')
        NOT NULL DEFAULT 'Draft',
    discharged_by BIGINT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (admission_id) REFERENCES admissions(id),
    FOREIGN KEY (patient_id) REFERENCES patients(id),
    FOREIGN KEY (discharged_by) REFERENCES users(id)
        ON DELETE SET NULL
) ENGINE=InnoDB;
