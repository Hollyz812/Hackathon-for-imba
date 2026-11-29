// §17.4 contract check page: type + quote, found / missing requisites, registry comparison, questions.
(() => {
  const form = document.getElementById("contractForm");
  const textEl = document.getElementById("text");
  const fileEl = document.getElementById("file");
  const drop = document.getElementById("drop");
  const preview = document.getElementById("preview");
  const fileName = document.getElementById("fileName");
  const clearBtn = document.getElementById("clearFile");
  const status = document.getElementById("status");
  const submitBtn = document.getElementById("submitBtn");
  let file = null, fileUrl = null, last = null;

  const L = () => (LANG === "kk" ? 1 : 0);
  const pair = (v) => (v ? v[L()] : "—");
  const fmtDate = (iso) => (iso ? iso.split("-").reverse().join(".") : "—");
  function setStatus(msg, err) { status.textContent = msg || ""; status.classList.toggle("err", !!err); }

  function okFile(f) { return f && ((f.type || "").startsWith("image/") || f.type === "application/pdf" || /\.pdf$/i.test(f.name || "")); }
  function setFile(f) {
    if (fileUrl) URL.revokeObjectURL(fileUrl);
    file = okFile(f) ? f : null;
    const isImg = file && (file.type || "").startsWith("image/");
    fileUrl = isImg ? URL.createObjectURL(file) : null;
    preview.hidden = !isImg; clearBtn.hidden = !file;
    fileName.hidden = !file || isImg; fileName.textContent = file && !isImg ? "📄 " + file.name : "";
    drop.classList.toggle("has-file", !!file);
    if (isImg) preview.src = fileUrl; else preview.removeAttribute("src");
  }

  drop.addEventListener("click", (e) => { if (e.target !== clearBtn) fileEl.click(); });
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileEl.click(); } });
  fileEl.addEventListener("change", () => setFile(fileEl.files[0]));
  clearBtn.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); fileEl.value = ""; setFile(null); });
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) setFile(f); });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!file && !textEl.value.trim()) { setStatus(t("st_need"), true); return; }
    const fd = new FormData(form);
    fd.delete("file");
    if (file) fd.append("file", file, file.name || "contract");
    submitBtn.disabled = true;
    setStatus(file ? t("st_pdf") : t("st_checking"));
    try {
      const r = await fetch("/api/contract", { method: "POST", body: fd });
      const data = await r.json().catch(() => ({}));
      if (r.status === 503) { setStatus(t("st_ocr_off"), true); return; }
      if (!r.ok) { setStatus(t("st_err") + (data.detail || r.status), true); return; }
      if (data.garbage) {
        textEl.value = data.text || ""; fileEl.value = ""; setFile(null);
        setStatus(t("st_garbage"), true); textEl.focus(); return;
      }
      setStatus("");
      last = data;
      show(data, true);
    } catch (err) {
      setStatus(t("st_err") + err, true);
    } finally {
      submitBtn.disabled = false;
    }
  });

  function quoteOf(c, kind) { const q = (c.quotes || []).find((x) => x.kind === kind); return q ? q.quote : null; }

  function show(data, replay) {
    const c = data.check, lab = data.labels;
    const caseEl = document.getElementById("case");
    caseEl.hidden = false;
    document.getElementById("caseDate").textContent = c.contract_date ? fmtDate(c.contract_date) : "—";
    document.getElementById("ctype").textContent = pair(lab.type[c.contract_type]);
    const by = { title: "c_by_title", body: "c_by_body", llm: "c_by_llm" }[c.type_source];
    const tq = document.getElementById("ctypeQuote");
    tq.replaceChildren();
    if (c.type_quote) tq.append(t(by) + ": ", el("mark", { class: "hl on", text: c.type_quote.replace(/\s+/g, " ") }));

    const stamp = document.getElementById("stamp");
    const st = lab.stamp[c.contract_type] || lab.stamp.unknown;
    stamp.querySelector(".s1").textContent = st[L()];
    stamp.querySelector(".s2").textContent = st[1 - L()];
    stamp.querySelector(".s3").textContent = data.note || "";
    if (replay) { stamp.classList.remove("go"); void stamp.offsetWidth; stamp.classList.add("go"); }

    // original: text with marks, or the rendered pages (markers + stamp drawn server-side)
    const ot = document.getElementById("origText"), pg = document.getElementById("pages");
    if (data.source === "text") {
      pg.hidden = true; ot.hidden = false;
      ot.replaceChildren(markedText(data.text, data.spans));
      if (replay) animateMarks(document.querySelector(".original")); else ot.querySelectorAll("mark").forEach((m) => m.classList.add("on"));
    } else {
      ot.hidden = true; pg.hidden = false;
      pg.replaceChildren(...data.pages.map((src, i) => el("figure", {},
        el("img", { src, alt: `${i + 1} ${t("c_pages")}`, loading: "lazy" }),
        el("figcaption", { class: "mono small", text: `${i + 1} / ${data.page_count} ${t("c_pages")}` }))));
    }

    // found requisites, each with its quote
    const found = document.getElementById("found");
    const rows = [];
    const add = (k, v, q) => { rows.push(el("dt", { text: pair(lab.req[k]) }), el("dd", {}, v, q && q !== v ? el("div", { class: "q small", text: "«" + q.replace(/\s+/g, " ") + "»" }) : null)); };
    if (c.developer_name) add("developer_name", c.developer_name, null);
    if (c.developer_bin) add("developer_bin", c.developer_bin, quoteOf(c, "bin"));
    if (c.contract_date) add("contract_date", fmtDate(c.contract_date), quoteOf(c, "date"));
    if ((c.found || []).includes("object")) add("object", c.registry ? c.registry.label : "✓", null);
    (c.basis_refs_found || []).forEach((r) => add("basis_ref", [pair(lab.basis[r.kind]), r.number && "№ " + r.number, r.date && fmtDate(r.date)].filter(Boolean).join(" · "), r.quote));
    found.replaceChildren(...(rows.length ? rows : [el("dd", { text: "—" })]));

    const miss = document.getElementById("missing");
    miss.replaceChildren(...((c.missing || []).length ? c.missing.map((k) => el("li", { text: "✕ " + pair(lab.req[k]) }))
      : [el("li", { class: "none", text: "—" })]));

    // registry on the contract date
    const reg = document.getElementById("registry");
    reg.replaceChildren();
    if (!c.registry) reg.append(el("p", { class: "muted", text: t("c_reg_none") }));
    else {
      const r = c.registry;
      const head = el("p", {}, el("a", { href: "/complex/" + encodeURIComponent(r.complex_id), text: r.label }),
        ` · ${t("c_reg_on")} ${fmtDate(r.on_date)}`);
      reg.append(head);
      if (!r.active) reg.append(el("p", { class: "muted", text: t("c_reg_inactive") }));
      else {
        const dl = el("dl", { class: "req" });
        [[t("c_status"), pair(lab.status[r.construction_status])],
         [t("c_basis"), pair(lab.basis[r.basis_status]) + (r.document_ref ? " · " + r.document_ref : "")],
         [t("f_developer"), [r.developer, r.developer_bin].filter(Boolean).join(" · ") || "—"],
         [t("c_source"), [r.source_ref, r.valid_from && fmtDate(r.valid_from)].filter(Boolean).join(" · ") || "—"]]
          .forEach(([k, v]) => dl.append(el("dt", { text: k }), el("dd", { text: v })));
        reg.append(dl);
      }
      if ((c.registry_checks || []).length) {
        const fl = { developer_bin: "f_developer_bin", developer: "f_developer", basis: "f_basis" };
        const tb = el("table", { class: "cmp" }, el("thead", {}, el("tr", {},
          el("th", { text: t("c_th_field") }), el("th", { text: t("c_th_contract") }), el("th", { text: t("c_th_registry") }), el("th", { text: "" }))));
        const body = el("tbody");
        // basis values are "<code> <number> <date>"; show the code as a label
        const val = (x, v) => (!v ? "—" : x.field !== "basis" ? v : v.split("; ").map((part) => {
          const [k, ...rest] = part.split(" ");
          return [lab.basis[k] ? pair(lab.basis[k]) : k, ...rest.map((r) => (/^\d{4}-\d{2}-\d{2}$/.test(r) ? fmtDate(r) : r))].join(" ");
        }).join("; "));
        c.registry_checks.forEach((x) => body.append(el("tr", { class: x.same === false ? "diff" : x.same ? "same" : "" },
          el("td", { text: t(fl[x.field]) }), el("td", { class: "mono", text: val(x, x.contract) }),
          el("td", { class: "mono", text: val(x, x.registry) }),
          el("td", { text: x.same === true ? "✓ " + t("c_same") : x.same === false ? "✕ " + t("c_diff") : t("c_na") }))));
        tb.append(body);
        reg.append(el("h4", { text: t("c_cmp") }), tb);
      }
    }

    const qs = LANG === "kk" ? c.questions_kk : c.questions_ru;
    document.getElementById("questions").replaceChildren(...qs.map((q) => el("li", { text: q })));
    const dlBtn = document.getElementById("download");
    if (data.pages && data.pages.length) { dlBtn.hidden = false; dlBtn.href = data.pages[0]; } else dlBtn.hidden = true;
    if (replay) caseEl.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  document.getElementById("copyQ").addEventListener("click", async (e) => {
    if (!last) return;
    const qs = LANG === "kk" ? last.check.questions_kk : last.check.questions_ru;
    const txt = qs.map((q, i) => `${i + 1}. ${q}`).join("\n");
    try { await navigator.clipboard.writeText(txt); e.target.textContent = t("copied"); setTimeout(applyI18n, 1500); }
    catch (err) { window.prompt("", txt); }
  });

  document.addEventListener("langchange", () => { if (last) show(last, false); });
  const d = document.getElementById("date");
  if (d && !d.value) d.value = new Date().toISOString().slice(0, 10);
})();
