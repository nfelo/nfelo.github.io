(() => {
  "use strict";

  window.__nfeloBoot = window.__nfeloBoot || {};
  window.__nfeloBoot.started = true;

  const DATA = "data/";
  const content = document.getElementById("content");
  const cache = new Map();
  const MATCH_FIELDS = [
    "id", "date", "home", "away", "home_goals", "away_goals",
    "competition", "kind", "home_tier", "away_tier", "neutral",
    "cross_border", "status", "leg", "tie_key", "aggregate_before_home",
    "aggregate_after_home", "aggregate_weight", "evidence_weight",
    "pre_home_rating", "pre_away_rating", "post_home_rating",
    "post_away_rating", "home_probability", "draw_probability",
    "away_probability", "home_rating_delta", "surprise", "source",
    "source_ref", "round",
  ];

  let bootstrap = null;
  let clubCatalog = null;
  let clubMap = null;
  let fixtureRows = null;

  const PAGE_FAMILIES = {
    home: "cover",
    club: "cover",
    methodology: "salon",
    faq: "salon",
    about: "salon",
  };

  const escapeHTML = (value) => String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");

  const tierLabel = (club) => club.tier != null ? `Tier ${number(club.tier)}`
    : club.membership === "state_only" ? "State only" : "—";

  const number = (value, digits = 0) => {
    if (value == null) return "—";
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return "—";
    return numeric.toLocaleString("en", {
      useGrouping: true,
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  };

  const rating = (value) => {
    if (value == null) return "—";
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return "—";
    return numeric.toLocaleString("en", {
      useGrouping: false,
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    });
  };

  const percent = (value) => `${number(Number(value) * 100, 1)}%`;
  const signed = (value, digits = 1) => {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return "—";
    return `${numeric > 0 ? "+" : ""}${number(numeric, digits)}`;
  };
  const slugLabel = (value) => String(value || "")
    .replaceAll("_", " ")
    .replaceAll("-", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());

  function syncScrollableTableRegions() {
    document.querySelectorAll(".table-shell").forEach((shell) => {
      const table = shell.querySelector(":scope > table");
      if (!table) return;
      const active = shell.scrollWidth > shell.clientWidth + 2;
      const hint = shell.previousElementSibling?.matches(".table-hint")
        ? shell.previousElementSibling : null;
      if (hint) hint.hidden = !active;
      shell.toggleAttribute("data-nfelo-scroll-region", active);
      if (active) {
        shell.setAttribute("tabindex", "0");
        shell.setAttribute("role", "region");
        shell.setAttribute("aria-label", `${table.getAttribute("aria-label") || "Scrollable data table"}. Scroll horizontally for more columns.`);
      } else {
        shell.removeAttribute("tabindex");
        shell.removeAttribute("role");
        shell.removeAttribute("aria-label");
      }
    });
  }

  function syncScrollableFormulaRegions() {
    document.querySelectorAll(".methodology-page .formula").forEach((formula) => {
      const active = formula.scrollWidth > formula.clientWidth + 2;
      formula.toggleAttribute("data-nfelo-formula-overflow", active);
      if (active) {
        formula.setAttribute("tabindex", "0");
        formula.setAttribute("role", "region");
        formula.setAttribute("aria-label", "Scrollable formula. Scroll horizontally to see the full formula.");
      } else {
        formula.removeAttribute("tabindex");
        formula.removeAttribute("role");
        formula.removeAttribute("aria-label");
      }
    });
  }

  function syncHeadingRibbonGeometry() {
    if (typeof document.createRange !== "function") return;
    document.querySelectorAll(".page-heading h1").forEach((heading) => {
      heading.style.removeProperty("--nfelo-ribbon-inline");
      const headingRect = heading.getBoundingClientRect();
      if (headingRect.width < 1) return;
      const range = document.createRange();
      range.selectNodeContents(heading);
      const fragments = [...range.getClientRects()].filter((rect) => rect.width > 1 && rect.height > 1);
      range.detach?.();
      if (!fragments.length) return;
      const left = Math.min(...fragments.map((rect) => rect.left));
      const right = Math.max(...fragments.map((rect) => rect.right));
      const centre = Math.max(0, Math.min(headingRect.width, (left + right) / 2 - headingRect.left));
      heading.style.setProperty("--nfelo-ribbon-inline", `${centre.toFixed(2)}px`);
    });
  }

  function syncTabletRankingPresentation() {
    const desktop = document.querySelector('body[data-route="rankings"] .ranking-desktop');
    const cards = document.querySelector('body[data-route="rankings"] .ranking-cards');
    if (!desktop || !cards) return;
    const tablet = typeof window.matchMedia === "function"
      && window.matchMedia("(min-width: 901px) and (max-width: 1180px)").matches;
    desktop.toggleAttribute("hidden", tablet);
    cards.toggleAttribute("data-q8-tablet", tablet);
  }

  let responsiveFrame = 0;
  function syncResponsivePresentation() {
    cancelAnimationFrame(responsiveFrame);
    responsiveFrame = requestAnimationFrame(() => {
      syncScrollableTableRegions();
      syncScrollableFormulaRegions();
      syncHeadingRibbonGeometry();
      syncTabletRankingPresentation();
    });
  }

  const validDate = (value) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(value || ""))) return escapeHTML(value || "—");
    const [year, month, day] = String(value).split("-").map(Number);
    return new Intl.DateTimeFormat("en-GB", {
      day: "numeric",
      month: "long",
      year: "numeric",
      timeZone: "UTC",
    }).format(new Date(Date.UTC(year, month - 1, day)));
  };

  const validTimestamp = (value) => {
    const parsed = new Date(value);
    if (Number.isNaN(parsed.valueOf())) return escapeHTML(value || "—");
    return new Intl.DateTimeFormat("en-GB", {
      day: "numeric",
      month: "long",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "UTC",
      timeZoneName: "short",
    }).format(parsed);
  };

  async function getJSON(path, reload = false) {
    if (reload) cache.delete(path);
    if (!cache.has(path)) {
      const pending = fetch(`${DATA}${path}`, reload ? { cache: "reload" } : {}).then(async (response) => {
        if (!response.ok) {
          const error = new Error(`${path} returned HTTP ${response.status}`);
          error.status = response.status;
          throw error;
        }
        if (!path.endsWith(".gz")) return response.json();
        const bytes = new Uint8Array(await response.arrayBuffer());
        if (bytes[0] !== 0x1f || bytes[1] !== 0x8b) {
          return JSON.parse(new TextDecoder().decode(bytes));
        }
        if (typeof DecompressionStream !== "function") {
          throw new Error("This browser cannot open the compressed match archive.");
        }
        const stream = new Blob([bytes]).stream()
          .pipeThrough(new DecompressionStream("gzip"));
        return new Response(stream).json();
      }).catch((error) => {
        if (cache.get(path) === pending) cache.delete(path);
        throw error;
      });
      cache.set(path, pending);
    }
    return cache.get(path);
  }

  async function getClubs() {
    if (!clubCatalog) {
      clubCatalog = (await getJSON("clubs.json")).clubs;
      clubMap = new Map(clubCatalog.map((club) => [club.code, club]));
    }
    return clubCatalog;
  }

  async function getMatchYear(year, club = null, reload = false) {
    const root = `matches/web/${year}/`;
    const home = MATCH_FIELDS.indexOf("home");
    const away = MATCH_FIELDS.indexOf("away");
    let index;
    try {
      index = await getJSON(root + "index.json", reload);
    } catch (error) {
      if (error.status !== 404) throw error;
      // Older exports only have the canonical yearly archive.
      const archive = await getJSON("matches/index.json", reload);
      const entry = archive.years.find((item) => String(item.year) === String(year));
      if (!entry) throw error;
      const data = await getJSON("matches/" + entry.file, reload);
      return club ? { matches: data.matches.filter((r) => r[home] === club || r[away] === club) } : data;
    }
    const files = club ? (index.clubs[club] || []).map((part) => index.parts[part]) : index.parts;
    let packets;
    try {
      packets = await Promise.all(files.map((file) => getJSON(root + file, reload)));
    } catch (error) {
      // A new deployment can replace a part while a tab still has the previous index.
      if (!reload && [404, 410].includes(error.status)) return getMatchYear(year, club, true);
      throw error;
    }
    const found = [];
    for (const packet of packets) {
      const strings = Object.entries(packet.strings);
      packet.matches.forEach((encoded, i) => {
        const row = encoded.slice();
        for (const [column, values] of strings) row[column] = values[row[column]];
        if (!club || row[home] === club || row[away] === club) found.push([packet.order[i], row]);
      });
    }
    found.sort((a, b) => a[0] - b[0]);
    return { matches: found.map((entry) => entry[1]) };
  }

  async function getReviewedYear(year, reload, revision, hasArchive, code = null) {
    if (!revision) return getMatchYear(year, code, reload);
    const [archive, changes] = await Promise.all([
      hasArchive ? getMatchYear(year, code, reload) : { matches: [] },
      getJSON("matches/reviewed/" + revision, reload),
    ]);
    const id = MATCH_FIELDS.indexOf("id");
    const day = MATCH_FIELDS.indexOf("date");
    const removed = new Set(code ? changes.removed[code] || [] : Object.values(changes.removed).flat());
    const matches = archive.matches.filter((row) => !removed.has(row[id]));
    const added = code ? (changes.added[code] || []).map((i) => changes.matches[i]) : changes.matches;
    for (const row of added) matches.push(row);
    const compare = (a, b) => a < b ? -1 : a > b ? 1 : 0;
    matches.sort((a, b) => compare(a[day], b[day]) || compare(a[id], b[id]));
    return { matches };
  }

  function getLedgerYear(index, year, reload = false) {
    const revision = index.reviewed_years?.find((row) => row.year === Number(year))?.revision;
    return getReviewedYear(year, reload, revision, index.years.some((row) => row.year === Number(year)));
  }

  function bindMatchYear(select, target, render, fetchYear = (year, reload) => getMatchYear(year, null, reload)) {
    let request = 0;
    const load = async (reload = false) => {
      const selected = select.value;
      const current = ++request;
      if (!selected) {
        target.innerHTML = '<div class="empty"><p>No match years are available.</p></div>';
        return;
      }
      target.innerHTML = `<div class="loading-shell compact-loading" role="status"><span class="spinner" aria-hidden="true"></span><p>Loading ${escapeHTML(selected)}…</p></div>`;
      try {
        const data = await fetchYear(selected, reload);
        if (current === request && target.isConnected) render(data.matches, selected);
      } catch (error) {
        if (current !== request || !target.isConnected) return;
        console.error(error);
        target.innerHTML = `<div class="empty" role="alert"><p>Matches for ${escapeHTML(selected)} could not be loaded.</p><button class="button button-quiet" type="button">Retry match history</button></div>`;
        target.querySelector("button").addEventListener("click", () => load(true));
      }
    };
    select.addEventListener("change", () => load());
    return load();
  }

  async function getFixtures() {
    if (!fixtureRows) {
      const index = await getJSON("fixtures/index.json");
      const archives = await Promise.all(
        index.months.map((row) => getJSON(`fixtures/${row.file}`)),
      );
      fixtureRows = archives.flatMap((payload) => payload.fixtures || []);
    }
    return fixtureRows;
  }

  function v8ClubIdentity(side) {
    const club = side?.club ? clubFor(side.club) : null;
    if (club) return clubIdentity(club);
    const name = side?.name || "Unassigned club";
    const association = slugLabel(side?.association || "unassigned");
    return `<span class="club-identity"><span class="club-name">${escapeHTML(name)}</span><span class="club-context">${escapeHTML(association)}</span></span>`;
  }

  function v8ProbabilityStrip(forecast) {
    const values = forecast?.probabilities;
    if (!values) return `<span class="v8-forecast-unavailable">No rating forecast</span>`;
    return `<div class="club-probabilities v8-probabilities" aria-label="Frozen pre-match probabilities">
      <span>Home<b>${percent(values.home)}</b></span>
      <span>Draw<b>${percent(values.draw)}</b></span>
      <span>Away<b>${percent(values.away)}</b></span>
    </div>`;
  }

  function v8EventCard(row, { fixture = false, unresolved = false } = {}) {
    const displayed = row.score?.displayed || row.rating_score;
    const score = fixture ? "v" : row.score?.model_status === "P?" ? "Draw" : displayed ? `${displayed[0]}–${displayed[1]}` : "—";
    const shootout = row.score?.shootout
      ? `<span class="v8-event-note">Shootout ${escapeHTML(row.score.shootout.join("–"))}</span>` : "";
    const status = unresolved
      ? `<span class="status-pill status-warning">${escapeHTML(slugLabel(row.reason || row.lifecycle))}</span>`
      : fixture
        ? `<span class="status-pill">Scheduled</span>`
        : row.rating_eligible
          ? `<span class="status-pill status-good">Rated result</span>`
          : `<span class="status-pill status-warning">Excluded from ratings</span>`;
    const coverageKey = encodeURIComponent(`${row.competition.scope}::${row.competition.season_anchor}`);
    const dateLabel = row.date
      ? `<a href="#/date/${encodeURIComponent(row.date)}">${validDate(row.date)}</a>`
      : `<span>Date unresolved</span>`;
    return `<article class="v8-event-card" data-event-id="${escapeHTML(row.id)}">
      <header class="v8-event-meta">
        ${dateLabel}
        ${status}
      </header>
      <div class="v8-event-matchup">
        ${v8ClubIdentity(row.home)}
        <strong class="v8-event-score">${escapeHTML(score)}</strong>
        ${v8ClubIdentity(row.away)}
      </div>
      ${shootout}
      ${fixture ? v8ProbabilityStrip(row.forecast) : ""}
      <footer class="v8-event-footer">
        <a href="#/competition/${coverageKey}">${escapeHTML(row.competition.name)}</a>
        <span>${escapeHTML(row.round || row.competition.season || "")}</span>
        <span>${escapeHTML(row.source?.key || "")}</span>
      </footer>
    </article>`;
  }

  function v8EventList(rows, options = {}) {
    if (!rows.length && options.emptyMessage) return `<div class="empty"><p>${escapeHTML(options.emptyMessage)}</p></div>`;
    if (!rows.length) return `<div class="empty"><h2>No matching events</h2><p>Try another date, competition or search term.</p></div>`;
    return `<div class="v8-event-list">${rows.map((row) => v8EventCard(row, options)).join("")}</div>`;
  }

  function matchObject(row) {
    return Object.fromEntries(MATCH_FIELDS.map((field, index) => [field, row[index]]));
  }

  function setTitle(title = "") {
    document.title = title
      ? `${title} · Club Ratings · Network Football Elo`
      : "Club Ratings · Network Football Elo";
  }

  function loading(label = "Loading club data…") {
    content.innerHTML = `<div class="loading-shell" role="status"><span class="spinner" aria-hidden="true"></span><p>${escapeHTML(label)}</p></div>`;
  }

  function fail(error) {
    console.error(error);
    window.__nfeloBoot.failed = true;
    content.innerHTML = `
      <div class="error-panel" role="alert">
        <p class="eyebrow">Build data unavailable</p>
        <h2>The club ratings could not be loaded.</h2>
        <p>${escapeHTML(error?.message || error)}</p>
        <button class="button button-dark" type="button" id="retry-route">Retry</button>
      </div>`;
    document.getElementById("retry-route")?.addEventListener("click", () => route(true));
  }

  function pageHeading(eyebrow, title, lede, salon = false) {
    return `
      <header class="page-heading${salon ? " page-heading-salon" : ""}">
        <div><p class="eyebrow">${escapeHTML(eyebrow)}</p><h1>${escapeHTML(title)}</h1></div>
        <p class="lede">${lede}</p>
      </header>`;
  }

  function clubFor(value) {
    return typeof value === "string" ? clubMap?.get(value) : value;
  }

  function clubLink(code, name) {
    return `<a class="team-link" href="#/club/${encodeURIComponent(code)}">${escapeHTML(name)}</a>`;
  }

  function clubIdentity(value, { link = true, compact = false } = {}) {
    const club = clubFor(value) || {
      code: typeof value === "string" ? value : "",
      name: typeof value === "string" ? value : "Unknown club",
      country_name: "",
      continent: "",
    };
    const name = link ? clubLink(club.code, club.name) : escapeHTML(club.name);
    const context = [club.country_name, club.continent].filter(Boolean).join(" · ");
    return `<span class="club-identity${compact ? " club-identity-compact" : ""}"><span class="club-name">${name}</span><span class="club-context">${escapeHTML(context)}</span></span>`;
  }

  function selectionOptions(items, selected, includeRank = false) {
    return items.map((club) => `<option value="${escapeHTML(club.code)}"${club.code === selected ? " selected" : ""}>${includeRank && club.rank ? `No. ${club.rank} · ` : ""}${escapeHTML(club.name)} · ${escapeHTML(club.country_name)}</option>`).join("");
  }

  function paginationHTML(shown, total, prefix) {
    if (shown >= total) return `<div class="pagination"><span class="muted small">Showing all ${number(total)}</span></div>`;
    return `
      <div class="pagination">
        <span class="muted small" aria-live="polite">Showing ${number(shown)} of ${number(total)}</span>
        <div class="pagination-actions">
          <button class="button" type="button" id="${prefix}-more">Show more</button>
          <button class="button button-quiet" type="button" id="${prefix}-all">Show all</button>
        </div>
      </div>`;
  }

  function clubRankingTable(items, { useStoredRank = true, prefix = "ranking" } = {}) {
    if (!items.length) return `<div class="empty"><h2>No matching clubs</h2><p>Try a broader search or another filter.</p></div>`;
    const rowRank = (club, index) => useStoredRank ? (club.rank ?? index + 1) : index + 1;
    return `
      <div class="ranking-desktop">
        <div class="table-shell">
          <table class="ranking-table club-ranking-table">
            <thead><tr>
              <th class="numeric">Rank</th><th>Club</th><th class="numeric">Rating</th>
              <th class="numeric">Underlying strength estimate</th>
              <th class="numeric hide-mobile">Uncertainty</th>
              <th class="numeric hide-mobile">Matches</th>
              <th>Latest tier / result</th>
            </tr></thead>
            <tbody>${items.map((club, index) => `<tr>
              <td class="rank-cell numeric">${rowRank(club, index)}</td>
              <td>${clubIdentity(club)}</td>
              <td class="numeric"><span class="rating-main">${rating(club.rating)}</span><span class="rating-sub">uncertainty ${rating(club.se)}</span></td>
              <td class="numeric">${rating(club.mean)}</td>
              <td class="numeric hide-mobile">±${rating(club.se)}</td>
              <td class="numeric hide-mobile">${number(club.matches)}</td>
              <td><span class="club-tier">${tierLabel(club)}</span><span class="rating-sub">${validDate(club.last)}</span></td>
            </tr>`).join("")}</tbody>
          </table>
        </div>
      </div>
      <ol class="ranking-cards" aria-label="Club rankings">
        ${items.map((club, index) => `<li class="ranking-card">
          <div class="ranking-card-heading">
            <span class="ranking-card-rank">No. ${rowRank(club, index)}</span>
            <div class="ranking-card-rating"><strong>${rating(club.rating)}</strong><small>uncertainty ${rating(club.se)}</small></div>
          </div>
          <div class="ranking-card-team">${clubIdentity(club)}</div>
          <div class="ranking-card-snapshot">
            <div><span>Underlying strength</span><b>${rating(club.mean)}</b></div>
            <div><span>Latest tier</span><b>${tierLabel(club)}</b></div>
          </div>
          <details class="ranking-card-details">
            <summary>More ranking details</summary>
            <dl>
              <div><dt>Matches</dt><dd>${number(club.matches)}</dd></div>
              <div><dt>Latest result</dt><dd>${validDate(club.last)}</dd></div>
              <div><dt>Status</dt><dd>${club.reserve ? "Reserve team" : club.rank ? "Current" : club.active ? "Unranked" : "Historical"}${club.provisional ? " · provisional" : ""}</dd></div>
            </dl>
          </details>
        </li>`).join("")}
      </ol>`;
  }

  function associationRankingTable(items) {
    return `
      <div class="ranking-desktop"><div class="table-shell"><table class="ranking-table">
        <thead><tr><th class="numeric">Order</th><th>Nation</th><th class="numeric">Cross-regional coefficient</th><th class="numeric">Index</th><th class="numeric">Uncertainty</th><th class="numeric">Cross-border updates</th></tr></thead>
        <tbody>${items.map((row) => `<tr>
          <td class="rank-cell numeric">${row.rank}</td>
          <td><span class="club-identity"><span class="club-name">${escapeHTML(row.name)}</span><span class="club-context">${escapeHTML(row.continent)}</span></span></td>
          <td class="numeric"><span class="rating-main">${signed(row.coefficient, 1)}</span></td>
          <td class="numeric">${rating(row.index)}</td>
          <td class="numeric">±${rating(row.se)}</td>
          <td class="numeric">${number(row.cross_border_updates)}</td>
        </tr>`).join("")}</tbody>
      </table></div></div>
      <ol class="ranking-cards" aria-label="Association rankings">
        ${items.map((row) => `<li class="ranking-card">
          <div class="ranking-card-heading"><span class="ranking-card-rank">No. ${row.rank}</span><div class="ranking-card-rating"><strong>${signed(row.coefficient, 1)}</strong><small>cross-regional coefficient</small></div></div>
          <div class="ranking-card-team"><span class="club-identity"><span class="club-name">${escapeHTML(row.name)}</span><span class="club-context">${escapeHTML(row.continent)}</span></span></div>
          <div class="ranking-card-snapshot"><div><span>Index</span><b>${rating(row.index)}</b></div><div><span>Uncertainty</span><b>±${rating(row.se)}</b></div></div>
          <details class="ranking-card-details"><summary>More ranking details</summary><dl><div><dt>Cross-border updates</dt><dd>${number(row.cross_border_updates)}</dd></div></dl></details>
        </li>`).join("")}
      </ol>`;
  }

  function probabilityMarkup(match) {
    if (match.home_probability == null || match.draw_probability == null || match.away_probability == null) return "—";
    const values = [
      Math.max(0, Number(match.home_probability)),
      Math.max(0, Number(match.draw_probability)),
      Math.max(0, Number(match.away_probability)),
    ];
    return `<div class="club-probabilities" aria-label="Pre-match probabilities"><span>H <b>${percent(values[0])}</b></span><span>D <b>${percent(values[1])}</b></span><span>A <b>${percent(values[2])}</b></span></div>`;
  }

  function aggregateExplanation(match) {
    if (Number(match.leg) !== 2 || match.aggregate_before_home === null) return "";
    const margin = (value) => {
      const numeric = Number(value);
      if (numeric === 0) return "the tie was level";
      return `the home club ${numeric > 0 ? "led" : "trailed"} by ${Math.abs(numeric)}`;
    };
    const weight = match.aggregate_weight == null ? "" : ` This result supplied ${number(Number(match.aggregate_weight) * 100, 1)}% of ordinary match information.`;
    return `Before this leg, ${margin(match.aggregate_before_home)}; afterwards, ${margin(match.aggregate_after_home)}.${weight}`;
  }

  function matchStatus(match) {
    if (match.status === "P?") return "Decided on penalties · exact football score unavailable in the source";
    if (String(match.status).startsWith("P")) {
      const kicks = bootstrap?.shootouts?.[match.id];
      return kicks ? `Penalties ${kicks.join("–")}` : "Decided on penalties";
    }
    if (match.status === "E") return "After extra time";
    return "Full time";
  }

  function displayedScore(match) {
    return match.status === "P?"
      ? "Draw"
      : `${escapeHTML(match.home_goals)}–${escapeHTML(match.away_goals)}`;
  }

  function recordMetric(match, recordType) {
    if (recordType === "strongest") {
      return `<span class="record-metric"><b>${rating(Number(match.pre_home_rating) + Number(match.pre_away_rating))}</b> combined pre-match rating</span>`;
    }
    if (recordType === "upsets") {
      const observed = Number(match.home_goals) > Number(match.away_goals)
        ? Number(match.home_probability) : Number(match.away_probability);
      return `<span class="record-metric"><b>${percent(observed)}</b> winner probability · surprise ${number(match.surprise, 2)}</span>`;
    }
    if (recordType === "aggregate") {
      return `<span class="record-metric"><b>${number(Number(match.aggregate_weight) * 100, 1)}%</b> information weight</span>`;
    }
    return "";
  }

  function matchCardsHTML(rows, recordType = "") {
    return `<ol class="club-match-cards" aria-label="Matches">${rows.map((match) => {
      const aggregate = aggregateExplanation(match);
      const source = /^https?:\/\//.test(String(match.source_ref || ""))
        ? `<a href="${escapeHTML(match.source_ref)}" rel="external">Verified source</a>`
        : escapeHTML(match.source_ref || match.source);
      return `<li class="club-match-card">
        <header><time datetime="${escapeHTML(match.date)}">${validDate(match.date)}</time><span>${escapeHTML(match.competition)}</span></header>
        <div class="club-match-card-pair"><div>${clubIdentity(match.home)}</div><strong>${displayedScore(match)}</strong><div>${clubIdentity(match.away)}</div></div>
        <p class="club-match-status">${escapeHTML(matchStatus(match))} · ${escapeHTML(slugLabel(match.kind))}</p>
        ${recordMetric(match, recordType)}
        <dl class="club-match-card-data">
          <div><dt>Home rating</dt><dd>${rating(match.pre_home_rating)} → ${rating(match.post_home_rating)}</dd></div>
          <div><dt>Away rating</dt><dd>${rating(match.pre_away_rating)} → ${rating(match.post_away_rating)}</dd></div>
        </dl>
        ${probabilityMarkup(match)}
        ${aggregate ? `<div class="aggregate-note"><b>Aggregate context</b><p>${escapeHTML(aggregate)}</p></div>` : ""}
        <details><summary>Venue and provenance</summary><p>${match.neutral ? "Neutral venue" : "Home venue"} · ${match.cross_border ? "cross-border" : "domestic"}${match.round ? ` · ${escapeHTML(match.round)}` : ""}</p><p>${escapeHTML(match.source)} · ${source}</p></details>
      </li>`;
    }).join("")}</ol>`;
  }

  function matchTableHTML(rows, { recordType = "" } = {}) {
    if (!rows.length) return `<div class="empty"><h2>No matching matches</h2><p>Try another year or broader filters.</p></div>`;
    return `
      <div class="club-match-table-view">
      <div class="table-hint" aria-hidden="true">Swipe horizontally to see every column →</div>
      <div class="table-shell club-match-table"><table aria-label="Club match ledger">
        <thead><tr><th>Date</th><th>Match</th><th>Competition</th><th class="numeric">Ratings before → after</th><th>Pre-match W/D/L</th><th class="hide-mobile">Context / source</th></tr></thead>
        <tbody>${rows.map((match) => {
          const aggregate = Number(match.leg) === 2 && match.aggregate_before_home !== null;
          const context = [
            match.neutral ? "Neutral" : "Home venue",
            match.cross_border ? "cross-border" : "domestic",
            aggregate ? aggregateExplanation(match) : "",
          ].filter(Boolean).join(" · ");
          return `<tr>
            <td data-label="Date">${validDate(match.date)}</td>
            <td data-label="Match"><div class="club-match-pair"><span>${clubIdentity(match.home, { compact: true })}</span><strong class="score">${displayedScore(match)}</strong><span>${clubIdentity(match.away, { compact: true })}</span></div></td>
            <td data-label="Competition">${escapeHTML(match.competition)}<span class="rating-sub">${escapeHTML(slugLabel(match.kind))} · ${escapeHTML(matchStatus(match))}</span>${recordMetric(match, recordType)}</td>
            <td class="numeric" data-label="Ratings"><span class="rating-pair"><b>Home</b> ${rating(match.pre_home_rating)} → ${rating(match.post_home_rating)}</span><span class="rating-pair"><b>Away</b> ${rating(match.pre_away_rating)} → ${rating(match.post_away_rating)}</span></td>
            <td data-label="Probabilities">${probabilityMarkup(match)}</td>
            <td class="hide-mobile" data-label="Context">${escapeHTML(context)}<span class="rating-sub" title="${escapeHTML(match.source_ref)}">${escapeHTML(match.source)} · ${escapeHTML(match.round || match.source_ref)}</span></td>
          </tr>`;
        }).join("")}</tbody>
      </table></div></div>${matchCardsHTML(rows, recordType)}`;
  }

  function renderPagedMatches(target, rows, initial = 100, options = {}) {
    let shown = Math.min(initial, rows.length);
    const draw = () => {
      target.innerHTML = matchTableHTML(rows.slice(0, shown), options) + paginationHTML(shown, rows.length, `matches-${target.id || "table"}`);
      document.getElementById(`matches-${target.id || "table"}-more`)?.addEventListener("click", () => {
        shown = Math.min(rows.length, shown + initial);
        draw();
      });
      document.getElementById(`matches-${target.id || "table"}-all`)?.addEventListener("click", () => {
        shown = rows.length;
        draw();
      });
      syncResponsivePresentation();
    };
    draw();
  }

  function lineChart(series, label) {
    const points = series.flatMap((item) => item.points)
      .filter((point) => Number.isFinite(Number(point[0])) && Number.isFinite(Number(point[1])));
    if (points.length < 2) return `<div class="empty"><h3>Not enough rating history</h3></div>`;
    const width = 920;
    const height = 320;
    const margin = { left: 58, right: 20, top: 20, bottom: 38 };
    let minX = Math.min(...points.map((point) => Number(point[0])));
    let maxX = Math.max(...points.map((point) => Number(point[0])));
    let minY = Math.min(...points.map((point) => Number(point[1])));
    let maxY = Math.max(...points.map((point) => Number(point[1])));
    if (minX === maxX) maxX += 1;
    const padding = Math.max(30, (maxY - minY) * 0.12);
    minY = Math.floor((minY - padding) / 50) * 50;
    maxY = Math.ceil((maxY + padding) / 50) * 50;
    const x = (value) => margin.left + ((value - minX) / (maxX - minX)) * (width - margin.left - margin.right);
    const y = (value) => margin.top + ((maxY - value) / (maxY - minY)) * (height - margin.top - margin.bottom);
    const grid = Array.from({ length: 5 }, (_, index) => {
      const value = minY + ((maxY - minY) * index) / 4;
      return `<line x1="${margin.left}" x2="${width - margin.right}" y1="${y(value)}" y2="${y(value)}"></line><text x="${margin.left - 9}" y="${y(value) + 4}" text-anchor="end">${Math.round(value)}</text>`;
    }).join("");
    const years = [...new Set([minX, Math.round((minX + maxX) / 2), maxX])]
      .map((value) => `<text x="${x(value)}" y="${height - 10}" text-anchor="middle">${value}</text>`).join("");
    const paths = series.map((item, index) => {
      const ordered = [...item.points].sort((a, b) => a[0] - b[0]);
      const d = ordered.map((point, pointIndex) => `${pointIndex ? "L" : "M"}${x(point[0]).toFixed(1)},${y(point[1]).toFixed(1)}`).join(" ");
      return `<path class="club-chart-series club-chart-series-${index + 1}" d="${d}"></path>`;
    }).join("");
    return `<div class="club-chart-wrap"><svg class="club-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHTML(label)}"><g class="club-chart-grid">${grid}</g><g class="club-chart-years">${years}</g>${paths}</svg>${series.length > 1 ? `<div class="club-chart-legend">${series.map((item, index) => `<span class="club-chart-key-${index + 1}">${escapeHTML(item.name)}</span>`).join("")}</div>` : ""}</div>`;
  }

  async function homePage() {
    setTitle();
    loading("Loading the latest club ratings…");
    const [records] = await Promise.all([getJSON("records.json"), getClubs()]);
    const topTen = bootstrap.top.slice(0, 10);
    const strongest = records.strongest_matches.slice(0, 5).map(matchObject);
    const recent = bootstrap.recent_results || [];
    const upcoming = bootstrap.upcoming_fixtures || [];
    content.innerHTML = `
      <div class="page home-page">
        <section class="home-intro">
          <div class="home-intro-copy">
            <p class="eyebrow">Club football · past and present</p>
            <h1>Club football, past and present.</h1>
            <p class="lede">Explore club ratings, match results and football history from around the world. Follow the latest rankings, compare clubs and see the probabilities for upcoming matches.</p>
            <div class="hero-actions">
              <a class="button button-primary home-action home-action-rankings" href="#/rankings">See the rankings</a>
              <a class="button home-action home-action-fixtures" href="#/fixtures">Upcoming matches</a>
              <a class="button home-action home-action-predict" href="#/predict">Predict a matchup</a>
            </div>
          </div>
          <dl class="home-facts">
            <div><dt>Latest result</dt><dd>${validDate(bootstrap.meta.results_through)}</dd></div>
            <div><dt>Matches</dt><dd>${number(bootstrap.meta.matches)}</dd></div>
            <div><dt>Clubs</dt><dd>${number(bootstrap.meta.rated_clubs)}</dd></div>
            <div class="home-accuracy"><dt>Associations</dt><dd>${number(bootstrap.meta.associations)}</dd></div>
          </dl>
        </section>
        <section class="home-dashboard">
          <div class="home-ranking-list">
            <div class="compact-heading"><div><p class="eyebrow">Current rankings</p><h2>Top ten</h2></div><a href="#/rankings">Full rankings →</a></div>
            <ol>${topTen.map((club, index) => `<li><span class="home-rank">${index + 1}</span><span class="home-club-identity">${clubIdentity(club)}</span><strong>${rating(club.rating)}</strong><small>±${rating(club.se)}</small></li>`).join("")}</ol>
          </div>
          <aside class="home-upcoming">
            <div class="compact-heading"><div><p class="eyebrow">Match centre</p><h2>Results and fixtures</h2></div><a href="#/fixtures">Upcoming matches →</a></div>
            <p class="club-home-date">${number(bootstrap.meta.completed_results ?? bootstrap.meta.matches)} completed</p>
            <p class="muted">Browse recent scores and forecasts for ${number(bootstrap.meta.fixtures ?? 0)} upcoming fixtures.</p>
            <a class="button button-dark" href="#/results">Recent results →</a>
          </aside>
        </section>
        <section class="section home-v8-events" aria-label="Latest results and fixtures">
          <div><div class="compact-heading"><div><p class="eyebrow">Completed</p><h2>Latest results</h2></div><a href="#/results">All recent results →</a></div>${v8EventList(recent.slice(0, 5))}</div>
          <div><div class="compact-heading"><div><p class="eyebrow">Frozen after ${validDate(bootstrap.meta.results_through)}</p><h2>Next fixtures</h2></div><a href="#/fixtures">All upcoming matches →</a></div>${v8EventList(upcoming.slice(0, 5), { fixture: true })}</div>
        </section>
        <section class="home-support">
          <div>
            <p class="eyebrow">What makes it different</p><h2>How clubs are compared</h2>
            <p>Results update the two clubs’ ratings. International matches connect leagues and continents, allowing the model to compare opponents from different competitions.</p>
            <div class="home-help-links"><a href="#/methodology?section=strength">How the ratings work →</a><a href="#/faq">Questions? Read the FAQ →</a></div>
          </div>
          <div class="home-records">
            <div class="compact-heading"><div><p class="eyebrow">Record book</p><h2>Highest-rated archived matches</h2></div><a href="#/records">All records →</a></div>
            <ol>${strongest.map((match, index) => `<li><span class="home-record-rank">${index + 1}</span><div class="home-record-match"><span class="home-record-teams">${clubLink(match.home, clubFor(match.home)?.name || match.home)} <i>v</i> ${clubLink(match.away, clubFor(match.away)?.name || match.away)}</span><time datetime="${match.date}">${validDate(match.date)}</time></div><strong><small>Combined</small><span>${rating(Number(match.pre_home_rating) + Number(match.pre_away_rating))}</span></strong></li>`).join("")}</ol>
          </div>
        </section>
        <nav class="home-explore" aria-labelledby="home-explore-title">
          <div class="compact-heading"><div><p class="eyebrow">More ways to explore</p><h2 id="home-explore-title">Explore</h2></div></div>
          <div class="home-explore-links">
            <a href="#/history"><b>Historical rankings</b><span>Choose any year-opening snapshot.</span></a>
            <a href="#/tournaments"><b>Tournaments</b><span>Inspect every retained competition family and its coverage.</span></a>
            <a href="#/records"><b>Records</b><span>Peaks, number ones, matches, upsets and aggregate cases.</span></a>
            <a href="#/compare"><b>Compare clubs</b><span>Latest states and rating histories on one scale.</span></a>
          </div>
        </nav>
      </div>`;
  }

  async function rankingsPage() {
    setTitle("Rankings");
    loading("Loading club ratings…");
    const [rankings, associations, allClubs] = await Promise.all([
      getJSON("rankings.json"),
      getJSON("associations.json"),
      getClubs(),
    ]);
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Current ratings", "Club rating order", `Ratings estimate playing strength from competitive results. Uncertainty is shown separately. Comparisons are less reliable where competitions have few connecting matches. <a href="#/history">Choose a historical year →</a>`)}
        <div class="toolbar">
          <div class="field field-grow"><label for="ranking-search">Find a club or nation</label><input id="ranking-search" type="search" placeholder="Club, nation or confederation…"></div>
          <div class="field"><label for="ranking-sort">Sort</label><select id="ranking-sort"><option value="rating">Rating</option><option value="matches">Matches played</option><option value="name">Name</option><option value="country">Nation</option></select></div>
          <div class="toggle-group" role="group" aria-label="Ranking pool">
            <button class="button" data-pool="current" aria-pressed="true">Current clubs</button>
            <button class="button" data-pool="all" aria-pressed="false">All clubs, including historical</button>
            <button class="button" data-pool="associations" aria-pressed="false">Archived nation ratings</button>
          </div>
        </div>
        <div class="record-note"><strong>Reading the ratings</strong><div><b>One strength estimate for rankings and forecasts.</b> Venue affects match forecasts. Wider uncertainty signals weaker evidence; it does not deduct rating points. See <a href="#/methodology">methodology</a> and <a href="#/coverage">coverage</a>.</div></div>
        <div id="rankings-table"></div>
      </div>`;
    const search = document.getElementById("ranking-search");
    const sort = document.getElementById("ranking-sort");
    const target = document.getElementById("rankings-table");
    let pool = "current";
    let shown = 250;
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      if (pool === "associations") {
        const rows = associations.associations.filter((row) => !query || `${row.name} ${row.continent}`.toLocaleLowerCase().includes(query));
        target.innerHTML = `<p class="muted small club-list-count">${number(rows.length)} matching nations</p>` + associationRankingTable(rows);
        return;
      }
      const source = pool === "all" ? allClubs : rankings.clubs;
      const rows = source.filter((club) => !query || `${club.name} ${club.country_name} ${club.continent}`.toLocaleLowerCase().includes(query));
      rows.sort((a, b) => {
        if (sort.value === "name") return a.name.localeCompare(b.name);
        if (sort.value === "country") return a.country_name.localeCompare(b.country_name) || a.name.localeCompare(b.name);
        if (sort.value === "matches") return Number(b.matches) - Number(a.matches) || Number(b.rating) - Number(a.rating);
        return Number(b.rating) - Number(a.rating);
      });
      const visible = rows.slice(0, shown);
      target.innerHTML = clubRankingTable(visible, { useStoredRank: pool === "current" && sort.value === "rating" }) + paginationHTML(visible.length, rows.length, "rankings");
      document.getElementById("rankings-more")?.addEventListener("click", () => { shown += 250; draw(); });
      document.getElementById("rankings-all")?.addEventListener("click", () => { shown = rows.length; draw(); });
    };
    search.addEventListener("input", () => { shown = 250; draw(); });
    sort.addEventListener("change", () => { shown = 250; draw(); });
    document.querySelectorAll("[data-pool]").forEach((button) => button.addEventListener("click", () => {
      pool = button.dataset.pool;
      shown = 250;
      document.querySelectorAll("[data-pool]").forEach((item) => item.setAttribute("aria-pressed", String(item === button)));
      draw();
    }));
    draw();
  }

  async function historyPage() {
    setTitle("History");
    loading("Loading historical rankings…");
    const [index] = await Promise.all([getJSON("history/index.json"), getClubs()]);
    const latest = index.years.at(-1)?.year;
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Year-opening snapshots", "Historical rankings", "Choose the opening of any year. Each table uses only results completed before that snapshot and the same strength estimate used throughout the site.")}
        <div class="toolbar history-toolbar">
          <div class="field"><label for="history-year">Opening of year</label><select id="history-year">${[...index.years].reverse().map((row) => `<option value="${row.year}"${row.year === latest ? " selected" : ""}>${row.year} · ${number(row.clubs)} clubs</option>`).join("")}</select></div>
          <div class="field field-grow"><label for="history-search">Find a club or nation</label><input id="history-search" type="search" placeholder="Club, nation or confederation…"></div>
        </div>
        <div class="record-note"><strong>Snapshot</strong><div><b>Each year is a frozen start-of-year state.</b> Club is the main label; nation and confederation remain directly beneath it in both table and card views.</div></div>
        <div id="history-table"></div>
      </div>`;
    const year = document.getElementById("history-year");
    const search = document.getElementById("history-search");
    const target = document.getElementById("history-table");
    let rows = [];
    let shown = 250;
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      const clubs = rows.map((row) => {
        const metadata = clubMap.get(row[1]) || { code: row[1], name: row[1], country_name: "", continent: "" };
        return { ...metadata, rank: row[0], rating: row[2], mean: row[3], se: row[4], matches: row[5], tier: row[6], last: row[7] };
      }).filter((club) => !query || `${club.name} ${club.country_name} ${club.continent}`.toLocaleLowerCase().includes(query));
      const visible = clubs.slice(0, shown);
      target.innerHTML = clubRankingTable(visible) + paginationHTML(visible.length, clubs.length, "history");
      document.getElementById("history-more")?.addEventListener("click", () => { shown += 250; draw(); });
      document.getElementById("history-all")?.addEventListener("click", () => { shown = clubs.length; draw(); });
    };
    const load = async () => {
      target.innerHTML = `<div class="loading-shell compact-loading" role="status"><span class="spinner" aria-hidden="true"></span><p>Loading ${escapeHTML(year.value)}…</p></div>`;
      rows = (await getJSON(`history/${year.value}.json`)).rankings;
      shown = 250;
      draw();
    };
    year.addEventListener("change", load);
    search.addEventListener("input", () => { shown = 250; draw(); });
    await load();
  }

  async function tournamentsPage() {
    setTitle("Tournaments");
    loading("Loading competition coverage…");
    const payload = await getJSON("competitions.json");
    const kinds = [...new Set(payload.competitions.map((row) => row.kind))].sort();
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Domestic · continental · global", "Tournaments", "Explore every retained competition key. Domestic leagues, state championships, cups, playoffs, continental competitions and global events all feed the same club model.")}
        <div class="toolbar">
          <div class="field field-grow"><label for="competition-search">Find a competition</label><input id="competition-search" type="search" placeholder="Name, source or jurisdiction…"></div>
          <div class="field"><label for="competition-kind">Competition type</label><select id="competition-kind"><option value="">All types</option>${kinds.map((kind) => `<option value="${escapeHTML(kind)}">${escapeHTML(slugLabel(kind))}</option>`).join("")}</select></div>
        </div>
        <div class="record-note"><strong>Coverage</strong><div><b>Competition rows describe the retained match ledger, not titles or trophies.</b> Distinct domestic systems remain separate even where raw source labels are incomplete or reused.</div></div>
        <div id="competition-table"></div>
      </div>`;
    const search = document.getElementById("competition-search");
    const kind = document.getElementById("competition-kind");
    const target = document.getElementById("competition-table");
    let shown = 150;
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      const rows = payload.competitions.filter((row) => (!kind.value || row.kind === kind.value) && (!query || `${row.name} ${row.key} ${row.sources.join(" ")}`.toLocaleLowerCase().includes(query)));
      const visible = rows.slice(0, shown);
      target.innerHTML = `<div class="table-hint" aria-hidden="true">Swipe horizontally to see every column →</div><div class="table-shell"><table><thead><tr><th>Competition</th><th>Type</th><th class="numeric">Matches</th><th class="numeric">Clubs</th><th>Coverage</th><th>Sources</th></tr></thead><tbody>${visible.map((row) => `<tr><td><b>${escapeHTML(row.name)}</b><span class="rating-sub">${escapeHTML(row.key)}</span></td><td>${escapeHTML(slugLabel(row.kind))}</td><td class="numeric">${number(row.matches)}</td><td class="numeric">${number(row.club_sides)}</td><td>${validDate(row.first)} – ${validDate(row.last)}</td><td>${escapeHTML(row.sources.join(", "))}</td></tr>`).join("")}</tbody></table></div>` + paginationHTML(visible.length, rows.length, "competitions");
      document.getElementById("competitions-more")?.addEventListener("click", () => { shown += 150; draw(); });
      document.getElementById("competitions-all")?.addEventListener("click", () => { shown = rows.length; draw(); });
    };
    search.addEventListener("input", () => { shown = 150; draw(); });
    kind.addEventListener("change", () => { shown = 150; draw(); });
    draw();
  }

  async function matchesPage() {
    setTitle("Matches");
    loading("Loading the match archive…");
    const [index] = await Promise.all([getJSON("matches/index.json"), getClubs()]);
    const yearOptions = (years) => [...years].reverse().map((row) =>
      `<option value="${row.year}">${row.year} · ${number(row.count)}</option>`).join("");
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Completed results", "Matches", "Browse competitive matches by calendar year. Scores exclude penalty shootouts.")}
        <div class="toolbar">
          ${index.reviewed_years ? '<div class="field"><label for="match-edition">Match history</label><select id="match-edition"><option value="reviewed">Reviewed results</option><option value="archive">Original archive</option></select></div>' : ""}
          <div class="field"><label for="match-year">Calendar year</label><select id="match-year">${yearOptions(index.reviewed_years || index.years)}</select></div>
          <div class="field field-grow"><label for="match-search">Club or competition</label><input id="match-search" type="search" placeholder="Club, nation or competition…"></div>
          <div class="field"><label for="match-kind">Competition type</label><select id="match-kind"><option value="">All types</option><option value="league">League</option><option value="state">State</option><option value="domestic_cup">Domestic cup</option><option value="playoff">Playoff</option><option value="continental">Continental</option><option value="intercontinental">Intercontinental</option><option value="global">Global</option><option value="super_cup">Super cup</option></select></div>
        </div>
        <div class="record-note"><strong>Pre-match</strong><div><b>Ratings and probabilities are frozen before the listed match.</b> Same-date matches share one start-of-day state. A controlled second-leg loss may receive reduced information weight when the club still advances comfortably on aggregate.</div></div>
        <div id="match-table"></div>
      </div>`;
    const year = document.getElementById("match-year");
    const edition = document.getElementById("match-edition");
    edition?.addEventListener("change", () => {
      const previous = year.value;
      year.innerHTML = yearOptions(edition.value === "archive" ? index.years : index.reviewed_years);
      if ([...year.options].some((option) => option.value === previous)) year.value = previous;
      year.dispatchEvent(new Event("change"));
    });
    const search = document.getElementById("match-search");
    const kind = document.getElementById("match-kind");
    const target = document.getElementById("match-table");
    let rows = [];
    let loadedYear;
    const draw = () => {
      if (loadedYear !== year.value) return;
      const query = search.value.trim().toLocaleLowerCase();
      const filtered = rows.filter((match) => (!kind.value || match.kind === kind.value) && (!query || `${clubFor(match.home)?.name} ${clubFor(match.away)?.name} ${clubFor(match.home)?.country_name} ${clubFor(match.away)?.country_name} ${match.competition}`.toLocaleLowerCase().includes(query)));
      renderPagedMatches(target, filtered, 100);
    };
    search.addEventListener("input", draw);
    kind.addEventListener("change", draw);
    await bindMatchYear(year, target, (matches, selected) => {
      loadedYear = selected;
      rows = matches.map(matchObject).reverse();
      draw();
    }, (selected, reload) => edition?.value === "archive"
      ? getMatchYear(selected, null, reload) : getLedgerYear(index, selected, reload));
  }

  function v8EventSearchText(row) {
    return `${row.home?.name || clubFor(row.home?.club)?.name || ""} ${row.away?.name || clubFor(row.away?.club)?.name || ""} ${row.home?.association || ""} ${row.away?.association || ""} ${row.competition?.name || ""} ${row.competition?.scope || ""} ${row.round || ""}`.toLocaleLowerCase();
  }

  async function resultsPage(selectedDate = "") {
    setTitle(selectedDate ? `Results · ${selectedDate}` : "Recent results");
    loading("Loading recent completed results…");
    const [payload] = await Promise.all([getJSON("results/recent.json"), getClubs()]);
    const competitions = [...new Set(payload.results.map((row) => row.competition.scope))].sort();
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Completed · validated · separate from fixtures", selectedDate ? `Results on ${validDate(selectedDate)}` : "Recent results", `Completed results from ${validDate(payload.window_start)} through ${validDate(payload.as_of)}. Rating exclusions remain visible and never update form, records or ratings.`)}
        <div class="toolbar">
          <div class="field field-grow"><label for="v8-result-search">Club or competition</label><input id="v8-result-search" type="search" placeholder="Search recent results…"></div>
          <div class="field"><label for="v8-result-date">Date</label><input id="v8-result-date" type="date" value="${escapeHTML(selectedDate)}" min="${escapeHTML(payload.window_start)}" max="${escapeHTML(payload.as_of)}"></div>
          <div class="field"><label for="v8-result-competition">Competition</label><select id="v8-result-competition"><option value="">All competitions</option>${competitions.map((key) => `<option value="${escapeHTML(key)}">${escapeHTML(slugLabel(key))}</option>`).join("")}</select></div>
        </div>
        <div class="record-note"><strong>Lifecycle boundary</strong><div><b>These rows are completed results.</b> Upcoming fixtures live on their own page and cannot affect any rating, match count, form line or record.</div></div>
        <div id="v8-results-list"></div>
      </div>`;
    const search = document.getElementById("v8-result-search");
    const dateInput = document.getElementById("v8-result-date");
    const competition = document.getElementById("v8-result-competition");
    const target = document.getElementById("v8-results-list");
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      const rows = payload.results.filter((row) => (
        (!dateInput.value || row.date === dateInput.value)
        && (!competition.value || row.competition.scope === competition.value)
        && (!query || v8EventSearchText(row).includes(query))
      ));
      target.innerHTML = v8EventList(rows.slice(0, 250));
      if (rows.length > 250) target.insertAdjacentHTML("beforeend", `<p class="muted small">Showing the newest 250 of ${number(rows.length)} matching results.</p>`);
    };
    [search, dateInput, competition].forEach((field) => field.addEventListener("input", draw));
    draw();
  }

  async function fixturesPage() {
    setTitle("Upcoming matches");
    loading("Loading accepted future fixtures…");
    const [rows, index] = await Promise.all([getFixtures(), getJSON("fixtures/index.json"), getClubs()]);
    const competitions = [...new Set(rows.map((row) => row.competition.scope))].sort();
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Scheduled · future · zero rating effect", "Upcoming matches", `${number(index.count)} accepted fixtures through ${validDate(index.months.at(-1)?.last)}. Every probability is frozen after the latest completed model day, ${validDate(index.frozen_after)}.`)}
        <div class="toolbar">
          <div class="field field-grow"><label for="v8-fixture-search">Club or competition</label><input id="v8-fixture-search" type="search" placeholder="Search fixtures…"></div>
          <div class="field"><label for="v8-fixture-month">Month</label><select id="v8-fixture-month"><option value="">All months</option>${index.months.map((row) => `<option value="${escapeHTML(row.month)}">${escapeHTML(row.month)} · ${number(row.count)}</option>`).join("")}</select></div>
          <div class="field"><label for="v8-fixture-competition">Competition</label><select id="v8-fixture-competition"><option value="">All competitions</option>${competitions.map((key) => `<option value="${escapeHTML(key)}">${escapeHTML(slugLabel(key))}</option>`).join("")}</select></div>
        </div>
        <div class="record-note"><strong>Frozen forecast</strong><div><b>Fixtures use the latest accepted rating state without updating it.</b> Unknown club identities remain held until they can be resolved.</div></div>
        <div id="v8-fixtures-list"></div>
      </div>`;
    const search = document.getElementById("v8-fixture-search");
    const month = document.getElementById("v8-fixture-month");
    const competition = document.getElementById("v8-fixture-competition");
    const target = document.getElementById("v8-fixtures-list");
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      const filtered = rows.filter((row) => (
        (!month.value || row.date.startsWith(month.value))
        && (!competition.value || row.competition.scope === competition.value)
        && (!query || v8EventSearchText(row).includes(query))
      ));
      target.innerHTML = v8EventList(filtered.slice(0, 250), { fixture: true });
      if (filtered.length > 250) target.insertAdjacentHTML("beforeend", `<p class="muted small">Showing the next 250 of ${number(filtered.length)} matching fixtures.</p>`);
    };
    [search, month, competition].forEach((field) => field.addEventListener("input", draw));
    draw();
  }

  async function coveragePage() {
    setTitle("Coverage");
    loading("Loading competition-season coverage…");
    const payload = await getJSON("coverage.json");
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Competition · season · observed completeness", "Coverage", `${number(payload.coverage.length)} competition-season rows disclose observed results, fixtures, unresolved observations, conflicts and identity quarantine.`)}
        <div class="toolbar">
          <div class="field field-grow"><label for="v8-coverage-search">Competition or association</label><input id="v8-coverage-search" type="search" placeholder="Search coverage…"></div>
          <div class="field"><label for="v8-coverage-status">Coverage status</label><select id="v8-coverage-status"><option value="">All statuses</option>${payload.statuses.map((status) => `<option value="${escapeHTML(status)}">${escapeHTML(slugLabel(status))}</option>`).join("")}</select></div>
        </div>
        <div id="v8-coverage-table"></div>
      </div>`;
    const search = document.getElementById("v8-coverage-search");
    const status = document.getElementById("v8-coverage-status");
    const target = document.getElementById("v8-coverage-table");
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      const rows = payload.coverage.filter((row) => (
        (!status.value || row.coverage_status === status.value)
        && (!query || `${row.name} ${row.competition_scope} ${row.season_anchor}`.toLocaleLowerCase().includes(query))
      )).slice(0, 500);
      target.innerHTML = `<div class="table-hint" aria-hidden="true">Swipe horizontally to see every column →</div><div class="table-shell"><table aria-label="Competition-season coverage"><thead><tr><th>Competition season</th><th>Status</th><th class="numeric">Results</th><th class="numeric">Fixtures</th><th class="numeric">Unresolved</th><th>Observed span</th><th>Sources</th></tr></thead><tbody>${rows.map((row) => `<tr><td><a href="#/competition/${encodeURIComponent(`${row.competition_scope}::${row.season_anchor}`)}"><b>${escapeHTML(row.name)}</b></a><span class="rating-sub">${escapeHTML(row.season_anchor)} · ${escapeHTML(row.competition_scope)}</span></td><td><span class="status-pill">${escapeHTML(slugLabel(row.coverage_status))}</span></td><td class="numeric">${number(row.results)}</td><td class="numeric">${number(row.fixtures)}</td><td class="numeric">${number(row.unresolved)}</td><td>${validDate(row.earliest_result)} – ${validDate(row.latest_fixture || row.latest_result)}</td><td>${escapeHTML((row.sources || []).join(", "))}</td></tr>`).join("")}</tbody></table></div>`;
      syncResponsivePresentation();
    };
    [search, status].forEach((field) => field.addEventListener("input", draw));
    draw();
  }

  async function healthPage() {
    setTitle("Data health");
    loading("Loading source freshness…");
    const payload = await getJSON("source-health.json");
    for (const row of payload.source_health) {
      if (row.archive_only && row.health === "unavailable") row.health = "no_archive";
    }
    const counts = payload.source_health.reduce((result, row) => ({ ...result, [row.health]: (result[row.health] || 0) + 1 }), {});
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Freshness · horizon · provenance", "Data health", "The latest result is the most recent score matched to both clubs in each feed. A match reported by several feeds counts once. No archive means a retired feed has no saved data.")}
        <div class="v8-health-grid">${Object.entries(counts).map(([name, count]) => `<div><span>${escapeHTML(slugLabel(name))}</span><strong>${number(count)}</strong></div>`).join("")}</div>
        <div class="toolbar"><div class="field field-grow"><label for="v8-health-search">Source or competition</label><input id="v8-health-search" type="search" placeholder="Search source health…"></div><div class="field"><label for="v8-health-status">Health</label><select id="v8-health-status"><option value="">All statuses</option>${Object.keys(counts).sort().map((name) => `<option value="${escapeHTML(name)}">${escapeHTML(slugLabel(name))}</option>`).join("")}</select></div></div>
        <div id="v8-health-table"></div>
      </div>`;
    const search = document.getElementById("v8-health-search");
    const status = document.getElementById("v8-health-status");
    const target = document.getElementById("v8-health-table");
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      const rows = payload.source_health.filter((row) => (!status.value || row.health === status.value) && (!query || `${row.source_name} ${row.source_key} ${row.competition_scope}`.toLocaleLowerCase().includes(query)));
      target.innerHTML = `<div class="table-hint" aria-hidden="true">Swipe horizontally to see every column →</div><div class="table-shell"><table aria-label="Source health and freshness"><thead><tr><th>Source</th><th>Competition scope</th><th>Status</th><th>Latest result</th><th>Fixture horizon</th><th>Retrieved</th></tr></thead><tbody>${rows.map((row) => `<tr><td><b>${escapeHTML(row.source_name)}</b><span class="rating-sub">${escapeHTML(row.authority || "")}</span></td><td>${escapeHTML(row.competition_scope)}</td><td><span class="status-pill status-${["fresh", "healthy"].includes(row.health) ? "good" : "warning"}">${escapeHTML(slugLabel(row.health))}</span>${row.normalised_results != null ? `<span class="rating-sub">${number(row.normalised_results)} results · ${number(row.held || 0)} held</span>` : ""}${row.backfill ? `<span class="rating-sub">${number(row.backfill.rounds_retrieved)} of ${number(row.backfill.rounds_listed)} rounds checked</span>` : ""}${row.error ? `<span class="rating-sub">${escapeHTML(row.error)}</span>` : ""}</td><td>${validDate(row.latest_result)}<span class="rating-sub">${row.result_lag_days == null ? "No current result" : `${number(row.result_lag_days)} day lag`}</span></td><td>${row.fixture_horizon_days == null ? "—" : `${number(row.fixture_horizon_days)} days`}</td><td>${validTimestamp(row.latest_retrieved_at)}</td></tr>`).join("")}</tbody></table></div>`;
      syncResponsivePresentation();
    };
    [search, status].forEach((field) => field.addEventListener("input", draw));
    draw();
  }

  async function unresolvedPage() {
    setTitle("Unresolved observations");
    loading("Loading quarantine audit…");
    const index = await getJSON("unresolved/index.json");
    const reasons = Object.entries(index.reasons).slice(0, 20);
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Quarantined · disclosed · zero rating effect", "Unresolved observations", `${number(index.count)} postponed, undated, conflicting, disputed or identity-unsafe observations are retained for audit without entering the model.`)}
        <div class="v8-health-grid">${reasons.slice(0, 6).map(([reason, count]) => `<div><span>${escapeHTML(slugLabel(reason))}</span><strong>${number(count)}</strong></div>`).join("")}</div>
        <div class="toolbar"><div class="field"><label for="v8-unresolved-period">Archive period</label><select id="v8-unresolved-period">${[...index.archives].reverse().map((row) => `<option value="${escapeHTML(row.file)}">${escapeHTML(row.period)} · ${number(row.count)}</option>`).join("")}</select></div><div class="field field-grow"><label for="v8-unresolved-search">Club, competition or reason</label><input id="v8-unresolved-search" type="search" placeholder="Search quarantine…"></div></div>
        <div id="v8-unresolved-list"></div>
      </div>`;
    const period = document.getElementById("v8-unresolved-period");
    const search = document.getElementById("v8-unresolved-search");
    const target = document.getElementById("v8-unresolved-list");
    let rows = [];
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      const filtered = rows.filter((row) => !query || `${v8EventSearchText(row)} ${row.reason}`.toLocaleLowerCase().includes(query));
      target.innerHTML = v8EventList(filtered.slice(0, 250), { unresolved: true });
    };
    const load = async () => {
      target.innerHTML = `<div class="loading-shell compact-loading" role="status"><span class="spinner" aria-hidden="true"></span><p>Loading quarantine archive…</p></div>`;
      if (!period.value) {
        rows = [];
        draw();
        return;
      }
      rows = (await getJSON(`unresolved/${period.value}`)).observations || [];
      draw();
    };
    period.addEventListener("change", load);
    search.addEventListener("input", draw);
    await load();
  }

  async function competitionPage(value) {
    setTitle("Competition coverage");
    loading("Loading competition-season evidence…");
    const [payload, recent, fixtures, unresolved] = await Promise.all([
      getJSON("coverage.json"), getJSON("results/recent.json"), getFixtures(), getJSON("unresolved/index.json"), getClubs(),
    ]);
    const [scope, seasonAnchor] = value.split("::");
    const row = payload.coverage.find((item) => item.competition_scope === scope && String(item.season_anchor) === String(seasonAnchor));
    if (!row) throw new Error("Competition-season coverage row was not found.");
    const matchesKey = (item) => item.competition.scope === scope && String(item.competition.season_anchor) === String(seasonAnchor);
    const resultRows = recent.results.filter(matchesKey);
    const fixtureRowsForCompetition = fixtures.filter(matchesKey);
    const unresolvedRows = unresolved.recent.filter(matchesKey);
    content.innerHTML = `<div class="page">
      ${pageHeading("Competition-season evidence", row.name, `${escapeHTML(row.season_anchor)} · ${escapeHTML(slugLabel(row.coverage_status))}. Observed counts are disclosed without inferring completeness from a global row total.`)}
      <div class="v8-health-grid"><div><span>Results</span><strong>${number(row.results)}</strong></div><div><span>Rated</span><strong>${number(row.rated_results)}</strong></div><div><span>Fixtures</span><strong>${number(row.fixtures)}</strong></div><div><span>Unresolved</span><strong>${number(row.unresolved)}</strong></div></div>
      <section class="section"><div class="section-heading"><div><p class="eyebrow">Current window</p><h2>Recent results</h2></div></div>${v8EventList(resultRows.slice(0, 50))}</section>
      <section class="section"><div class="section-heading"><div><p class="eyebrow">Future only</p><h2>Upcoming fixtures</h2></div></div>${v8EventList(fixtureRowsForCompetition.slice(0, 50), { fixture: true })}</section>
      ${unresolvedRows.length ? `<section class="section"><div class="section-heading"><div><p class="eyebrow">Quarantine</p><h2>Unresolved observations</h2></div></div>${v8EventList(unresolvedRows, { unresolved: true })}</section>` : ""}
    </div>`;
  }

  async function datePage(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) throw new Error("Date routes use YYYY-MM-DD.");
    setTitle(`Events · ${value}`);
    loading("Loading date view…");
    const [dateIndex, recent, fixtures, unresolvedIndex] = await Promise.all([
      getJSON("indexes/dates.json"), getJSON("results/recent.json"), getFixtures(), getJSON("unresolved/index.json"), getClubs(),
    ]);
    const counts = dateIndex.dates.find((row) => row.date === value) || { results: 0, fixtures: 0, unresolved: 0 };
    const results = recent.results.filter((row) => row.date === value);
    let historical = [];
    if ((counts.reviewed_results ?? counts.results) > results.filter((row) => row.in_reviewed_history !== false).length) {
      const index = await getJSON("matches/index.json");
      const recentIds = new Set(results.map((row) => row.id));
      historical = (await getLedgerYear(index, value.slice(0, 4))).matches.map(matchObject)
        .filter((row) => row.date === value && !recentIds.has(row.id));
    }
    const fixtureRowsForDate = fixtures.filter((row) => row.date === value);
    const unresolvedArchive = unresolvedIndex.archives.find((row) => row.period === value.slice(0, 4));
    const unresolvedRows = unresolvedArchive
      ? (await getJSON(`unresolved/${unresolvedArchive.file}`)).observations.filter((row) => row.date === value)
      : [];
    content.innerHTML = `<div class="page">
      ${pageHeading("Completed · scheduled · unresolved", validDate(value), `${number(results.length + historical.length)} completed results, ${number(counts.fixtures)} future fixtures and ${number(counts.unresolved)} unresolved observations.`)}
      <section class="section"><div class="section-heading"><div><p class="eyebrow">Completed</p><h2>Results</h2></div></div>${results.length || !historical.length ? v8EventList(results) : ""}${historical.length ? matchTableHTML(historical) : ""}</section>
      <section class="section"><div class="section-heading"><div><p class="eyebrow">Future</p><h2>Fixtures</h2></div></div>${v8EventList(fixtureRowsForDate, { fixture: true })}</section>
      <section class="section"><div class="section-heading"><div><p class="eyebrow">Quarantine</p><h2>Unresolved</h2></div></div>${v8EventList(unresolvedRows, { unresolved: true })}</section>
    </div>`;
  }

  function recordDefinitionHTML(definition) {
    return `<article class="record-definition" aria-label="Record definition">
      <p class="eyebrow">Definition · order · safeguards</p>
      <h2>${escapeHTML(definition.title)}</h2>
      <dl>
        <div><dt>What is measured</dt><dd>${escapeHTML(definition.measure)}</dd></div>
        <div><dt>How it is ordered</dt><dd>${escapeHTML(definition.order)}</dd></div>
        <div><dt>Who is eligible</dt><dd>${escapeHTML(definition.eligibility)}</dd></div>
        <div><dt>How to read it</dt><dd>${escapeHTML(definition.interpretation)}</dd></div>
        <div><dt>Evidence</dt><dd><a href="data/${escapeHTML(definition.evidence_manifest || "records-evidence.json")}">Machine-readable record manifest</a></dd></div>
      </dl>
    </article>`;
  }

  function peakRecordsHTML(rows) {
    return `<div class="record-desktop"><div class="table-shell"><table aria-label="Historical club peaks"><thead><tr><th class="numeric">Rank</th><th>Club</th><th class="numeric">Historical peak</th><th>Match on peak date</th><th class="numeric">Underlying mean</th><th class="numeric">Uncertainty</th></tr></thead><tbody>${rows.map((row, index) => {
      const metadata = clubFor(row.club) || { code: row.club, name: row.name, country_name: row.country, continent: "" };
      const opponent = clubFor(row.opponent) || { code: row.opponent, name: row.opponent_name };
      return `<tr><td class="rank-cell numeric">${index + 1}</td><td>${clubIdentity(metadata)}</td><td class="numeric"><span class="rating-main">${rating(row.rating)}</span><span class="rating-sub">after ${number(row.matches_at_peak)} results</span></td><td>${validDate(row.date)}<span class="rating-sub">${escapeHTML(row.goals_for)}–${escapeHTML(row.goals_against)} v ${clubLink(opponent.code, opponent.name)} · ${escapeHTML(row.competition)}</span></td><td class="numeric">${rating(row.mean)}</td><td class="numeric">±${rating(row.se)}</td></tr>`;
    }).join("")}</tbody></table></div></div>
    <ol class="record-cards" aria-label="Historical club peaks">${rows.map((row, index) => {
      const metadata = clubFor(row.club) || { code: row.club, name: row.name, country_name: row.country, continent: "" };
      const opponent = clubFor(row.opponent) || { code: row.opponent, name: row.opponent_name };
      return `<li class="record-card"><header><span>No. ${index + 1}</span><strong>${rating(row.rating)}</strong></header>${clubIdentity(metadata)}<dl><div><dt>Reached</dt><dd>${validDate(row.date)}</dd></div><div><dt>Match on peak date</dt><dd>${escapeHTML(row.goals_for)}–${escapeHTML(row.goals_against)} v ${clubLink(opponent.code, opponent.name)}</dd></div><div><dt>Competition</dt><dd>${escapeHTML(row.competition)}</dd></div><div><dt>Mean · uncertainty</dt><dd>${rating(row.mean)} · ±${rating(row.se)}</dd></div></dl></li>`;
    }).join("")}</ol>`;
  }

  function leaderRecordsHTML(rows) {
    const ordered = [...rows].reverse();
    return `<div class="record-desktop"><div class="table-shell"><table aria-label="Year-opening leaders"><thead><tr><th>Opening year</th><th>Leading club</th><th class="numeric">Rating</th><th class="numeric">Uncertainty</th><th class="numeric">Published order</th></tr></thead><tbody>${ordered.map((row) => `<tr><td>${row.year}</td><td>${clubIdentity(clubFor(row.club) || { code: row.club, name: row.name, country_name: row.country })}</td><td class="numeric"><span class="rating-main">${rating(row.rating)}</span></td><td class="numeric">±${rating(row.se)}</td><td class="numeric">${number(row.published_rank)}</td></tr>`).join("")}</tbody></table></div></div>
    <ol class="record-cards" aria-label="Year-opening leaders">${ordered.map((row) => `<li class="record-card"><header><span>${row.year}</span><strong>${rating(row.rating)}</strong></header>${clubIdentity(clubFor(row.club) || { code: row.club, name: row.name, country_name: row.country })}<dl><div><dt>Uncertainty</dt><dd>±${rating(row.se)}</dd></div><div><dt>Rank</dt><dd>${number(row.published_rank)}</dd></div></dl></li>`).join("")}</ol>`;
  }

  async function recordsPage() {
    setTitle("Records");
    loading("Loading club records…");
    const [records] = await Promise.all([getJSON("records.json"), getClubs()]);
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Historical records", "Records", "")}
        <div class="record-tabs" role="tablist" aria-label="Record type">
          <button class="button button-dark" role="tab" data-record="peaks" aria-pressed="true" aria-selected="true">Club peaks</button>
          <button class="button" role="tab" data-record="strongest" aria-pressed="false" aria-selected="false">Highest-rated matches</button>
          <button class="button" role="tab" data-record="upsets" aria-pressed="false" aria-selected="false">Largest upsets</button>
          <button class="button" role="tab" data-record="aggregate" aria-pressed="false" aria-selected="false">Controlled second legs</button>
          <button class="button" role="tab" data-record="leaders" aria-pressed="false" aria-selected="false">Year-opening leaders</button>
        </div>
        <div id="record-table"></div>
      </div>`;
    const target = document.getElementById("record-table");
    const draw = (name) => {
      const key = name === "strongest" ? "strongest_matches"
        : name === "aggregate" ? "aggregate_examples"
          : name === "leaders" ? "year_opening_number_ones" : name;
      const definition = records.definitions[key];
      const isPeaks = name === "peaks";
      content.querySelector(".page-heading .lede").textContent = isPeaks
        ? "A peak is a club’s highest rating relative to the top ten at the time."
        : "Match records and year-opening rankings use archived estimates.";
      const introduction = isPeaks
        ? '<p><a href="world/NFElo_Historical_Club_Peaks.html">Search all club peaks →</a></p>'
        : recordDefinitionHTML(definition);
      target.innerHTML = `${introduction}<div id="record-results"></div>`;
      const results = document.getElementById("record-results");
      if (name === "peaks") {
        results.innerHTML = peakRecordsHTML(records.peaks.slice(0,250));
      } else if (name === "leaders") {
        results.innerHTML = leaderRecordsHTML(records.year_opening_number_ones);
      } else {
        renderPagedMatches(results, records[key].map(matchObject), 100, { recordType: name });
      }
      syncResponsivePresentation();
    };
    document.querySelectorAll("[data-record]").forEach((button) => button.addEventListener("click", () => {
      document.querySelectorAll("[data-record]").forEach((item) => {
        const selected = item === button;
        item.setAttribute("aria-pressed", String(selected));
        item.setAttribute("aria-selected", String(selected));
        item.classList.toggle("button-dark", selected);
      });
      draw(button.dataset.record);
    }));
    draw("peaks");
  }

  async function comparePage(query) {
    setTitle("Compare");
    loading("Loading comparison data…");
    const [rankings] = await Promise.all([getJSON("rankings.json"), getClubs()]);
    const choices = [...clubCatalog].sort((a, b) => a.name.localeCompare(b.name));
    const first = clubMap.has(query.get("club")) ? query.get("club") : rankings.clubs[0]?.code;
    const second = rankings.clubs.find((club) => club.code !== first)?.code;
    content.innerHTML = `
      <div class="page">
        ${pageHeading("Head to head", "Compare clubs", "Compare two clubs’ current ratings, results and rating histories.")}
        <section class="comparison-selection" aria-labelledby="comparison-selection-title">
          <div class="section-heading compact-heading"><div><p class="eyebrow">Two clubs</p><h2 id="comparison-selection-title">Clubs in this comparison</h2></div></div>
          <div class="predictor comparison-picker">
            <div class="team-picker"><label for="compare-a">First club</label><select id="compare-a">${selectionOptions(choices, first)}</select></div>
            <div class="versus" aria-hidden="true">v</div>
            <div class="team-picker"><label for="compare-b">Second club</label><select id="compare-b">${selectionOptions(choices, second)}</select></div>
          </div>
        </section>
        <div id="compare-result"></div>
      </div>`;
    const a = document.getElementById("compare-a");
    const b = document.getElementById("compare-b");
    const target = document.getElementById("compare-result");
    const draw = async () => {
      target.innerHTML = `<div class="loading-shell compact-loading" role="status"><span class="spinner" aria-hidden="true"></span><p>Loading both histories…</p></div>`;
      if (a.value === b.value) {
        target.innerHTML = `<div class="error-panel"><h2>Choose two different clubs</h2></div>`;
        return;
      }
      const [one, two] = await Promise.all([getJSON(`club/${a.value}.json`), getJSON(`club/${b.value}.json`)]);
      if (one.club.code !== a.value || two.club.code !== b.value) return;
      target.innerHTML = `
        <section class="section">
          <div class="section-heading"><div><p class="eyebrow">Latest published state</p><h2>Comparison summary</h2></div></div>
          <div class="table-shell"><table><thead><tr><th>Club</th><th class="numeric">Rating</th><th class="numeric">Underlying strength</th><th class="numeric">Uncertainty</th><th class="numeric">Matches</th><th>Coverage</th></tr></thead><tbody>
            ${[one.club, two.club].map((club) => `<tr><td>${clubIdentity(club)}</td><td class="numeric"><span class="rating-main">${rating(club.rating)}</span></td><td class="numeric">${rating(club.mean)}</td><td class="numeric">±${rating(club.se)}</td><td class="numeric">${number(club.matches)}</td><td>${validDate(club.first)} – ${validDate(club.last)}</td></tr>`).join("")}
          </tbody></table></div>
        </section>
        <section class="section"><div class="section-heading"><div><p class="eyebrow">Archived estimates at the opening of each year</p><h2>Rating histories</h2></div></div>${lineChart([
          { name: one.club.name, points: one.annual.map((row) => [row[0], row[1]]) },
          { name: two.club.name, points: two.annual.map((row) => [row[0], row[1]]) },
        ], `${one.club.name} and ${two.club.name} annual ratings`)}</section>`;
    };
    [a, b].forEach((select) => select.addEventListener("change", draw));
    await draw();
  }

/* NFElo regional club release */
  function decodeWorld(data) {
    const bytes = Uint8Array.from(atob(data.draws), char => char.charCodeAt(0));
    const buffer = new DataView(bytes.buffer);
    data.samples = new Float32Array(bytes.length / 4);
    for (let i = 0; i < data.samples.length; i++) data.samples[i] = buffer.getFloat32(4*i, true);
    data.ids = new Map(data.keys.map((value,i) => [value,i]));
    return data;
  }

  function worldForecast(data, home, away, advantage, day) {
    const h = data.ids.get(home), a = data.ids.get(away);
    if (h === undefined || a === undefined || h === a || day < data.cut) throw new Error("Invalid current matchup");
    const rh = data.region[h], ra = data.region[a], n = data.draw_count;
    const mean = data.mu[h] - data.mu[a] + advantage;
    let variance = data.drift*(2*day - data.last[h] - data.last[a]);
    variance += data.cov[rh][rh] + data.cov[ra][ra] - 2*data.cov[rh][ra];
    for (let j = 0; j < n; j++) variance += (data.samples[h*n+j] - data.samples[a*n+j])**2 / n;
    const sd = Math.sqrt(Math.max(0, variance)), out = [0,0,0];
    for (let j = 0; j < data.nodes.length; j++) {
      const p = 1/(1 + 10**(-(mean + sd*data.nodes[j])/400)), q = 1 - p, w = data.weights[j];
      out[0] += w*p*(1-.57*q);
      out[1] += w*1.14*p*q;
      out[2] += w*q*(1-.57*p);
    }
    return out;
  }

  function logistic10(difference) {
    return 1 / (1 + 10 ** (-Math.max(-4800, Math.min(4800, difference)) / 400));
  }

  function threeWay(difference, drawPeak) {
    const expected = logistic10(difference);
    const draw = drawPeak * 4 * expected * (1 - expected);
    const home = Math.max(1e-12, expected - 0.5 * draw);
    const away = Math.max(1e-12, 1 - expected - 0.5 * draw);
    const total = home + draw + away;
    return [home / total, draw / total, away / total];
  }

  async function predictPage(query) {
    setTitle("Predict a match");
    loading("Loading current predictor state…");
    const [rankings, meta] = await Promise.all([getJSON("rankings.json"), getJSON("meta.json")]);
    const posterior = decodeWorld(await getJSON("world-forecasts.json"));
    const clubs = rankings.clubs;
    const first = clubs.some((club) => club.code === query.get("club")) ? query.get("club") : clubs[0]?.code;
    const second = clubs.find((club) => club.code !== first)?.code;
    content.innerHTML = `
      <div class="page predict-page">
        ${pageHeading("Current match calculator", "Predict a match", "Choose two active clubs and a venue. The forecast uses underlying club strength plus the relevant domestic or cross-border home adjustment; the displayed ranking uses the same strength estimate.")}
        <div class="predictor" aria-label="Match pairing">
          <div class="team-picker"><p class="eyebrow">Club one</p><select id="predict-a" aria-label="Club one">${selectionOptions(clubs, first, true)}</select></div>
          <div class="versus" aria-hidden="true">v</div>
          <div class="team-picker"><p class="eyebrow">Club two</p><select id="predict-b" aria-label="Club two">${selectionOptions(clubs, second, true)}</select></div>
        </div>
        <div class="toolbar section predict-options"><div class="field"><label for="predict-venue">Venue</label><select id="predict-venue"><option value="neutral">Neutral</option><option value="home">Club one at home</option><option value="away">Club two at home</option></select></div></div>
        <div id="forecast"></div>
        <div class="record-note"><strong>Model view</strong><div><b>This is not a fixture feed or betting recommendation.</b> It does not invent an aggregate state for a future second leg and does not use line-ups, injuries, travel, rest or market prices.</div></div>
      </div>`;
    const a = document.getElementById("predict-a");
    const b = document.getElementById("predict-b");
    const venue = document.getElementById("predict-venue");
    const target = document.getElementById("forecast");
    const byCode = new Map(clubs.map((club) => [club.code, club]));
    const draw = () => {
      const one = byCode.get(a.value);
      const two = byCode.get(b.value);
      if (!one || !two || one.code === two.code) {
        target.innerHTML = `<div class="error-panel"><h2>Choose two different clubs</h2></div>`;
        return;
      }
      const crossBorder = one.country !== two.country;
      const baseAdvantage = Number((meta.world_parameters || meta.parameters)[crossBorder ? "home_advantage_cross_border" : "home_advantage_domestic"]);
      const advantage = venue.value === "neutral" ? 0 : baseAdvantage * (venue.value === "home" ? 1 : -1);
      const probabilities = worldForecast(posterior,one.code,two.code,advantage,posterior.cut);
      const maximum = Math.max(...probabilities);
      const labels = [`${one.name} win`, "Draw", `${two.name} win`];
      target.innerHTML = `<section class="forecast" aria-live="polite"><div class="forecast-title"><div><p class="eyebrow">Current club forecast</p><h2>${escapeHTML(one.name)} v ${escapeHTML(two.name)}</h2></div><span>${venue.value === "neutral" ? "neutral venue" : venue.value === "home" ? `${escapeHTML(one.name)} home` : `${escapeHTML(two.name)} home`}</span></div><div class="forecast-bars">${probabilities.map((value, index) => `<div class="forecast-outcome${value === maximum ? " is-top" : ""}"><span>${escapeHTML(labels[index])}</span><strong>${percent(value)}</strong></div>`).join("")}</div><div class="forecast-meta"><span>${escapeHTML(one.name)} <b>No. ${one.rank} · ${rating(one.rating)}</b><small class="club-forecast-context">${escapeHTML(one.country_name)} · ${escapeHTML(one.continent)}</small></span><span>${escapeHTML(two.name)} <b>No. ${two.rank} · ${rating(two.rating)}</b><small class="club-forecast-context">${escapeHTML(two.country_name)} · ${escapeHTML(two.continent)}</small></span><span>Underlying difference <b>${signed(Number(one.mean) - Number(two.mean), 1)}</b></span><span>${crossBorder ? "Cross-border" : "Domestic"} venue adjustment <b>${signed(advantage, 1)}</b></span></div></section>`;
    };
    [a, b, venue].forEach((control) => control.addEventListener("change", draw));
    draw();
  }

  async function clubPage(code) {
    code = bootstrap.meta.club_redirects?.[code] || code;
    loading("Loading club history…");
    await getClubs();
    const payload = await getJSON(`club/${encodeURIComponent(code)}.json`);
    const club = { ...payload.club, ...(clubMap.get(code) || {}) };
    setTitle(club.name);
    const nativeYears = new Map(payload.match_years);
    const counts = new Map(nativeYears);
    for (const [year, revision] of Object.entries(payload.history_revisions || {})) {
      counts.set(Number(year), (counts.get(Number(year)) || 0) + revision.delta);
    }
    for (const [year, rows] of Object.entries(payload.reviewed_matches || {})) counts.set(Number(year), rows.length);
    const matchYears = [...counts].filter(([, count]) => count > 0).sort((a, b) => a[0] - b[0]);
    const yearOptions = (years) => [...years].reverse().map(([year, count]) =>
      `<option value="${year}">${year} · ${number(count)} matches</option>`).join("");
    const historyCount = matchYears.reduce((sum, year) => sum + year[1], 0);
    const peak = payload.historical_peak;
    const selected = encodeURIComponent(code);
    content.innerHTML = `
      <div class="page">
        <section class="team-hero">
          <div><p class="eyebrow">${escapeHTML(club.country_name)} · ${escapeHTML(club.continent)} · ${club.rank ? `current rank no. ${club.rank}` : "historical club record"}</p><h1>${escapeHTML(club.name)}</h1></div>
          <div class="team-rating"><strong>${rating(club.rating)}</strong><span>uncertainty ${rating(club.se)}</span>${club.rank && club.rank_range ? `<span>80% rank range ${number(club.rank_range[0])}–${number(club.rank_range[1])}</span>` : ""}</div>
        </section>
        <div class="team-stats">
          <div><span>Historical peak</span><strong>${peak ? rating(peak.rating) : "—"}</strong>${peak ? `<small>${validDate(peak.date)}</small>` : ""}</div>
          <div><span>Nation</span><strong>${escapeHTML(club.country_name)}</strong></div>
          <div><span>Confederation</span><strong>${escapeHTML(club.continent)}</strong></div>
          <div><span>Latest tier</span><strong>${tierLabel(club)}</strong></div>
          <div><span>Coverage</span><strong>${validDate(club.first)} – ${validDate(club.last)}</strong></div>
        </div>
        <nav class="context-actions team-context-actions" aria-label="Club tools"><a class="button button-quiet" href="#/compare?club=${selected}">Compare this club</a>${club.rank ? `<a class="button button-quiet" href="#/predict?club=${selected}">Predict a matchup</a>` : ""}<a class="button button-quiet" href="#/rankings">Current rankings</a></nav>
        <div class="v8-health-grid" aria-label="Club event coverage"><div><span>Matches in history</span><strong>${number(historyCount)}</strong></div><div><span>Matches used in ratings</span><strong>${club.rating == null ? "—" : number(club.matches)}</strong></div><div><span>Recent results</span><strong>${number(payload.recent_results?.length ?? 0)}</strong></div><div><span>Upcoming fixtures</span><strong>${number(payload.upcoming_fixtures?.length ?? payload.coverage?.fixtures ?? 0)}</strong></div></div>
        <section class="section"><div class="section-heading"><div><p class="eyebrow">Completed only</p><h2>Recent results</h2></div><a href="#/results">All recent results →</a></div>${v8EventList(payload.recent_results || [], { emptyMessage: "No results for this club in the recent feed." })}</section>
        <section class="section"><div class="section-heading"><div><h2>Upcoming fixtures</h2></div><a href="#/fixtures">All fixtures →</a></div>${v8EventList(payload.upcoming_fixtures || [], { fixture: true, emptyMessage: "No upcoming fixtures are listed for this club." })}</section>
        <section class="section"><div class="section-heading"><div><p class="eyebrow">Archived estimates at the opening of each year</p><h2>Rating history</h2></div></div>${lineChart([{ name: club.name, points: payload.annual.map((row) => [row[0], row[1]]) }], `${club.name} annual ratings`)}</section>
        <section class="section"><div class="section-heading"><div><p class="eyebrow">${payload.reviewed_matches || payload.history_revisions ? "Reviewed match history" : "Retained competitive record"}</p><h2>Matches</h2></div></div><div class="toolbar">${payload.history_revisions && nativeYears.size ? `<div class="field"><label for="club-match-edition">Match history</label><select id="club-match-edition"><option value="reviewed">Reviewed results</option><option value="archive">Original archive</option></select></div>` : ""}<div class="field"><label for="club-match-year">Calendar year</label><select id="club-match-year">${yearOptions(matchYears)}</select></div></div><div id="club-matches"></div></section>
      </div>`;
    const year = document.getElementById("club-match-year");
    const target = document.getElementById("club-matches");
    const edition = document.getElementById("club-match-edition");
    edition?.addEventListener("change", () => {
      const previous = year.value;
      year.innerHTML = yearOptions(edition.value === "archive" ? nativeYears : matchYears);
      if ([...year.options].some((option) => option.value === previous)) year.value = previous;
      year.dispatchEvent(new Event("change"));
    });
    bindMatchYear(year, target, (matches) => {
      renderPagedMatches(target, matches.map(matchObject).reverse(), 100);
    }, (selected, reload) => {
      if (edition?.value === "archive") return getMatchYear(selected, code, reload);
      if (payload.reviewed_matches) return { matches: payload.reviewed_matches[selected] };
      return getReviewedYear(selected, reload, payload.history_revisions?.[selected]?.file, nativeYears.has(Number(selected)), code);
    });
  }

  async function methodologyPage(query = new URLSearchParams()) {
    if (bootstrap.meta.world_model && query.get("section") !== "archive") {
      setTitle("Club ratings methodology");
      content.innerHTML = (await getJSON("world-method.json")).html;
      return;
    }
    setTitle("Methodology");
    loading("Loading club methodology…");
    const meta = await getJSON("meta.json");
    const p = meta.parameters;
    const fit = meta.fit || {};
    const exampleWeight = Number(p.aggregate_floor) + (1 - Number(p.aggregate_floor)) * Math.exp(-3 / Number(p.aggregate_scale));
    const parameterRows = [
      ["Base rating", rating(p.base_rating), "Origin of the shared model scale"],
      ["K factor", number(p.k_factor, 1), "Base size of an ordinary result update"],
      ["Domestic home advantage", signed(p.home_advantage_domestic, 1), "Home adjustment when both clubs share an association"],
      ["Cross-border home advantage", signed(p.home_advantage_cross_border, 1), "Home adjustment when the clubs represent different associations"],
      ["Draw peak", number(p.draw_peak, 3), "Maximum modeled draw probability at equal strength"],
      ["Margin scale", number(p.margin_scale, 2), "Diminishing extra influence for wins by more than one goal"],
      ["Club annual retention", number(p.club_retention, 2), "Club residual carried into the next calendar year"],
      ["Tier annual retention", number(p.tier_retention, 2), "Learned association-tier effect carried into the next year"],
      ["Tier update share", number(p.tier_share, 2), "Cross-tier domestic signal assigned to the two tier levels"],
      ["Tier baseline gap", rating(p.tier_gap), "Starting difference between adjacent domestic tiers"],
      ["Nation annual retention", number(p.country_retention, 2), "Association coefficient carried into the next year"],
      ["Nation update share", number(p.country_share, 2), "Cross-border signal assigned to the two associations"],
      ["Nation anchor", `${number(Number(p.country_anchor_quantile) * 100, 0)}th percentile`, "Elite-club anchor used inside each confederation"],
      ["Confederation annual retention", number(p.confederation_retention, 2), "Regional bridge carried into the next year"],
      ["Confederation update share", number(p.confederation_share, 2), "Inter-confederation signal assigned to the two regional bridges"],
      ["Extra-time weight", number(p.extra_time_weight, 2), "Evidence retained from an extra-time decision"],
      ["Penalty-decision weight", number(p.penalty_weight, 2), "Evidence retained from a shootout-decided match"],
      ["Aggregate floor", number(p.aggregate_floor, 2), "Minimum weight for a controlled second-leg loss"],
      ["Aggregate scale", `${number(p.aggregate_scale, 2)} goals`, "How quickly aggregate leverage reduces second-leg information"],
      ["Evidence half-life", `${number(p.effective_matches_half_life_days, 0)} days`, "Recency decay used in uncertainty"],
      ["Club prior SD", rating(p.club_prior_sd), "Initial club uncertainty"],
      ["Tier prior SD", rating(p.tier_prior_sd), "Initial learned-tier uncertainty"],
      ["Nation prior SD", rating(p.country_prior_sd), "Initial association uncertainty"],
      ["Confederation prior SD", rating(p.confederation_prior_sd), "Initial regional-bridge uncertainty"],
      ["Uncertainty penalty", number(p.uncertainty_penalty, 2), "Set to zero: uncertainty is reported separately"],
    ];
    const competitionRows = Object.entries(p.competition_weights || {})
      .map(([key, value]) => [slugLabel(key), number(value, 2)]);
    const correctionRows = Object.entries(meta.quality?.corrections || {});
    content.innerHTML = `
      <article class="page page-narrow prose methodology-page">
        ${pageHeading("Model · evidence · safeguards", "Methodology", "A complete description of the separate club replay: what enters it, how identities and ties are resolved, how every rating moves, and which claims the evidence is strong enough to publish.", true)}
        <nav class="method-contents" aria-label="Methodology sections">
          <a href="#/methodology?section=overview">Overview</a><a href="#/methodology?section=scope">Scope</a><a href="#/methodology?section=identity">Identity</a><a href="#/methodology?section=strength">Strength hierarchy</a><a href="#/methodology?section=tiers">Tiers</a><a href="#/methodology?section=venue">Venue</a><a href="#/methodology?section=probabilities">Probabilities</a><a href="#/methodology?section=learning">Result updates</a><a href="#/methodology?section=decisions">Extra time & penalties</a><a href="#/methodology?section=aggregate">Two-leg ties</a><a href="#/methodology?section=chronology">Chronology</a><a href="#/methodology?section=ratings">Published ratings</a><a href="#/methodology?section=records">Records</a><a href="#/methodology?section=coefficients">Coefficients</a><a href="#/methodology?section=validation">Validation</a><a href="#/methodology?section=limits">Limits</a>
        </nav>
        <section class="method-section" aria-labelledby="method-overview"><h2 id="method-overview" tabindex="-1">In plain English</h2><ol class="method-steps"><li><b>Keep the club primary.</b> A result chiefly changes the two clubs that played it.</li><li><b>Join otherwise separate leagues.</b> Cross-border matches estimate association strength; inter-confederation matches join regional scales where evidence exists.</li><li><b>Respect competitive depth.</b> Domestic tiers have an explicit baseline and can learn from cross-tier cup evidence.</li><li><b>Predict before learning.</b> The archived W/D/L probabilities and ratings are frozen before the result is applied.</li><li><b>Judge a two-leg contest in context.</b> A controlled second-leg loss can carry less information when the losing club remains safely ahead on aggregate.</li><li><b>Show the estimate and its uncertainty.</b> Rankings use the strength estimate; uncertainty describes the evidence behind it.</li></ol></section>
        <section class="method-section" aria-labelledby="method-scope"><h2 id="method-scope" tabindex="-1">Scope and source order</h2><p>The replay retains validated senior men’s competitive club results: domestic and state leagues, lower tiers, cups, playoffs, continental competitions, intercontinental competitions and global tournaments. Friendlies are excluded. Future fixtures are published in a separate ledger with frozen forecasts and zero rating effect.</p><p>Provider IDs, country-scoped names and repeated dated fixtures connect source records to clubs. Agreeing providers produce one result. Conflicts retain the last accepted result and appear in data health. Daily updates and periodic season reconciliation fill internal gaps and follow season changes automatically.</p></section>
        <section class="method-section" aria-labelledby="method-identity"><h2 id="method-identity" tabindex="-1">Club identity and duplicate control</h2><p>A normalized name is never a global identifier by itself. Identity resolution uses the name together with association, competition jurisdiction, season and curated aliases. That keeps same-named clubs in different countries separate and gives ambiguous historical successions separate records.</p><p>Competition-aware corrections can repair a bad country label when the competition makes the association unambiguous. Same-day home/away/score fingerprints, source references and explicit priorities remove duplicate rows. The build then rejects self-matches, unresolved associations and known cross-country collision signatures.</p></section>
        <section class="method-section" aria-labelledby="method-strength"><h2 id="method-strength" tabindex="-1">Club, tier, nation and confederation strength</h2><p>Each forecast mean is additive. The club remains the largest and most specific component; the other levels make sparse and cross-border comparisons possible without treating every domestic competition as equally strong.</p><div class="formula">mean = ${rating(p.base_rating)} + club residual + tier component + nation coefficient + confederation bridge<br>forecast difference = home mean − away mean + venue adjustment</div><details class="method-details"><summary>Why the nation anchor uses elite clubs</summary><p>Continental and global competitions select leading clubs rather than an average club from each association. Nation coefficients are therefore centred at the evidence-weighted ${number(Number(p.country_anchor_quantile) * 100, 0)}th percentile within each confederation. The same amount is transferred to the confederation component, preserving every club’s total strength and every forecast.</p></details></section>
        <section class="method-section" aria-labelledby="method-tiers"><h2 id="method-tiers" tabindex="-1">Domestic tiers, promotion and relegation</h2><p>Tier one is constrained to zero; each lower level begins ${rating(p.tier_gap)} points below the previous one. Cross-tier domestic cups and playoffs can learn a country-specific departure from that baseline. Recentring every learned tier gap on tier one is essential: a domestic cup can identify the distance between divisions, but cannot make an entire association stronger than another. A club’s tier follows its league membership. Promotion and relegation change the division component and the club component by equal and opposite amounts, preserving its strength estimate. Cup entries cannot change league membership.</p><div class="formula">tier component = −(tier − 1) × ${rating(p.tier_gap)} + learned gap relative to tier one</div><p>The club receives ${number((1 - Number(p.tier_share)) * 100, 0)}% of ordinary cross-tier learning and the tier levels share the remaining ${number(Number(p.tier_share) * 100, 0)}%. Rankings include lower-tier clubs. Records that require top-division status say so in their definitions.</p></section>
        <section class="method-section" aria-labelledby="method-venue"><h2 id="method-venue" tabindex="-1">Home, away and neutral</h2><p>Domestic home advantage is <b>${signed(p.home_advantage_domestic, 0)}</b> points. Cross-border home advantage is <b>${signed(p.home_advantage_cross_border, 0)}</b> points. Neutral and correctly identified global-tournament matches receive zero.</p><div class="formula">d = μhome − μaway + H<br>H = 0 at a neutral venue</div></section>
        <section class="method-section" aria-labelledby="method-probabilities"><h2 id="method-probabilities" tabindex="-1">Win, draw and loss probabilities</h2><p>The strength difference first becomes a logistic expected score. A draw curve then reaches its maximum when the clubs are equal and declines as the mismatch grows. The three displayed values are normalized to sum to 100%.</p><div class="formula">E = 1 / (1 + 10<sup>−d/400</sup>)<br>P(draw) = ${number(p.draw_peak, 3)} × 4E(1 − E)<br>P(home) = E − P(draw)/2 &nbsp; · &nbsp; P(away) = 1 − E − P(draw)/2</div><p>Forecasts use the underlying mean and venue adjustment. The displayed rating uses the same strength estimate. Forecasts do not include line-ups, injuries, travel, weather, rest or betting prices.</p></section>
        <section class="method-section" aria-labelledby="method-learning"><h2 id="method-learning" tabindex="-1">How a result changes the model</h2><p>The observed score is 1 for a home win, ½ for a draw and 0 for an away win. The residual between that score and the pre-match expectation is multiplied by competition, duration, aggregate and goal-margin factors.</p><div class="formula">Δ = K × competition weight × duration weight × aggregate weight × margin multiplier × (observed − expected)<br>margin multiplier = 1 + ${number(p.margin_scale, 2)} × ln(1 + winning margin − 1), for margins above one</div><p>Same-association, same-tier matches update the clubs. Cross-tier matches can also update tier levels. Cross-border matches can update association coefficients, and all competitive matches between confederations update the regional bridge, including guest clubs in continental tournaments. The opposite sides receive equal and opposite changes at each active level.</p></section>
        <section class="method-section" aria-labelledby="method-decisions"><h2 id="method-decisions" tabindex="-1">Extra time, penalties and football scores</h2><p>An extra-time decision keeps ${number(Number(p.extra_time_weight) * 100, 0)}% of ordinary duration evidence. A penalty decision keeps ${number(Number(p.penalty_weight) * 100, 0)}%. Shootout kicks are never added to the football score. A one-match shootout follows a draw; in a two-leg tie the actual second-leg win or loss is retained when aggregate is level.</p><p>Some source rows declare a shootout but publish only a total that includes the kicks. When the regulation/extra-time score cannot be recovered safely, the ledger stores a <b>P?</b> decision: “Draw” is displayed instead of inventing a score, the source limitation is shown, and no goal-margin bonus is applied.</p></section>
        <section class="method-section" aria-labelledby="method-aggregate"><h2 id="method-aggregate" tabindex="-1">Two-leg ties and the Aggregate cases list</h2><p>The first leg is an ordinary match. A paired second leg keeps full weight when the tie was level, changes leader, ends level, or the match result confirms the aggregate leader. Only a controlled loss by a club that remains ahead is discounted.</p><div class="formula">weight = floor + (1 − floor) × max(exp(−|before margin| / scale), exp(−|after margin| / scale))<br>floor = ${number(p.aggregate_floor, 2)} &nbsp; · &nbsp; scale = ${number(p.aggregate_scale, 2)} goals</div><p>A 4–0 first leg followed by a controlled 0–1 loss retains about <b>${number(exampleWeight * 100, 1)}%</b> of ordinary second-leg information. The Records page’s <b>Controlled second legs</b> list contains precisely these discounted cases, ordered by lowest information weight. Its before/after margins use the second-leg home club’s perspective: positive means that club led the tie.</p></section>
        <section class="method-section" aria-labelledby="method-chronology"><h2 id="method-chronology" tabindex="-1">Chronology, same-day matches and annual carryover</h2><p>All forecasts on one calendar date use the same frozen start-of-day state. Their updates are accumulated and applied together, so file order cannot let one same-day match leak into another forecast. Post-match values shown for that date include the completed date batch.</p><p>At each calendar-year boundary, club, learned tier, nation and confederation components regress toward their priors using the disclosed retention factors. This limits permanent drift while preserving most established evidence. Uncertainty uses decayed effective match counts with a ${number(p.effective_matches_half_life_days, 0)}-day half-life.</p></section>
        <section class="method-section" aria-labelledby="method-ratings"><h2 id="method-ratings" tabindex="-1">The published rating</h2><div class="formula">rating = mean − ${number(p.uncertainty_penalty, 2)} × standard error</div><p>The published rating is the strength estimate, with no uncertainty deduction. The same estimate powers forecasts. Historical values use the strongest-association reference at that date, which limits comparisons between eras. Ratings are always displayed with one decimal place and no thousands separator.</p></section>
        <section class="method-section" aria-labelledby="method-records"><h2 id="method-records" tabindex="-1">What every Records list means</h2><dl class="method-definition-list"><div><dt>Post-match club peaks</dt><dd>A club’s highest estimated rating immediately after a retained match, with at least ${number(meta.quality.world_comparable_min_matches)} results and uncertainty no greater than ${rating(meta.quality.world_comparable_max_se)}.</dd></div><div><dt>Highest-rated matches</dt><dd>The sum of both clubs’ pre-match strength estimates; both uncertainties must clear the published ceiling.</dd></div><div><dt>Largest winning upsets</dt><dd>−ln(pre-match probability of the eventual winner). Draws, shootouts and low-evidence results are excluded.</dd></div><div><dt>Controlled second legs</dt><dd>The aggregate-context cases defined above, ordered by the smallest retained information weight.</dd></div><div><dt>Year-opening leader</dt><dd>The highest eligible rating at the start of a year. The club must be active, tier one, have at least ${number(meta.quality.world_comparable_min_matches)} results and uncertainty no greater than ${rating(meta.quality.world_comparable_max_se)}.</dd></div></dl><p>Historical peaks are always <b>post-match</b>. Match strength and upset probability are always <b>pre-match</b>. Those timing labels and evidence digests are tested before release.</p></section>
        <section class="method-section" aria-labelledby="method-coefficients"><h2 id="method-coefficients" tabindex="-1">Every release coefficient</h2><div class="table-hint" aria-hidden="true">Swipe horizontally to see every column →</div><div class="table-shell parameter-table"><table aria-label="Complete club model coefficients"><thead><tr><th>Coefficient</th><th class="numeric">Value</th><th>Role</th></tr></thead><tbody>${parameterRows.map(([name, value, role]) => `<tr><td>${escapeHTML(name)}</td><td class="numeric">${escapeHTML(value)}</td><td>${escapeHTML(role)}</td></tr>`).join("")}</tbody></table></div><h3>Competition multipliers</h3><div class="table-shell parameter-table"><table aria-label="Competition update multipliers"><thead><tr><th>Competition kind</th><th class="numeric">Multiplier</th></tr></thead><tbody>${competitionRows.map(([name, value]) => `<tr><td>${escapeHTML(name)}</td><td class="numeric">${escapeHTML(value)}</td></tr>`).join("")}</tbody></table></div></section>
        <section class="method-section" aria-labelledby="method-validation"><h2 id="method-validation" tabindex="-1">Release validation and update safety</h2><p><b>Chronological validation.</b> ${escapeHTML(fit.selection || "")}</p><p>The first corrected update replays the chronology and generates a temporary static archive. Later updates can resume a verified saved state. Ledger, model, record and browser-data checks run before publication. Publication occurs only after every check passes, so a failed source refresh cannot mix old indexes with new club or match files.</p><ul><li>Identity, association, competition-jurisdiction and self-match checks.</li><li>Duplicate and score normalization checks, including shootout totals.</li><li>Probability-sum, chronology, venue and aggregate-pairing checks.</li><li>Current-tier, regional representation and uncertainty safeguards.</li><li>Named regression checks for known identity collisions, implausible historical leaders and the latest reviewed final.</li></ul>${correctionRows.length ? `<details class="method-details"><summary>Corrections made during this replay</summary><ul>${correctionRows.map(([name, value]) => `<li>${escapeHTML(slugLabel(name))}: ${number(value)}</li>`).join("")}</ul></details>` : ""}<div class="record-note"><strong>Release</strong><div><b>${escapeHTML(meta.model_version)}</b><br>${number(meta.matches)} retained matches from ${validDate(meta.first_result)} through ${validDate(meta.results_through)}; ${number(meta.active_clubs)} active clubs, ${number(meta.rated_clubs)} club histories and ${number(meta.associations)} associations. ${number(meta.quality.passed)} of ${number(meta.quality.checks)} ledger release checks passed.</div></div></section>
        <section class="method-section" aria-labelledby="method-limits"><h2 id="method-limits" tabindex="-1">Reproducibility and limits</h2><p>The updater builds and validates a temporary ledger, model database and static archive before publication. Routine updates restore the saved state; model changes trigger a replay. A failed refresh leaves the previous site intact.</p><p>The model does not know line-ups, injuries, red cards, tactics, travel, rest, weather or betting markets. Historical identity resolution and incomplete competition coverage remain modelling limits.</p></section>
      </article>`;
    const requested = query.get("section");
    if (["overview", "scope", "identity", "strength", "tiers", "venue", "probabilities", "learning", "decisions", "aggregate", "chronology", "ratings", "records", "coefficients", "validation", "limits"].includes(requested)) {
      requestAnimationFrame(() => document.getElementById(`method-${requested}`)?.scrollIntoView({ block: "start" }));
    }
  }

  function faqItems() {
    return [
      ["What is the club rating?", "It is the estimated playing strength used for rankings, histories and records. Uncertainty is displayed separately and does not subtract rating points."],
      ["What is underlying strength?", "It is the model estimate used by both rankings and match forecasts. Forecasts also account for venue and the draw probability."],
      ["Why do ratings look like 1867.4 rather than 1,867?", "Ratings follow the national NFELO convention: one decimal place and no thousands separator. Ordinary counts, such as matches or clubs, still use grouping separators."],
      ["Why can a lower-rated club be favoured in a forecast?", "Venue can favor a slightly lower-rated home club. At a neutral venue the higher estimate has the higher win probability."],
      ["Why are nation and confederation shown beneath each club?", "The club remains the large primary identity. Nation and confederation are smaller context labels and identify the two structural levels that connect otherwise separate domestic systems."],
      ["How can clubs from different continents be compared?", "Competitive continental matches estimate association strength inside each region. Inter-confederation and global matches bridge those regional scales. Sparse bridges retain visibly larger uncertainty."],
      ["Does a strong domestic league automatically receive a high coefficient?", "No. Its coefficient is learned from competitive cross-border results, anchored around elite clubs because continental competitions select elite clubs rather than a league-average team."],
      ["Can a lower-tier club appear in the ratings?", "Yes, if it has recent competitive evidence. Its tier baseline and uncertainty still apply. Each record list states its separate eligibility rule."],
      ["How are promotions and relegations kept current?", "The newest complete domestic league membership files override stale tier labels from older cup or historical feeds. Cross-tier cup evidence then updates both the clubs and the relevant learned tier effects."],
      ["What does active mean?", "A club is active when it has a retained competitive result inside the published activity window. Historical clubs remain searchable on club and archive pages but are not mixed into the current active ranking."],
      ["What does provisional mean?", "The club has limited effective evidence and therefore larger uncertainty. That uncertainty is shown alongside its rating; it does not automatically reduce the estimate."],
      ["How is home advantage handled?", "The model has separate domestic and cross-border home adjustments. A verified neutral match receives no home adjustment, regardless of which club the source lists first."],
      ["What happens when two matches are played on the same date?", "Every probability on that date is calculated from one frozen start-of-day state. Updates are combined afterwards, so arbitrary source order cannot leak one result into another."],
      ["How are two-leg ties handled?", "The first leg is learned normally. A second leg keeps full weight unless it is a controlled loss by a club that remains ahead on aggregate; comebacks, level ties and confirming results keep ordinary weight."],
      ["What is the Controlled second legs or Aggregate cases list?", "It is the exact set of discounted second legs, ordered from lowest information weight. Before and after margins are stated from the second-leg home club’s perspective; positive means that club led the tie."],
      ["Why discount a controlled second-leg loss?", "A club that won the first leg 4–0 may rationally accept a 0–1 loss. Treating both legs as unrelated overstates the small loss; the 4–1 aggregate is stronger evidence of the tie’s balance."],
      ["Are penalty shootout kicks included in the score?", "No. The football score contains regulation and declared extra-time goals only. The shootout reduces the evidence weight. The actual football result is used, including a second-leg win when aggregate is level."],
      ["What does P? mean beside a match?", "The source says penalties decided the match but its numeric total mixes in shootout kicks and the exact football score cannot be recovered safely. The site displays Draw rather than inventing a score, preserves provenance and applies no margin bonus."],
      ["How is extra time handled?", "A result decided after extra time keeps 86% of ordinary duration evidence. Its football score may include declared extra-time goals, but it is explicitly labeled After extra time."],
      ["Are peaks measured before or after a match?", "After the match. A peak is the highest post-match strength estimate produced by a retained result, subject to the stated match-count and uncertainty safeguards."],
      ["What does Highest-rated matches measure?", "It adds the two clubs’ strength estimates immediately before kick-off. Both clubs must clear the uncertainty ceiling. It measures the strength of the pairing, not spectacle or historical importance."],
      ["How is Largest upset calculated?", "It is minus the natural logarithm of the eventual winner’s pre-match win probability. Only decisive, sufficiently evidenced wins qualify; draws and penalty decisions do not."],
      ["What is a year-opening leader?", "It is the highest eligible rating in the retained match archive at the opening of that calendar year. Eligibility rules and historical coverage are explained on the Methodology page."],
      ["Why might the historical No. 1 differ after an update?", "Newly recovered historical results, corrected identities or better competition metadata cause the entire chronology to replay. The model version, source hashes and results-through date identify each release."],
      ["How are same-named clubs kept apart?", "A name alone is never treated as a global identifier. Association, competition jurisdiction, season and curated aliases are part of resolution; known cross-country collision patterns are release-blocking checks."],
      ["How are duplicate results handled?", "Normalized date, clubs, score, competition and source fingerprints are merged under explicit source priorities. The final ledger must have unique match IDs and cannot contain a club playing itself."],
      ["Which matches are included?", "Validated competitive senior men’s domestic, state, lower-tier, cup, playoff, continental, intercontinental and global results are eligible. Friendlies are excluded."],
      ["Why might a club or result still be missing?", "Worldwide historical club data remain uneven. A row that cannot be assigned a safe identity, score or competition is withheld rather than allowed to corrupt the connected replay."],
      ["How can an important missing match be added?", "A small reviewed layer accepts the date, clubs, football score, competition, venue, decision status and a direct authoritative source. It passes the same identity, duplicate and model checks as bulk data."],
      ["Are upcoming fixtures included?", "Yes. Accepted future fixtures are published separately with probabilities frozen after the latest completed model day. They never update ratings, form, records or match counts before becoming validated results."],
      ["Can a data update partly break the published site?", "The installer builds and checks the ledger, replay and complete static archive before publication. Only a successful full build is committed, so old indexes cannot be mixed with new match or club files."],
      ["Is this a betting model?", "No. It is a historical strength and fixture-forecast system. It does not account for line-ups, injuries, tactics, travel, rest, weather or market prices."],
      ["What should a correction report contain?", "Include both clubs, date, football score excluding shootout kicks, competition, venue, decision status and a reliable supporting URL in the project’s GitHub repository."],
    ];
  }

  function faqPage() {
    setTitle("Frequently asked questions");
    content.innerHTML = `
      <article class="page page-narrow prose faq-page">
        ${pageHeading("Understanding the club section", "Frequently asked questions", "Straightforward answers about club ratings, regional coefficients, aggregate ties, penalties, records, coverage and updates.", true)}
        <div class="faq-tools" role="search"><div class="field field-grow"><label for="faq-search">Search questions</label><input id="faq-search" type="search" placeholder="Ratings, continents, penalties…" autocomplete="off"></div><div class="faq-actions" aria-label="Question controls"><button class="button" type="button" id="faq-expand">Expand all</button><button class="button button-quiet" type="button" id="faq-collapse">Collapse all</button></div></div>
        <p id="faq-count" class="muted small" aria-live="polite"></p><div id="faq-list" class="faq-list"></div>
        <div class="callout faq-more"><b>Looking for the exact calculations?</b> Start with <a href="#/methodology?section=strength">how club strengths and regions are estimated</a>, or open the full Methodology page.</div>
      </article>`;
    const edits = {"What is the club rating?": "It is estimated playing strength on the date shown. Current ranks include the regional adjustment learned from international matches. A difference of 100 points has the same meaning anywhere on the scale.", "Why are nation and confederation shown beneath each club?": "They identify each club and give its competitive context. The association determines the domestic or cross-border venue adjustment. Confederation comparisons learn from matches between regions.", "How can clubs from different continents be compared?": "Domestic and international games connect clubs. Official intercontinental games reveal whether a region’s entrants usually exceed their pre-event forecasts. The model learns six adjustments from those errors, with declining weight on older results.", "Does a strong domestic league automatically receive a high coefficient?": "League membership supplies no fixed bonus in the current model. A club’s strength is inferred from its opponents and results. The archived nations table displays coefficients from the dated model used for that series.", "Can a lower-tier club appear in the ratings?": "Yes. A first team needs 50 results overall, 10 matchdays in the past year and a result within 180 days. A cup match can connect clubs from different tiers.", "How are promotions and relegations kept current?": "The site uses league participation to show a club’s latest known tier. The revised model learns a club’s strength from its results across those divisions.", "What does active mean?": "The club has a competitive result within 180 days of the latest recorded match. A current rank also requires a resolved first-team identity, 50 results overall and 10 distinct matchdays in the past 365 days.", "What does provisional mean?": "The club lacks the evidence or eligibility needed for a current rank. The archive can still show its identifiable results.", "What happens when two matches are played on the same date?": "An upcoming fixture uses a model fitted through an earlier completed day. Results on the same day share each club’s dated strength in the revised fit. Archived match forecasts retain their original publication basis.", "How are two-leg ties handled?": "The revised strength model uses the regulation outcome of each retained leg with its competition weight. The archive also preserves its original aggregate-aware estimates for match records.", "What is the Controlled second legs or Aggregate cases list?": "This archive lists second legs discounted by the earlier match model. Each before-and-after margin is from the second-leg home club’s perspective. Positive means that club led the tie.", "Why discount a controlled second-leg loss?": "The archived model treated a narrow loss while protecting a first-leg lead as weaker evidence. A club that wins 4–0 and then loses 0–1 still wins the tie 4–1. The revised current model uses the recorded regulation outcome.", "Are penalty shootout kicks included in the score?": "Current probabilities describe 90 minutes plus stoppage time. A new match marked as going to extra time or penalties needs a verified regulation result before it can enter the fit.", "How is extra time handled?": "A sourced regulation result takes precedence. The ledger reports new knockout results held because the 90-minute outcome has yet to be verified. Archive labels preserve the original source’s decision status.", "Are peaks measured before or after a match?": "A peak is measured on a playing date. The club and the ten benchmark clubs must belong to the same international match network over the preceding 730 days. A club can qualify through its domestic opponents. The full dated archive supplies the strength estimate. Future results can inform that reconstruction. The peak’s pointwise interval describes the selected date.", "What is a year-opening leader?": "It is the highest eligible club at the opening of a calendar year in the archived year-by-year series. The revised historical peaks have their own date-specific top-ten reference.", "How are duplicate results handled?": "Stable match and club identifiers are reconciled with the reviewed history. Corrections can replace an old value and withdrawals can remove a match. Conflicting records are retained for review.", "Are upcoming fixtures included?": "Yes. Scheduled matches appear separately and can carry regulation-time forecasts. They begin to affect ratings after a confirmed result enters the reviewed ledger.", "How are same-named clubs kept apart?": "Clubs have separate identifiers that can depend on association, competition and season. Mixed legacy histories retain distinct labels and are ineligible for a current ranking.", "What does Highest-rated matches measure?": "The archive adds the two opponents’ dated strength estimates immediately before kick-off. Each one must clear that record series’ uncertainty threshold.", "How is Largest upset calculated?": "The archive ranks decisive results by minus the logarithm of the eventual winner’s pre-match win probability. The records use the original forecasts issued by that series."};
    const items = faqItems().map(([q,a]) => [q,edits[q] || a]);
    const search = document.getElementById("faq-search");
    const list = document.getElementById("faq-list");
    const count = document.getElementById("faq-count");
    const draw = () => {
      const query = search.value.trim().toLocaleLowerCase();
      const rows = items.filter(([question, answer]) => !query || `${question} ${answer}`.toLocaleLowerCase().includes(query));
      list.innerHTML = rows.length ? rows.map(([question, answer], index) => `<details class="faq-item"${!query && index === 0 ? " open" : ""}><summary>${escapeHTML(question)}</summary><div class="faq-answer"><p>${escapeHTML(answer)}</p></div></details>`).join("") : `<div class="empty-state"><h2>No matching questions</h2><p>Try a broader term or clear the search.</p></div>`;
      count.textContent = query ? `${rows.length} of ${items.length} questions shown` : `${items.length} questions`;
    };
    search.addEventListener("input", draw);
    document.getElementById("faq-expand").addEventListener("click", () => list.querySelectorAll("details").forEach((item) => { item.open = true; }));
    document.getElementById("faq-collapse").addEventListener("click", () => list.querySelectorAll("details").forEach((item) => { item.open = false; }));
    draw();
  }

  async function aboutPage() {
    setTitle("About");
    loading("Loading source and build information…");
    const [sources, competitions, meta, publication] = await Promise.all([
      getJSON("sources.json"), getJSON("competitions.json"), getJSON("meta.json"), getJSON("publication.json"),
    ]);
    const runtimeSources = (sources.runtime?.sources || []).map((source) => ({
      name: source.name || source.attribution || source.key,
      key: source.key || "source",
      authority: source.authority || source.licence || "declared source",
      roles: source.roles || [],
      snapshots: source.snapshots ?? source.files ?? 0,
      status: source.status || "verified",
    }));
    const discovery = sources.discovery_index || {};
    const discoveryName = escapeHTML(discovery.name || "the declared source registry");
    const discoveryLink = discovery.url
      ? `<a href="${escapeHTML(discovery.url)}" rel="external">${discoveryName}</a>`
      : discoveryName;
    content.innerHTML = `
      <div class="page page-narrow prose about-page">
        ${pageHeading("Data · updates · limitations", "About", "Network Football Elo’s club section separates completed results, future fixtures and unresolved observations. Its model remains independent from the national-team model, while the interface deliberately follows the national site.", true)}
        <section class="section split">
          <div class="panel"><p class="eyebrow">Results included through</p><h2>${validDate(bootstrap.meta.results_through)}</h2><p>${number(publication.results)} completed results, ${number(publication.fixtures)} accepted future fixtures and ${number(publication.unresolved)} quarantined observations across ${number(publication.clubs)} club identities.</p><p class="muted small">Publication evidence through: ${validDate(publication.as_of)}<br>Latest immutable snapshot: ${validTimestamp(bootstrap.meta.generated_at)}<br>Model: ${escapeHTML(bootstrap.meta.model_version)}</p></div>
          <div class="panel panel-dark"><p class="eyebrow">Update safety</p><h2>Built before it replaces anything.</h2><p class="muted">Each refresh creates and validates temporary databases and a complete temporary static archive. Only a successful build replaces the live club data; a failed update leaves the previous site unchanged.</p></div>
        </section>
        <article class="section prose">
          <nav class="context-actions" aria-label="Publication evidence"><a class="button button-quiet" href="#/coverage">Competition coverage</a><a class="button button-quiet" href="#/health">Source health</a><a class="button button-quiet" href="#/unresolved">Unresolved audit</a></nav>
          <h2>Data sources</h2><p>The discovery starting point was ${discoveryLink}. The installation accepts immutable, schema-checked snapshots and keeps every public event linked to its selected source observation. A declared adapter without a cached snapshot contributes no event rows.</p>
          <div class="table-hint" aria-hidden="true">Swipe horizontally to see every column →</div><div class="table-shell"><table aria-label="V8 source registry"><thead><tr><th>Source</th><th>Authority</th><th>Roles</th><th class="numeric">Snapshots</th><th>Status</th></tr></thead><tbody>${runtimeSources.map((source) => `<tr><td><b>${escapeHTML(source.name)}</b><span class="rating-sub">${escapeHTML(source.key)}</span></td><td>${escapeHTML(slugLabel(source.authority))}</td><td>${escapeHTML(source.roles.map(slugLabel).join(", ") || "Declared only")}</td><td class="numeric">${number(source.snapshots)}</td><td><span class="status-pill">${escapeHTML(slugLabel(source.status))}</span></td></tr>`).join("")}</tbody></table></div>
          <h2>Retained coverage</h2><div class="table-hint" aria-hidden="true">Swipe horizontally to see every column →</div><div class="table-shell"><table aria-label="Retained club match coverage by source"><thead><tr><th>Source</th><th class="numeric">Matches</th><th>First</th><th>Last</th><th class="numeric">Competitions</th></tr></thead><tbody>${sources.coverage.map((row) => `<tr><td>${escapeHTML(row.source)}</td><td class="numeric">${number(row.matches)}</td><td>${validDate(row.first)}</td><td>${validDate(row.last)}</td><td class="numeric">${number(row.competitions)}</td></tr>`).join("")}</tbody></table></div>
          <h2>Competition scope</h2><p>The rating archive contains ${number(competitions.competitions.length)} retained competition keys. The coverage report lists ${number(publication.coverage_rows)} competition-season observations and never infers completeness from a global result count.</p>
          <h2>Known limitations</h2><ul>${sources.limitations.map((item) => `<li>${escapeHTML(item)}</li>`).join("")}</ul>
          <h2>Quality checks</h2><p>This release passed ${number(meta.quality.passed)} of ${number(meta.quality.checks)} blocking ledger checks. The updater separately validates input/output agreement and finite normalized probabilities. Historical global coverage remains incomplete.</p><div class="table-hint" aria-hidden="true">Swipe horizontally to see every column →</div><div class="table-shell"><table aria-label="Blocking club ledger quality checks"><thead><tr><th>Check</th><th class="numeric">Actual</th><th class="numeric">Expected</th><th>Status</th><th>Purpose</th></tr></thead><tbody>${sources.quality_checks.map((row) => `<tr><td>${escapeHTML(slugLabel(row.name))}</td><td class="numeric">${number(row.actual)}</td><td class="numeric">${number(row.expected)}</td><td><b>${row.passed ? "Passed" : "Failed"}</b></td><td>${escapeHTML(row.note)}</td></tr>`).join("")}</tbody></table></div>
          ${Object.keys(meta.quality.corrections || {}).length ? `<h3>Automatic source corrections in this replay</h3><ul>${Object.entries(meta.quality.corrections).map(([name, value]) => `<li>${escapeHTML(slugLabel(name))}: ${number(value)}</li>`).join("")}</ul>` : ""}
          <div class="callout"><b>One result, one trace.</b> Every archive row retains its source family and source reference. The complete formulas, timing rules, coefficients and record eligibility gates are published on <a href="#/methodology">Methodology</a>.</div>
        </article>
      </div>`;
  }

  function parseRoute() {
    const raw = decodeURIComponent(location.hash.replace(/^#\/?/, ""));
    const [path, queryString = ""] = raw.split("?");
    const parts = path.split("/").filter(Boolean);
    return {
      name: parts[0] || "home",
      value: parts[1] || "",
      query: new URLSearchParams(queryString),
    };
  }

  function updateNavigation(name) {
    const active = name === "club" || name === "clubs" ? "rankings" : name;
    document.querySelectorAll(".site-nav a[href^='#/']").forEach((link) => {
      const section = link.getAttribute("href").replace(/^#\//, "").split("?")[0];
      if (section === active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    document.querySelectorAll(".nav-group").forEach((group) => {
      const current = Boolean(group.querySelector("[aria-current='page']"));
      const summary = group.querySelector("summary");
      if (current) summary.setAttribute("aria-current", "page");
      else summary.removeAttribute("aria-current");
    });
  }

  function closeNavigation() {
    document.getElementById("site-nav")?.classList.remove("is-open");
    document.querySelector(".menu-button")?.setAttribute("aria-expanded", "false");
    document.querySelectorAll(".nav-group[open]").forEach((group) => { group.open = false; });
  }

  async function route(force = false) {
    if (force) {
      cache.clear();
      bootstrap = null;
      clubCatalog = null;
      clubMap = null;
      fixtureRows = null;
      window.__nfeloBoot.failed = false;
    }
    const current = parseRoute();
    const aliases = { sources: "about", clubs: "rankings" };
    const name = aliases[current.name] || current.name;
    updateNavigation(name);
    document.body.dataset.route = name;
    document.body.dataset.pageFamily = PAGE_FAMILIES[name] || "ledger";
    content.setAttribute("aria-busy", "true");
    try {
      if (!bootstrap) bootstrap = await getJSON("bootstrap.json");
      await (window.__nfeloStyleReady || Promise.resolve());
      const handlers = {
        home: homePage,
        rankings: rankingsPage,
        history: historyPage,
        tournaments: tournamentsPage,
        matches: matchesPage,
        results: () => resultsPage(),
        fixtures: fixturesPage,
        coverage: coveragePage,
        health: healthPage,
        unresolved: unresolvedPage,
        competition: () => current.value ? competitionPage(current.value) : coveragePage(),
        date: () => current.value ? datePage(current.value) : resultsPage(),
        records: recordsPage,
        compare: () => comparePage(current.query),
        predict: () => predictPage(current.query),
        club: () => current.value ? clubPage(current.value) : rankingsPage(),
        methodology: () => methodologyPage(current.query),
        faq: faqPage,
        about: aboutPage,
      };
      if (!handlers[name]) {
        content.innerHTML = `<div class="error-panel"><p class="eyebrow">404</p><h2>Page not found</h2><p>Return to a main section below.</p><div class="context-actions"><a class="button button-dark" href="#/rankings">Rankings</a><a class="button button-quiet" href="#/matches">Matches</a><a class="button button-quiet" href="#/">Home</a></div></div>`;
      } else {
        await handlers[name]();
      }
      content.setAttribute("aria-busy", "false");
      closeNavigation();
      window.__nfeloBoot.ready = true;
      content.focus({ preventScroll: true });
      window.scrollTo({ top: 0, behavior: "instant" });
      syncResponsivePresentation();
    } catch (error) {
      content.setAttribute("aria-busy", "false");
      fail(error);
    }
  }

  const menuButton = document.querySelector(".menu-button");
  menuButton?.addEventListener("click", () => {
    const nav = document.getElementById("site-nav");
    const open = nav.classList.toggle("is-open");
    menuButton.setAttribute("aria-expanded", String(open));
  });
  document.querySelectorAll(".nav-group").forEach((group) => group.addEventListener("toggle", () => {
    if (!group.open) return;
    document.querySelectorAll(".nav-group[open]").forEach((other) => {
      if (other !== group) other.open = false;
    });
  }));
  document.addEventListener("click", (event) => {
    if (event.target.closest(".site-header")) return;
    closeNavigation();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeNavigation();
  });
  window.addEventListener("hashchange", () => route());
  window.addEventListener("resize", syncResponsivePresentation, { passive: true });
  window.addEventListener("orientationchange", syncResponsivePresentation, { passive: true });
  route();
})();
