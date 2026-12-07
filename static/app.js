"use strict";
const $ = (s, r = document) => r.querySelector(s), app = $("#app"), tip = $("#tip"), drawer = $("#drawer");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pct = x => (x > 0 ? "+" : "") + Math.round(x * 100) + "%";
const api = async (u, o) => { const r = await fetch(u, o); const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "The server did not accept that. Check the fields and try again."); return j; };
const QUAD = { whitespace: ["Whitespace", "#f2a600"], crowded: ["Highly crowded", "#0f4a96"], niche: ["Niche", "#7d8b9b"], cooling: ["Less crowded", "#519ced"] };
let RUN, A, rid, filtered = false, quadDim = "technologies", timer;

/* ---------- landing ---------- */
function plat() {
  let s = "", seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const ramp = ["#e3effb", "#b6d5f8", "#84b9f3", "#519ced", "#2370cd", "#0f4a96"];
  for (let y = 0; y < 9; y++) for (let x = 0; x < 8; x++) {
    const open = (x === 4 && y === 3) || (x === 5 && y === 6) || (x === 2 && y === 5), d = Math.hypot(x - 4, y - 4);
    const k = Math.max(0, Math.min(5, Math.round(5.2 - d * 1.05 + (rnd() - .5) * 2.6)));
    s += open ? `<rect x="${x * 100 + 7}" y="${y * 100 + 7}" width="86" height="86" fill="url(#h)" stroke="#f2a600" stroke-width="8"/>` : `<rect x="${x * 100 + 2}" y="${y * 100 + 2}" width="96" height="96" fill="${ramp[k]}"/>`;
  }
  return `<svg viewBox="0 0 800 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><defs><pattern id="h" width="14" height="14" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="14" height="14" fill="#fff5d9"/><rect width="4" height="14" fill="#f2a600" opacity=".45"/></pattern></defs>${s}</svg>`;
}
async function landing(error) {
  clearTimeout(timer); document.title = "Patent Whitespace Dashboard";
  const st = await api("/api/status").catch(() => ({ max: 150 })), open = st.epo || st.ai_available;
  app.innerHTML = `<div class="land"><main><h1>Find the gaps in any patent field</h1>
  <p class="lead">Enter a technology or a list of patents. You get maps of what is crowded, what is open, and what to test first.</p>
  <div id="err" class="err" role="alert" ${error ? "" : "hidden"}>${esc(error)}</div>
  <form id="f"><div class="tabs" role="tablist"><button type="button" role="tab" data-t="tech" aria-selected="true">Technology</button><button type="button" role="tab" data-t="nums" aria-selected="false">Publication numbers</button></div>
  <div data-p="tech"><div class="field"><label for="topic">Technology</label><input type="text" id="topic" maxlength="200" placeholder="Sulfide solid-state battery" autocomplete="off"></div>
  ${st.epo ? "" : `<div class="field"><b>${open ? "For a stronger set, load real search results (optional)" : "Get the patents for it"}</b><ol><li><a id="gp" href="https://patents.google.com/" target="_blank" rel="noopener">Open this search on Google Patents</a></li><li>Choose Download, then CSV (sign in to Google if it asks)</li><li><button type="button" class="link" data-up="seeds">Load the CSV here</button></li></ol></div>`}
  <div class="field"><label for="seeds">${open ? "Starting patents (optional)" : "Or type 3 to 5 patents you know"}</label><textarea id="seeds" style="min-height:${open ? 46 : 72}px" placeholder="US11271246B2, US12113210B2"></textarea><p class="small"><span data-msg="seeds" role="status"></span> With fewer than 20 patents, the set grows from their citations and similar documents.</p></div></div>
  <div data-p="nums" hidden><div class="field"><label for="nums">Publication numbers</label><textarea id="nums" placeholder="One per line, or separated by commas"></textarea><p class="small">Up to ${st.max}. Or <button type="button" class="link" data-up="nums">load an Excel or CSV file</button>. <span data-msg="nums" role="status"></span></p><input type="file" id="file" accept=".xlsx,.xlsm,.csv,.txt" hidden></div>
  <div class="field"><label class="check"><input type="checkbox" id="grow"><span>Add related patents until the set reaches the size below</span></label></div></div>
  <div class="row field"><div><label for="size">Set size</label><select id="size"><option>40</option><option selected>80</option><option>150</option></select></div><div><label for="years">Go back</label><select id="years"><option value="7">7 years</option><option value="10" selected>10 years</option><option value="15">15 years</option></select></div></div>
  ${st.code ? `<div class="field"><label for="code">Access code</label><input type="password" id="code" autocomplete="off"></div>` : ""}
  <button class="btn" id="go">Build the whitespace map</button>
  <p class="small" style="margin-top:12px">${st.ai_available ? `${esc(st.ai)} reads each patent and writes the insights. A run takes a few minutes.` : "No AI is available right now, so tagging and insights use the simpler rule-based engine."}</p></form></main><div class="plat">${plat()}</div></div>`;
  let tab = "tech";
  app.querySelectorAll("[data-t]").forEach(b => b.onclick = () => { tab = b.dataset.t; app.querySelectorAll("[data-t]").forEach(x => x.setAttribute("aria-selected", x === b)); app.querySelectorAll("[data-p]").forEach(p => p.hidden = p.dataset.p !== tab); });
  let into = "nums"; const say = t => $(`[data-msg=${into}]`).textContent = t;
  app.querySelectorAll("[data-up]").forEach(b => b.onclick = () => { into = b.dataset.up; $("#file").value = ""; $("#file").click(); });
  $("#file").onchange = async e => { const fd = new FormData(); if (!e.target.files[0]) return; fd.append("file", e.target.files[0]); try { const d = await api("/api/numbers", { method: "POST", body: fd }); $("#" + into).value = d.numbers.join("\n"); say(d.found > d.numbers.length ? `${d.found} patents found. An even spread of ${d.numbers.length} was taken.` : `${d.numbers.length} patents loaded.`); } catch (x) { say(x.message); } };
  const link = () => { const g = $("#gp"), t = $("#topic").value.trim(); if (g) g.href = "https://patents.google.com/" + (t ? `?q=(${encodeURIComponent(t)})&country=US,EP,WO&language=ENGLISH&after=filing:${new Date().getFullYear() - +$("#years").value}0101` : ""); };
  $("#topic").oninput = $("#years").onchange = link;
  $("#f").onsubmit = async e => {
    e.preventDefault(); $("#go").disabled = true; $("#err").hidden = true;
    const t = tab === "tech", numbers = t ? $("#seeds").value : $("#nums").value;
    try {
      const d = await api("/api/runs", { method: "POST", headers: { "content-type": "application/json", "x-access-code": $("#code")?.value || "" }, body: JSON.stringify({ topic: t ? $("#topic").value : "", numbers, grow: t ? numbers.trim().split(/[\n;]+|,(?!\d{3}\b)/).filter(x => x.trim()).length < 20 && !!numbers.trim() : $("#grow").checked, size: +$("#size").value, years: +$("#years").value }) });
      location.hash = d.id;
    } catch (x) { $("#err").textContent = x.message; $("#err").hidden = false; $("#go").disabled = false; }
  };
}
async function follow(id) {
  if (id !== location.hash.slice(1)) return;
  let p; try { p = await api(`/api/runs/${id}/progress`); } catch (x) { if (x instanceof TypeError) { timer = setTimeout(() => follow(id), 4000); return; } history.replaceState(null, "", "/"); return landing(x.message); }
  if (p.state === "failed") { history.replaceState(null, "", "/"); return landing(p.message); }
  if (p.state === "done") { RUN = await api(`/api/runs/${id}`); A = RUN.analysis; rid = id; filtered = false; return dash(); }
  if (!$("#pm")) app.innerHTML = `<div class="land"><main><h1>Building your map</h1><div class="bar" role="progressbar" aria-label="Progress"><i id="pb"></i></div><p id="pm" aria-live="polite"></p><p class="small">You can leave this page open. The link in your address bar returns to this run.</p></main><div class="plat">${plat()}</div></div>`;
  $("#pb").style.width = p.progress + "%"; $("#pm").textContent = p.message;
  timer = setTimeout(() => follow(id), 1500);
}

/* ---------- charts ---------- */
function heat(key, m, o = {}) {
  if (!m.rows.length || !m.cols.length) return `<p>${o.empty || "There is no data for this map."}</p>`;
  const top = Math.max(1, ...m.cells.flatMap((r, i) => r.map((c, j) => m.sym && i === j ? 0 : c.length)));
  return `<div class="scroll"><table class="heat"><thead><tr><td></td>${m.cols.map(c => `<th scope="col">${esc(c)}</th>`).join("")}</tr></thead><tbody>${m.rows.map((r, i) => `<tr><th scope="row">${esc(r)}</th>${m.cells[i].map((c, j) => {
    const n = c.length, self = m.sym && i === j, g = m.gap?.[i][j] || 0, st = m.strong?.[i][j];
    const t = self ? `${r}\n${n} inventions in total` : `${r} + ${m.cols[j]}\n${n} invention${n === 1 ? "" : "s"}${st ? `\n${st} cite it in the abstract or claims` : ""}${g ? "\nFewer than expected: possible gap" : ""}`;
    return `<td><button class="${self ? "self" : n ? "q" + Math.min(6, 1 + Math.floor(n / top * 5.999)) : ""} ${g ? "g" + g : ""}" data-m="${key}" data-i="${i}" data-j="${j}" data-tip="${esc(t)}" aria-label="${esc(t.replace(/\n/g, ", "))}">${n || ""}</button></td>`;
  }).join("")}</tr>`).join("")}</tbody></table></div><div class="key"><span>Fewer <span class="ramp">${[1, 2, 3, 4, 5, 6].map(i => `<i style="background:var(--r${i})"></i>`).join("")}</span> more inventions (highest ${top})</span>${m.gap ? `<span><i style="background:var(--gapwash);box-shadow:inset 0 0 0 3px var(--gap)"></i>Shortlisted gap</span><span><i style="background:repeating-linear-gradient(135deg,#fff 0 4px,var(--gap) 4px 6px)"></i>Other under-served pair</span>` : ""}</div>`;
}
function quadrant() {
  const th = A.themes[quadDim], it = th.items.filter(t => t.n), W = 900, H = 540, L = 46, B = 44, f = A.field.growth;
  if (!it.length) return "<p>There is no data for this map.</p>";
  const xm = Math.max(th.mid * 2, ...it.map(t => t.n)) * 1.12, ym = Math.max(.1, ...it.map(t => Math.abs(t.growth - f))) * 1.25;
  const X = n => L + (W - L) * n / xm, Y = g => (H - B) * (1 - ((g - f) / ym + 1) / 2), mx = X(th.mid), my = Y(f);
  const zone = (x, y, w, h, q) => `<rect x="${x + 1}" y="${y + 1}" width="${Math.max(0, w - 2)}" height="${h - 2}" fill="${q === "whitespace" ? "#fff5d9" : "#f3f6f9"}"/><text class="m" x="${x + 12}" y="${y ? y + h - 12 : 24}" font-size="17" font-weight="700">${QUAD[q][0]}</text>`;
  const rmax = Math.max(...it.map(t => t.owners), 1), R = t => 6 + 10 * Math.sqrt(t.owners / rmax), placed = [];
  const dots = [...it].sort((a, b) => b.n - a.n).map(t => {
    const x = X(t.n), y = Y(t.growth), r = R(t), w = t.name.length * 7.1, right = x + r + 6 + w < W, tx = right ? x + r + 6 : x - r - 6 - w;
    const hit = v => placed.some(p => Math.abs(p[1] - v) < 16 && tx < p[0] + p[2] && p[0] < tx + w) || v < 34 || v > H - B - 30;
    let ty = y + 5; for (const d of [0, 16, -16, 32, -32, 48, -48, 64, -64]) if (!hit(y + 5 + d)) { ty = y + 5 + d; break; }
    placed.push([tx, ty, w]);
    const c = QUAD[t.quad][1], i = th.items.indexOf(t);
    return `<g class="dot" tabindex="0" role="button" data-theme="${i}" aria-label="${esc(t.name)}, ${QUAD[t.quad][0]}" data-tip="${esc(`${t.name}: ${QUAD[t.quad][0]}\n${t.n} inventions, ${t.owners} owners\nGrowth ${pct(t.growth)} a year (field ${pct(f)})${t.thin ? "\nFewer than 5 recent filings" : ""}`)}">${Math.abs(ty - y - 5) > 10 ? `<line x1="${x}" y1="${y}" x2="${right ? tx - 2 : tx + w + 2}" y2="${ty - 5}" stroke="#9fadbd"/>` : ""}<circle cx="${x}" cy="${y}" r="${r}" fill="${t.thin ? "#fff" : c}" stroke="${t.thin ? c : "#fff"}" stroke-width="${t.thin ? 3 : 2}"/><text x="${tx}" y="${ty}" font-size="15">${esc(t.name)}</text></g>`;
  }).join("");
  return `<div class="scroll"><svg viewBox="0 0 ${W} ${H}" style="min-width:640px;width:100%" role="group" aria-label="Opportunity quadrant">${zone(L, 0, mx - L, my, "whitespace")}${zone(mx, 0, W - mx, my, "crowded")}${zone(L, my, mx - L, H - B - my, "niche")}${zone(mx, my, W - mx, H - B - my, "cooling")}${dots}
  <text class="m" x="${L}" y="${H - 14}" font-size="15">Patent density: number of inventions</text><text class="m" x="${mx}" y="${H - 28}" font-size="13" text-anchor="middle">median ${th.mid}</text><text class="m" transform="translate(18 ${H - B}) rotate(-90)" font-size="15">Filing growth compared with the field</text></svg></div><div class="key"><span>Bigger dot: more owners</span><span>Hollow dot: fewer than 5 recent filings</span></div>`;
}
function trend() {
  const it = A.themes.technologies.items, top = Math.max(1, ...it.flatMap(t => t.series.slice(0, 5)));
  return `<div class="scroll"><table class="heat"><thead><tr><td></td>${A.windows.map(w => `<th scope="col">${esc(w)}</th>`).join("")}<th scope="col">Newer, not all published</th><th scope="col">Growth a year</th></tr></thead><tbody>${it.map((t, i) => `<tr><th scope="row">${esc(t.name)}</th>${t.series.map((n, k) => `<td><button data-theme="${i}" data-dim="technologies" class="${k === 5 ? "part" : n ? "q" + Math.min(6, 1 + Math.floor(n / top * 5.999)) : ""}" data-tip="${esc(`${t.name}\n${n} filings`)}" aria-label="${esc(t.name)}, ${n} filings">${n || ""}</button></td>`).join("")}<td style="padding-left:10px">${pct(t.growth)}${t.thin ? "*" : ""}</td></tr>`).join("")}</tbody></table></div><div class="key"><span>* Fewer than 5 filings in the period</span></div>`;
}
/* ---------- dashboard ---------- */
const SECT = [
  ["quadrant", "Opportunity quadrant", "Density against five-year filing growth. Upper left is the space to scout: few patents, and filings are rising faster than in the rest of the field."],
  ["problem_solution", "Problem and solution", "Which mechanisms are used against which problems. Read from title, abstract, claims and background."],
  ["tech_tech", "Technology and technology", "Which technologies are combined in one invention. Read from title, abstract and claims only. The diagonal is each technology's total."],
  ["tech_app", "Technology and application", "Where each technology is being used. Applications also draw on the background text."],
  ["tech_standard", "Technology and standards", "Which standards these patents mention anywhere in their text. A mention does not make a patent standard-essential."],
  ["trend", "Filing trend", "Filings in the last five complete 12-month windows. Applications publish about 18 months after filing, so newer ones are shown apart and left out of growth."],
  ["owner_tech", "Owners and technologies", "Where the ten largest owners file, and where they do not."]];
function chart(k) {
  return k === "quadrant" ? `<div class="seg" role="group" aria-label="What to plot">${[["technologies", "Technologies"], ["solutions", "Solutions"], ["problems", "Problems"], ["applications", "Applications"]].map(([d, n]) => `<button data-dimset="${d}" aria-pressed="${d === quadDim}">${n}</button>`).join("")}</div><div id="quad">${quadrant()}</div>`
    : k === "trend" ? trend() : heat(k, A.matrices[k], { empty: k === "tech_standard" ? "None of these patents mention a technical standard the app recognises." : "" });
}
function opportunity(o, i) {
  const g = RUN.analysis.gaps.find(x => x.id === o.gap_id), b = (t, v) => v ? `<div><b>${t}</b>${esc(v)}</div>` : "";
  return `<li><details ${i ? "" : "open"}><summary><span>${i + 1}</span><div><h3>${esc(o.name)}</h3>${o.name === `${g.a} + ${g.b}` ? "" : `<span class="small">${esc(g.a)} with ${esc(g.b)}</span>`}</div><span>${esc(o.verdict[0].toUpperCase() + o.verdict.slice(1))}</span><span class="score" data-tip="${esc(`Gap strength ${g.parts.gap} of 45\nMomentum ${g.parts.momentum} of 25\nActivity ${g.parts.activity} of 15\nOpenness ${g.parts.openness} of 15`)}"><i style="width:${g.score}px"></i>${g.score}</span></summary>
  <div class="brief">${b("Why it is open", o.why_open)}${b("Concept to test", o.hypothesis)}${b("First experiment", o.first_experiment)}${b("Obstacles", o.obstacles)}
  <div class="full"><b>Evidence</b>Found ${g.observed}, expected about ${g.expected} if the two sides were unrelated. ${g.confidence[0].toUpperCase() + g.confidence.slice(1)} signal.${g.external != null ? ` The full EPO database has ${g.external.toLocaleString("en")} title or abstract hits for this pair.` : ""} <a href="${esc(g.check_url)}" target="_blank" rel="noopener">Check on Google Patents</a></div>
  ${o.nearest.length ? `<div class="full"><b>Read these first</b>${o.nearest.map(n => `<button class="link" data-ids="${esc(n)}">${esc(n)}</button>`).join(", ")}</div>` : ""}</div></details></li>`;
}
function charts() {
  return SECT.map(([k, t, s]) => { const x = RUN.insights.charts[k]; return `<section class="chart" id="${k}"><h2>${t}</h2><p class="sub">${s}</p><div class="two"><div>${chart(k)}</div><div class="ins">${filtered ? `<p class="small" style="margin-bottom:8px">This insight describes the full set, not the filter.</p>` : ""}<h3>${esc(x.headline)}</h3><ul>${x.findings.map(f => `<li>${esc(f)}</li>`).join("")}</ul>${x.so_what ? `<p class="so"><b>What to do:</b> ${esc(x.so_what)}</p>` : ""}</div></div></section>`; }).join("");
}
function dash() {
  const I = RUN.insights, owners = [...new Set(RUN.records.map(r => r.owner))].sort((a, b) => a.localeCompare(b)), yr = [...new Set(RUN.records.map(r => (r.filing || "").slice(0, 4)).filter(Boolean))].sort();
  document.title = `${RUN.topic} whitespace`;
  app.innerHTML = `<header class="top"><div><h1>${esc(RUN.topic)}</h1><button class="link" id="new">New map</button><a class="btn" style="text-decoration:none" href="/api/runs/${rid}/report.pdf" download>Download report</a></div></header>
  <div class="page"><div class="sum"><div><h2>Summary</h2><ul>${I.summary.map(s => `<li>${esc(s)}</li>`).join("")}</ul></div><div><h2>Conclusion</h2><p>${esc(I.conclusion)}</p></div></div>
  <div class="facts">${[[A.n, "inventions"], [A.owner_count, "owners"], [Math.round(A.top3_share * 100) + "%", "held by the top three"], [pct(A.field.growth), "filing growth a year"], [A.gap_count, "under-served pairs"]].concat(RUN.total ? [[RUN.total.toLocaleString("en"), "publications in the field"]] : []).map(([v, l]) => `<div><b>${esc(v)}</b><span class="small">${l}</span></div>`).join("")}</div>
  <section class="chart" style="border:0"><h2>Whitespace to investigate</h2><p class="sub">Pairs that are rarer than chance although both sides are active. Score out of 100.</p>${I.opportunities.length ? `<ol class="ops">${I.opportunities.map(opportunity).join("")}</ol>` : "<p>No pair passed the gap test. A larger set gives a sharper picture.</p>"}
  <h3 style="margin:26px 0 8px;font-size:18px">Next steps</h3><ol>${I.next_steps.map(s => `<li>${esc(s)}</li>`).join("")}</ol></section>
  <div class="filters"><b>Show on the maps</b><label>Owner <select id="fo"><option value="">All</option>${owners.map(o => `<option>${esc(o)}</option>`).join("")}</select></label><label>Filed since <select id="fy"><option value="">Any year</option>${yr.map(y => `<option>${y}</option>`).join("")}</select></label><label><input type="checkbox" id="fl">Active or pending only</label><span id="fn" class="small" role="status"></span></div>
  <nav class="jump" aria-label="Maps">${SECT.map(([k, t]) => `<button class="link" data-go="${k}">${t}</button>`).join("")}</nav>
  <div id="charts">${charts()}</div>
  <section class="chart"><h2>Patents in the set</h2><div class="scroll"><table class="list"><thead><tr><th>Publication</th><th>Title</th><th>Owner</th><th>Filed</th><th>Status</th></tr></thead><tbody>${RUN.records.map(r => `<tr><td><button class="link" data-ids="${esc(r.id)}">${esc(r.id)}</button></td><td>${esc(r.title)}</td><td>${esc(r.owner)}</td><td>${esc(r.filing)}</td><td>${esc(r.status)}</td></tr>`).join("")}</tbody></table></div></section>
  <div class="notes"><h2>About this data</h2><ul><li>Source: ${esc(RUN.method)}. Built ${esc(RUN.created)}.</li><li>Tags: ${esc(RUN.engine)}. Insights: ${esc(I.engine)}.</li><li>One record per patent family. ${RUN.merged} family duplicates were merged.${RUN.failed_count ? ` ${RUN.failed_count} records could not be read.` : ""}</li>${RUN.notes.map(n => `<li>${esc(n)}</li>`).join("")}${I.engine === "rule-based engine" ? "" : "<li>Concepts, experiments and pass thresholds are AI suggestions. Have an engineer review them first.</li>"}<li>An empty cell is a lead, not proof. Nothing here is a legal or freedom-to-operate opinion.</li></ul></div></div>`;
  scrollTo(0, 0);
  $("#new").onclick = () => { location.hash = ""; };
  const upd = async () => {
    const q = new URLSearchParams({ own: $("#fo").value, since: $("#fy").value, live: $("#fl").checked });
    filtered = !!($("#fo").value || $("#fy").value || $("#fl").checked);
    try { A = filtered ? await api(`/api/runs/${rid}/view?${q}`) : RUN.analysis; $("#fn").textContent = filtered ? `${A.n} of ${RUN.records.length} inventions` : ""; $("#charts").innerHTML = charts(); } catch (x) { $("#fn").textContent = x.message; }
  };
  ["#fo", "#fy", "#fl"].forEach(s => $(s).onchange = upd);
}
function openList(title, ids) {
  const by = Object.fromEntries(RUN.records.map(r => [r.id, r])), tags = r => ["problems", "solutions", "technologies", "applications"].map(d => [d, r.tags[d].map(i => RUN.cats[d][i].name)]).filter(x => x[1].length);
  drawer.innerHTML = `<button class="link x">Close</button><h2 id="drawer-title">${esc(title)}</h2><p class="small">${ids.length} invention${ids.length === 1 ? "" : "s"}</p>${ids.length ? ids.map(i => by[i]).filter(Boolean).map(r => `<article><h3>${esc(r.title)}</h3><p class="small"><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.id)}</a>, ${esc(r.owner)}, filed ${esc(r.filing || "date not recorded")}, ${esc(r.status.toLowerCase())}, cited by ${r.cited_by}</p>${r.why ? `<p>${esc(r.why)}</p>` : ""}<details><summary>Tags, claim and standards</summary><p class="small">${tags(r).map(([d, n]) => `<b>${d[0].toUpperCase() + d.slice(1)}:</b> ${esc(n.join(", "))}`).join("<br>")}${Object.keys(r.standards).length ? `<br><b>Standards mentioned:</b> ${esc(Object.values(r.standards).flatMap(s => s.refs).join(", "))}` : ""}</p><p style="margin-top:8px">${esc(r.claim1.split(" ").slice(0, 110).join(" "))}${r.claim1.split(" ").length > 110 ? "…" : ""}</p></details></article>`).join("") : `<p style="margin-top:14px">No invention in this set combines the two. If the cell is hatched, more were expected here.</p>`}`;
  tip.hidden = true; drawer.showModal(); drawer.scrollTop = 0;
}
/* ---------- events ---------- */
drawer.onclick = e => { if (e.target === drawer || e.target.closest(".x")) drawer.close(); };
app.addEventListener("click", e => {
  const t = e.target.closest("[data-m],[data-theme],[data-ids],[data-dimset],[data-go]"); if (!t) return; const d = t.dataset;
  if (d.m) { const m = A.matrices[d.m]; openList(m.sym && d.i === d.j ? m.rows[d.i] : `${m.rows[d.i]} + ${m.cols[d.j]}`, m.cells[d.i][d.j]); }
  else if (d.theme) { const x = A.themes[d.dim || quadDim].items[d.theme]; openList(x.name, x.ids); }
  else if (d.ids) openList(d.ids, [d.ids]);
  else if (d.go) document.getElementById(d.go).scrollIntoView({ behavior: "smooth" });
  else { quadDim = d.dimset; $("#quad").innerHTML = quadrant(); app.querySelectorAll("[data-dimset]").forEach(b => b.setAttribute("aria-pressed", b === t)); }
});
app.addEventListener("keydown", e => { if ((e.key === "Enter" || e.key === " ") && e.target.matches("g[data-theme]")) { e.preventDefault(); e.target.dispatchEvent(new MouseEvent("click", { bubbles: true })); } });
const showTip = (t, x, y) => { tip.textContent = t.dataset.tip; tip.hidden = false; const r = tip.getBoundingClientRect(); tip.style.left = Math.max(6, Math.min(x + 14, innerWidth - r.width - 8)) + "px"; tip.style.top = (y + 18 + r.height > innerHeight ? y - r.height - 12 : y + 18) + "px"; };
document.addEventListener("pointermove", e => { const t = e.target.closest?.("[data-tip]"); t && e.pointerType !== "touch" ? showTip(t, e.clientX, e.clientY) : tip.hidden = true; });
document.addEventListener("focusin", e => { const t = e.target.closest?.("[data-tip]"); if (t && t.matches(":focus-visible")) { const r = t.getBoundingClientRect(); showTip(t, r.left, r.bottom - 12); } });
document.addEventListener("focusout", () => tip.hidden = true);
const route = () => { clearTimeout(timer); const id = location.hash.slice(1); /^[0-9a-f]{32}$/.test(id) ? follow(id) : landing(); };
addEventListener("hashchange", route); route();
