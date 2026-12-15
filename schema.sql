-- =====================================================================
-- SOCIETY EMPOWERMENT GROUP (SEG) - PRODUCTION DATABASE SCHEMA
-- Village: Gorhand, Jharkhand | Founded: Durga Puja 2022
-- Requires MySQL 8.0.16 or newer (CHECK constraints & generated columns).
-- =====================================================================

CREATE DATABASE IF NOT EXISTS society_empowerment
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE society_empowerment;

-- ---------------------------------------------------------------------
-- 1. SETTINGS
-- ---------------------------------------------------------------------
CREATE TABLE settings (
    setting_key   VARCHAR(50)  NOT NULL PRIMARY KEY,
    setting_value VARCHAR(100) NOT NULL,
    description   VARCHAR(255) NULL,
    updated_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

INSERT INTO settings
    (setting_key, setting_value, description)
VALUES
    ('monthly_contribution',      '50',                        'Default monthly contribution in rupees'),
    ('late_fine_amount',          '25',                        'Flat fine for a late monthly payment in rupees'),
    ('late_fine_after_day',       '10',                        'Payment after this day of the month incurs a late fine'),
    ('dues_start_month',          '2026-01-01',                'First month (YYYY-MM-01) from which digital dues are tracked'),
    ('large_expense_threshold',   '2000',                      'Amount in rupees above which self-approval shows a warning'),
    ('max_failed_login_attempts', '5',                         'Lock user account after this many consecutive failed logins'),
    ('lockout_minutes',           '15',                        'Account lockout duration in minutes'),
    ('default_language',          'en',                        'Default interface language: en or hi'),
    ('group_name',                'Society Empowerment Group', 'Organization name shown in UI and receipts'),
    ('group_location',            'Gorhand, Jharkhand',        'Village / location shown in UI and receipts'),
    ('founded_info',              'Durga Puja 2022',           'Founding occasion shown on public About page'),
    ('upi_vpa',                   '',                          'Official SEG UPI ID for member online payments'),
    ('upi_payee_name',            'Society Empowerment Group', 'Payee display name shown in UPI apps'),
    ('theme_primary',             '#14532d',                   'Primary theme color hex matching SEG logo'),
    ('theme_primary_dark',        '#0f3d21',                   'Dark primary hover/gradient color hex'),
    ('theme_accent',              '#d97706',                   'Accent highlight color hex'),
    ('theme_bg',                  '#f4f7f5',                   'Page background tint color hex'),
    ('logo_filename',             '',                          'Uploaded official SEG logo filename'),
    ('contact_phone',             '',                          'Public society helpline / contact phone'),
    ('contact_email',             '',                          'Public society contact email'),
    ('contact_address',           'Gorhand, Jharkhand',        'Public society office / village address');

-- ---------------------------------------------------------------------
-- 2. MEMBERS
-- ---------------------------------------------------------------------
CREATE TABLE members (
    member_id         INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    member_code       VARCHAR(20)  NOT NULL,
    full_name         VARCHAR(100) NOT NULL,
    fathers_name      VARCHAR(100) NOT NULL,
    phone             VARCHAR(15)  NULL,
    area_or_ward      VARCHAR(50)  NULL,
    address           VARCHAR(255) NULL,
    registration_date DATE         NOT NULL,
    status            ENUM('ACTIVE','INACTIVE')
                      NOT NULL DEFAULT 'ACTIVE',
    is_pre_generated  BOOLEAN      NOT NULL DEFAULT FALSE,
    assigned_note     VARCHAR(150) NULL,
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                                 ON UPDATE CURRENT_TIMESTAMP,

    CONSTRAINT uq_members_code UNIQUE (member_code),
    CONSTRAINT chk_member_code
        CHECK (member_code REGEXP '^SEG-[0-9]{4,}$'),

    INDEX idx_members_name (full_name),
    INDEX idx_members_status (status),
    INDEX idx_members_ward (area_or_ward)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 3. USERS
-- ---------------------------------------------------------------------
CREATE TABLE users (
    user_id              INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    member_id            INT UNSIGNED NOT NULL,
    password_hash        VARCHAR(255) NOT NULL,
    role                 ENUM('ADMIN','MEMBER') NOT NULL DEFAULT 'MEMBER',
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    must_change_password BOOLEAN NOT NULL DEFAULT TRUE,
    profile_verified     BOOLEAN NOT NULL DEFAULT TRUE,
    failed_attempts      TINYINT UNSIGNED NOT NULL DEFAULT 0,
    locked_until         TIMESTAMP NULL,
    password_changed_at  TIMESTAMP NULL,
    last_login           TIMESTAMP NULL,
    created_at           TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_users_member UNIQUE (member_id),
    CONSTRAINT chk_user_role CHECK (role IN ('ADMIN','MEMBER')),

    CONSTRAINT fk_users_member FOREIGN KEY (member_id)
        REFERENCES members (member_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 3B. PAYMENT TRANSACTIONS (Multi-Member Batch Payments)
-- ---------------------------------------------------------------------
CREATE TABLE payment_transactions (
    transaction_id    INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    tx_code           VARCHAR(25) NOT NULL,
    payer_member_id   INT UNSIGNED NULL,
    payer_name        VARCHAR(100) NOT NULL,
    payer_phone       VARCHAR(15) NULL,
    total_amount      DECIMAL(10,2) NOT NULL,
    payment_date      DATE NOT NULL,
    payment_method    ENUM('CASH','UPI','BANK_TRANSFER') NOT NULL,
    reference_id      VARCHAR(60) NULL,
    is_historical     BOOLEAN NOT NULL DEFAULT FALSE,
    historical_source VARCHAR(150) NULL,
    notes             VARCHAR(255) NULL,
    status            ENUM('COMPLETED','REVERSED') NOT NULL DEFAULT 'COMPLETED',
    recorded_by       INT UNSIGNED NOT NULL,
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    active_reference_id VARCHAR(60) GENERATED ALWAYS AS
        (CASE WHEN status = 'COMPLETED' THEN reference_id END) STORED,

    CONSTRAINT uq_tx_code UNIQUE (tx_code),
    CONSTRAINT uq_tx_active_ref UNIQUE (active_reference_id),
    CONSTRAINT chk_tx_amount CHECK (total_amount > 0),
    CONSTRAINT fk_tx_payer_member FOREIGN KEY (payer_member_id)
        REFERENCES members (member_id),
    CONSTRAINT fk_tx_recorder FOREIGN KEY (recorded_by)
        REFERENCES users (user_id),

    INDEX idx_tx_date (payment_date),
    INDEX idx_tx_status (status)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 4. CONTRIBUTIONS
-- ---------------------------------------------------------------------
CREATE TABLE contributions (
    contribution_id        INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    member_id              INT UNSIGNED NOT NULL,
    for_month              DATE NOT NULL,
    amount                 DECIMAL(10,2) NOT NULL,
    payment_date           DATE NOT NULL,
    payment_method         ENUM('CASH','UPI','BANK_TRANSFER') NOT NULL,
    reference_id           VARCHAR(60) NULL,
    payment_transaction_id INT UNSIGNED NULL,
    is_historical          BOOLEAN NOT NULL DEFAULT FALSE,
    historical_source      VARCHAR(150) NULL,
    remarks                VARCHAR(255) NULL,
    status                 ENUM('PAID','REVERSED') NOT NULL DEFAULT 'PAID',
    recorded_by            INT UNSIGNED NOT NULL,
    created_at             TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- PAID rows protect against duplicate monthly payments.
    -- After reversal, this becomes NULL, allowing a corrected entry.
    active_month DATE GENERATED ALWAYS AS
        (CASE WHEN status = 'PAID' THEN for_month END) STORED,

    -- Direct single-member PAID rows enforce unique non-cash reference IDs.
    -- Multi-member batch rows enforce uniqueness on payment_transactions.
    active_reference_id VARCHAR(60) GENERATED ALWAYS AS
        (CASE WHEN status = 'PAID' AND payment_transaction_id IS NULL THEN reference_id END) STORED,

    CONSTRAINT uq_member_active_month UNIQUE (member_id, active_month),
    CONSTRAINT uq_contribution_active_reference UNIQUE (active_reference_id),

    CONSTRAINT chk_contribution_amount CHECK (amount > 0),
    CONSTRAINT chk_contribution_month CHECK (DAY(for_month) = 1),
    CONSTRAINT chk_contribution_reference
        CHECK (
            (payment_method = 'CASH' AND reference_id IS NULL)
            OR
            (payment_method IN ('UPI','BANK_TRANSFER')
             AND reference_id IS NOT NULL
             AND TRIM(reference_id) <> '')
        ),

    CONSTRAINT fk_contrib_member FOREIGN KEY (member_id)
        REFERENCES members (member_id),
    CONSTRAINT fk_contrib_user FOREIGN KEY (recorded_by)
        REFERENCES users (user_id),
    CONSTRAINT fk_contrib_tx FOREIGN KEY (payment_transaction_id)
        REFERENCES payment_transactions (transaction_id),

    INDEX idx_contrib_month (for_month),
    INDEX idx_contrib_paydate (payment_date),
    INDEX idx_contrib_status (status),
    INDEX idx_contrib_tx (payment_transaction_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 4B. CONTRIBUTION ALLOCATIONS (Member-wise Breakdown of Batch Payments)
-- ---------------------------------------------------------------------
CREATE TABLE contribution_allocations (
    allocation_id    INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    transaction_id   INT UNSIGNED NOT NULL,
    contribution_id  INT UNSIGNED NOT NULL,
    member_id        INT UNSIGNED NOT NULL,
    allocated_amount DECIMAL(10,2) NOT NULL,
    fine_amount      DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    created_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_alloc_contribution UNIQUE (contribution_id),
    CONSTRAINT fk_alloc_tx FOREIGN KEY (transaction_id)
        REFERENCES payment_transactions (transaction_id),
    CONSTRAINT fk_alloc_contrib FOREIGN KEY (contribution_id)
        REFERENCES contributions (contribution_id),
    CONSTRAINT fk_alloc_member FOREIGN KEY (member_id)
        REFERENCES members (member_id),
    INDEX idx_alloc_tx (transaction_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 5. FINES
-- ---------------------------------------------------------------------
CREATE TABLE fines (
    fine_id         INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    contribution_id INT UNSIGNED NOT NULL,
    amount          DECIMAL(10,2) NOT NULL,
    reason          VARCHAR(255) NOT NULL DEFAULT 'Late payment',
    status          ENUM('ACTIVE','REVERSED') NOT NULL DEFAULT 'ACTIVE',
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_fine_contribution UNIQUE (contribution_id),
    CONSTRAINT chk_fine_amount CHECK (amount > 0),

    CONSTRAINT fk_fine_contribution FOREIGN KEY (contribution_id)
        REFERENCES contributions (contribution_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 6. EXPENSE CATEGORIES
-- ---------------------------------------------------------------------
CREATE TABLE expense_categories (
    category_id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name        VARCHAR(80) NOT NULL,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,

    CONSTRAINT uq_category_name UNIQUE (name)
) ENGINE=InnoDB;

INSERT INTO expense_categories (name) VALUES
    ('Emergency Financial Assistance'),
    ('Community Events'),
    ('Cricket Tournaments'),
    ('Social Activities'),
    ('Other Community Development'),
    ('Financial Assistance'),
    ('Medical Assistance'),
    ('Educational Assistance'),
    ('Marriage Assistance'),
    ('Emergency Support'),
    ('Social Welfare Activities'),
    ('Administrative Expenses'),
    ('Other Miscellaneous Expenses');

-- ---------------------------------------------------------------------
-- 7. EXPENSES
-- ---------------------------------------------------------------------
CREATE TABLE expenses (
    expense_id                 INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    serial_no                  VARCHAR(20) NOT NULL,
    description                VARCHAR(255) NOT NULL,
    amount                     DECIMAL(10,2) NOT NULL,
    expense_date               DATE NOT NULL,
    category_id                INT UNSIGNED NOT NULL,
    beneficiary_name           VARCHAR(120) NULL,
    beneficiary_category       VARCHAR(60) NULL,
    recorded_by                INT UNSIGNED NOT NULL,
    approved_by                INT UNSIGNED NULL,
    self_approved_acknowledged BOOLEAN NOT NULL DEFAULT FALSE,
    notes                      TEXT NULL,
    receipt_ref                VARCHAR(100) NULL,
    receipt_file               VARCHAR(255) NULL,
    is_historical              BOOLEAN NOT NULL DEFAULT FALSE,
    historical_source          VARCHAR(150) NULL,
    status                     ENUM('ACTIVE','REVERSED') NOT NULL DEFAULT 'ACTIVE',
    created_at                 TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_expense_serial UNIQUE (serial_no),
    CONSTRAINT chk_expense_amount CHECK (amount > 0),
    CONSTRAINT chk_expense_serial
        CHECK (serial_no REGEXP '^EXP-[0-9]{4}-[0-9]{4,}$'),

    CONSTRAINT fk_expense_category FOREIGN KEY (category_id)
        REFERENCES expense_categories (category_id),
    CONSTRAINT fk_expense_recorder FOREIGN KEY (recorded_by)
        REFERENCES users (user_id),
    CONSTRAINT fk_expense_approver FOREIGN KEY (approved_by)
        REFERENCES users (user_id),

    INDEX idx_expense_date (expense_date),
    INDEX idx_expense_status (status),
    INDEX idx_expense_category (category_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 8. REVERSALS
-- ---------------------------------------------------------------------
CREATE TABLE reversals (
    reversal_id     INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    contribution_id INT UNSIGNED NULL,
    expense_id      INT UNSIGNED NULL,
    reason          TEXT NOT NULL,
    reversed_by     INT UNSIGNED NOT NULL,
    reversed_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_reversal_contribution UNIQUE (contribution_id),
    CONSTRAINT uq_reversal_expense UNIQUE (expense_id),

    -- Exactly one target must be supplied.
    CONSTRAINT chk_reversal_target
        CHECK (
            (contribution_id IS NULL AND expense_id IS NOT NULL)
            OR
            (contribution_id IS NOT NULL AND expense_id IS NULL)
        ),

    CONSTRAINT chk_reversal_reason CHECK (TRIM(reason) <> ''),

    CONSTRAINT fk_reversal_contribution FOREIGN KEY (contribution_id)
        REFERENCES contributions (contribution_id),
    CONSTRAINT fk_reversal_expense FOREIGN KEY (expense_id)
        REFERENCES expenses (expense_id),
    CONSTRAINT fk_reversal_user FOREIGN KEY (reversed_by)
        REFERENCES users (user_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 9. AUDIT LOG
-- ---------------------------------------------------------------------
CREATE TABLE audit_log (
    audit_id   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id    INT UNSIGNED NULL,
    action     VARCHAR(30) NOT NULL,
    table_name VARCHAR(50) NOT NULL,
    record_id  INT UNSIGNED NULL,
    old_value  JSON NULL,
    new_value  JSON NULL,
    ip_address VARCHAR(45) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_audit_user FOREIGN KEY (user_id)
        REFERENCES users (user_id),

    INDEX idx_audit_table (table_name, record_id),
    INDEX idx_audit_date (created_at),
    INDEX idx_audit_user (user_id, created_at)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 10. ANNOUNCEMENTS
-- ---------------------------------------------------------------------
CREATE TABLE announcements (
    announcement_id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    title           VARCHAR(150) NOT NULL,
    body            TEXT NOT NULL,
    posted_by       INT UNSIGNED NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_announcement_user FOREIGN KEY (posted_by)
        REFERENCES users (user_id),

    INDEX idx_announcement_active (is_active, created_at)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 11. PAYMENT CLAIMS (Smart UPI QR / Member Payment Proofs)
-- ---------------------------------------------------------------------
CREATE TABLE payment_claims (
    claim_id        INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    member_id       INT UNSIGNED NOT NULL,
    for_month       DATE NOT NULL,
    claimed_amount  DECIMAL(10,2) NOT NULL,
    expected_fine   DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    payment_date    DATE NOT NULL,
    payment_method  ENUM('UPI','BANK_TRANSFER') NOT NULL DEFAULT 'UPI',
    reference_id    VARCHAR(60) NOT NULL,
    notes           VARCHAR(255) NULL,
    is_batch        BOOLEAN NOT NULL DEFAULT FALSE,
    payer_name      VARCHAR(100) NULL,
    status          ENUM('PENDING','APPROVED','REJECTED') NOT NULL DEFAULT 'PENDING',
    contribution_id INT UNSIGNED NULL,
    reviewed_by     INT UNSIGNED NULL,
    review_note     VARCHAR(255) NULL,
    reviewed_at     TIMESTAMP NULL,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Only one single-member PENDING claim per member + month at a time
    pending_month DATE GENERATED ALWAYS AS
        (CASE WHEN status = 'PENDING' AND is_batch = FALSE THEN for_month END) STORED,

    -- Only one PENDING or APPROVED claim can hold a reference_id
    active_claim_ref VARCHAR(60) GENERATED ALWAYS AS
        (CASE WHEN status IN ('PENDING','APPROVED') THEN reference_id END) STORED,

    CONSTRAINT uq_claim_pending_month UNIQUE (member_id, pending_month),
    CONSTRAINT uq_claim_active_ref UNIQUE (active_claim_ref),

    CONSTRAINT chk_claim_amount CHECK (claimed_amount > 0),
    CONSTRAINT chk_claim_month CHECK (DAY(for_month) = 1),
    CONSTRAINT chk_claim_ref CHECK (TRIM(reference_id) <> ''),

    CONSTRAINT fk_claim_member FOREIGN KEY (member_id)
        REFERENCES members (member_id),
    CONSTRAINT fk_claim_contribution FOREIGN KEY (contribution_id)
        REFERENCES contributions (contribution_id),
    CONSTRAINT fk_claim_reviewer FOREIGN KEY (reviewed_by)
        REFERENCES users (user_id),

    INDEX idx_claim_status (status, created_at)
) ENGINE=InnoDB;

CREATE TABLE payment_claim_items (
    item_id         INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    claim_id        INT UNSIGNED NOT NULL,
    member_id       INT UNSIGNED NOT NULL,
    for_month       DATE NOT NULL,
    claimed_amount  DECIMAL(10,2) NOT NULL,
    expected_fine   DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    contribution_id INT UNSIGNED NULL,

    CONSTRAINT fk_claim_item_claim FOREIGN KEY (claim_id)
        REFERENCES payment_claims (claim_id),
    CONSTRAINT fk_claim_item_member FOREIGN KEY (member_id)
        REFERENCES members (member_id),
    CONSTRAINT fk_claim_item_contrib FOREIGN KEY (contribution_id)
        REFERENCES contributions (contribution_id),
    INDEX idx_claim_item_claim (claim_id)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 12. MEMBER SELF-REGISTRATION REQUESTS (Pending Admin Approval)
-- ---------------------------------------------------------------------
CREATE TABLE member_registrations (
    registration_id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    full_name       VARCHAR(100) NOT NULL,
    fathers_name    VARCHAR(100) NOT NULL,
    phone           VARCHAR(15) NULL,
    area_or_ward    VARCHAR(50) NULL,
    address         VARCHAR(255) NULL,
    requested_date  DATE NOT NULL,
    notes           VARCHAR(255) NULL,
    status          ENUM('PENDING','APPROVED','REJECTED') NOT NULL DEFAULT 'PENDING',
    member_id       INT UNSIGNED NULL,
    reviewed_by     INT UNSIGNED NULL,
    review_note     VARCHAR(255) NULL,
    reviewed_at     TIMESTAMP NULL,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_reg_member FOREIGN KEY (member_id)
        REFERENCES members (member_id),
    CONSTRAINT fk_reg_reviewer FOREIGN KEY (reviewed_by)
        REFERENCES users (user_id),
    INDEX idx_reg_status (status, created_at)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 13. EXTERNAL DONORS & NON-MEMBER DONATIONS
-- ---------------------------------------------------------------------
CREATE TABLE external_donors (
    donor_id          INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    donor_name        VARCHAR(120) NOT NULL,
    donor_type        ENUM('INDIVIDUAL','SOCIAL_WORKER','ORGANIZATION','POLITICAL_ORG','WELL_WISHER','OTHER')
                      NOT NULL DEFAULT 'INDIVIDUAL',
    organization_name VARCHAR(150) NULL,
    phone             VARCHAR(20) NULL,
    email             VARCHAR(120) NULL,
    address           VARCHAR(255) NULL,
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    INDEX idx_donor_name (donor_name),
    INDEX idx_donor_type (donor_type)
) ENGINE=InnoDB;

CREATE TABLE external_donations (
    donation_id       INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    receipt_no        VARCHAR(25) NOT NULL,
    donor_id          INT UNSIGNED NOT NULL,
    amount            DECIMAL(10,2) NOT NULL,
    donation_date     DATE NOT NULL,
    purpose           VARCHAR(150) NOT NULL,
    payment_method    ENUM('CASH','UPI','BANK_TRANSFER','CHEQUE') NOT NULL,
    reference_id      VARCHAR(60) NULL,
    is_historical     BOOLEAN NOT NULL DEFAULT FALSE,
    historical_source VARCHAR(150) NULL,
    remarks           TEXT NULL,
    status            ENUM('PENDING','VERIFIED','REJECTED','REVERSED') NOT NULL DEFAULT 'VERIFIED',
    recorded_by       INT UNSIGNED NULL,
    verified_by       INT UNSIGNED NULL,
    verified_at       TIMESTAMP NULL,
    reversal_reason   TEXT NULL,
    reversed_by       INT UNSIGNED NULL,
    reversed_at       TIMESTAMP NULL,
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    active_reference_id VARCHAR(60) GENERATED ALWAYS AS
        (CASE WHEN status IN ('PENDING','VERIFIED') THEN reference_id END) STORED,

    CONSTRAINT uq_ext_don_receipt UNIQUE (receipt_no),
    CONSTRAINT uq_ext_don_active_ref UNIQUE (active_reference_id),
    CONSTRAINT chk_ext_don_amount CHECK (amount > 0),

    CONSTRAINT fk_ext_don_donor FOREIGN KEY (donor_id)
        REFERENCES external_donors (donor_id),
    CONSTRAINT fk_ext_don_recorder FOREIGN KEY (recorded_by)
        REFERENCES users (user_id),
    CONSTRAINT fk_ext_don_verifier FOREIGN KEY (verified_by)
        REFERENCES users (user_id),
    CONSTRAINT fk_ext_don_reverser FOREIGN KEY (reversed_by)
        REFERENCES users (user_id),

    INDEX idx_ext_don_status (status, donation_date),
    INDEX idx_ext_don_date (donation_date)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 14. OTHER INCOME RECORDS (Individual/Special/Other Income)
-- ---------------------------------------------------------------------
CREATE TABLE income_records (
    income_id            INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    tx_no                VARCHAR(25) NOT NULL,
    category             ENUM('INDIVIDUAL_DONATION','EXTERNAL_DONATION','SPECIAL_CONTRIBUTION','OTHER_INCOME')
                         NOT NULL,
    contributor_name     VARCHAR(120) NOT NULL,
    member_id            INT UNSIGNED NULL,
    external_donation_id INT UNSIGNED NULL,
    amount               DECIMAL(10,2) NOT NULL,
    payment_date         DATE NOT NULL,
    payment_method       ENUM('CASH','UPI','BANK_TRANSFER','CHEQUE') NOT NULL,
    reference_id         VARCHAR(60) NULL,
    is_historical        BOOLEAN NOT NULL DEFAULT FALSE,
    historical_source    VARCHAR(150) NULL,
    remarks              TEXT NULL,
    status               ENUM('ACTIVE','REVERSED') NOT NULL DEFAULT 'ACTIVE',
    recorded_by          INT UNSIGNED NOT NULL,
    reversal_reason      TEXT NULL,
    reversed_by          INT UNSIGNED NULL,
    reversed_at          TIMESTAMP NULL,
    created_at           TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    active_reference_id VARCHAR(60) GENERATED ALWAYS AS
        (CASE WHEN status = 'ACTIVE' THEN reference_id END) STORED,

    CONSTRAINT uq_income_tx_no UNIQUE (tx_no),
    CONSTRAINT uq_income_active_ref UNIQUE (active_reference_id),
    CONSTRAINT chk_income_amount CHECK (amount > 0),

    CONSTRAINT fk_income_member FOREIGN KEY (member_id)
        REFERENCES members (member_id),
    CONSTRAINT fk_income_ext_don FOREIGN KEY (external_donation_id)
        REFERENCES external_donations (donation_id),
    CONSTRAINT fk_income_recorder FOREIGN KEY (recorded_by)
        REFERENCES users (user_id),
    CONSTRAINT fk_income_reverser FOREIGN KEY (reversed_by)
        REFERENCES users (user_id),

    INDEX idx_income_date (payment_date),
    INDEX idx_income_cat (category, status)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 15. LEADERSHIP / TEAM PROFILES
-- ---------------------------------------------------------------------
CREATE TABLE leadership (
    leader_id        INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    full_name        VARCHAR(100) NOT NULL,
    designation      VARCHAR(80) NOT NULL,
    photo_file       VARCHAR(255) NULL,
    short_intro      VARCHAR(300) NULL,
    responsibilities TEXT NULL,
    contact_info     VARCHAR(120) NULL,
    display_order    INT NOT NULL DEFAULT 0,
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,
    created_by       INT UNSIGNED NULL,
    created_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    CONSTRAINT fk_leader_creator FOREIGN KEY (created_by)
        REFERENCES users (user_id),
    INDEX idx_leader_active (is_active, display_order)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 16. SOCIAL ACTIVITIES & IMPACT GALLERY
-- ---------------------------------------------------------------------
CREATE TABLE society_activities (
    activity_id          INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    title                VARCHAR(150) NOT NULL,
    description          TEXT NOT NULL,
    activity_date        DATE NOT NULL,
    assistance_type      VARCHAR(80) NOT NULL,
    beneficiary_category VARCHAR(80) NOT NULL,
    amount_spent         DECIMAL(10,2) NULL,
    privacy_confirmed    BOOLEAN NOT NULL DEFAULT TRUE,
    is_published         BOOLEAN NOT NULL DEFAULT TRUE,
    created_by           INT UNSIGNED NOT NULL,
    created_at           TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_activity_creator FOREIGN KEY (created_by)
        REFERENCES users (user_id),
    INDEX idx_activity_pub (is_published, activity_date)
) ENGINE=InnoDB;

CREATE TABLE activity_photos (
    photo_id    INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    activity_id INT UNSIGNED NOT NULL,
    photo_file  VARCHAR(255) NOT NULL,
    caption     VARCHAR(200) NULL,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order  INT NOT NULL DEFAULT 0,
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_act_photo_activity FOREIGN KEY (activity_id)
        REFERENCES society_activities (activity_id),
    INDEX idx_act_photo (activity_id, is_active, sort_order)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------
-- 17. EDITABLE SITE CONTENT (About Us History, Vision, First-Login Guide)
-- ---------------------------------------------------------------------
CREATE TABLE site_content (
    section_key VARCHAR(50) NOT NULL PRIMARY KEY,
    title       VARCHAR(150) NOT NULL,
    body        TEXT NOT NULL,
    sort_order  INT NOT NULL DEFAULT 0,
    updated_by  INT UNSIGNED NULL,
    updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    CONSTRAINT fk_site_content_user FOREIGN KEY (updated_by)
        REFERENCES users (user_id)
) ENGINE=InnoDB;

INSERT INTO site_content (section_key, title, body, sort_order) VALUES
    ('history', 'Society Establishment History (2022)',
     'Society Empowerment Group (SEG) was founded during Durga Puja 2022 in Gorhand, Jharkhand by 20 dedicated youngsters united by the goal of supporting families in urgent need through collective monthly contributions.', 1),
    ('why_established', 'Why the Society Was Established',
     'Many hardworking families face sudden medical emergencies, educational gaps, or urgent marriage and household crises without immediate financial support. SEG was created so small, regular contributions from many hands can create a dependable community safety net.', 2),
    ('objectives', 'Primary Objectives',
     'Collect transparent monthly ₹50 contributions from registered members, maintain an emergency welfare fund, support orphans, marriages, medical and educational needs, and welcome external well-wishers without compromising financial accountability.', 3),
    ('mission_vision', 'Mission and Vision',
     'Our mission is compassionate, transparent community solidarity. Our vision is a self-reliant village and regional welfare network where every rupee is accounted for digitally and reaches people who need help with dignity.', 4),
    ('social_responsibilities', 'Social Responsibilities',
     'We protect beneficiary privacy, never publish personal details or photographs without permission, maintain zero tolerance for silent record deletion, and publish clear aggregate financial transparency for members and donors.', 5),
    ('long_term_goals', 'Long-Term Goals',
     'Build a sustainable emergency reserve, expand scholarship and medical assistance programs, partner with verified social workers and institutions, and maintain complete multi-year digital audit trails.', 6),
    ('future_plans', 'Future Development Plans',
     'Expand member participation, digitize verified historical records from 2022 onwards only where supporting evidence exists, automate cloud backups, and streamline bilingual community reporting.', 7),
    ('first_login_guide', 'First-Time Member Login Guide',
     '1. Sign in using your assigned Member ID (for example SEG-0001) and the temporary password shared by your Admin.\n2. Immediately set a new personal password (minimum 8 characters with at least 1 letter and 1 number).\n3. Verify and complete your profile details (name, father''s name, mobile number, and address).\n4. Check your Member Dashboard for your monthly ₹50 contribution status, pending months, and payment receipts.', 8);

-- ---------------------------------------------------------------------
-- 18. CONTACT INQUIRIES
-- ---------------------------------------------------------------------
CREATE TABLE contact_inquiries (
    inquiry_id  INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    sender_name VARCHAR(100) NOT NULL,
    phone       VARCHAR(20) NULL,
    email       VARCHAR(120) NULL,
    subject     VARCHAR(150) NOT NULL,
    message     TEXT NOT NULL,
    status      ENUM('NEW','REVIEWED','RESOLVED') NOT NULL DEFAULT 'NEW',
    admin_note  VARCHAR(255) NULL,
    reviewed_by INT UNSIGNED NULL,
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_inquiry_reviewer FOREIGN KEY (reviewed_by)
        REFERENCES users (user_id),
    INDEX idx_inquiry_status (status, created_at)
) ENGINE=InnoDB;

-- =====================================================================
-- PROTECTION & AUDIT TRIGGERS
-- =====================================================================

DELIMITER $$

-- Members can never be deleted.
CREATE TRIGGER trg_members_no_delete
BEFORE DELETE ON members
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Members cannot be deleted. Mark them INACTIVE instead.';
END$$

-- Financial & history records can never be deleted.
CREATE TRIGGER trg_contributions_no_delete
BEFORE DELETE ON contributions
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Contributions cannot be deleted. Use a reversal.';
END$$

CREATE TRIGGER trg_fines_no_delete
BEFORE DELETE ON fines
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Fines cannot be deleted. Use a reversal.';
END$$

CREATE TRIGGER trg_expenses_no_delete
BEFORE DELETE ON expenses
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Expenses cannot be deleted. Use a reversal.';
END$$

CREATE TRIGGER trg_reversals_no_delete
BEFORE DELETE ON reversals
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Reversal records cannot be deleted.';
END$$

CREATE TRIGGER trg_reversals_no_update
BEFORE UPDATE ON reversals
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Reversal records cannot be edited.';
END$$

CREATE TRIGGER trg_audit_no_delete
BEFORE DELETE ON audit_log
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Audit log entries cannot be deleted.';
END$$

CREATE TRIGGER trg_audit_no_update
BEFORE UPDATE ON audit_log
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Audit log entries cannot be changed.';
END$$

CREATE TRIGGER trg_claims_no_delete
BEFORE DELETE ON payment_claims
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Payment claims cannot be deleted. Reject them instead.';
END$$

CREATE TRIGGER trg_ext_donations_no_delete
BEFORE DELETE ON external_donations
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'External donations cannot be deleted. Use reversal or rejection.';
END$$

CREATE TRIGGER trg_income_no_delete
BEFORE DELETE ON income_records
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Income records cannot be deleted. Use reversal.';
END$$

CREATE TRIGGER trg_tx_no_delete
BEFORE DELETE ON payment_transactions
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Payment transactions cannot be deleted. Use reversal.';
END$$

-- Contributions: only status may change, and only after a reversal exists.
CREATE TRIGGER trg_contributions_no_edit
BEFORE UPDATE ON contributions
FOR EACH ROW
BEGIN
    IF OLD.status = 'REVERSED' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'A reversed contribution cannot be edited again.';
    END IF;

    IF NOT (
        NEW.member_id              <=> OLD.member_id
        AND NEW.for_month          <=> OLD.for_month
        AND NEW.amount             <=> OLD.amount
        AND NEW.payment_date       <=> OLD.payment_date
        AND NEW.payment_method     <=> OLD.payment_method
        AND NEW.reference_id       <=> OLD.reference_id
        AND NEW.payment_transaction_id <=> OLD.payment_transaction_id
        AND NEW.is_historical      <=> OLD.is_historical
        AND NEW.historical_source  <=> OLD.historical_source
        AND NEW.remarks            <=> OLD.remarks
        AND NEW.recorded_by        <=> OLD.recorded_by
    ) THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Contributions cannot be edited. Use a reversal.';
    END IF;

    IF NEW.status = 'REVERSED'
       AND NOT EXISTS (
           SELECT 1 FROM reversals
           WHERE contribution_id = OLD.contribution_id
       ) THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT =
            'Create a reversal record before marking a contribution REVERSED.';
    END IF;
END$$

-- When a contribution is reversed, reverse its fine automatically.
CREATE TRIGGER trg_contributions_reverse_fine
AFTER UPDATE ON contributions
FOR EACH ROW
BEGIN
    IF OLD.status = 'PAID' AND NEW.status = 'REVERSED' THEN
        UPDATE fines
        SET status = 'REVERSED'
        WHERE contribution_id = NEW.contribution_id
          AND status = 'ACTIVE';
    END IF;
END$$

-- Fines: only status may change.
CREATE TRIGGER trg_fines_no_edit
BEFORE UPDATE ON fines
FOR EACH ROW
BEGIN
    IF OLD.status = 'REVERSED' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'A reversed fine cannot be edited again.';
    END IF;

    IF NOT (
        NEW.contribution_id <=> OLD.contribution_id
        AND NEW.amount          <=> OLD.amount
        AND NEW.reason          <=> OLD.reason
    ) THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Fines cannot be edited. Use a reversal.';
    END IF;
END$$

-- Expenses: only status may change, and only after a reversal exists.
CREATE TRIGGER trg_expenses_no_edit
BEFORE UPDATE ON expenses
FOR EACH ROW
BEGIN
    IF OLD.status = 'REVERSED' THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'A reversed expense cannot be edited again.';
    END IF;

    IF NOT (
        NEW.serial_no                  <=> OLD.serial_no
        AND NEW.description                <=> OLD.description
        AND NEW.amount                     <=> OLD.amount
        AND NEW.expense_date               <=> OLD.expense_date
        AND NEW.category_id                <=> OLD.category_id
        AND NEW.beneficiary_name           <=> OLD.beneficiary_name
        AND NEW.beneficiary_category       <=> OLD.beneficiary_category
        AND NEW.recorded_by                <=> OLD.recorded_by
        AND NEW.approved_by                <=> OLD.approved_by
        AND NEW.self_approved_acknowledged <=> OLD.self_approved_acknowledged
        AND NEW.notes                      <=> OLD.notes
        AND NEW.receipt_ref                <=> OLD.receipt_ref
        AND NEW.receipt_file               <=> OLD.receipt_file
        AND NEW.is_historical              <=> OLD.is_historical
        AND NEW.historical_source          <=> OLD.historical_source
    ) THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = 'Expenses cannot be edited. Use a reversal.';
    END IF;

    IF NEW.status = 'REVERSED'
       AND NOT EXISTS (
           SELECT 1 FROM reversals
           WHERE expense_id = OLD.expense_id
       ) THEN
        SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT =
            'Create a reversal record before marking an expense REVERSED.';
    END IF;
END$$

-- Automatic audit entries for new contributions.
CREATE TRIGGER trg_contributions_audit_insert
AFTER INSERT ON contributions
FOR EACH ROW
BEGIN
    INSERT INTO audit_log
        (user_id, action, table_name, record_id, new_value, ip_address)
    VALUES
        (COALESCE(@app_user_id, NEW.recorded_by),
         'CREATE',
         'contributions',
         NEW.contribution_id,
         JSON_OBJECT(
            'member_id', NEW.member_id,
            'for_month', DATE_FORMAT(NEW.for_month, '%Y-%m-%d'),
            'amount', NEW.amount,
            'payment_date', DATE_FORMAT(NEW.payment_date, '%Y-%m-%d'),
            'payment_method', NEW.payment_method,
            'reference_id', NEW.reference_id
         ),
         @app_ip_address);
END$$

-- Automatic audit entries for new expenses.
CREATE TRIGGER trg_expenses_audit_insert
AFTER INSERT ON expenses
FOR EACH ROW
BEGIN
    INSERT INTO audit_log
        (user_id, action, table_name, record_id, new_value, ip_address)
    VALUES
        (COALESCE(@app_user_id, NEW.recorded_by),
         'CREATE',
         'expenses',
         NEW.expense_id,
         JSON_OBJECT(
            'serial_no', NEW.serial_no,
            'description', NEW.description,
            'amount', NEW.amount,
            'expense_date', DATE_FORMAT(NEW.expense_date, '%Y-%m-%d'),
            'category_id', NEW.category_id,
            'approved_by', NEW.approved_by
         ),
         @app_ip_address);
END$$

-- Automatic audit entries for contribution reversals.
CREATE TRIGGER trg_contributions_audit_reverse
AFTER UPDATE ON contributions
FOR EACH ROW
BEGIN
    DECLARE v_reversed_by INT UNSIGNED DEFAULT NULL;
    DECLARE v_reason TEXT DEFAULT NULL;

    IF OLD.status = 'PAID' AND NEW.status = 'REVERSED' THEN
        SELECT reversed_by, reason
        INTO v_reversed_by, v_reason
        FROM reversals
        WHERE contribution_id = NEW.contribution_id
        LIMIT 1;

        INSERT INTO audit_log
            (user_id, action, table_name, record_id, old_value, new_value, ip_address)
        VALUES
            (COALESCE(@app_user_id, v_reversed_by, NEW.recorded_by),
             'REVERSE',
             'contributions',
             NEW.contribution_id,
             JSON_OBJECT('status', OLD.status),
             JSON_OBJECT('status', NEW.status, 'reason', v_reason),
             @app_ip_address);
    END IF;
END$$

-- Automatic audit entries for expense reversals.
CREATE TRIGGER trg_expenses_audit_reverse
AFTER UPDATE ON expenses
FOR EACH ROW
BEGIN
    DECLARE v_reversed_by INT UNSIGNED DEFAULT NULL;
    DECLARE v_reason TEXT DEFAULT NULL;

    IF OLD.status = 'ACTIVE' AND NEW.status = 'REVERSED' THEN
        SELECT reversed_by, reason
        INTO v_reversed_by, v_reason
        FROM reversals
        WHERE expense_id = NEW.expense_id
        LIMIT 1;

        INSERT INTO audit_log
            (user_id, action, table_name, record_id, old_value, new_value, ip_address)
        VALUES
            (COALESCE(@app_user_id, v_reversed_by, NEW.recorded_by),
             'REVERSE',
             'expenses',
             NEW.expense_id,
             JSON_OBJECT('status', OLD.status),
             JSON_OBJECT('status', NEW.status, 'reason', v_reason),
             @app_ip_address);
    END IF;
END$$

DELIMITER ;

-- =====================================================================
-- VIEWS (Single source of truth for totals and summaries)
-- =====================================================================

CREATE OR REPLACE VIEW v_financial_summary AS
SELECT
    t.total_contributions,
    t.total_fines,
    t.total_external_donations,
    t.total_other_income,
    (t.total_contributions + t.total_fines + t.total_external_donations + t.total_other_income)
        AS total_income,
    t.total_expenses,
    (t.total_contributions + t.total_fines + t.total_external_donations + t.total_other_income - t.total_expenses)
        AS available_balance
FROM (
    SELECT
        COALESCE((
            SELECT SUM(amount)
            FROM contributions
            WHERE status = 'PAID'
        ), 0.00) AS total_contributions,

        COALESCE((
            SELECT SUM(amount)
            FROM fines
            WHERE status = 'ACTIVE'
        ), 0.00) AS total_fines,

        COALESCE((
            SELECT SUM(amount)
            FROM external_donations
            WHERE status = 'VERIFIED'
        ), 0.00) AS total_external_donations,

        COALESCE((
            SELECT SUM(amount)
            FROM income_records
            WHERE status = 'ACTIVE' AND external_donation_id IS NULL
        ), 0.00) AS total_other_income,

        COALESCE((
            SELECT SUM(amount)
            FROM expenses
            WHERE status = 'ACTIVE'
        ), 0.00) AS total_expenses
) AS t;

CREATE OR REPLACE VIEW v_monthly_collection AS
SELECT
    for_month,
    COUNT(*) AS members_paid,
    SUM(amount) AS amount_collected
FROM contributions
WHERE status = 'PAID'
GROUP BY for_month;

CREATE OR REPLACE VIEW v_monthly_fines AS
SELECT
    c.for_month,
    COUNT(*) AS fine_count,
    SUM(f.amount) AS fines_collected
FROM fines f
JOIN contributions c
    ON c.contribution_id = f.contribution_id
WHERE f.status = 'ACTIVE'
GROUP BY c.for_month;

CREATE OR REPLACE VIEW v_expense_by_category AS
SELECT
    ec.category_id,
    ec.name AS category_name,
    COUNT(e.expense_id) AS expense_count,
    COALESCE(SUM(e.amount), 0.00) AS total_spent
FROM expense_categories ec
LEFT JOIN expenses e
    ON e.category_id = ec.category_id
   AND e.status = 'ACTIVE'
GROUP BY ec.category_id, ec.name;

CREATE OR REPLACE VIEW v_monthly_expenses AS
SELECT
    DATE_FORMAT(expense_date, '%Y-%m-01') AS expense_month,
    COUNT(*) AS expense_count,
    SUM(amount) AS total_spent
FROM expenses
WHERE status = 'ACTIVE'
GROUP BY DATE_FORMAT(expense_date, '%Y-%m-01');

CREATE OR REPLACE VIEW v_member_collection AS
SELECT
    m.member_id,
    m.member_code,
    m.full_name,
    c.contribution_id,
    c.for_month,
    c.amount AS contribution_amount,
    COALESCE(f.amount, 0.00) AS fine_amount,
    c.payment_date,
    c.payment_method,
    c.reference_id,
    c.status
FROM members m
JOIN contributions c
    ON c.member_id = m.member_id
LEFT JOIN fines f
    ON f.contribution_id = c.contribution_id
   AND f.status = 'ACTIVE'
ORDER BY c.for_month DESC, m.full_name;
