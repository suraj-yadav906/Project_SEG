/* Interactive Chart.js visualizations for SEG Dashboard (CSP-safe) */

document.addEventListener("DOMContentLoaded", function () {
  const dataEl = document.getElementById("dashboardChartData");
  if (!dataEl || !window.Chart) return;

  let payload;
  try {
    payload = JSON.parse(dataEl.textContent || "{}");
  } catch (_err) {
    return;
  }

  const labels = payload.month_labels || [];
  const inrTooltip = function (ctx) {
    return ctx.dataset.label + ": " + window.formatInrClient(ctx.parsed.y !== undefined ? ctx.parsed.y : ctx.parsed);
  };

  // 1. Monthly Collection Chart (Contributions + Fines)
  const colCanvas = document.getElementById("monthlyCollectionChart");
  if (colCanvas && labels.length > 0) {
    new window.Chart(colCanvas, {
      type: "bar",
      data: {
        labels: labels,
        datasets: [
          {
            label: colCanvas.dataset.contribLabel || "Contributions",
            data: payload.monthly_contributions || [],
            backgroundColor: "rgba(20, 83, 45, 0.85)",
            borderRadius: 6,
          },
          {
            label: colCanvas.dataset.fineLabel || "Late Fines",
            data: payload.monthly_fines || [],
            backgroundColor: "rgba(217, 119, 6, 0.85)",
            borderRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          tooltip: { callbacks: { label: inrTooltip } },
        },
        scales: {
          x: { stacked: true },
          y: {
            stacked: true,
            beginAtZero: true,
          },
        },
      },
    });
  }

  // 2. Expense by Category Chart
  const catCanvas = document.getElementById("expenseCategoryChart");
  const catLabels = payload.category_labels || [];
  const catAmounts = payload.category_amounts || [];
  if (catCanvas && catLabels.length > 0) {
    new window.Chart(catCanvas, {
      type: "doughnut",
      data: {
        labels: catLabels,
        datasets: [
          {
            data: catAmounts,
            backgroundColor: [
              "#14532d",
              "#d97706",
              "#0284c7",
              "#7c3aed",
              "#dc2626",
              "#059669",
              "#475569",
            ],
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: "bottom" },
          tooltip: { callbacks: { label: inrTooltip } },
        },
      },
    });
  }

  // 3. Balance Trend Chart
  const balCanvas = document.getElementById("balanceTrendChart");
  if (balCanvas && labels.length > 0) {
    new window.Chart(balCanvas, {
      type: "line",
      data: {
        labels: labels,
        datasets: [
          {
            label: balCanvas.dataset.balanceLabel || "Available Balance",
            data: payload.balance_trend || [],
            borderColor: "#14532d",
            backgroundColor: "rgba(20, 83, 45, 0.12)",
            fill: true,
            tension: 0.25,
            pointRadius: 4,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          tooltip: { callbacks: { label: inrTooltip } },
        },
        scales: {
          y: { beginAtZero: true },
        },
      },
    });
  }
});
