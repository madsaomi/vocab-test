// CSS limits disclosure to narrow screens. Without JS all server rows remain readable.
for (const table of document.querySelectorAll("table[data-report]")) {
  const wrap = table.closest(".table-wrap");
  if (!wrap || !table.tBodies.length) continue;
  const rows = [...table.tBodies[0].rows].filter(row => !row.classList.contains("row-detail"));
  for (const row of rows) {
    if (!row.querySelector("[data-extra]")) continue;
    const cell = row.cells[0];
    const title = cell.querySelector("a, .term, strong") || cell;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "report-toggle";
    const name = title.textContent.trim();
    function expand(open) {
      row.classList.toggle("report-compact", !open);
      button.setAttribute("aria-expanded", String(open));
      button.textContent = open ? "Скрыть" : "Детали";
      button.setAttribute("aria-label", button.textContent + " · " + name);
    }
    button.addEventListener("click", () => expand(row.classList.contains("report-compact")));
    cell.append(button);
    expand(false);
  }

  const step = 5;
  if (rows.length <= step) continue;
  const more = document.createElement("button");
  more.type = "button";
  more.className = "btn btn-secondary btn-full report-more";
  wrap.after(more);
  let limit = step;
  function render() {
    rows.forEach((row, i) => row.classList.toggle("report-later", i >= limit));
    const left = rows.length - limit;
    more.textContent = left ? "Показать ещё " + Math.min(step, left) + " · осталось " + left : "Свернуть до пяти";
  }
  more.addEventListener("click", () => {
    const collapse = limit === rows.length;
    const first = rows[collapse ? 0 : limit];
    limit = collapse ? step : Math.min(limit + step, rows.length);
    render();
    first.tabIndex = -1;
    first.focus({preventScroll: true});
    first.scrollIntoView({block: "start"});
  });
  render();
}
