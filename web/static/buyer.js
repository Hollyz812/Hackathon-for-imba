(() => {
  const form = document.getElementById("checkForm");
  const textEl = document.getElementById("text");
  const fileEl = document.getElementById("file");
  const drop = document.getElementById("drop");
  const preview = document.getElementById("preview");
  const clearBtn = document.getElementById("clearFile");
  const status = document.getElementById("status");
  const submitBtn = document.getElementById("submitBtn");
  let file = null, fileUrl = null, last = null, timers = [];
  const STEP_MS = 350;
  const CASE_PAGE = !!document.getElementById("caseData");

  function setStatus(msg, err) { status.textContent = msg || ""; status.classList.toggle("err", !!err); }

  function setFile(f) {
    if (fileUrl) URL.revokeObjectURL(fileUrl);
    file = f && f.type && f.type.startsWith("image/") ? f : null;
    fileUrl = file ? URL.createObjectURL(file) : null;
    preview.hidden = !file; clearBtn.hidden = !file;
    drop.classList.toggle("has-file", !!file);
    if (file) preview.src = fileUrl; else preview.removeAttribute("src");
  }

  if (form) {
    drop.addEventListener("click", (e) => { if (e.target !== clearBtn) fileEl.click(); });
    drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileEl.click(); } });
    fileEl.addEventListener("change", () => setFile(fileEl.files[0]));
    clearBtn.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); fileEl.value = ""; setFile(null); });
    ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) setFile(f); });
    document.addEventListener("paste", (e) => {
      const it = [...(e.clipboardData || {}).items || []].find((i) => i.type.startsWith("image/"));
      if (it) { e.preventDefault(); setFile(it.getAsFile()); }
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!file && !textEl.value.trim()) { setStatus(t("st_need"), true); return; }
      const fd = new FormData(form);
      fd.delete("file");
      if (file) fd.append("file", file, file.name || "screenshot.png");
      submitBtn.disabled = true;
      setStatus(file ? t("st_ocr") : t("st_checking"));
      try {
        const r = await fetch("/api/check", { method: "POST", body: fd });
        const data = await r.json().catch(() => ({}));
        if (r.status === 503) { setStatus(t("st_ocr_off"), true); return; }
        if (!r.ok) { setStatus(t("st_err") + (data.detail || r.status), true); return; }
        if (data.garbage) {
          textEl.value = data.text || "";
          fileEl.value = ""; setFile(null);
          setStatus(t("st_garbage"), true);
          textEl.focus();
          return;
        }
        setStatus("");
        last = { data, imgUrl: file ? fileUrl : null };
        show(last);
      } catch (err) {
        setStatus(t("st_err") + err, true);
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  function evidenceItem(e) {
    const flag = lbl("flag", e.flag);
    if (e.type === "text") return el("li", {}, el("span", { class: "q", text: "«" + e.quote + "»" }), " — " + flag);
    if (e.type === "registry") return el("li", { text: `${flag}: ${e.source_ref || "—"} · ${e.field} = ${e.value} (${e.complex_id})` });
    if (e.type === "lookup") {
      const keys = Object.entries(e.keys || {}).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join("/") : v}`).join(", ");
      return el("li", { text: `${flag}: ${keys || "—"} → ${e.match_status}` });
    }
    if (e.type === "calculation") {
      const f = (x) => Number(x).toLocaleString("ru-RU");
      return el("li", { text: `${flag}: ${f(e.price_kzt)} ₸ / ${e.area_m2} м² = ${f(e.price_per_m2)} ₸/м² < 0,75 × ${f(e.median_kzt_m2)} (${e.district_id}, ${e.month})` });
    }
    return el("li", { text: JSON.stringify(e) });
  }

  function show({ data, imgUrl }, replay = true) {
    const p = data.prediction, L = LANG === "kk" ? "kk" : "ru";
    const caseEl = document.getElementById("case");
    caseEl.hidden = false;
    document.getElementById("caseNo").textContent = data.check_id || (p.listing_id === "check" ? "" : p.listing_id) ||
      Math.abs([...data.text].reduce((h, c) => (h * 31 + c.charCodeAt(0)) | 0, 7)).toString(36).toUpperCase().slice(0, 6);
    document.getElementById("caseDate").textContent = data.date ? data.date.split("-").reverse().join(".") : "";
    document.getElementById("verdict").textContent = data.verdict[L];
    document.getElementById("head").textContent = data.advice[L].head;

    const stamp = document.getElementById("stamp");
    stamp.className = "stamp r-" + p.risk;
    const [s1, s2] = LABELS.stamp[p.risk] || ["", ""];
    stamp.querySelector(".s1").textContent = L === "kk" ? s2 : s1;
    stamp.querySelector(".s2").textContent = L === "kk" ? s1 : s2;
    stamp.querySelector(".s3").textContent = data.note || "";
    timers.forEach(clearTimeout); timers = [];
    const vbox = document.getElementById("verdictBox");
    const steps = renderTrace(data, p);
    const finish = () => {
      vbox.classList.remove("wait");
      stamp.classList.remove("wait"); void stamp.offsetWidth; stamp.classList.add("go");
      animateMarks(document.querySelector(".original"));
    };
    if (replay) {
      vbox.classList.add("wait"); stamp.classList.add("wait");
      steps.forEach((li, i) => timers.push(setTimeout(() => li.classList.add("on"), i * STEP_MS)));
      timers.push(setTimeout(finish, steps.length * STEP_MS + 100));
    } else {
      steps.forEach((li) => li.classList.add("on"));
      vbox.classList.remove("wait"); stamp.classList.remove("wait");
    }

    const ot = document.getElementById("origText"), oi = document.getElementById("origImg");
    if (data.source === "image" && imgUrl) {
      ot.hidden = true; oi.hidden = false;
      document.getElementById("origImgEl").src = imgUrl;
      const marks = oi.querySelector(".marks");
      marks.replaceChildren(...data.boxes.map(([x, y, w, h]) =>
        el("i", { style: `left:${x}%;top:${y}%;width:${w}%;height:${h}%` })));
      if (!replay) marks.querySelectorAll("i").forEach((m) => m.classList.add("on"));
    } else {
      oi.hidden = true; ot.hidden = false;
      ot.replaceChildren(markedText(data.text, data.spans));
      if (!replay) ot.querySelectorAll("mark").forEach((m) => m.classList.add("on"));
    }

    const req = document.getElementById("req");
    const conf = p.match_status === "matched" ? ` · ${Number(p.match_confidence).toFixed(2)}` : "";
    const rows = [
      [t("r_obj"), data.complex_label || "—"], [t("r_cid"), p.complex_id || "—"],
      [t("r_match"), lbl("match", p.match_status) + conf], [t("r_scope"), lbl("scope", p.construction_scope)],
      [t("r_price"), lbl("price", p.price_kind)], [t("r_date"), document.getElementById("caseDate").textContent],
      [t("r_record"), data.note || "—"],
    ];
    req.replaceChildren(...rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })]));
    if (p.complex_id) {  // §17.2: link to the house passport
      req.querySelector("dd").replaceChildren(el("a", { href: "/complex/" + encodeURIComponent(p.complex_id), text: data.complex_label || p.complex_id }));
    }

    const flags = document.getElementById("flags");
    flags.replaceChildren(...(p.flags.length ? p.flags.map((f) => el("li", {
      class: "chip " + (SCHEME_FLAGS.includes(f) || f === "no_permit" ? "scheme" : f === "completed" ? "info" : "reg"),
      text: lbl("flag", f), title: f,
    })) : [el("li", { class: "none", text: t("no_flags") })]));

    renderLaw(data, p);

    const ev = document.getElementById("evidence");
    ev.replaceChildren(...(p.evidence.length ? p.evidence.map((e, i) => { const li = evidenceItem(e); li.id = "ev-" + i; return li; })
      : [el("li", { text: t("no_evidence") })]));

    document.getElementById("questions").replaceChildren(...data.advice[L].questions.map((q) => el("li", { text: q })));
    const dl = document.getElementById("download");
    if (data.card) { dl.hidden = false; dl.href = data.card; } else dl.hidden = true;
    const fo = document.getElementById("follow");   // §17.5: deep link into the bot (hidden without TELEGRAM_BOT_USERNAME)
    if (data.follow_url) { fo.hidden = false; fo.href = data.follow_url; } else fo.hidden = true;
    // §17.7: the stored check has its own page and certificate
    const cl = document.getElementById("caseLink"), ce = document.getElementById("certLink");
    cl.hidden = !data.check_id || CASE_PAGE; ce.hidden = !data.check_id;
    if (data.check_id) { cl.href = "/case/" + data.check_id; ce.href = `/cert/listing/${data.check_id}?lang=${LANG}`; }
    document.getElementById("traceNote").hidden = data.trace_status !== "absent";
    if (replay && !CASE_PAGE) caseEl.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // §17.3: «Почему это важно» + article link, only for what the team has filled in adal/law.py
  function renderLaw(data, p) {
    const L = LANG === "kk" ? "kk" : "ru";
    const ul = document.getElementById("law");
    const items = p.flags.filter((f) => data.law && data.law[f]).map((f) => {
      const e = data.law[f];
      const li = el("li", {}, el("b", { text: lbl("flag", f) }));
      const expl = e["explanation_" + L] || e.explanation_ru;
      if (expl) li.append(el("p", {}, el("span", { class: "why", text: t("why") + " " }), expl));
      if (e.articles || e.source_url) {
        const law = e["law_" + L] || e.law_ru || "";
        const label = [(e.articles || []).join(", "), law].filter(Boolean).join(" — ") || t("law_link");
        li.append(el("p", { class: "mono small" }, e.source_url
          ? el("a", { href: e.source_url, target: "_blank", rel: "noopener", text: label }) : label));
      }
      return li;
    });
    ul.replaceChildren(...items);
    ul.hidden = items.length === 0;
  }

  // §17.1: one line per check step; quotes inside titles are marked
  function renderTrace(data, p) {
    const L = LANG === "kk" ? "kk" : "ru";
    const ol = document.getElementById("trace");
    const items = (data.trace || []).map((s) => {
      const title = s["title_" + L] || s.title_ru;
      const q = s.detail && s.detail.quote;
      const i = q ? title.indexOf(q) : -1;
      const tt = el("span", { class: "tt" }, i >= 0 ? markedText(title, [[i, i + q.length]]) : title);
      if (s.evidence_ref != null) tt.append(el("a", { class: "evref", href: "#ev-" + s.evidence_ref, text: `${t("ev_short")} ${s.evidence_ref + 1}` }));
      return el("li", { class: "k-" + s.kind + (s.kind === "verdict" ? " r-" + p.risk : "") },
        el("span", { class: "tk", text: lbl("kind", s.kind) }), tt);
    });
    ol.replaceChildren(...items);
    return items;
  }

  document.getElementById("copyQ").addEventListener("click", async (e) => {
    if (!last) return;
    const L = LANG === "kk" ? "kk" : "ru";
    const txt = last.data.advice[L].questions.map((q, i) => `${i + 1}. ${q}`).join("\n");
    try { await navigator.clipboard.writeText(txt); e.target.textContent = t("copied"); setTimeout(applyI18n, 1500); }
    catch (err) { window.prompt("", txt); }
  });

  document.addEventListener("langchange", () => { if (last) show(last, false); });

  const d = document.getElementById("date");
  if (d && !d.value) d.value = new Date().toISOString().slice(0, 10);

  // §17.7 /case/{id}: the payload is embedded in the page
  if (CASE_PAGE) {
    try { last = { data: JSON.parse(document.getElementById("caseData").textContent), imgUrl: null }; show(last); }
    catch (err) { console.error(err); }
  }
})();
