-- Idempotent migration for existing databases to add Smart UPI QR & Payment Claims.
USE society_empowerment;

INSERT IGNORE INTO settings (setting_key, setting_value, description) VALUES
    ('upi_vpa',        '',                          'Official SEG UPI ID for member online payments'),
    ('upi_payee_name', 'Society Empowerment Group', 'Payee display name shown in UPI apps');

CREATE TABLE IF NOT EXISTS payment_claims (
    claim_id        INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    member_id       INT UNSIGNED NOT NULL,
    for_month       DATE NOT NULL,
    claimed_amount  DECIMAL(10,2) NOT NULL,
    expected_fine   DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    payment_date    DATE NOT NULL,
    payment_method  ENUM('UPI','BANK_TRANSFER') NOT NULL DEFAULT 'UPI',
    reference_id    VARCHAR(60) NOT NULL,
    notes           VARCHAR(255) NULL,
    status          ENUM('PENDING','APPROVED','REJECTED') NOT NULL DEFAULT 'PENDING',
    contribution_id INT UNSIGNED NULL,
    reviewed_by     INT UNSIGNED NULL,
    review_note     VARCHAR(255) NULL,
    reviewed_at     TIMESTAMP NULL,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    pending_month DATE GENERATED ALWAYS AS
        (CASE WHEN status = 'PENDING' THEN for_month END) STORED,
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

DROP TRIGGER IF EXISTS trg_claims_no_delete;
DELIMITER $$
CREATE TRIGGER trg_claims_no_delete
BEFORE DELETE ON payment_claims
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
    SET MESSAGE_TEXT = 'Payment claims cannot be deleted. Reject them instead.';
END$$
DELIMITER ;
