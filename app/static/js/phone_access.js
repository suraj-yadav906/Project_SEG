/* Render QR codes for Phone Access & Cloudflare Tunnel URLs (CSP-safe) */

document.addEventListener("DOMContentLoaded", function () {
  if (typeof window.qrcode !== "function") return;

  document.querySelectorAll("[data-qr-url]").forEach(function (holder) {
    const url = holder.getAttribute("data-qr-url") || "";
    if (!url) return;
    try {
      const qr = window.qrcode(0, "M");
      qr.addData(url);
      qr.make();
      holder.innerHTML = qr.createImgTag(5, 8);
      const img = holder.querySelector("img");
      if (img) {
        img.alt = "SEG Phone Access QR Code";
        img.className = "img-fluid border rounded p-2 bg-white";
      }
    } catch (_err) {
      holder.textContent = url;
    }
  });
});
