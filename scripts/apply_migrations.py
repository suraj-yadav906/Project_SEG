"""Idempotent MySQL 8.0 schema upgrade script for existing SEG databases.

Safely upgrades an existing `society_empowerment` database to include all
new tables, columns, settings, triggers, and views without dropping data.
"""

import os
import sys

import pymysql
from dotenv import dotenv_values

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)


def _column_exists(cur, db_name, table_name, col_name):
    cur.execute(
        """
        SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s
        """,
        (db_name, table_name, col_name),
    )
    return cur.fetchone()[0] > 0


def _table_exists(cur, db_name, table_name):
    cur.execute(
        """
        SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
        """,
        (db_name, table_name),
    )
    return cur.fetchone()[0] > 0


def _index_exists(cur, db_name, table_name, index_name):
    cur.execute(
        """
        SELECT COUNT(*) FROM INFORMATION_SCHEMA.STATISTICS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND INDEX_NAME = %s
        """,
        (db_name, table_name, index_name),
    )
    return cur.fetchone()[0] > 0


from app.db import build_ssl_options


def apply_migrations(host, port, user, password, db_name, ssl_opts=None):
    kwargs = {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "database": db_name,
        "charset": "utf8mb4",
    }
    if ssl_opts is not None:
        kwargs["ssl"] = ssl_opts
    conn = pymysql.connect(**kwargs)
    try:
        with conn.cursor() as cur:
            # 1. Settings
            new_settings = [
                ("theme_primary", "#14532d", "Primary theme color hex matching SEG logo"),
                ("theme_primary_dark", "#0f3d21", "Dark primary hover/gradient color hex"),
                ("theme_accent", "#d97706", "Accent highlight color hex"),
                ("theme_bg", "#f4f7f5", "Page background tint color hex"),
                ("logo_filename", "", "Uploaded official SEG logo filename"),
                ("contact_phone", "", "Public society helpline / contact phone"),
                ("contact_email", "", "Public society contact email"),
                ("contact_address", "Gorhand, Jharkhand", "Public society office / village address"),
            ]
            for k, v, d in new_settings:
                cur.execute(
                    "INSERT IGNORE INTO settings (setting_key, setting_value, description) VALUES (%s, %s, %s)",
                    (k, v, d),
                )

            # 2. Members columns
            if not _column_exists(cur, db_name, "members", "address"):
                cur.execute("ALTER TABLE members ADD COLUMN address VARCHAR(255) NULL AFTER area_or_ward")
            if not _column_exists(cur, db_name, "members", "is_pre_generated"):
                cur.execute("ALTER TABLE members ADD COLUMN is_pre_generated BOOLEAN NOT NULL DEFAULT FALSE AFTER status")
            if not _column_exists(cur, db_name, "members", "assigned_note"):
                cur.execute("ALTER TABLE members ADD COLUMN assigned_note VARCHAR(150) NULL AFTER is_pre_generated")

            # 3. Users columns
            if not _column_exists(cur, db_name, "users", "profile_verified"):
                cur.execute("ALTER TABLE users ADD COLUMN profile_verified BOOLEAN NOT NULL DEFAULT TRUE AFTER must_change_password")

            # 4. Payment transactions
            if not _table_exists(cur, db_name, "payment_transactions"):
                cur.execute(
                    """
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
                        CONSTRAINT fk_tx_payer_member FOREIGN KEY (payer_member_id) REFERENCES members (member_id),
                        CONSTRAINT fk_tx_recorder FOREIGN KEY (recorded_by) REFERENCES users (user_id),
                        INDEX idx_tx_date (payment_date),
                        INDEX idx_tx_status (status)
                    ) ENGINE=InnoDB
                    """
                )

            # 5. Contributions columns + updated generated column
            if not _column_exists(cur, db_name, "contributions", "payment_transaction_id"):
                cur.execute("ALTER TABLE contributions ADD COLUMN payment_transaction_id INT UNSIGNED NULL AFTER reference_id")
                cur.execute("ALTER TABLE contributions ADD CONSTRAINT fk_contrib_tx FOREIGN KEY (payment_transaction_id) REFERENCES payment_transactions (transaction_id)")
                cur.execute("ALTER TABLE contributions ADD INDEX idx_contrib_tx (payment_transaction_id)")
            if not _column_exists(cur, db_name, "contributions", "is_historical"):
                cur.execute("ALTER TABLE contributions ADD COLUMN is_historical BOOLEAN NOT NULL DEFAULT FALSE AFTER payment_transaction_id")
            if not _column_exists(cur, db_name, "contributions", "historical_source"):
                cur.execute("ALTER TABLE contributions ADD COLUMN historical_source VARCHAR(150) NULL AFTER is_historical")
            if not _column_exists(cur, db_name, "contributions", "remarks"):
                cur.execute("ALTER TABLE contributions ADD COLUMN remarks VARCHAR(255) NULL AFTER historical_source")

            # Refresh active_reference_id on contributions to allow batch transactions
            cur.execute(
                """
                SELECT GENERATION_EXPRESSION FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'contributions' AND COLUMN_NAME = 'active_reference_id'
                """,
                (db_name,),
            )
            gen_row = cur.fetchone()
            if gen_row and "payment_transaction_id" not in (gen_row[0] or ""):
                if _index_exists(cur, db_name, "contributions", "uq_contribution_active_reference"):
                    cur.execute("ALTER TABLE contributions DROP INDEX uq_contribution_active_reference")
                cur.execute(
                    """
                    ALTER TABLE contributions
                    MODIFY COLUMN active_reference_id VARCHAR(60) GENERATED ALWAYS AS
                        (CASE WHEN status = 'PAID' AND payment_transaction_id IS NULL THEN reference_id END) STORED,
                    ADD CONSTRAINT uq_contribution_active_reference UNIQUE (active_reference_id)
                    """
                )

            # 6. Contribution allocations
            if not _table_exists(cur, db_name, "contribution_allocations"):
                cur.execute(
                    """
                    CREATE TABLE contribution_allocations (
                        allocation_id    INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        transaction_id   INT UNSIGNED NOT NULL,
                        contribution_id  INT UNSIGNED NOT NULL,
                        member_id        INT UNSIGNED NOT NULL,
                        allocated_amount DECIMAL(10,2) NOT NULL,
                        fine_amount      DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                        created_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        CONSTRAINT uq_alloc_contribution UNIQUE (contribution_id),
                        CONSTRAINT fk_alloc_tx FOREIGN KEY (transaction_id) REFERENCES payment_transactions (transaction_id),
                        CONSTRAINT fk_alloc_contrib FOREIGN KEY (contribution_id) REFERENCES contributions (contribution_id),
                        CONSTRAINT fk_alloc_member FOREIGN KEY (member_id) REFERENCES members (member_id),
                        INDEX idx_alloc_tx (transaction_id)
                    ) ENGINE=InnoDB
                    """
                )

            # 7. Payment claims batch support
            if not _column_exists(cur, db_name, "payment_claims", "is_batch"):
                cur.execute("ALTER TABLE payment_claims ADD COLUMN is_batch BOOLEAN NOT NULL DEFAULT FALSE AFTER notes")
            if not _column_exists(cur, db_name, "payment_claims", "payer_name"):
                cur.execute("ALTER TABLE payment_claims ADD COLUMN payer_name VARCHAR(100) NULL AFTER is_batch")
            cur.execute(
                """
                SELECT GENERATION_EXPRESSION FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'payment_claims' AND COLUMN_NAME = 'pending_month'
                """,
                (db_name,),
            )
            pm_row = cur.fetchone()
            if pm_row and "is_batch" not in (pm_row[0] or ""):
                if not _index_exists(cur, db_name, "payment_claims", "idx_claim_member"):
                    cur.execute("ALTER TABLE payment_claims ADD INDEX idx_claim_member (member_id)")
                if _index_exists(cur, db_name, "payment_claims", "uq_claim_pending_month"):
                    cur.execute("ALTER TABLE payment_claims DROP INDEX uq_claim_pending_month")
                cur.execute(
                    """
                    ALTER TABLE payment_claims
                    MODIFY COLUMN pending_month DATE GENERATED ALWAYS AS
                        (CASE WHEN status = 'PENDING' AND is_batch = FALSE THEN for_month END) STORED,
                    ADD CONSTRAINT uq_claim_pending_month UNIQUE (member_id, pending_month)
                    """
                )

            if not _table_exists(cur, db_name, "payment_claim_items"):
                cur.execute(
                    """
                    CREATE TABLE payment_claim_items (
                        item_id         INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        claim_id        INT UNSIGNED NOT NULL,
                        member_id       INT UNSIGNED NOT NULL,
                        for_month       DATE NOT NULL,
                        claimed_amount  DECIMAL(10,2) NOT NULL,
                        expected_fine   DECIMAL(10,2) NOT NULL DEFAULT 0.00,
                        contribution_id INT UNSIGNED NULL,
                        CONSTRAINT fk_claim_item_claim FOREIGN KEY (claim_id) REFERENCES payment_claims (claim_id),
                        CONSTRAINT fk_claim_item_member FOREIGN KEY (member_id) REFERENCES members (member_id),
                        CONSTRAINT fk_claim_item_contrib FOREIGN KEY (contribution_id) REFERENCES contributions (contribution_id),
                        INDEX idx_claim_item_claim (claim_id)
                    ) ENGINE=InnoDB
                    """
                )

            # 8. Expense categories + expense columns
            for cat in (
                "Financial Assistance",
                "Medical Assistance",
                "Educational Assistance",
                "Marriage Assistance",
                "Emergency Support",
                "Social Welfare Activities",
                "Administrative Expenses",
                "Other Miscellaneous Expenses",
            ):
                cur.execute("INSERT IGNORE INTO expense_categories (name) VALUES (%s)", (cat,))

            if not _column_exists(cur, db_name, "expenses", "beneficiary_name"):
                cur.execute("ALTER TABLE expenses ADD COLUMN beneficiary_name VARCHAR(120) NULL AFTER category_id")
            if not _column_exists(cur, db_name, "expenses", "beneficiary_category"):
                cur.execute("ALTER TABLE expenses ADD COLUMN beneficiary_category VARCHAR(60) NULL AFTER beneficiary_name")
            if not _column_exists(cur, db_name, "expenses", "is_historical"):
                cur.execute("ALTER TABLE expenses ADD COLUMN is_historical BOOLEAN NOT NULL DEFAULT FALSE AFTER receipt_file")
            if not _column_exists(cur, db_name, "expenses", "historical_source"):
                cur.execute("ALTER TABLE expenses ADD COLUMN historical_source VARCHAR(150) NULL AFTER is_historical")

            # 9. New feature tables
            if not _table_exists(cur, db_name, "member_registrations"):
                cur.execute(
                    """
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
                        CONSTRAINT fk_reg_member FOREIGN KEY (member_id) REFERENCES members (member_id),
                        CONSTRAINT fk_reg_reviewer FOREIGN KEY (reviewed_by) REFERENCES users (user_id),
                        INDEX idx_reg_status (status, created_at)
                    ) ENGINE=InnoDB
                    """
                )

            if not _table_exists(cur, db_name, "external_donors"):
                cur.execute(
                    """
                    CREATE TABLE external_donors (
                        donor_id          INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        donor_name        VARCHAR(120) NOT NULL,
                        donor_type        ENUM('INDIVIDUAL','SOCIAL_WORKER','ORGANIZATION','POLITICAL_ORG','WELL_WISHER','OTHER') NOT NULL DEFAULT 'INDIVIDUAL',
                        organization_name VARCHAR(150) NULL,
                        phone             VARCHAR(20) NULL,
                        email             VARCHAR(120) NULL,
                        address           VARCHAR(255) NULL,
                        created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        INDEX idx_donor_name (donor_name),
                        INDEX idx_donor_type (donor_type)
                    ) ENGINE=InnoDB
                    """
                )

            if not _table_exists(cur, db_name, "external_donations"):
                cur.execute(
                    """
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
                        CONSTRAINT fk_ext_don_donor FOREIGN KEY (donor_id) REFERENCES external_donors (donor_id),
                        CONSTRAINT fk_ext_don_recorder FOREIGN KEY (recorded_by) REFERENCES users (user_id),
                        CONSTRAINT fk_ext_don_verifier FOREIGN KEY (verified_by) REFERENCES users (user_id),
                        CONSTRAINT fk_ext_don_reverser FOREIGN KEY (reversed_by) REFERENCES users (user_id),
                        INDEX idx_ext_don_status (status, donation_date),
                        INDEX idx_ext_don_date (donation_date)
                    ) ENGINE=InnoDB
                    """
                )

            if not _table_exists(cur, db_name, "income_records"):
                cur.execute(
                    """
                    CREATE TABLE income_records (
                        income_id            INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        tx_no                VARCHAR(25) NOT NULL,
                        category             ENUM('INDIVIDUAL_DONATION','EXTERNAL_DONATION','SPECIAL_CONTRIBUTION','OTHER_INCOME') NOT NULL,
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
                        CONSTRAINT fk_income_member FOREIGN KEY (member_id) REFERENCES members (member_id),
                        CONSTRAINT fk_income_ext_don FOREIGN KEY (external_donation_id) REFERENCES external_donations (donation_id),
                        CONSTRAINT fk_income_recorder FOREIGN KEY (recorded_by) REFERENCES users (user_id),
                        CONSTRAINT fk_income_reverser FOREIGN KEY (reversed_by) REFERENCES users (user_id),
                        INDEX idx_income_date (payment_date),
                        INDEX idx_income_cat (category, status)
                    ) ENGINE=InnoDB
                    """
                )

            if not _table_exists(cur, db_name, "leadership"):
                cur.execute(
                    """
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
                        CONSTRAINT fk_leader_creator FOREIGN KEY (created_by) REFERENCES users (user_id),
                        INDEX idx_leader_active (is_active, display_order)
                    ) ENGINE=InnoDB
                    """
                )

            if not _table_exists(cur, db_name, "society_activities"):
                cur.execute(
                    """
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
                        CONSTRAINT fk_activity_creator FOREIGN KEY (created_by) REFERENCES users (user_id),
                        INDEX idx_activity_pub (is_published, activity_date)
                    ) ENGINE=InnoDB
                    """
                )

            if not _table_exists(cur, db_name, "activity_photos"):
                cur.execute(
                    """
                    CREATE TABLE activity_photos (
                        photo_id    INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        activity_id INT UNSIGNED NOT NULL,
                        photo_file  VARCHAR(255) NOT NULL,
                        caption     VARCHAR(200) NULL,
                        is_active   BOOLEAN NOT NULL DEFAULT TRUE,
                        sort_order  INT NOT NULL DEFAULT 0,
                        created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        CONSTRAINT fk_act_photo_activity FOREIGN KEY (activity_id) REFERENCES society_activities (activity_id),
                        INDEX idx_act_photo (activity_id, is_active, sort_order)
                    ) ENGINE=InnoDB
                    """
                )

            if not _table_exists(cur, db_name, "site_content"):
                cur.execute(
                    """
                    CREATE TABLE site_content (
                        section_key VARCHAR(50) NOT NULL PRIMARY KEY,
                        title       VARCHAR(150) NOT NULL,
                        body        TEXT NOT NULL,
                        sort_order  INT NOT NULL DEFAULT 0,
                        updated_by  INT UNSIGNED NULL,
                        updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                        CONSTRAINT fk_site_content_user FOREIGN KEY (updated_by) REFERENCES users (user_id)
                    ) ENGINE=InnoDB
                    """
                )

            default_sections = [
                ("history", "Society Establishment History (2022)",
                 "Society Empowerment Group (SEG) was founded during Durga Puja 2022 in Gorhand, Jharkhand by 20 dedicated youngsters united by the goal of supporting families in urgent need through collective monthly contributions.", 1),
                ("why_established", "Why the Society Was Established",
                 "Many hardworking families face sudden medical emergencies, educational gaps, or urgent marriage and household crises without immediate financial support. SEG was created so small, regular contributions from many hands can create a dependable community safety net.", 2),
                ("objectives", "Primary Objectives",
                 "Collect transparent monthly ₹50 contributions from registered members, maintain an emergency welfare fund, support orphans, marriages, medical and educational needs, and welcome external well-wishers without compromising financial accountability.", 3),
                ("mission_vision", "Mission and Vision",
                 "Our mission is compassionate, transparent community solidarity. Our vision is a self-reliant village and regional welfare network where every rupee is accounted for digitally and reaches people who need help with dignity.", 4),
                ("social_responsibilities", "Social Responsibilities",
                 "We protect beneficiary privacy, never publish personal details or photographs without permission, maintain zero tolerance for silent record deletion, and publish clear aggregate financial transparency for members and donors.", 5),
                ("long_term_goals", "Long-Term Goals",
                 "Build a sustainable emergency reserve, expand scholarship and medical assistance programs, partner with verified social workers and institutions, and maintain complete multi-year digital audit trails.", 6),
                ("future_plans", "Future Development Plans",
                 "Expand member participation, digitize verified historical records from 2022 onwards only where supporting evidence exists, automate cloud backups, and streamline bilingual community reporting.", 7),
                ("first_login_guide", "First-Time Member Login Guide",
                 "1. Sign in using your assigned Member ID (for example SEG-0001) and the temporary password shared by your Admin.\n2. Immediately set a new personal password (minimum 8 characters with at least 1 letter and 1 number).\n3. Verify and complete your profile details (name, father's name, mobile number, and address).\n4. Check your Member Dashboard for your monthly ₹50 contribution status, pending months, and payment receipts.", 8),
            ]
            for sk, st, sb, so in default_sections:
                cur.execute(
                    "INSERT IGNORE INTO site_content (section_key, title, body, sort_order) VALUES (%s, %s, %s, %s)",
                    (sk, st, sb, so),
                )

            if not _table_exists(cur, db_name, "contact_inquiries"):
                cur.execute(
                    """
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
                        CONSTRAINT fk_inquiry_reviewer FOREIGN KEY (reviewed_by) REFERENCES users (user_id),
                        INDEX idx_inquiry_status (status, created_at)
                    ) ENGINE=InnoDB
                    """
                )

            # 10. Refresh Triggers & Summary View
            for trig in (
                "trg_ext_donations_no_delete",
                "trg_income_no_delete",
                "trg_tx_no_delete",
                "trg_contributions_no_edit",
                "trg_expenses_no_edit",
            ):
                cur.execute(f"DROP TRIGGER IF EXISTS {trig}")

            cur.execute(
                """
                CREATE TRIGGER trg_ext_donations_no_delete
                BEFORE DELETE ON external_donations
                FOR EACH ROW
                BEGIN
                    SIGNAL SQLSTATE '45000'
                    SET MESSAGE_TEXT = 'External donations cannot be deleted. Use reversal or rejection.';
                END
                """
            )
            cur.execute(
                """
                CREATE TRIGGER trg_income_no_delete
                BEFORE DELETE ON income_records
                FOR EACH ROW
                BEGIN
                    SIGNAL SQLSTATE '45000'
                    SET MESSAGE_TEXT = 'Income records cannot be deleted. Use reversal.';
                END
                """
            )
            cur.execute(
                """
                CREATE TRIGGER trg_tx_no_delete
                BEFORE DELETE ON payment_transactions
                FOR EACH ROW
                BEGIN
                    SIGNAL SQLSTATE '45000'
                    SET MESSAGE_TEXT = 'Payment transactions cannot be deleted. Use reversal.';
                END
                """
            )
            cur.execute(
                """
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
                           SELECT 1 FROM reversals WHERE contribution_id = OLD.contribution_id
                       ) THEN
                        SIGNAL SQLSTATE '45000'
                        SET MESSAGE_TEXT = 'Create a reversal record before marking a contribution REVERSED.';
                    END IF;
                END
                """
            )
            cur.execute(
                """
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
                           SELECT 1 FROM reversals WHERE expense_id = OLD.expense_id
                       ) THEN
                        SIGNAL SQLSTATE '45000'
                        SET MESSAGE_TEXT = 'Create a reversal record before marking an expense REVERSED.';
                    END IF;
                END
                """
            )

            cur.execute(
                """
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
                        COALESCE((SELECT SUM(amount) FROM contributions WHERE status = 'PAID'), 0.00) AS total_contributions,
                        COALESCE((SELECT SUM(amount) FROM fines WHERE status = 'ACTIVE'), 0.00) AS total_fines,
                        COALESCE((SELECT SUM(amount) FROM external_donations WHERE status = 'VERIFIED'), 0.00) AS total_external_donations,
                        COALESCE((SELECT SUM(amount) FROM income_records WHERE status = 'ACTIVE' AND external_donation_id IS NULL), 0.00) AS total_other_income,
                        COALESCE((SELECT SUM(amount) FROM expenses WHERE status = 'ACTIVE'), 0.00) AS total_expenses
                ) AS t
                """
            )
            # Grant read-only mysqldump metadata privileges to local app user if running as root
            env_dev = dotenv_values(os.path.join(BASE_DIR, ".env"))
            app_user = env_dev.get("MYSQL_USER")
            if host in ("127.0.0.1", "localhost") and app_user and app_user != user:
                for host_scope in ("localhost", "127.0.0.1"):
                    cur.execute(
                        f"GRANT SHOW VIEW, TRIGGER ON `{db_name}`.* TO %s@%s",
                        (app_user, host_scope),
                    )
                cur.execute("FLUSH PRIVILEGES")
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    env_dev = dotenv_values(os.path.join(BASE_DIR, ".env"))
    env_test = dotenv_values(os.path.join(BASE_DIR, ".env.test"))
    host = os.environ.get("MYSQL_HOST") or env_dev.get("MYSQL_HOST") or "127.0.0.1"
    port = int(os.environ.get("MYSQL_PORT") or env_dev.get("MYSQL_PORT") or "3306")
    user = os.environ.get("MIGRATION_MYSQL_USER") or os.environ.get("MYSQL_USER") or env_test.get("TEST_MYSQL_ADMIN_USER") or "root"
    password = os.environ.get("MIGRATION_MYSQL_PASSWORD") or os.environ.get("MYSQL_PASSWORD") or env_test.get("TEST_MYSQL_ADMIN_PASSWORD") or env_dev.get("MYSQL_PASSWORD") or ""
    db_name = os.environ.get("MYSQL_DB") or env_dev.get("MYSQL_DB") or "society_empowerment"
    ca_path = os.environ.get("MYSQL_SSL_CA") or env_dev.get("MYSQL_SSL_CA") or ""
    ca_pem = os.environ.get("MYSQL_SSL_CA_PEM") or env_dev.get("MYSQL_SSL_CA_PEM") or ""
    ssl_flag = (os.environ.get("MYSQL_SSL_ENABLED") or env_dev.get("MYSQL_SSL_ENABLED") or "").lower() == "true" or bool(ca_path or ca_pem)
    ssl_opts = build_ssl_options({"MYSQL_SSL_CA": ca_path, "MYSQL_SSL_CA_PEM": ca_pem, "MYSQL_SSL_ENABLED": ssl_flag})
    apply_migrations(host, port, user, password, db_name, ssl_opts=ssl_opts)
    print(f"Migrations applied cleanly to {db_name} on {host}:{port}.")
