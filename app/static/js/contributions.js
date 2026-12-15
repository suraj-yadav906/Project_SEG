/* Contribution form live preview: Reference ID toggle and automatic late fine preview */

document.addEventListener("DOMContentLoaded", function () {
  const form = document.getElementById("contributionForm");
  if (!form) return;

  const methodEl = document.getElementById("payment_method");
  const refGroup = document.getElementById("referenceGroup");
  const refInput = document.getElementById("reference_id");
  const monthEl = document.getElementById("for_month");
  const payDateEl = document.getElementById("payment_date");
  const previewBox = document.getElementById("finePreviewBox");

  const baseAmount = Number(form.dataset.baseAmount || 50);
  const fineAmount = Number(form.dataset.fineAmount || 25);
  const afterDay = Number(form.dataset.afterDay || 10);

  function updateReferenceVisibility() {
    if (!methodEl || !refInput || !refGroup) return;
    const isCash = methodEl.value === "CASH";
    refInput.required = !isCash;
    refInput.disabled = isCash;
    if (isCash) {
      refInput.value = "";
      refGroup.classList.add("opacity-50");
    } else {
      refGroup.classList.remove("opacity-50");
    }
  }

  function updateFinePreview() {
    if (!monthEl || !payDateEl || !previewBox) return;
    const ym = monthEl.value;
    const pdate = payDateEl.value;
    if (!ym || !pdate) return;

    const parts = ym.split("-");
    if (parts.length < 2) return;
    const year = Number(parts[0]);
    const month = Number(parts[1]);
    const lastDay = new Date(year, month, 0).getDate();
    const cutoffDay = Math.min(Math.max(1, afterDay), lastDay);
    const cutoffStr =
      String(year).padStart(4, "0") +
      "-" +
      String(month).padStart(2, "0") +
      "-" +
      String(cutoffDay).padStart(2, "0");

    const isLate = pdate > cutoffStr && fineAmount > 0;
    const total = baseAmount + (isLate ? fineAmount : 0);

    const fineTextEl = previewBox.querySelector("[data-fine-status]");
    const totalEl = previewBox.querySelector("[data-total-payable]");
    if (fineTextEl) {
      if (isLate) {
        fineTextEl.textContent = "Late fine applies: ₹" + fineAmount.toFixed(2) + " (paid after " + cutoffStr + ")";
        previewBox.classList.remove("alert-success");
        previewBox.classList.add("alert-warning");
      } else {
        fineTextEl.textContent = "On-time / Advance payment: ₹0.00 fine (cut-off " + cutoffStr + ")";
        previewBox.classList.remove("alert-warning");
        previewBox.classList.add("alert-success");
      }
    }
    if (totalEl) {
      totalEl.textContent = window.formatInrClient(total);
    }
  }

  if (methodEl) {
    methodEl.addEventListener("change", updateReferenceVisibility);
  }
  if (monthEl) {
    monthEl.addEventListener("change", updateFinePreview);
  }
  if (payDateEl) {
    payDateEl.addEventListener("change", updateFinePreview);
  }

  updateReferenceVisibility();
  updateFinePreview();
});
