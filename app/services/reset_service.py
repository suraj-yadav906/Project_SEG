"""Shared service to cleanly reset financial ledger data for a fresh start while preserving members, users, and CMS content."""

NO_DELETE_TRIGGERS = [
    (
        "trg_contributions_no_delete",
        "contributions",
        "Contributions cannot be deleted. Use a reversal.",
    ),
    (
        "trg_fines_no_delete",
        "fines",
        "Fines cannot be deleted. Use a reversal.",
    ),
    (
        "trg_expenses_no_delete",
        "expenses",
        "Expenses cannot be deleted. Use a reversal.",
    ),
    (
        "trg_reversals_no_delete",
        "reversals",
        "Reversal records cannot be deleted.",
    ),
    (
        "trg_claims_no_delete",
        "payment_claims",
        "Payment claims cannot be deleted. Reject them instead.",
    ),
    (
        "trg_ext_donations_no_delete",
        "external_donations",
        "External donations cannot be deleted. Use reversal or rejection.",
    ),
    (
        "trg_income_no_delete",
        "income_records",
        "Income records cannot be deleted. Use reversal.",
    ),
    (
        "trg_tx_no_delete",
        "payment_transactions",
        "Payment transactions cannot be deleted. Use reversal.",
    ),
]

FINANCIAL_TABLES_ORDER = [
    "contribution_allocations",
    "payment_claim_items",
    "payment_claims",
    "reversals",
    "fines",
    "contributions",
    "payment_transactions",
    "expenses",
    "income_records",
    "external_donations",
    "external_donors",
]


def _restore_triggers(cur):
    for trig_name, table_name, msg in NO_DELETE_TRIGGERS:
        cur.execute(f"DROP TRIGGER IF EXISTS `{trig_name}`")
        cur.execute(
            f"""
            CREATE TRIGGER `{trig_name}`
            BEFORE DELETE ON `{table_name}`
            FOR EACH ROW
            BEGIN
                SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '{msg}';
            END
            """
        )


def reset_financial_tables(conn, acting_user_id=None, ip_address=None):
    """
    Delete all financial collections, donations, claims, fines, reversals, and expenses
    so Available Balance starts cleanly at Rs 0.00 while preserving members, users,
    settings, leadership, activities, and site_content.
    """
    deleted_counts = {}
    with conn.cursor() as cur:
        for trig_name, _tbl, _msg in NO_DELETE_TRIGGERS:
            cur.execute(f"DROP TRIGGER IF EXISTS `{trig_name}`")

        try:
            for tbl in FINANCIAL_TABLES_ORDER:
                cur.execute(f"DELETE FROM `{tbl}`")
                deleted_counts[tbl] = cur.rowcount
                cur.execute(f"ALTER TABLE `{tbl}` AUTO_INCREMENT = 1")
        finally:
            _restore_triggers(cur)

        cur.execute(
            """
            INSERT INTO audit_log (user_id, action, table_name, record_id, new_value, ip_address)
            VALUES (%s, 'FRESH_FINANCIAL_RESET', 'system', NULL, %s, %s)
            """,
            (
                acting_user_id,
                '{"note": "Cleared financial transactions for fresh accurate balances"}',
                ip_address,
            ),
        )
    conn.commit()
    return deleted_counts
