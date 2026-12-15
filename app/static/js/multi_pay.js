/* Dynamic row manager & live total calculator for Multi-Member Payments */
document.addEventListener("DOMContentLoaded", function () {
  const form = document.getElementById("multiPayForm");
  if (!form) return;

  const baseAmt = Number(form.dataset.baseAmount || 50);
  const container = document.getElementById("allocRowsContainer");
  const addBtn = document.getElementById("addAllocRowBtn");
  const totalEl = document.getElementById("multiTotalPreview");
  const payerSelect = document.getElementById("payer_member_id");
  const payerNameInput = document.getElementById("payer_name");
  const commonMonthInput = document.getElementById("common_month");

  function refreshTotal() {
    let count = 0;
    container.querySelectorAll(".alloc-member-select").forEach(function (sel) {
      if (sel.value) count += 1;
    });
    if (totalEl) {
      totalEl.textContent = "₹" + (count * baseAmt).toFixed(2) + " (" + count + " member" + (count === 1 ? "" : "s") + ")";
    }
  }

  if (payerSelect && payerNameInput) {
    payerSelect.addEventListener("change", function () {
      const opt = payerSelect.options[payerSelect.selectedIndex];
      if (opt && opt.dataset.name && !payerNameInput.value.trim()) {
        payerNameInput.value = opt.dataset.name;
      }
    });
  }

  if (addBtn && container) {
    addBtn.addEventListener("click", function () {
      const firstRow = container.querySelector(".alloc-row");
      if (!firstRow) return;
      const clone = firstRow.cloneNode(true);
      const sel = clone.querySelector("select");
      if (sel) sel.value = "";
      const mInput = clone.querySelector('input[type="month"]');
      if (mInput && commonMonthInput) mInput.value = commonMonthInput.value;
      container.appendChild(clone);
      refreshTotal();
    });
  }

  container.addEventListener("click", function (e) {
    if (e.target.classList.contains("remove-alloc-row")) {
      const rows = container.querySelectorAll(".alloc-row");
      if (rows.length > 1) {
        e.target.closest(".alloc-row").remove();
        refreshTotal();
      }
    }
  });

  container.addEventListener("change", refreshTotal);
  refreshTotal();
});
