USE society_empowerment;

-- =====================================================
-- TEST 1: Fund balance should calculate correctly
-- Expected: 150 contributions + 25 fine - 0 active expenses
-- Expected available_balance = 175.00
-- =====================================================
SELECT * FROM v_financial_summary;

-- =====================================================
-- TEST 2: Monthly collection report
-- Expected:
-- 2026-01-01: 2 members, 100.00
-- 2026-02-01: 1 member, 50.00
-- =====================================================
SELECT * FROM v_monthly_collection
ORDER BY for_month;

-- =====================================================
-- TEST 3: Duplicate monthly payment must fail
-- SHOULD FAIL: Ravi already paid for January 2026.
-- Expected error: Duplicate entry ... for key 'uq_member_active_month'
-- =====================================================
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, reference_id, recorded_by)
VALUES
    (1, '2026-01-01', 50.00, '2026-01-20', 'UPI', 'UPI-DEMO-DUPLICATE', 1);

-- =====================================================
-- TEST 4: UPI payment without reference ID must fail
-- SHOULD FAIL.
-- Expected error: Check constraint 'chk_contribution_reference' is violated.
-- =====================================================
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, recorded_by)
VALUES
    (1, '2026-03-01', 50.00, '2026-03-05', 'UPI', 1);

-- =====================================================
-- TEST 5: Cash payment with reference ID must fail
-- SHOULD FAIL.
-- Expected error: Check constraint 'chk_contribution_reference' is violated.
-- =====================================================
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, reference_id, recorded_by)
VALUES
    (1, '2026-03-01', 50.00, '2026-03-05', 'CASH', 'CASH-001', 1);

-- =====================================================
-- TEST 6: Invalid month date must fail
-- SHOULD FAIL: for_month must be the first day.
-- Expected error: Check constraint 'chk_contribution_month' is violated.
-- =====================================================
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, reference_id, recorded_by)
VALUES
    (1, '2026-03-15', 50.00, '2026-03-15', 'UPI', 'UPI-DEMO-002', 1);

-- =====================================================
-- TEST 7: Zero or negative amount must fail
-- SHOULD FAIL.
-- Expected error: Check constraint 'chk_contribution_amount' is violated.
-- =====================================================
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, reference_id, recorded_by)
VALUES
    (1, '2026-04-01', 0.00, '2026-04-05', 'UPI', 'UPI-DEMO-003', 1);

-- =====================================================
-- TEST 8: Deleting a contribution must fail
-- SHOULD FAIL.
-- Expected error: Contributions cannot be deleted. Use a reversal.
-- =====================================================
DELETE FROM contributions WHERE contribution_id = 1;

-- =====================================================
-- TEST 9: Editing contribution amount must fail
-- SHOULD FAIL.
-- Expected error: Contributions cannot be edited. Use a reversal.
-- =====================================================
UPDATE contributions
SET amount = 100.00
WHERE contribution_id = 1;

-- =====================================================
-- TEST 10: Marking a contribution reversed without reversal record
-- SHOULD FAIL.
-- Expected error:
-- Create a reversal record before marking a contribution REVERSED.
-- =====================================================
UPDATE contributions
SET status = 'REVERSED'
WHERE contribution_id = 1;

-- =====================================================
-- TEST 11: Correct reversal process must succeed
-- 1. Insert reversal reason.
-- 2. Change only the status.
-- =====================================================
INSERT INTO reversals
    (contribution_id, reason, reversed_by)
VALUES
    (1, 'Demo test: payment entered for the wrong member.', 1);

UPDATE contributions
SET status = 'REVERSED'
WHERE contribution_id = 1;

-- After this, the January collection should become 1 member / 50.00.
SELECT * FROM v_monthly_collection
ORDER BY for_month;

-- =====================================================
-- TEST 12: Reversed contribution can be re-entered (even with same ref ID)
-- SHOULD SUCCEED.
-- =====================================================
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, reference_id, recorded_by)
VALUES
    (1, '2026-01-01', 50.00, '2026-01-06', 'UPI', 'UPI-DEMO-001', 1);

-- =====================================================
-- TEST 13: Duplicate active reference_id must fail
-- SHOULD FAIL: 'UPI-DEMO-001' is active again on the new PAID row.
-- Expected error: Duplicate entry ... for key 'uq_contribution_active_reference'
-- =====================================================
INSERT INTO contributions
    (member_id, for_month, amount, payment_date, payment_method, reference_id, recorded_by)
VALUES
    (3, '2026-03-01', 50.00, '2026-03-05', 'UPI', 'UPI-DEMO-001', 1);

-- =====================================================
-- TEST 14: Deleting a member must fail
-- SHOULD FAIL.
-- Expected error:
-- Members cannot be deleted. Mark them INACTIVE instead.
-- =====================================================
DELETE FROM members WHERE member_id = 3;

-- =====================================================
-- TEST 15: Marking a member inactive must succeed
-- =====================================================
UPDATE members
SET status = 'INACTIVE'
WHERE member_id = 3;

-- =====================================================
-- TEST 16: Editing or deleting audit log must fail
-- SHOULD FAIL both statements.
-- =====================================================
UPDATE audit_log
SET action = 'HACKED'
WHERE audit_id = 1;

DELETE FROM audit_log WHERE audit_id = 1;

-- =====================================================
-- TEST 17: Editing or deleting reversal records must fail
-- SHOULD FAIL both statements.
-- =====================================================
UPDATE reversals
SET reason = 'Edited reason'
WHERE reversal_id = 1;

DELETE FROM reversals WHERE reversal_id = 1;

-- =====================================================
-- TEST 18: Deleting fines or expenses must fail
-- SHOULD FAIL both statements.
-- =====================================================
DELETE FROM fines WHERE fine_id = 1;
DELETE FROM expenses WHERE expense_id = 1;

-- =====================================================
-- TEST 19: Check audit log recorded CREATE and REVERSE entries
-- SHOULD SUCCEED.
-- =====================================================
SELECT audit_id, user_id, action, table_name, record_id, new_value
FROM audit_log
ORDER BY audit_id;
