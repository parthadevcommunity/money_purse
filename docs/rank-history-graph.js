(function (global) {
  const CAP_CATEGORIES = ["Large Cap", "Mid Cap", "Small Cap"];
  const COLORS = [
    "#E6194B", "#4363D8", "#3CB44B", "#F58231", "#911EB4",
    "#42D4F4", "#F032E6", "#FFE119", "#469990", "#9A6324", "#FABED4",
  ];
  const states = new WeakMap();

  function number(value) {
    if (value === null || value === undefined || value === "") return null;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    })[char]);
  }

  function createGroup() {
    return { count: 0, valueSum: 0, above75: 0, coverageSum: 0, coverageCount: 0 };
  }

  function addToGroup(groups, name, value, coverage) {
    const group = groups[name] || (groups[name] = createGroup());
    group.count += 1;
    group.valueSum += value;
    if (value >= 75) group.above75 += 1;
    if (coverage !== null) {
      group.coverageSum += coverage;
      group.coverageCount += 1;
    }
  }

  function toMetrics(groups, kind) {
    return Object.fromEntries(Object.entries(groups).map(([name, group]) => {
      const metrics = {
        ranked_count: group.count,
        avg_coverage: group.coverageCount
          ? group.coverageSum / group.coverageCount
          : null,
      };
      if (kind === "score") {
        metrics.avg_score = group.valueSum / group.count;
        metrics.above75_pct = group.above75 / group.count * 100;
      } else {
        metrics.rank_score = group.valueSum / group.count;
        metrics.above75_pct = group.above75 / group.count * 100;
      }
      return [name, metrics];
    }));
  }

  function summarize(snapshot, kind) {
    const sectors = {};
    const sectorMarketCaps = {};
    let excludedMissingSector = 0;
    let excludedMissingMarketCap = 0;

    for (const row of snapshot.rows || []) {
      const sector = String(row.sector || "").trim();
      if (!sector || sector === "Unclassified") {
        excludedMissingSector += 1;
        continue;
      }
      const value = number(row.value);
      if (value === null) continue;
      const coverage = number(row.coverage_pct);
      addToGroup(sectors, sector, value, coverage);

      const marketCap = String(row.market_cap || "").trim();
      if (CAP_CATEGORIES.includes(marketCap)) {
        const byCap = sectorMarketCaps[sector] || (sectorMarketCaps[sector] = {});
        addToGroup(byCap, marketCap, value, coverage);
      } else {
        excludedMissingMarketCap += 1;
      }
    }

    return {
      snapshot_date: snapshot.snapshot_date,
      sectors: toMetrics(sectors, kind),
      sector_market_caps: Object.fromEntries(
        Object.entries(sectorMarketCaps).map(([sector, groups]) => [
          sector,
          toMetrics(groups, kind),
        ]),
      ),
      excluded_missing_sector: excludedMissingSector,
      excluded_missing_market_cap: excludedMissingMarketCap,
    };
  }

  function formatValue(value, metric) {
    if (metric.unit === "%") return `${value.toFixed(1)}%`;
    if (metric.integer) return Math.round(value).toLocaleString();
    return value.toFixed(1);
  }

  function render(state) {
    const { root, snapshots, kind } = state;
    const view = root.querySelector("[data-history-view]").value;
    const measure = root.querySelector("[data-history-measure]").value;
    const range = root.querySelector("[data-history-range]").value;
    const sectorSelect = root.querySelector("[data-history-sector]");
    const metric = {
      avg_score: { key: "avg_score", label: "Average score", unit: "" },
      above75_pct: { key: "above75_pct", label: "Score ≥75 share", unit: "%" },
      ranked_count: { key: "ranked_count", label: "Ranked stocks", integer: true, unit: "" },
      avg_coverage: { key: "avg_coverage", label: "Average data coverage", unit: "%" },
      rank_score: { key: "rank_score", label: "Weighted rank score (higher is better)", unit: "" },
    }[measure];

    let visibleSnapshots = snapshots.filter((snapshot) =>
      !state.asOfDate || snapshot.snapshot_date <= state.asOfDate
    );
    if (range !== "all" && visibleSnapshots.length) {
      const latest = new Date(`${visibleSnapshots.at(-1).snapshot_date}T00:00:00Z`);
      latest.setUTCDate(latest.getUTCDate() - Number(range));
      const start = latest.toISOString().slice(0, 10);
      visibleSnapshots = visibleSnapshots.filter((snapshot) => snapshot.snapshot_date >= start);
    }

    const availableSectors = [...new Set(
      visibleSnapshots.flatMap((snapshot) => Object.keys(snapshot.sector_market_caps)),
    )].sort();
    sectorSelect.innerHTML = availableSectors
      .map((sector) => `<option>${escapeHtml(sector)}</option>`)
      .join("");
    const selectedSector = availableSectors.includes(sectorSelect.dataset.value)
      ? sectorSelect.dataset.value
      : (availableSectors[0] || "");
    sectorSelect.value = selectedSector;
    sectorSelect.dataset.value = selectedSector;
    root.querySelector("[data-history-sector-label]").hidden = view !== "market-cap";
    sectorSelect.hidden = view !== "market-cap";

    const chart = root.querySelector("[data-history-chart]");
    const legend = root.querySelector("[data-history-legend]");
    const current = root.querySelector("[data-history-current]");
    const names = view === "sectors"
      ? [...new Set(visibleSnapshots.flatMap((snapshot) => Object.keys(snapshot.sectors)))].sort()
      : CAP_CATEGORIES.filter((cap) =>
        visibleSnapshots.some((snapshot) =>
          snapshot.sector_market_caps[selectedSector]?.[cap]
        )
      );
    const allNames = view === "sectors"
      ? [...new Set(state.snapshots.flatMap((snapshot) => Object.keys(snapshot.sectors)))].sort()
      : CAP_CATEGORIES;
    const colorByName = Object.fromEntries(allNames.map((name, index) => [name, COLORS[index % COLORS.length]]));
    const series = names.map((name) => ({
      name,
      values: visibleSnapshots.map((snapshot) => ({
        date: snapshot.snapshot_date,
        summary: view === "sectors"
          ? snapshot.sectors[name]
          : snapshot.sector_market_caps[selectedSector]?.[name],
      })),
    }));
    const values = series.flatMap((line) => line.values
      .map((point) => point.summary?.[metric.key])
      .filter((value) => Number.isFinite(value)));
    if (!visibleSnapshots.length || !values.length) {
      chart.innerHTML = '<div class="empty">No rank history is available for this selection. Try a different timeframe, view, measure, or sector.</div>';
      legend.innerHTML = "";
      current.textContent = "";
      return;
    }

    const width = Math.max(620, chart.clientWidth || 900);
    const height = 310, left = 58, right = 20, top = 18, bottom = 40;
    const innerWidth = width - left - right, innerHeight = height - top - bottom;
    const minValue = Math.min(...values), maxValue = Math.max(...values);
    const padding = Math.max(1, (maxValue - minValue) * 0.12);
    const bounded = ["avg_score", "above75_pct", "avg_coverage"].includes(measure);
    const yMin = bounded ? Math.max(0, Math.floor(minValue - padding)) : measure === "ranked_count"
      ? 0
      : Math.max(0, Math.floor(minValue - padding));
    const yMax = bounded ? Math.min(100, Math.ceil(maxValue + padding)) : Math.ceil(maxValue + padding);
    const x = (index) => left + (visibleSnapshots.length < 2
      ? innerWidth / 2
      : index / (visibleSnapshots.length - 1) * innerWidth);
    const y = (value) => top + (yMax - value) / (yMax - yMin || 1) * innerHeight;
    const grid = Array.from({ length: 5 }, (_, index) =>
      yMin + (yMax - yMin) * index / 4
    ).map((value) => `<g><line class="rank-history-grid" x1="${left}" x2="${width - right}" y1="${y(value)}" y2="${y(value)}"/><text class="rank-history-axis" x="${left - 8}" y="${y(value) + 4}" text-anchor="end">${formatValue(value, metric)}</text></g>`).join("");
    const tickIndexes = [...new Set([
      0,
      Math.floor((visibleSnapshots.length - 1) / 2),
      visibleSnapshots.length - 1,
    ])];
    const labels = tickIndexes.map((index) =>
      `<text class="rank-history-axis" x="${x(index)}" y="${height - 10}" text-anchor="${index === 0 ? "start" : index === visibleSnapshots.length - 1 ? "end" : "middle"}">${escapeHtml(visibleSnapshots[index].snapshot_date)}</text>`
    ).join("");
    const paths = series.map((line, lineIndex) => {
      const points = line.values.map((point, index) => ({
        index,
        value: point.summary?.[metric.key],
      })).filter((point) => Number.isFinite(point.value));
      if (!points.length) return "";
      const color = colorByName[line.name] || COLORS[lineIndex % COLORS.length];
      const path = points.map((point, index) =>
        `${index ? "L" : "M"}${x(point.index).toFixed(1)},${y(point.value).toFixed(1)}`
      ).join(" ");
      const circles = points.map((point) => {
        const pointValue = point.summary?.[metric.key];
        const title = `${line.name} · ${point.date}: ${Number.isFinite(pointValue) ? formatValue(pointValue, metric) : "—"}`;
        return `<circle class="rank-history-point" cx="${x(point.index)}" cy="${y(point.value)}" r="3.5" fill="${color}"><title>${escapeHtml(title)}</title></circle>`;
      }).join("");
      return `<path class="rank-history-line" stroke="${color}" d="${path}"/>${circles}`;
    }).join("");
    chart.innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(metric.label)} by ${view === "sectors" ? "sector" : "market capitalization"} over time">${grid}${labels}${paths}</svg>`;
    legend.innerHTML = series.map((line) =>
      `<div class="rank-history-legend-item"><span class="rank-history-swatch" style="background:${colorByName[line.name] || COLORS[0]}"></span>${escapeHtml(line.name)}</div>`
    ).join("");

    const latestValues = series.map((line) => {
      const point = line.values.slice().reverse().find((item) =>
        Number.isFinite(item.summary?.[metric.key])
      );
      return point
        ? `${line.name}: ${formatValue(point.summary[metric.key], metric)}`
        : null;
    }).filter(Boolean).join(" · ");
    const latestSnapshot = visibleSnapshots.at(-1);
    current.textContent = `Latest available (${latestSnapshot.snapshot_date}) · ${metric.label}: ${latestValues}. Excluded from sector view: ${latestSnapshot.excluded_missing_sector} without a sector · excluded from cap view: ${latestSnapshot.excluded_missing_market_cap} without an AMFI cap category.`;
  }

  function mount(root, snapshots, options) {
    if (!root) throw new Error("Rank history graph container is missing.");
    const kind = options.kind;
    const measure = root.querySelector("[data-history-measure]");
    if (kind === "score") {
      measure.innerHTML = [
        '<option value="avg_score">Average score</option>',
        '<option value="above75_pct">Score ≥75 share</option>',
        '<option value="ranked_count">Ranked stocks</option>',
        '<option value="avg_coverage">Average data coverage</option>',
      ].join("");
    } else {
      measure.innerHTML = [
        '<option value="rank_score">Weighted rank score (higher is better)</option>',
        '<option value="above75_pct">Score ≥75 share</option>',
      ].join("");
    }
    const state = {
      root,
      kind,
      asOfDate: options.asOfDate || "",
      snapshots: snapshots
        .map((snapshot) => summarize(snapshot, kind))
        .sort((a, b) => a.snapshot_date.localeCompare(b.snapshot_date)),
    };
    states.set(root, state);
    if (!measure.value && measure.options.length) {
      measure.value = measure.options[0].value;
    }
    root.querySelectorAll("[data-history-view], [data-history-sector], [data-history-measure], [data-history-range]")
      .forEach((control) => control.addEventListener("change", () => {
        if (control.matches("[data-history-sector]")) {
          control.dataset.value = control.value;
        }
        render(state);
      }));
    let resizeTimer = null;
    const onResize = () => {
      if (resizeTimer) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => render(state), 120);
    };
    window.addEventListener("resize", onResize);
    render(state);
    return root;
  }

  function update(root, asOfDate) {
    const state = states.get(root);
    if (!state) throw new Error("Rank history graph has not been initialized.");
    state.asOfDate = asOfDate || "";
    render(state);
  }

  function latestDateAtOrBefore(dates, anchor) {
    return [...dates].filter((date) => date <= anchor).sort().at(-1);
  }

  async function loadJson(path) {
    const response = await fetch(path, { cache: "no-store" });
    if (!response.ok) throw new Error(`Could not load rank history snapshot ${path}.`);
    return response.json();
  }

  async function loadCompositeRankHistory(sources, weights) {
    if (!sources.length || sources.length !== weights.length) {
      throw new Error("Rank history sources and weights must match.");
    }
    const anchors = [...(sources[0].index.snapshot_dates || [])].sort();
    const points = anchors.map((anchor) => ({
      anchor,
      dates: sources.map((source) =>
        latestDateAtOrBefore(source.index.snapshot_dates || [], anchor)
      ),
    })).filter((point) => point.dates.every(Boolean));
    const cache = new Map();
    const load = (source, date) => {
      const path = `${source.folder}/${encodeURIComponent(date)}.json`;
      if (!cache.has(path)) cache.set(path, loadJson(path));
      return cache.get(path);
    };
    await Promise.all(points.flatMap((point) =>
      sources.map((source, index) => load(source, point.dates[index]))
    ));

    return Promise.all(points.map(async (point) => {
      const snapshots = await Promise.all(sources.map((source, index) =>
        load(source, point.dates[index])
      ));
      const maps = snapshots.map((snapshot, index) => new Map(
        (snapshot.rows || []).map((row) => {
          const symbol = String(row.symbol ?? row.Stock ?? "").trim().toUpperCase();
          const rank = number(row[sources[index].rankField]);
          return [symbol, { row, rank }];
        }).filter(([symbol, item]) => symbol && item.rank !== null)
      ));
      const rankRanges = maps.map((map) => {
        let min = Infinity;
        let max = -Infinity;
        for (const { rank } of map.values()) {
          min = Math.min(min, rank);
          max = Math.max(max, rank);
        }
        return { min, max };
      });
      const symbols = [...maps[0].keys()].filter((symbol) =>
        maps.every((map) => map.has(symbol))
      );
      const rows = symbols.map((symbol) => {
        const items = maps.map((map) => map.get(symbol));
        const rankScore = items.reduce((sum, item, index) => {
          const { min, max } = rankRanges[index];
          const score = max === min ? 100 : (max - item.rank) / (max - min) * 100;
          return sum + weights[index] * score;
        }, 0);
        const sector = items.map(({ row }) => row.sector ?? row.Sector)
          .find((value) => value && value !== "Unclassified") || "Unclassified";
        const marketCap = items.map(({ row }) => row.market_cap ?? row.Market_Cap)
          .find((value) => CAP_CATEGORIES.includes(value)) || "Unclassified";
        return { sector, market_cap: marketCap, value: rankScore };
      });
      return { snapshot_date: point.anchor, rows };
    }));
  }

  global.RankHistoryGraph = { mount, update, loadCompositeRankHistory };
})(window);
