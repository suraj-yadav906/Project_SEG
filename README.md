# Society Empowerment Group (SEG) — Gorhand, Jharkhand

Founded during **Durga Puja 2022** by 20 youngsters of Gorhand village, SEG is a transparent village-level community fund built to help families in urgent need.

---

## Non-Technical Admin Guide (Daily Operations)

### 1. How to Log In
1. Open your SEG website address in Chrome or any phone browser and tap **Member Login**.
2. Enter your **Member ID** (for example `SEG-0001`) and your **Password**.
3. If this is your first login (or after a password reset), the portal will ask you to set a new personal password (at least 8 characters with 1 letter and 1 number).
4. You can switch between **EN** (English) and **हिंदी** (Hindi) anytime from the top bar.

### 2. How to Register a New Member
1. Open **Members → Register Member**.
2. Enter Full Name, Father's Name, optional 10-digit Mobile Number, Ward/Tola, Registration Date, and Role (`MEMBER` or `ADMIN`).
3. Click **Register Member**. The system assigns the next ID (like `SEG-0004`) and shows a **Temporary Password** once — write it down or message it privately to the member.
4. *(For bulk additions)* Use **Members → Import CSV**, download the sample template, save as **CSV UTF-8**, and upload.

### 3. How to Record a Monthly Payment
1. Open **Contributions → Record Payment** (or go to **Pending Dues** and tap **Collect Oldest** next to a member).
2. Select the **Member**, **For Month** (advance future months are allowed), **Payment Date**, and **Payment Method** (`CASH`, `UPI`, or `BANK_TRANSFER`).
3. For `UPI` or `BANK_TRANSFER`, enter the unique Transaction/Reference ID. Leave it blank for `CASH`.
4. The portal automatically checks the cut-off day (default: after the 10th of the month adds a ₹25 late fine).
5. Click **Save Payment & Print Receipt**. You can tap **Print / Save PDF** to share a receipt on WhatsApp.

### 4. How to Record an Expense
1. Open **Expenses → Record Expense**.
2. Fill in the **Description**, **Amount (₹)**, **Expense Date**, **Category**, and **Approved By (Admin)**.
3. *(Optional)* Enter the bill number and upload a clear photo or PDF of the bill (under 5 MB).
4. If the expense is ₹2,000 or more and you chose yourself as Approver, the system shows a warning — either ask another Admin to approve or tick the acknowledgement box to proceed.
5. Click **Save Expense**. An auto serial number (`EXP-YYYY-NNNN`) is assigned.

### 5. How to Reverse a Mistake (Never Delete!)
Financial records are permanently protected and can **never** be deleted or silently edited:
* **Wrong Contribution:** Open **Contributions**, find the entry, click **Reverse**, type a clear written reason (e.g., *"Entered for wrong member"*), and confirm. Both the payment and any attached fine become `REVERSED`. You can now re-enter the corrected payment!
* **Wrong Expense:** Open **Expenses**, find the entry, click **Reverse**, type the written reason, and confirm. The amount is immediately restored to the Available Balance.
* **Inactive Member:** Never delete a member. Open **Members** and click **Mark Inactive**; their full history stays intact.

### 6. How to Take & Automate SQL Backups to OneDrive
* **One-Click Backup (Admin Portal):** Go to **Admin → SQL Backup & OneDrive** and click **Run Backup to OneDrive Now** to save a compressed `.sql.gz` database dump (plus `uploads` `.zip`) directly into `C:\Users\Dell\OneDrive\SEG_Backups`.
* **Automatic Daily Windows Backup (2:00 AM):** Run once in PowerShell:
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\deploy\setup_windows_backup_task.ps1
  ```
* **Automatic Daily Backup (Linux Server):** `deploy/backup_seg.sh` saves compressed `.sql.gz` + `.tar.gz` archives in `/opt/seg_backups/`.

### 7. Upgrading an Existing Database
If you already had an older `society_empowerment` database before the expansion modules, run:
```powershell
python scripts/apply_migrations.py
```

### 7. What to Do If the Site Goes Down
1. **Check Health URL:** Visit `https://yourdomain.in/health` in your browser.
   * If it says `"database": false`: MySQL stopped or needs a restart.
   * If the page doesn't load at all: the web service (`seg` or `nginx`) stopped.
2. **Restart Services on Server (via SSH):**
   ```bash
   sudo systemctl restart mysql
   sudo systemctl restart seg
   sudo systemctl restart nginx
   ```
3. **Check Logs for Errors:**
   ```bash
   tail -n 50 /opt/seg/logs/seg_app.log
   tail -n 50 /opt/seg/logs/gunicorn-error.log
   sudo tail -n 50 /var/log/nginx/error.log
   ```
4. **Verify Health Again:** Visit `https://yourdomain.in/health` — you should see `{"database": true, "status": "ok"}`.

---

## Developer Quick Reference (Local Windows Setup)

1. Load `schema.sql` and `seed_demo.sql` into MySQL 8.0+ (for local testing only).
2. Install Python packages:
   ```powershell
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and fill in `SECRET_KEY` and MySQL credentials.
4. Run locally:
   ```powershell
   python run.py
   ```
5. Run automated tests (uses isolated `society_empowerment_test` DB configured in `.env.test`):
   ```powershell
   python -m pytest -v
   ```
