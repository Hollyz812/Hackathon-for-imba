(() => {
  const RISK_ORDER = ["red", "yellow", "insufficient_data", "green", "not_applicable"];
  const RISK_HEX = { red: "#C8102E", yellow: "#D98E04", green: "#1F7A4D", insufficient_data: "#1D4E89", not_applicable: "#7A7A7A" };
  const form = document.getElementById("jForm");
  const status = document.getElementById("jStatus");
  let J = null, selFlags = new Set(), selRisks = new Set(), map = null, layer = null;

  function setStatus(msg, err) { status.textContent = msg || ""; status.classList.toggle("err", !!err); }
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
      J = data; selFlags = new Set(); selRisks = new Set();
      setStatus(`${J.rows.length} ${t("st_rows")}`);
      document.getElementById("jView").hidden = false;
      draw();
      drawMap();
    } catch (err) { setStatus(t("st_err") + err, true); }
  });

  function visible() {
    return J.rows.filter((r) => (!selFlags.size || r.flags.some((f) => selFlags.has(f))) &&
                                (!selRisks.size || selRisks.has(r.risk)));
  }

  function draw() {
    const counters = document.getElementById("counters");
    counters.replaceChildren(...RISK_ORDER.map((risk) => {
      const b = el("button", { type: "button", class: "counter r-" + risk, "aria-pressed": String(selRisks.has(risk)) },
        el("b", { text: String(J.counts[risk] || 0) }), el("span", { text: lbl("risk", risk) }));
      b.addEventListener("click", () => { selRisks.has(risk) ? selRisks.delete(risk) : selRisks.add(risk); draw(); });
      return b;
    }));

    const ff = document.getElementById("flagFilter");
    ff.replaceChildren(...J.flags.map((f) => {
      const b = el("button", { type: "button", class: "chip", "aria-pressed": String(selFlags.has(f)), title: f, text: lbl("flag", f) });
      b.addEventListener("click", () => { selFlags.has(f) ? selFlags.delete(f) : selFlags.add(f); draw(); });
      return b;
    }));

    const rows = visible();
    document.getElementById("jEmpty").hidden = rows.length > 0;
    document.getElementById("jBody").replaceChildren(...rows.map((r) => {
      const quote = el("td", { class: "quote" });
      if (r.snippet) quote.append(markedText(r.snippet, r.mark ? [r.mark] : []));
      const tr = el("tr", { class: "r-" + r.risk },
        el("td", {}, el("span", { class: "badge", text: lbl("risk", r.risk) })),
        el("td", {}, r.complex_id
          ? el("a", { href: "/complex/" + encodeURIComponent(r.complex_id), text: r.complex_label || r.complex_id })
          : (r.match_status === "not_found" ? lbl("match", "not_found") : "—"),
          el("span", { class: "lid", text: r.listing_id + (r.complex_id ? " · " + r.complex_id : "") })),
        el("td", {}, el("ul", { class: "chips" }, ...r.flags.map((f) => el("li", { class: "chip", title: f, text: lbl("flag", f) })))),
        quote,
        el("td", { class: "mono", text: r.source_ref || "—" }),
        el("td", { class: "mono", text: r.date || "—" }));
      return tr;
    }));
    document.querySelectorAll("#jBody mark").forEach((m) => m.classList.add("on"));
  }

  function drawMap() {
    const box = document.getElementById("map");
    if (!J.points.length || typeof L === "undefined") { box.hidden = true; return; }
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

  document.getElementById("xlsx").addEventListener("click", async () => {
    if (!J) return;
    const fd = files();
    fd.append("flags", [...selFlags].join(","));
    fd.append("risks", [...selRisks].join(","));
    const r = await fetch("/api/journal.xlsx", { method: "POST", body: fd });
    if (!r.ok) { setStatus(t("st_err") + r.status, true); return; }
    const url = URL.createObjectURL(await r.blob());
    const a = el("a", { href: url, download: "journal.xlsx" });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  });

  document.addEventListener("langchange", () => {
    if (J) { setStatus(`${J.rows.length} ${t("st_rows")}`); draw(); drawMap(); }
  });
})();
