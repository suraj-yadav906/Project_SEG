/* Dynamic Smart UPI QR Code & deep-link updater (CSP-safe) */

document.addEventListener("DOMContentLoaded", function () {
  const container = document.getElementById("upiPaymentCard");
  if (!container) return;

  const vpa = container.dataset.upiVpa || "";
  const payeeName = container.dataset.payeeName || "Society Empowerment Group";
  const memberCode = container.dataset.memberCode || "SEG";
  const baseAmount = Number(container.dataset.baseAmount || 50);
  const fineAmount = Number(container.dataset.fineAmount || 25);
  const afterDay = Number(container.dataset.afterDay || 10);

  const monthInput = document.getElementById("for_month");
  const payDateInput = document.getElementById("payment_date");
  const qrHolder = document.getElementById("upiQrHolder");
  const payBtn = document.getElementById("upiDeepLinkBtn");
  const totalDisplay = document.getElementById("upiTotalDisplay");
  const fineBadge = document.getElementById("upiFineStatusBadge");
  const payModeSingle = document.getElementById("payModeSingle");
  const payModeMulti = document.getElementById("payModeMulti");
  const multiMemberBox = document.getElementById("multiMemberBox");
  const batchCheckboxes = document.querySelectorAll(".batch-member-cb");

  function getSelectedCount() {
    if (payModeMulti && payModeMulti.checked) {
      let cnt = 0;
      batchCheckboxes.forEach(function (cb) {
        if (cb.checked) cnt += 1;
      });
      return Math.max(1, cnt);
    }
    return 1;
  }

  function syncPayModeUI() {
    if (multiMemberBox && payModeMulti) {
      if (payModeMulti.checked) {
        multiMemberBox.classList.remove("d-none");
      } else {
        multiMemberBox.classList.add("d-none");
      }
    }
    refreshQrAndAmount();
  }

  function refreshQrAndAmount() {
    if (!monthInput || !payDateInput) return;
    const ym = monthInput.value;
    const pdate = payDateInput.value;
    if (!ym || !pdate) return;

    const parts = ym.split("-");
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
    const memberCount = getSelectedCount();
    const unitTotal = baseAmount + (isLate ? fineAmount : 0);
    const total = unitTotal * memberCount;

    if (totalDisplay) {
      totalDisplay.textContent = window.formatInrClient(total);
    }
    if (fineBadge) {
      const countText = memberCount > 1 ? " (" + memberCount + " members)" : "";
      if (isLate) {
        fineBadge.textContent = "+ ₹" + fineAmount.toFixed(0) + " late fine/member" + countText;
        fineBadge.className = "badge badge-saffron";
      } else {
        fineBadge.textContent = "₹0 fine (on time / advance)" + countText;
        fineBadge.className = "badge bg-success-subtle text-success border border-success-subtle";
      }
    }

    if (!vpa) return;
    const note = memberCode + " " + ym;
    const params = new URLSearchParams({
      pa: vpa,
      pn: payeeName,
      am: total.toFixed(2),
      cu: "INR",
      tn: note,
    });
    const upiUri = "upi://pay?" + params.toString();

    if (payBtn) {
      payBtn.setAttribute("href", upiUri);
    }
    if (qrHolder && typeof window.qrcode === "function") {
      try {
        const qr = window.qrcode(0, "M");
        qr.addData(upiUri);
        qr.make();
        qrHolder.innerHTML = qr.createImgTag(5, 8);
        const img = qrHolder.querySelector("img");
        if (img) {
          img.alt = "SEG UPI QR Code";
          img.className = "img-fluid border rounded p-2 bg-white";
        }
      } catch (_err) {
        qrHolder.textContent = upiUri;
      }
    }
  }

  if (monthInput) monthInput.addEventListener("change", refreshQrAndAmount);
  if (payDateInput) payDateInput.addEventListener("change", refreshQrAndAmount);
  if (payModeSingle) payModeSingle.addEventListener("change", syncPayModeUI);
  if (payModeMulti) payModeMulti.addEventListener("change", syncPayModeUI);
  batchCheckboxes.forEach(function (cb) {
    cb.addEventListener("change", refreshQrAndAmount);
  });
  refreshQrAndAmount();
});
