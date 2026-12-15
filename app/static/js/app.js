/* Shared client-side UI helpers for Society Empowerment Group (SEG) */

document.addEventListener("DOMContentLoaded", function () {
  // Auto-dismiss success alerts smoothly
  document.querySelectorAll(".alert[data-auto-dismiss='true']").forEach(function (el) {
    setTimeout(function () {
      if (window.bootstrap && window.bootstrap.Alert) {
        const alertObj = window.bootstrap.Alert.getOrCreateInstance(el);
        alertObj.close();
      }
    }, 5000);
  });

  // Confirm actions that carry data-confirm attribute
  document.querySelectorAll("[data-confirm]").forEach(function (el) {
    el.addEventListener("click", function (evt) {
      const msg = el.getAttribute("data-confirm");
      if (msg && !window.confirm(msg)) {
        evt.preventDefault();
      }
    });
  });

  // Print buttons (CSP-safe replacement for inline onclick)
  document.querySelectorAll("[data-print-btn]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      window.print();
    });
  });

  // Copy-to-clipboard buttons (e.g. copy UPI ID)
  document.querySelectorAll("[data-copy-text]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const text = btn.getAttribute("data-copy-text") || "";
      if (!text || !navigator.clipboard) return;
      navigator.clipboard.writeText(text).then(function () {
        const orig = btn.innerHTML;
        btn.textContent = btn.getAttribute("data-copied-label") || "Copied!";
        setTimeout(function () {
          btn.innerHTML = orig;
        }, 2000);
      });
    });
  });

  // Shared modal wiring for reversals and claim rejection
  ["reverseModal", "rejectClaimModal"].forEach(function (modalId) {
    const modalEl = document.getElementById(modalId);
    if (!modalEl) return;
    modalEl.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      if (!trigger) return;
      const form = modalEl.querySelector("form");
      const label = modalEl.querySelector("[data-reverse-target-label]");
      const reasonInput = modalEl.querySelector("textarea[name='reason']");
      if (form) {
        form.setAttribute("action", trigger.getAttribute("data-reverse-url") || "#");
      }
      if (label) {
        label.textContent = trigger.getAttribute("data-reverse-label") || "";
      }
      if (reasonInput) {
        reasonInput.value = "";
      }
    });
  });
});

/**
 * Format a number in Indian Rupee digit grouping for Chart.js tooltips.
 */
window.formatInrClient = function (value) {
  const num = Number(value || 0);
  return "₹" + num.toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
};
