(() => {
  "use strict";
  const form = document.getElementById("threshold-form");
  const input = document.getElementById("threshold-value");
  const status = document.getElementById("threshold-status");
  const colourToggle = document.getElementById("colour-indicators");
  const metrics = ["runs", "balls", "fours", "sixes", "wickets", "overs"];
  const propToggles = Array.from(document.querySelectorAll(".prop-toggle"));
  const teamButtons = Array.from(document.querySelectorAll(".team-select-button"));
  const tables = Array.from(document.querySelectorAll(".team-tables table.match-stat-table"));
  let appliedThreshold = null;
  if (!form || !input || !status || !colourToggle) return;

  function selectedMetrics() {
    return propToggles.filter(toggle => toggle.checked).map(toggle => toggle.dataset.prop);
  }

  function setIndicatorMode() {
    document.querySelector(".competition-page").classList.toggle("markers-mode", !colourToggle.checked);
  }

  function updatePercentages(table, threshold, activeMetrics) {
    const count = activeMetrics.length;
    table.querySelectorAll(".percentage-group-heading").forEach(heading => {
      heading.colSpan = Math.max(1, count);
      heading.style.display = count ? "" : "none";
    });
    table.querySelectorAll(".match-heading-row .match-heading").forEach(heading => {
      heading.colSpan = count;
      heading.style.display = count ? "" : "none";
    });

    for (const metric of metrics) {
      const visible = activeMetrics.includes(metric);
      table.querySelectorAll(
        '.percentage-heading[data-stat="' + metric + '"], .percentage-cell[data-percent-for="' + metric + '"], ' +
        '.stat-heading[data-stat="' + metric + '"], .stat-cell[data-stat="' + metric + '"]'
      ).forEach(element => { element.style.display = visible ? "" : "none"; });
    }

    for (const row of table.querySelectorAll("tbody tr.player-row")) {
      const valuesByMetric = Object.create(null);
      for (const cell of row.querySelectorAll('.stat-cell[data-state="numeric"]')) {
        const metric = cell.dataset.stat;
        if (!activeMetrics.includes(metric)) continue;
        (valuesByMetric[metric] ||= []).push(Number(cell.dataset.value));
      }
      for (const metric of metrics) {
        const output = row.querySelector(
          '.percentage-cell[data-percent-for="' + metric + '"] .percentage-value'
        );
        if (!output) continue;
        const values = valuesByMetric[metric] || [];
        if (!activeMetrics.includes(metric) || threshold === null || !values.length) {
          output.textContent = "—";
          output.removeAttribute("title");
          continue;
        }
        const overCount = values.reduce((total, value) => total + (value >= threshold ? 1 : 0), 0);
        output.textContent = Math.round(overCount / values.length * 100) + "%";
        output.title = overCount + " of " + values.length + " visible games at or above the line";
      }
    }
  }

  function applyMetricVisibility(activeMetrics) {
    for (const table of tables) updatePercentages(table, appliedThreshold, activeMetrics);
  }

  function applyTeamVisibility() {
    const selected = new Set(
      teamButtons.filter(button => button.getAttribute("aria-pressed") === "true")
        .map(button => button.dataset.teamId)
    );
    document.querySelectorAll(".team-tables .team-section[data-team-id]").forEach(section => {
      section.classList.toggle("is-team-hidden", !selected.has(section.dataset.teamId));
    });
  }

  function applyThreshold(threshold, updateStatus = true) {
    appliedThreshold = threshold;
    let compared = 0, aboveOrEqual = 0, below = 0;
    const active = new Set(selectedMetrics());
    for (const table of tables) {
      for (const cell of table.querySelectorAll('td.stat-cell[data-state="numeric"]')) {
        if (!active.has(cell.dataset.stat)) continue;
        const value = Number(cell.dataset.value);
        if (!Number.isFinite(value)) continue;
        const over = value >= threshold;
        cell.classList.toggle("threshold-over", over);
        cell.classList.toggle("threshold-under", !over);
        cell.setAttribute("aria-label", value + ": " + (over ? "Over" : "Under"));
        compared++;
        if (over) aboveOrEqual++; else below++;
      }
      updatePercentages(table, threshold, Array.from(active));
    }
    setIndicatorMode();
    if (updateStatus) {
      status.textContent = "Applied line " + threshold + ": " + compared +
        " visible numeric cell(s) compared (" + aboveOrEqual + " Over, " + below +
        " Under). Percentages exclude DNB and DNP cells.";
    }
  }

  colourToggle.addEventListener("change", setIndicatorMode);
  teamButtons.forEach(button => button.addEventListener("click", () => {
    const selected = button.getAttribute("aria-pressed") === "true";
    button.setAttribute("aria-pressed", String(!selected));
  }));
  document.querySelectorAll(".team-tables .match-stat-table th.player-name").forEach(cell => {
    const fullName = cell.textContent.trim();
    if (fullName && !cell.hasAttribute("title")) cell.setAttribute("title", fullName);
  });
  setIndicatorMode();

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const threshold = input.valueAsNumber;
    if (input.value.trim() === "" || !Number.isFinite(threshold)) {
      input.setCustomValidity("Please enter a valid numeric Over/Under line.");
      input.reportValidity();
      status.textContent = "Enter a numeric threshold before applying configurations.";
      return;
    }
    input.setCustomValidity("");
    const applyButton = form.querySelector(".apply-configurations-button");
    applyButton.disabled = true;
    applyButton.setAttribute("aria-label", "Applying configurations");
    applyButton.setAttribute("aria-busy", "true");
    applyButton.innerHTML = '<span class="apply-spinner" aria-hidden="true"></span>';
    try {
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const activeMetrics = selectedMetrics();
      applyThreshold(threshold, true);
      applyMetricVisibility(activeMetrics);
      applyTeamVisibility();
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    } finally {
      applyButton.innerHTML = "Apply configurations";
      applyButton.removeAttribute("aria-label");
      applyButton.removeAttribute("aria-busy");
      applyButton.disabled = false;
    }
  });
})();