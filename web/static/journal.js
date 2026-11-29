// Specialist journal: §13 (predictions.jsonl from a file) + §17.6 radar tabs from the DB.
(() => {
  const RISK_ORDER = ["red", "yellow", "insufficient_data", "green", "not_applicable"];
  const RISK_HEX = { red: "#C8102E", yellow: "#D98E04", green: "#1F7A4D", insufficient_data: "#1D4E89", not_applicable: "#7A7A7A" };
  const $ = (id) => document.getElementById(id);
  const form = $("jForm"), impForm = $("impForm"), status = $("jStatus");
  let J = null, JF = null, D = null, tab = "today", selFlags = new Set(), selRisks = new Set(), map = null, layer = null;

  function setStatus(msg, err) { status.textContent = msg || ""; status.classList.toggle("err", !!err); }

  // «Сегодня» = new since the last visit. The previous visit time is kept in this browser only (no accounts):
  // a new browser session takes it from localStorage and stores «now» for the next one; within the session
  // (reloads) the same «since» is kept. First visit → server default (start of today, UTC+5).
  const K_LAST = "adal_journal_last_visit", K_SINCE = "adal_journal_since";
  function store(kind) { try { return window[kind]; } catch (e) { return null; } }
  function sinceGet() {
    const ss = store("sessionStorage"), ls = store("localStorage");
    try {
      let s = ss ? ss.getItem(K_SINCE) : null;
      if (s === null) {
        s = (ls && ls.getItem(K_LAST)) || "";
        if (ss) ss.setItem(K_SINCE, s);
        if (ls) ls.setItem(K_LAST, new Date().toISOString());
      }
      return s;
    } catch (e) { return ""; }
  }
  function sinceSet(v) {
    try { const ss = store("sessionStorage"), ls = store("localStorage"); if (ss) ss.setItem(K_SINCE, v); if (ls) ls.setItem(K_LAST, v); }
    catch (e) { /* ignore */ }
  }
  let since = sinceGet();

  function query() { return tab === "all" ? "days=30" : (since ? "since=" + encodeURIComponent(since) : ""); }

  // ---------------------------------------------------------------------------------------- tabs
  function setTab(name) {
    tab = name;
    document.querySelectorAll(".tabs [data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
    $("todayHead").hidden = name !== "today";
    impForm.hidden = !(name === "today" || name === "all");
    form.hidden = name !== "file";
    $("devView").hidden = name !== "devs";
    $("jView").hidden = true;
    setStatus("");
    try { sessionStorage.setItem("adal_journal_tab", name); } catch (e) { /* ignore */ }
    if (name === "today" || name === "all") loadDb();
    else if (name === "devs") loadDevs();
    else if (JF) show(JF);
  }
  document.querySelectorAll(".tabs [data-tab]").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));

  async function loadDb() {
    setStatus(t("st_loading"));
    try {
      const r = await fetch("/api/radar?" + query());
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || r.status);
      data.mode = tab;
      $("sinceText").textContent = data.since_local;
      show(data);
    } catch (err) { setStatus(t("st_err") + err, true); }
  }

  function show(data) {
    J = data; selFlags = new Set(); selRisks = new Set();
    setStatus(J.rows.length ? `${J.rows.length} ${t("st_rows")}` : (J.mode === "file" ? "" : t("st_none_new")));
    $("jView").hidden = J.mode === "file" ? false : !J.rows.length;
    document.querySelectorAll(".dbcol").forEach((x) => { x.hidden = J.mode === "file"; });
    draw();
    drawMap();
  }

  $("markSeen").addEventListener("click", () => { since = new Date().toISOString(); sinceSet(since); loadDb(); });

  // ---------------------------------------------------------------------------------------- import (ManualImport)
  impForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = impForm.file.files[0];
    if (!f) return;
    const st = $("impStatus");
    st.textContent = t("st_importing"); st.classList.remove("err");
    const fd = new FormData(); fd.append("file", f, f.name);
    try {
      const r = await fetch("/api/radar/import", { method: "POST", body: fd });
      const s = await r.json();
      if (!r.ok) throw new Error(s.detail || r.status);
      const risks = RISK_ORDER.filter((k) => s.risks[k]).map((k) => `${lbl("risk", k)}: ${s.risks[k]}`).join(", ");
      st.textContent = `${t("imp_new")} ${s.new} · ${t("imp_dup")} ${s.duplicates}` +
        (s.invalid + s.errors.length ? ` · ${t("imp_bad")} ${s.invalid + s.errors.length}` : "") + (risks ? ` — ${risks}` : "");
      impForm.reset();
      loadDb();
    } catch (err) { st.textContent = t("st_err") + err; st.classList.add("err"); }
  });

  // ---------------------------------------------------------------------------------------- file mode (§13)
  function files() {
    const fd = new FormData();
    fd.append("predictions", form.predictions.files[0]);
    if (form.listings.files[0]) fd.append("listings", form.listings.files[0]);
    return fd;
  }
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!form.predictions.files[0]) return;
    setStatus(t("st_loading"));
    try {
      const r = await fetch("/api/journal", { method: "POST", body: files() });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) { setStatus(t("st_err") + (data.detail || r.status), true); return; }
      data.mode = "file";
      JF = data;
      show(data);
    } catch (err) { setStatus(t("st_err") + err, true); }
  });

  // ---------------------------------------------------------------------------------------- table, counters, map
  function visible() {
    return J.rows.filter((r) => (!selFlags.size || r.flags.some((f) => selFlags.has(f))) &&
                                (!selRisks.size || selRisks.has(r.risk)));
  }

  function draw() {
    $("counters").replaceChildren(...RISK_ORDER.map((risk) => {
      const b = el("button", { type: "button", class: "counter r-" + risk, "aria-pressed": String(selRisks.has(risk)) },
        el("b", { text: String(J.counts[risk] || 0) }), el("span", { text: lbl("risk", risk) }));
      b.addEventListener("click", () => { selRisks.has(risk) ? selRisks.delete(risk) : selRisks.add(risk); draw(); });
      return b;
    }));
    $("flagFilter").replaceChildren(...J.flags.map((f) => {
      const b = el("button", { type: "button", class: "chip", "aria-pressed": String(selFlags.has(f)), title: f, text: lbl("flag", f) });
      b.addEventListener("click", () => { selFlags.has(f) ? selFlags.delete(f) : selFlags.add(f); draw(); });
      return b;
    }));
    const db = J.mode !== "file";
    const rows = visible();
    $("jEmpty").hidden = rows.length > 0;
    $("jBody").replaceChildren(...rows.map((r) => {
      const quote = el("td", { class: "quote" });
      if (r.snippet) quote.append(markedText(r.snippet, r.mark ? [r.mark] : []));
      const date = db ? el("td", { class: "mono" }, r.received || "—", r.date ? el("span", { class: "lid", text: r.date }) : null)
        : el("td", { class: "mono", text: r.date || "—" });
      const tr = el("tr", { class: "r-" + r.risk },
        el("td", {}, el("span", { class: "badge", text: lbl("risk", r.risk) })),
        el("td", {}, r.complex_id
          ? el("a", { href: "/complex/" + encodeURIComponent(r.complex_id), text: r.complex_label || r.complex_id })
          : (r.match_status === "not_found" ? lbl("match", "not_found") : "—"),
          r.check_id ? el("a", { class: "lid", href: "/case/" + r.check_id, text: `${t("case_no")} ${r.check_id} · ${r.listing_id}` })
            : el("span", { class: "lid", text: r.listing_id + (r.complex_id ? " · " + r.complex_id : "") })),
        el("td", {}, el("ul", { class: "chips" }, ...r.flags.map((f) => el("li", { class: "chip", title: f, text: lbl("flag", f) })))),
        quote,
        el("td", { class: "mono", text: r.source_ref || "—" }),
        date,
        db ? el("td", {}, el("a", { class: "btn small", href: `/cert/listing/${r.check_id}?lang=${LANG}`, target: "_blank", rel: "noopener", text: "PDF" })) : null);
      return tr;
    }));
    document.querySelectorAll("#jBody mark").forEach((m) => m.classList.add("on"));
  }

  function drawMap() {
    const box = $("map");
    if (!J.points.length || typeof L === "undefined" || $("jView").hidden) { box.hidden = true; return; }
    box.hidden = false;
    if (!map) {
      map = L.map(box, { scrollWheelZoom: false });
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      }).addTo(map);
    }
    if (layer) layer.remove();
    layer = L.featureGroup(J.points.map((p) => {
      const tip = el("div", {}, el("b", { text: p.label || p.complex_id }), el("br"),
        ...Object.entries(p.counts).map(([k, v]) => el("div", { text: `${lbl("risk", k)}: ${v}` })));
      return L.circleMarker([p.lat, p.lon], { radius: 9, color: RISK_HEX[p.risk], weight: 3, fillOpacity: 0.55 }).bindPopup(tip);
    })).addTo(map);
    map.fitBounds(layer.getBounds().pad(0.3), { maxZoom: 15 });
    setTimeout(() => map.invalidateSize(), 50);
  }

  $("xlsx").addEventListener("click", async () => {
    if (!J) return;
    let r;
    const sel = `flags=${encodeURIComponent([...selFlags].join(","))}&risks=${encodeURIComponent([...selRisks].join(","))}`;
    if (J.mode === "file") {
      const fd = files();
      fd.append("flags", [...selFlags].join(","));
      fd.append("risks", [...selRisks].join(","));
      r = await fetch("/api/journal.xlsx", { method: "POST", body: fd });
    } else r = await fetch(`/api/radar.xlsx?${query()}&${sel}`);
    if (!r.ok) { setStatus(t("st_err") + r.status, true); return; }
    const url = URL.createObjectURL(await r.blob());
    const a = el("a", { href: url, download: J.mode === "file" ? "journal.xlsx" : "radar.xlsx" });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  });

  // ---------------------------------------------------------------------------------------- developers (BIN, 7 days)
  async function loadDevs() {
    setStatus(t("st_loading"));
    try {
      const r = await fetch("/api/radar/developers?days=7");
      D = await r.json();
      if (!r.ok) throw new Error(D.detail || r.status);
      setStatus("");
      drawDevs();
    } catch (err) { setStatus(t("st_err") + err, true); }
  }

  function drawDevs() {
    $("devTotal").textContent = String(D.total);
    $("devBody").replaceChildren(...(D.rows.length ? D.rows.map((d) => el("tr", { class: d.risks.red ? "r-red" : d.risks.yellow ? "r-yellow" : "" },
      el("td", {}, el("a", { href: "/developer/" + d.bin, text: d.names.join(" / ") || d.bin }), el("span", { class: "lid", text: "БИН " + d.bin })),
      el("td", { class: "mono", text: String(d.total) }),
      el("td", {}, el("ul", { class: "mini-counts" }, ...RISK_ORDER.filter((k) => d.risks[k]).map((k) =>
        el("li", { class: "r-" + k }, el("b", { text: String(d.risks[k]) }), " " + lbl("risk", k))))),
      el("td", {}, el("ul", { class: "chips" }, ...d.flags.slice(0, 4).map(([f, n]) => el("li", { class: "chip", title: f, text: `${lbl("flag", f)} · ${n}` })))),
      el("td", {}, el("a", { class: "btn small", href: `/cert/developer/${d.bin}?lang=${LANG}`, target: "_blank", rel: "noopener", text: "PDF" }))))
      : [el("tr", {}, el("td", { colspan: "5", class: "hint", text: t("devs_none") }))]));
    $("devNoBin").textContent = D.no_bin ? `${t("devs_nobin")}: ${D.no_bin}` : "";
  }

  document.addEventListener("langchange", () => {
    if (tab === "devs" && D) drawDevs();
    else if (J && !$("jView").hidden) { setStatus(J.rows.length ? `${J.rows.length} ${t("st_rows")}` : ""); draw(); drawMap(); }
  });

  let first = "today";
  try { first = sessionStorage.getItem("adal_journal_tab") || "today"; } catch (e) { /* ignore */ }
  setTab(["today", "devs", "all", "file"].includes(first) ? first : "today");
})();
