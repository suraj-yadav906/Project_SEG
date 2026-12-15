-- =====================================================================
-- SOCIETY EMPOWERMENT GROUP (SEG) - FICTIONAL DEMO DATA
-- Use ONLY for local development and testing. NEVER run in production!
--
-- Demo Login Credentials (fictional):
--   Admin  : SEG-0001 / Admin@123   (must_change_password = TRUE)
--   Member : SEG-0002 / Member@123  (must_change_password = FALSE)
--   Member : SEG-0003 / Member@123  (must_change_password = FALSE)
-- =====================================================================

USE society_empowerment;

INSERT INTO members
    (member_code, full_name, fathers_name, phone, area_or_ward, registration_date)
VALUES
    ('SEG-0001', 'Ravi Kumar',  'Suresh Kumar', '9876543210', 'Ward 1', '2026-01-05'),
    ('SEG-0002', 'Anita Devi',  'Mohan Lal',    '9876543211', 'Ward 2', '2026-01-05'),
    ('SEG-0003', 'Karthik Raj', 'Ramesh Raj',   '9876543212', 'Ward 1', '2026-01-06');

-- Werkzeug-compatible PBKDF2-SHA256 hashes (600,000 iterations)
INSERT INTO users
    (member_id, password_hash, role, must_change_password)
VALUES
    (1, 'pbkdf2:sha256:600000$segadminsalt2026$9e2aae969e2bdfb1d2ddca284367fd49ebd2b85c289c668e6e9d9a8c076dcad1',  'ADMIN',  TRUE),
    (2, 'pbkdf2:sha256:600000$segmembersalt2026$a6e5aae63effd666bc2f29d8650f9bf1fd1664f2bae9aae33c67cd353f7050c0', 'MEMBER', FALSE),
    (3, 'pbkdf2:sha256:600000$segmembersalt2026$a6e5aae63effd666bc2f29d8650f9bf1fd1664f2bae9aae33c67cd353f7050c0', 'MEMBER', FALSE);

-- Ravi paid January on time (Rs 50).
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, reference_id, recorded_by)
VALUES
    (1, '2026-01-01', 50.00, '2026-01-05', 'UPI', 'UPI-DEMO-001', 1);

-- Anita paid January after day 10, so a Rs 25 fine is recorded.
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, reference_id, recorded_by)
VALUES
    (2, '2026-01-01', 50.00, '2026-01-15', 'BANK_TRANSFER', 'NEFT-DEMO-001', 1);

INSERT INTO fines
    (contribution_id, amount, reason)
VALUES
    (2, 25.00, 'Payment received after day 10');

-- Karthik paid February in cash (no reference ID).
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, recorded_by)
VALUES
    (3, '2026-02-01', 50.00, '2026-02-03', 'CASH', 1);

-- Community expense that was reversed during demo setup.
INSERT INTO expenses
    (serial_no, description, amount, expense_date, category_id, recorded_by, approved_by, receipt_ref)
VALUES
    ('EXP-2026-0001', 'Republic Day community event arrangements', 500.00, '2026-01-25', 2, 1, 1, 'BILL-2026-001');

INSERT INTO reversals
    (expense_id, reason, reversed_by)
VALUES
    (1, 'Entered wrong amount during testing; corrected by reversal entry.', 1);

UPDATE expenses
SET status = 'REVERSED'
WHERE expense_id = 1;

-- Sample announcement
INSERT INTO announcements
    (title, body, posted_by)
VALUES
    ('Welcome to the SEG Gorhand Digital Portal',
     'All members can now check their monthly contributions, pending dues, and community fund balance online.',
     1);
