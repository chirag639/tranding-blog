/* Agent HQ dashboard — live agents, feed, controls */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const COLORS = {scout: "#22d3ee", researcher: "#60a5fa", writer: "#f472b6", editor: "#fbbf24", photo: "#fb923c", publisher: "#34d399", social: "#38bdf8", indexer: "#a78bfa"};
const STATUS_TXT = {idle: "आराम", working: "काम पर", done: "हो गया", error: "दिक्कत"};
let OV = null, lastId = 0, LIVE = null, feedFilter = "all", serverSkew = 0, firstLive = true;

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const hhmm = iso => { const d = new Date(iso); return d.toLocaleTimeString("en-IN", {hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata"}); };
const dt = iso => { const d = new Date(iso); return d.toLocaleString("en-IN", {day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata"}); };
const fmtInt = n => (n || 0).toLocaleString("en-IN");

async function api(path, opts = {}) {
  const r = await fetch(path, {headers: {"Content-Type": "application/json"}, credentials: "same-origin", ...opts});
  if (r.status === 401) { location.href = "/admin/login"; throw new Error("auth"); }
  return r.json();
}
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2600); }

/* ---------------------------------------------------------------- tabs */
$$(".tab").forEach(b => b.onclick = () => {
  $$(".tab").forEach(x => x.classList.toggle("active", x === b));
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + b.dataset.tab));
  if (b.dataset.tab === "live") setTimeout(drawWires, 50);
  if (b.dataset.tab === "views") loadViews();
});
if (location.hash.length > 1) $(`.tab[data-tab="${location.hash.slice(1).replace(/[^a-z]/g, "")}"]`)?.click();

/* ---------------------------------------------------------------- agent office */
function buildAgents(agents) {
  $("#agents").innerHTML = agents.map(a => `
    <div class="agent idle" id="ag-${a.key}" style="--c:${COLORS[a.key]}">
      <span class="zz">z z</span>
      <div class="ava"><span class="emo">${a.icon}</span></div>
      <div class="nm">${esc(a.name)}</div>
      <div class="role">${esc(a.job)}</div>
      <span class="badge">आराम</span>
      <div class="say">${esc(a.job)}</div>
    </div>`).join("");
  $("#feedFilter").innerHTML = `<button class="chip on" data-f="all" style="--c:#cbd5e1">सभी</button>` +
    agents.map(a => `<button class="chip" data-f="${a.key}" style="--c:${COLORS[a.key]}">${a.icon} ${esc(a.name)}</button>`).join("");
  $$("#feedFilter .chip").forEach(c => c.onclick = () => {
    feedFilter = c.dataset.f;
    $$("#feedFilter .chip").forEach(x => x.classList.toggle("on", x === c));
    $$("#feed .ev").forEach(e => e.style.display = feedFilter === "all" || e.dataset.a === feedFilter ? "" : "none");
  });
  drawWires();
}

const paths = {};
function drawWires() {
  const office = $("#office"), svg = $("#wires");
  if (!OV || !office.offsetWidth) return;
  const ob = office.getBoundingClientRect();
  svg.setAttribute("viewBox", `0 0 ${ob.width} ${ob.height}`);
  const keys = OV.agents.map(a => a.key);
  let html = `<defs><linearGradient id="hotgrad" x1="0" x2="1"><stop offset="0" stop-color="#22d3ee"/><stop offset="1" stop-color="#f472b6"/></linearGradient></defs>`;
  for (let i = 0; i < keys.length - 1; i++) {
    const a = $("#ag-" + keys[i] + " .ava").getBoundingClientRect(), b = $("#ag-" + keys[i + 1] + " .ava").getBoundingClientRect();
    const x1 = a.left + a.width / 2 - ob.left, y1 = a.top + a.height / 2 - ob.top;
    const x2 = b.left + b.width / 2 - ob.left, y2 = b.top + b.height / 2 - ob.top;
    let d;
    if (Math.abs(y1 - y2) < 10) d = `M${x1},${y1} L${x2},${y2}`;
    else { const my = (y1 + y2) / 2; d = `M${x1},${y1} C${x1},${my + 60} ${x2},${my - 60} ${x2},${y2}`; }
    html += `<path class="wire" id="w-${keys[i]}-${keys[i + 1]}" d="${d}"/>`;
  }
  svg.innerHTML = html;
  $$("path.wire", svg).forEach(p => paths[p.id] = p);
  highlightWires();
}
window.addEventListener("resize", () => { clearTimeout(window._rz); window._rz = setTimeout(drawWires, 120); });

function highlightWires() {
  if (!LIVE) return;
  const ag = LIVE.state.agents;
  $$("path.wire").forEach(p => {
    const [, a, b] = p.id.split("-");
    p.classList.toggle("hot", LIVE.state.running && (ag[a]?.status === "working" || ag[b]?.status === "working") && ag[a]?.status !== "idle");
  });
}

function sendPacket(from, to, label) {
  const p = paths[`w-${from}-${to}`];
  if (!p || !$("#view-live").classList.contains("active")) return;
  const el = document.createElement("div");
  el.className = "packet"; el.style.setProperty("--c", COLORS[from]); el.textContent = label;
  $("#office").appendChild(el);
  const len = p.getTotalLength(), t0 = performance.now(), dur = 1800;
  (function step(t) {
    const k = Math.min(1, (t - t0) / dur), e = k < .5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
    const pt = p.getPointAtLength(len * e);
    el.style.left = pt.x + "px"; el.style.top = pt.y + "px";
    if (k < 1) requestAnimationFrame(step); else { el.style.transition = "opacity .4s"; el.style.opacity = 0; setTimeout(() => el.remove(), 450); }
  })(t0);
}

function renderAgents(state) {
  for (const [k, st] of Object.entries(state.agents)) {
    const el = $("#ag-" + k); if (!el) continue;
    el.className = "agent " + st.status;
    $(".badge", el).textContent = STATUS_TXT[st.status] || st.status;
    $(".say", el).innerHTML = esc(st.msg) + (st.status === "working" ? '<span class="typing"><i></i><i></i><i></i></span>' : "");
  }
  $("#nowTopic").textContent = state.running && state.topic ? "📌 अभी: " + state.topic : "";
  highlightWires();
}

/* ---------------------------------------------------------------- feed + radar */
function addEvents(evs, animate) {
  const feed = $("#feed"), atBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
  const names = Object.fromEntries((OV?.agents || []).map(a => [a.key, a.icon + " " + a.name]));
  const frag = document.createDocumentFragment();
  for (const e of evs) {
    const d = document.createElement("div");
    d.className = "ev " + e.kind; d.dataset.a = e.agent; d.style.setProperty("--c", COLORS[e.agent] || "#cbd5e1");
    if (feedFilter !== "all" && feedFilter !== e.agent) d.style.display = "none";
    d.innerHTML = `<time>${hhmm(e.at)}</time><span class="tag">${esc(names[e.agent] || e.agent)}</span><span class="m">${e.kind === "flow" ? "📦 " : ""}${esc(e.msg)}${e.kind === "flow" ? " → " + esc(names[e.data?.to] || "") : ""}</span>`;
    frag.appendChild(d);
    if (animate && e.kind === "flow" && e.data) sendPacket(e.data.from, e.data.to, e.msg);
    if (e.data?.topics) renderRadar(e.data.topics);
  }
  feed.appendChild(frag);
  while (feed.children.length > 350) feed.firstChild.remove();
  if (atBottom || firstLive) feed.scrollTop = feed.scrollHeight;
}

let RADAR = [];
function renderRadar(topics) {
  if (topics) RADAR = topics;
  if (!RADAR.length) return;
  const status = {};
  (OV?.topics || []).forEach(t => { if (!status[t.topic]) status[t.topic] = t; });
  const max = Math.max(...RADAR.map(t => t.traffic || 1));
  $("#radar").innerHTML = RADAR.map((t, i) => {
    const s = status[t.topic];
    const chip = s ? `<span class="st ${s.status}" title="${esc(s.note)}">${{published: "✅ लिखा", skipped: "⏭️ छोड़ा", rejected: "❌ रिजेक्ट", failed: "❌ फेल"}[s.status] || s.status}</span>` : "";
    const w = t.traffic ? Math.max(6, Math.log10(t.traffic) / Math.log10(max) * 100) : 4;
    return `<div class="rad"><span class="n">${i + 1}</span><div><div>${esc(t.topic)}</div><div class="bar" style="width:${w}%"></div></div>
      <div style="text-align:right">${chip}<div class="tr">${t.traffic ? fmtInt(t.traffic) + "+ सर्च" : ""}</div></div></div>`;
  }).join("");
}

function renderTopicLog() {
  const box = $("#topicLog"), list = OV.topics || [];
  if (!list.length) { box.innerHTML = '<p class="muted">अभी कोई टॉपिक नहीं।</p>'; return; }
  const lbl = {published: "✅ लिखा", skipped: "⏭️ छोड़ा", rejected: "❌ रिजेक्ट", failed: "❌ फेल"};
  box.innerHTML = list.slice(0, 80).map(t => `<div class="tl"><span class="st ${t.status}">${lbl[t.status] || t.status}</span>
    <span class="t" title="${esc(t.topic)}">${esc(t.topic)}</span><span class="why">${esc(t.status === "published" ? "" : t.note)}</span><time>${hhmm(t.at)}</time></div>`).join("");
}

/* ---------------------------------------------------------------- KPIs + chart + status */
function renderStats(st) {
  const s = OV.settings;
  $("#kToday").textContent = st.today; $("#kTodayCap").textContent = `लिमिट ${s.max_posts_per_day}/दिन`;
  $("#k24").textContent = st.last24; $("#kTotal").textContent = fmtInt(st.total);
  $("#kSpeed").textContent = st.per_hour + "/घंटा";
  $("#kSpeedDay").textContent = st.ai_strikes ? `⏳ AI लिमिट भरी — धीमी रफ़्तार (${Math.min(15 * 2 ** (st.ai_strikes - 1), 120)} मिनट बाद कोशिश)` : `≈ ${st.per_day_est} पोस्ट/दिन`;

  serverSkew = new Date(st.now).getTime() - Date.now();
  window._next = st.next_run_at; window._note = st.status_note;
  const max = Math.max(1, ...st.hours.map(h => h.count));
  $("#chart").innerHTML = st.hours.map(h => `<div class="col"><span class="v">${h.count || ""}</span>
    <div class="b ${h.count ? "" : "zero"}" style="height:${h.count ? Math.max(8, h.count / max * 170) : 3}px"></div><span class="l">${h.label}</span></div>`).join("");
  updateStatus();
}

function updateStatus() {
  if (!OV) return;
  const pill = $("#statusPill"), on = OV.settings.enabled, running = LIVE?.state.running;
  let txt, cls;
  if (running) { txt = "⚙️ एजेंट काम कर रहे हैं"; cls = "run"; }
  else if (!on) { txt = "🔴 बंद है"; cls = "off"; }
  else if (window._note) { txt = "⏸️ " + window._note; cls = "on"; }
  else { txt = "🟢 चालू — इंतज़ार में"; cls = "on"; }
  pill.textContent = txt; pill.className = "pill " + cls;
  $("#power").checked = on; $("#powerLabel").textContent = on ? "ON" : "OFF";
  // countdown
  if (running) { $("#kNext").textContent = "अभी"; $("#kNextAt").textContent = "काम चल रहा है"; return; }
  if (!on) { $("#kNext").textContent = "—"; $("#kNextAt").textContent = "एजेंट बंद"; return; }
  if (window._note) { $("#kNext").textContent = "रुका"; $("#kNextAt").textContent = window._note; return; }
  const ms = new Date(window._next).getTime() - (Date.now() + serverSkew);
  if (ms <= 0) { $("#kNext").textContent = "शुरू…"; $("#kNextAt").textContent = "कुछ सेकंड में"; return; }
  const m = Math.floor(ms / 60000), s = Math.floor(ms % 60000 / 1000);
  $("#kNext").textContent = m >= 60 ? `${Math.floor(m / 60)}घं ${m % 60}मि` : `${m}:${String(s).padStart(2, "0")}`;
  $("#kNextAt").textContent = hhmm(window._next) + " बजे";
}
setInterval(updateStatus, 1000);

/* ---------------------------------------------------------------- overview: forms, posts, system */
const HOUR_OPTS = Array.from({length: 25}, (_, h) => `<option value="${h}">${String(h).padStart(2, "0")}:00</option>`);
$("#active_from").innerHTML = HOUR_OPTS.slice(0, 24).join(""); $("#active_to").innerHTML = HOUR_OPTS.slice(1).join("");
const CONTROL = ["images_per_post", "posts_per_run", "interval_minutes", "max_posts_per_day", "active_from", "active_to", "min_words", "llm_order"];
const CA_KEYS = ["head", "body_end", "list_top", "in_article_top", "in_article_middle", "in_article_bottom", "sidebar"];
const SITE = ["adsterra_api_key", "site_name", "site_tagline", "site_url", "contact_email", "publisher_name", "publisher_role", "publisher_bio", "address", "contact_phone", "adsense_client", "google_site_verification", "bing_site_verification", "ga_id", "indexnow_key"];

function fillForms(s) {
  [...CONTROL, ...SITE].forEach(k => { const el = $("#" + k); if (el && document.activeElement !== el) el.value = s[k] ?? ""; });
  const iv = $("#interval_minutes");
  if (![...iv.options].some(o => +o.value === s.interval_minutes)) iv.insertAdjacentHTML("beforeend", `<option value="${s.interval_minutes}">हर ${s.interval_minutes} मिनट</option>`);
  iv.value = s.interval_minutes;
  $$("input[name=topic_source]").forEach(r => r.checked = r.value === s.topic_source);
  $$("#langBoxes input").forEach(c => c.checked = (s.languages || ["hi"]).includes(c.value));
  $("#topic_queue").value = (s.topic_queue || []).join("\n");
  $("#blocked_keywords").value = (s.blocked_keywords || []).join(", ");
  if (document.activeElement !== $("#social_profiles")) $("#social_profiles").value = (s.social_profiles || []).join(", ");
  $("#slot_top").value = s.adsense_slots?.in_article_top || ""; $("#slot_mid").value = s.adsense_slots?.in_article_middle || "";
  $("#slot_bot").value = s.adsense_slots?.in_article_bottom || "";
  $("#runPosts").value = s.posts_per_run;
  const miss = [!s.publisher_name && "असली नाम", !s.contact_email && "ईमेल", !s.address && "पता"].filter(Boolean);
  const tw = $("#trustWarn"); if (tw) { tw.style.color = miss.length ? "var(--red)" : ""; tw.textContent = miss.length ? `⚠️ भरोसे के लिए ज़रूरी: ${miss.join(", ")} भरें — Google न्यूज़ साइट पर असली प्रकाशक देखता है।` : "✅ प्रकाशक की जानकारी भरी हुई है"; }
  CA_KEYS.forEach(k => { const el = $("#ca_" + k); if (el && document.activeElement !== el) el.value = s.custom_ads?.[k] || ""; });
  if (document.activeElement !== $("#ads_txt_extra")) $("#ads_txt_extra").value = s.ads_txt_extra || "";
  schedSummary();
}

function schedSummary() {
  const nl = Math.max(1, $$("#langBoxes input:checked").length);
  const n = (+$("#posts_per_run").value || 1) * nl, iv = +$("#interval_minutes").value || 60, mx = +$("#max_posts_per_day").value || 24;
  const a = +$("#active_from").value, b = +$("#active_to").value, hrs = ((b - a + 24) % 24) || 24;
  const perDay = Math.min(mx, Math.floor(n * hrs * 60 / iv));
  const ivTxt = $("#interval_minutes").selectedOptions[0]?.textContent || iv + " मिनट";
  const pace = Math.max(iv, Math.floor(hrs * 60 / Math.max(1, Math.floor(mx / n))));
  const spread = pace > iv ? `<br>लिमिट सुबह ही खत्म न हो, इसलिए पोस्ट पूरे दिन में बँटेंगी: असल में <b>लगभग हर ${pace} मिनट</b> एक रन होगा।` : "";
  $("#schedSummary").innerHTML = `<b>${ivTxt}</b> एजेंट जागेगा और <b>${n} पोस्ट</b> डालेगा — रोज़ <b>${String(a).padStart(2, "0")}:00 से ${String(b).padStart(2, "0")}:00</b> तक।
    यानी लगभग <b>${perDay} पोस्ट/दिन</b> (रोज़ की लिमिट ${mx})।${spread}`;
}
CONTROL.forEach(k => $("#" + k)?.addEventListener("input", schedSummary));
$$("#langBoxes input").forEach(c => c.addEventListener("change", schedSummary));
$$(".stepper button").forEach(b => b.onclick = () => { const i = $("#" + b.dataset.for); i.value = Math.max(+i.min, Math.min(+i.max, (+i.value || 0) + +b.dataset.step)); schedSummary(); });

function renderPosts() {
  const q = $("#postSearch").value.trim().toLowerCase(), list = OV.posts.filter(p => !q || (p.title + p.topic).toLowerCase().includes(q));
  $("#postCount").textContent = `— ${fmtInt(OV.posts.length)}`;
  $("#posts").innerHTML = list.length ? list.map(p => `<div class="prow">
      <div><a href="${OV.base}/${p.slug}/" target="_blank">${esc(p.title)}</a><div class="m">${p.lang ? `<b>${{en: "EN", hi: "हिं", hinglish: "Hinglish"}[p.lang] || p.lang}</b> · ` : ""}${esc(OV.settings.categories[p.category] || p.category)} · ${esc(p.topic || "")}</div>${shareLinks(p)}</div>
      <span class="m">${dt(p.date)}</span><span class="m hide-m">👀 ${fmtInt(VW?.per_post?.[p.slug]?.total || 0)} व्यूज़</span><span class="m hide-m">${esc(p.provider || "")}</span>
      <span class="acts"><button class="ed" title="बदलो / छुपाओ" data-slug="${esc(p.slug)}">✏️</button><button class="del" title="हटाओ" data-slug="${esc(p.slug)}">🗑️</button></span></div>`).join("") : '<p class="muted">कोई पोस्ट नहीं।</p>';
  $$("#posts .del").forEach(b => b.onclick = async () => {
    if (!confirm("ये पोस्ट वेबसाइट से हमेशा के लिए हटानी है?")) return;
    await api("/api/posts/" + encodeURIComponent(b.dataset.slug), {method: "DELETE"}); toast("🗑️ पोस्ट हटाई गई"); loadOverview();
  });
  $$("#posts .ed").forEach(b => b.onclick = () => editPost(b.dataset.slug));
  $("#runs").innerHTML = (OV.runs || []).map(r => `<div class="run"><time>${dt(r.at)}</time><span>${r.manual ? "👆 मैनुअल" : "⏰ ऑटो"}</span>
    <span>✅ ${r.published.length} पोस्ट</span><span class="muted">${r.candidates} टॉपिक देखे · ${r.seconds}s${r.stopped ? " · रोका" : ""}</span></div>`).join("") || '<p class="muted">अभी कोई रन नहीं।</p>';
}
$("#postSearch").oninput = renderPosts;

/* edit a post by hand (wrong facts, bad title) or hide it from the website without deleting it */
async function editPost(slug) {
  const p = await api("/api/posts/" + encodeURIComponent(slug));
  let d = $("#editDlg");
  if (!d) {
    d = document.createElement("dialog"); d.id = "editDlg"; d.className = "edit-dlg";
    d.innerHTML = `<form method="dialog"><h3>✏️ पोस्ट बदलें</h3>
      <label>टाइटल<input id="ed_title" maxlength="110"></label>
      <label>छोटा विवरण (Google में दिखता है)<input id="ed_description" maxlength="170"></label>
      <label>लेख (Markdown — ## से हेडिंग)<textarea id="ed_body" rows="18"></textarea></label>
      <label class="chk"><input type="checkbox" id="ed_hidden"> वेबसाइट से छुपाओ (हटेगी नहीं, बाद में फिर दिखा सकते हैं)</label>
      <div class="row"><button value="cancel" class="btn ghost">रद्द</button><button id="ed_save" value="save" class="btn">💾 सेव</button></div></form>`;
    document.body.appendChild(d);
  }
  ["title", "description", "body"].forEach(k => $("#ed_" + k).value = p[k] || "");
  $("#ed_hidden").checked = !!p.hidden;
  $("#ed_save").onclick = async e => {
    e.preventDefault();
    const r = await api("/api/posts/" + encodeURIComponent(slug), {method: "PUT", body: JSON.stringify({
      title: $("#ed_title").value, description: $("#ed_description").value, body: $("#ed_body").value, hidden: $("#ed_hidden").checked})});
    d.close(); toast(r.changed && r.changed.length ? "✅ पोस्ट अपडेट हो गई" : "कुछ नहीं बदला"); loadOverview();
  };
  d.showModal();
}

/* ---------------------------------------------------------------- social sharing */
const FIELD_LABEL = {bot_token: "Bot Token", chat_id: "चैनल (@username)", page_id: "Page ID", page_token: "Page Access Token",
  handle: "Handle (name.bsky.social)", app_password: "App Password", access_token: "Access Token", board_id: "Board ID",
  instance: "सर्वर (जैसे mastodon.social)", webhook_url: "Webhook URL", ig_user_id: "Instagram User ID (सिर्फ Facebook वाले टोकन के साथ)",
  client_id: "Google OAuth Client ID", client_secret: "Google OAuth Client Secret"};
const SECRET = new Set(["bot_token", "page_token", "app_password", "access_token", "webhook_url", "client_secret"]);
const LANG_NAME = {hi: "हिंदी", en: "English", hinglish: "Hinglish"};
const OPT_NAME = {image: "फोटो पोस्ट", reel: "Reel (छोटा वीडियो)", public: "सबको दिखे (public)", unlisted: "सिर्फ लिंक से (unlisted)", private: "सिर्फ मुझे (private)"};
const HELP = {
  telegram: "Telegram में @BotFather → /newbot → Bot Token मिलेगा। अपना चैनल बनाओ, बॉट को चैनल का Admin बनाओ। चैनल में @username वाला नाम डालो।",
  facebook: "developers.facebook.com → My Apps → App बनाओ → Graph API Explorer में अपना पेज चुनो (pages_manage_posts) → Page Access Token (long-lived)। Page ID पेज के About में मिलेगी।",
  bluesky: "bsky.app → Settings → Privacy and security → App passwords → Add। Handle जैसे chirag.bsky.social।",
  pinterest: "developers.pinterest.com → App बनाओ → Access Token (pins:write)। Board ID अपने बोर्ड से। नई App को Pinterest से approval लेना पड़ता है।",
  mastodon: "Mastodon → Preferences → Development → New application (write:statuses) → Access Token।",
  discord: "Discord सर्वर → चैनल की Settings → Integrations → Webhooks → New Webhook → Copy Webhook URL।",
  instagram: "Instagram अकाउंट Professional (Business या Creator) होना चाहिए। developers.facebook.com → App बनाओ → 'Instagram API with Instagram login' जोड़ो → अपना अकाउंट जोड़कर Access Token (IGAA… से शुरू) बनाओ, यहाँ डालो। हर लेख से फोटो या Reel अपने-आप बनेगा, कैप्शन में लेख का लिंक और फोटो क्रेडिट रहेगा। टोकन हर ~20 दिन में अपने-आप नया होता रहेगा।",
  youtube: "console.cloud.google.com → नया प्रोजेक्ट → 'YouTube Data API v3' चालू करो → OAuth consent screen (External, अपना ईमेल Test user में) → Credentials → OAuth client ID (Web application), Redirect URI ऊपर वाला। Client ID और Secret यहाँ डालकर सेव करो, फिर 'YouTube से जोड़ो' दबाओ। हर लेख से ~24 सेकंड का Short बनेगा। Google की जाँच होने तक नए प्रोजेक्ट के वीडियो private रह सकते हैं। रोज़ ~6 वीडियो की सीमा है।",
};
function lastShare(ch) {
  for (const p of OV.posts || []) { const r = p.shares?.[ch]; if (r) return r; }
  return null;
}
function renderShare() {
  const S = OV.settings.social || {};
  $("#shareCards").innerHTML = Object.entries(OV.channels).map(([ch, info]) => {
    const c = S[ch] || {}, last = lastShare(ch);
    const st = last ? (last.ok ? `<span class="st published">✅ आख़िरी शेयर ${dt(last.at)}</span>` : `<span class="st failed" title="${esc(last.error)}">❌ ${esc((last.error || "").slice(0, 60))}</span>`) : "";
    return `<div class="panel scard ${c.enabled ? "on" : ""}" data-ch="${ch}">
      <div class="panel-h"><h2>${esc(info.name)}</h2>
        <label class="switch"><input type="checkbox" class="s-en" ${c.enabled ? "checked" : ""}><span class="slider"></span></label></div>
      ${[...info.fields, ...(info.optional || [])].filter(f => !(ch === "youtube" && f === "refresh_token")).map(f => `<label>${FIELD_LABEL[f] || f}<input class="s-f" data-f="${f}" ${SECRET.has(f) ? 'autocomplete="off"' : ""} value="${esc(c[f] || "")}"></label>`).join("")}
      ${Object.entries(info.options || {}).map(([k, vals]) => k === "langs"
        ? `<div class="s-langs">किस भाषा के लेख जाएँ: ${["hi", "en"].map(l => `<label class="chk"><input type="checkbox" value="${l}" ${(c.langs || vals).includes(l) ? "checked" : ""}> ${LANG_NAME[l]}</label>`).join(" ")}</div>`
        : `<label>${k === "format" ? "क्या डालें" : "वीडियो कौन देखे"}<select class="s-o" data-k="${k}">${vals.map(v => `<option value="${v}" ${(c[k] || vals[0]) === v ? "selected" : ""}>${OPT_NAME[v] || v}</option>`).join("")}</select></label>`).join("")}
      ${ch === "instagram" && c.connected_as ? `<p class="help">✅ जुड़ा अकाउंट: @${esc(c.connected_as)}</p>` : ""}
      ${ch === "youtube" ? `<p class="help">Redirect URI: <code>${esc(OV.base)}/admin/youtube/callback</code></p>
        <div class="row2"><a class="btn small" href="/admin/youtube/connect">🔗 YouTube से जोड़ो</a>
        <span class="st ${c.refresh_token ? "published" : "queued"}">${c.refresh_token ? "✅ जुड़ा हुआ" + (c.connected_as ? ": " + esc(c.connected_as) : "") : "अभी नहीं जुड़ा"}</span></div>` : ""}
      <label>एक दिन में ज़्यादा से ज़्यादा<input class="s-max" type="number" min="1" max="100" value="${c.max_per_day || info.max_per_day || 24}"></label>
      <p class="help">${HELP[ch] || ""}</p>
      ${info.options ? `<div class="row2"><button class="btn ghost small s-prev">👀 नमूना देखो (कुछ पोस्ट नहीं होगा)</button></div>` : ""}
      <div class="row2"><button class="btn ghost small s-test">${ch === "youtube" ? "🧪 टेस्ट (प्राइवेट वीडियो डालेगा)" : "🧪 टेस्ट (असली पोस्ट शेयर करेगा)"}</button>${st}</div>
    </div>`;
  }).join("");
  $$("#shareCards .s-test").forEach(b => b.onclick = async () => {
    const ch = b.closest(".scard").dataset.ch;
    b.disabled = true; b.textContent = "⏳ भेज रहा है…";
    await saveShare(true);
    const r = await api("/api/social/test", {method: "POST", body: JSON.stringify({channel: ch})});
    toast(r.ok ? "✅ टेस्ट पोस्ट चली गई!" : "❌ " + (r.error || "फेल").slice(0, 120));
    b.disabled = false; loadOverview();
  });
  $$("#shareCards .s-prev").forEach(b => b.onclick = async () => {
    const card = b.closest(".scard"), r = await api("/api/social/preview");
    if (!r.ok) return toast("❌ " + (r.error || "फेल"));
    const sel = $(".s-o", card);
    window.open(card.dataset.ch === "instagram" && (!sel || sel.value === "image") ? r.image : r.video, "_blank");
  });
  const yt = new URLSearchParams(location.search).get("yt");
  if (yt && !renderShare.ytShown) {
    renderShare.ytShown = true;
    toast({ok: "✅ YouTube चैनल जुड़ गया। ऊपर का बटन ऑन करके सेव करें, तभी वीडियो जाएँगे।",
      failed: "❌ YouTube नहीं जुड़ा, फिर से कोशिश करें", need_client: "पहले Client ID और Secret डालकर सेव करें"}[yt] || "");
  }
}
async function saveShare(silent) {
  const social = {};
  $$("#shareCards .scard").forEach(card => {
    const c = {enabled: $(".s-en", card).checked, max_per_day: +$(".s-max", card).value || 24};
    $$(".s-f", card).forEach(i => c[i.dataset.f] = i.value);
    $$(".s-o", card).forEach(i => c[i.dataset.k] = i.value);
    const lg = $(".s-langs", card);
    if (lg) c.langs = $$("input:checked", lg).map(i => i.value);
    social[card.dataset.ch] = c;
  });
  const r = await api("/api/settings", {method: "POST", body: JSON.stringify({social})});
  OV.settings = r.settings;
  if (!silent) { $("#savedShare").textContent = "✓ सेव हो गया"; setTimeout(() => $("#savedShare").textContent = "", 2500); toast("💾 सेव हो गया"); renderShare(); }
}
$("#saveShare").onclick = () => saveShare(false);
function shareLinks(p) {
  const u = encodeURIComponent(`${OV.base}/${p.slug}/`), t = encodeURIComponent(p.title);
  return `<div class="shr">📤 <a target="_blank" href="https://wa.me/?text=${t}%20${u}">WhatsApp</a>
    <a target="_blank" href="https://t.me/share/url?url=${u}&text=${t}">Telegram</a>
    <a target="_blank" href="https://www.facebook.com/sharer/sharer.php?u=${u}">Facebook</a>
    <a target="_blank" href="https://www.reddit.com/submit?url=${u}&title=${t}">Reddit</a>
    <a target="_blank" href="https://twitter.com/intent/tweet?url=${u}&text=${t}">X</a>
    ${Object.entries(p.shares || {}).filter(([, r]) => r.ok).map(([c]) => `<span class="st published">✓ ${esc(OV.channels[c]?.name || c)}</span>`).join("")}</div>`;
}

/* ---------------------------------------------------------------- views */
let VW = null, topRange = "today", srcRange = "sources_today";
function bars(el, rows, key, h = 170) {
  const max = Math.max(1, ...rows.map(r => r[key]));
  $(el).innerHTML = rows.map(r => `<div class="col" title="${esc(r.label)}: ${r[key]}"><span class="v">${r[key] || ""}</span>
    <div class="b ${r[key] ? "" : "zero"}" style="height:${r[key] ? Math.max(6, r[key] / max * h) : 3}px"></div><span class="l">${esc(r.label)}</span></div>`).join("");
}
function renderViews() {
  if (!VW) return;
  $("#vOnline").textContent = VW.online; $("#vToday").textContent = fmtInt(VW.today.views);
  const diff = VW.today.views - VW.yesterday;
  $("#vYest").textContent = `कल: ${fmtInt(VW.yesterday)} (${diff >= 0 ? "▲" : "▼"} ${fmtInt(Math.abs(diff))})`;
  $("#vVisitors").textContent = fmtInt(VW.today.visitors);
  const tot = VW.today.mobile + VW.today.desktop;
  $("#vDevice").textContent = tot ? `📱 ${Math.round(VW.today.mobile / tot * 100)}% मोबाइल` : "";
  $("#vWeek").textContent = fmtInt(VW.week); $("#vMonth").textContent = fmtInt(VW.month); $("#vAll").textContent = fmtInt(VW.all_time);
  $("#vOnlinePages").innerHTML = VW.online_pages.length ? VW.online_pages.map(p =>
    `<div class="tl"><span class="st published">👀 ${p.n}</span><span class="t"><a href="${OV.base}${esc(p.path)}" target="_blank">${esc(p.title === "/" ? "होम पेज" : p.title)}</a></span></div>`).join("")
    : '<p class="muted">अभी कोई ऑनलाइन नहीं।</p>';
  bars("#vHours", VW.hours, "views");
  bars("#vDays", VW.days, "views");
  const top = VW.top[topRange] || [];
  $("#vTop").innerHTML = top.length ? top.map((p, i) => `<div class="trow"><span class="rk">${i + 1}</span>
    <a href="${OV.base}/${p.slug}/" target="_blank">${esc(p.title)}</a><b>${fmtInt(p.views)}</b></div>`).join("")
    : '<p class="muted">अभी कोई व्यूज़ नहीं। लिंक शेयर करो या Google पर आने का इंतज़ार करो।</p>';
  const src = VW[srcRange] || [], smax = Math.max(1, ...src.map(s => s.views));
  $("#vSources").innerHTML = src.length ? src.map(s => `<div class="rad"><span class="n"></span><div><div>${esc(s.name)}</div>
    <div class="bar" style="width:${Math.max(4, s.views / smax * 100)}%"></div></div><div class="tr">${fmtInt(s.views)}</div></div>`).join("")
    : '<p class="muted">अभी कोई डेटा नहीं।</p>';
}
const usd = n => "$" + (n || 0).toFixed(n >= 100 ? 0 : 2);
async function loadEarnings() {
  let e;
  try { e = await api("/api/earnings"); } catch (x) { return; }
  const box = $("#earn");
  if (!e.connected) { box.innerHTML = '<p class="muted">Adsterra API key नहीं डाली — 💰 साइट और ऐड्स → Adsterra सेक्शन में "Adsterra API key" डालें।</p>'; return; }
  if (e.error) { box.innerHTML = `<p style="color:var(--red)">❌ ${esc(e.error)}</p>`; return; }
  $("#eUpdated").textContent = `— अपडेट ${e.updated} (हर 10 मिनट)`;
  box.innerHTML = `<div class="kpis">
    <div class="kpi accent"><span>आज की कमाई</span><b>${usd(e.today.revenue)}</b><small>${fmtInt(e.today.impressions)} impressions</small></div>
    <div class="kpi"><span>कल</span><b>${usd(e.yesterday.revenue)}</b><small>${fmtInt(e.yesterday.impressions)} impressions</small></div>
    <div class="kpi"><span>पिछले 7 दिन</span><b>${usd(e.week.revenue)}</b><small>CPM ${usd(e.week.cpm)}</small></div>
    <div class="kpi"><span>पिछले 30 दिन</span><b>${usd(e.month.revenue)}</b><small>≈ ₹${fmtInt(Math.round(e.month.revenue * 88))}</small></div>
  </div><div class="chart thin" id="eDays"></div>
  ${e.placements.length ? `<div class="toplist" style="margin-top:12px">${e.placements.map((p, i) => `<div class="trow"><span class="rk">${i + 1}</span><span>${esc(p.name)} <small class="muted">· ${fmtInt(p.impressions)} imp</small></span><b>${usd(p.revenue)}</b></div>`).join("")}</div>` : ""}`;
  bars("#eDays", e.days.map(d => ({label: d.label, rev: Math.round(d.revenue * 100) / 100})), "rev");
}
async function loadViews() {
  loadEarnings();
  try { VW = await api("/api/views"); } catch (e) { return; }
  $("#kViews").textContent = fmtInt(VW.today.views);
  $("#kOnline").textContent = `🟢 ${VW.online} अभी ऑनलाइन`;
  if (OV) renderPosts();
  renderViews();
}
$$("#topRange .chip").forEach(c => c.onclick = () => { topRange = c.dataset.r; $$("#topRange .chip").forEach(x => x.classList.toggle("on", x === c)); renderViews(); });
$$("#srcRange .chip").forEach(c => c.onclick = () => { srcRange = c.dataset.r; $$("#srcRange .chip").forEach(x => x.classList.toggle("on", x === c)); renderViews(); });
setInterval(() => { if ($("#view-views").classList.contains("active")) loadViews(); }, 15000);
setInterval(() => { if (!$("#view-views").classList.contains("active")) loadViews(); }, 60000);

function renderSystem() {
  const k = OV.keys, names = {xai: "Grok (xAI)", gemini: "Gemini", groq: "Groq", openrouter: "OpenRouter", anthropic: "Claude", custom: "Custom", pexels: "Pexels फ़ोटो (ऑप्शनल)", youtube: "YouTube वीडियो (ऑप्शनल)"};
  $("#keys").innerHTML = "<span class='muted' style='font-size:13px'>AI keys (Render में डाली जाती हैं):</span>" +
    Object.entries(k).map(([n, ok]) => `<span class="key ${ok ? "yes" : ""}">${ok ? "✅" : "⚪"} ${names[n]}</span>`).join("");
  $("#system").innerHTML = `
    <div class="sysrow"><span>स्टोरेज</span><b>${OV.storage === "mongodb" ? "✅ MongoDB (पक्का सेव)" : "⚠️ लोकल फ़ाइल (Render पर रीस्टार्ट में मिटेगा)"}</b></div>
    <div class="sysrow"><span>ब्लॉग का पता</span><a href="${OV.base}/" target="_blank">${esc(OV.base)}</a></div>
    <div class="sysrow"><span>Sitemap (Search Console में डालें)</span><span class="copy">${esc(OV.base)}/sitemap.xml · ${esc(OV.base)}/news-sitemap.xml</span></div>
    <div class="sysrow"><span>24×7 जगाए रखने का URL (cron-job.org पर हर 10 मिनट)</span><span class="copy">${OV.cron_url ? esc(OV.cron_url) : "CRON_KEY सेट नहीं"}</span></div>`;
  const al = [];
  const ac = OV.settings.adsense_client || "";
  if (ac && !/^ca-pub-\d{10,}$/.test(ac)) al.push(`⚠️ AdSense Publisher ID गलत लग रहा है ("${esc(ac)}") — ये ca-pub- से शुरू होकर 16 अंकों का होता है (AdSense → Account → Account information)। गलत ID से ऐड नहीं चलेंगे।`);
  if (OV.password_default) al.push("⚠️ एडमिन पासवर्ड डिफ़ॉल्ट (admin123) है — Render में ADMIN_PASSWORD सेट करें।");
  if (OV.storage !== "mongodb") al.push("⚠️ MONGODB_URI सेट नहीं — Render पर पोस्ट रीस्टार्ट होने पर मिट जाएँगी।");
  if (!Object.values(k).some(Boolean)) al.push("⚠️ कोई AI key नहीं मिली — Render → Environment में GEMINI_API_KEY या GROQ_API_KEY डालें।");
  $("#alerts").innerHTML = al.map(a => `<div class="alert">${a}</div>`).join("");
  $("#siteLink").innerHTML = `<a href="${OV.base}/" target="_blank">${esc(OV.settings.site_name)} ↗</a>`;
}

async function loadOverview() {
  OV = await api("/api/overview");
  if (!$("#agents").children.length) buildAgents(OV.agents);
  fillForms(OV.settings); renderPosts(); renderSystem(); renderTopicLog(); renderRadar(); updateStatus();
  if (!document.activeElement?.closest?.("#shareCards")) renderShare();
}

/* ---------------------------------------------------------------- live polling */
async function pollLive() {
  try {
    LIVE = await api("/api/live?after=" + lastId);
    renderAgents(LIVE.state);
    if (LIVE.events.length) {
      const fresh = LIVE.events.filter(e => Date.now() + serverSkew - new Date(e.at).getTime() < 20000);
      addEvents(LIVE.events, !firstLive);
      if (firstLive === false && fresh.some(e => e.kind === "ok" && /लाइव|रन पूरा/.test(e.msg))) loadOverview();
      lastId = LIVE.events[LIVE.events.length - 1].id;
    }
    if (OV) renderStats(LIVE.stats);
    firstLive = false;
  } catch (e) { /* network hiccup */ }
  setTimeout(pollLive, LIVE?.state.running ? 1500 : 3000);
}

/* ---------------------------------------------------------------- actions */
$("#power").onchange = async e => {
  const on = e.target.checked;
  await api("/api/toggle", {method: "POST", body: JSON.stringify({enabled: on})});
  OV.settings.enabled = on; updateStatus(); toast(on ? "🟢 एजेंट चालू" : "🔴 एजेंट बंद");
};
$("#runNow").onclick = async () => {
  const r = await api("/api/run", {method: "POST", body: JSON.stringify({posts: +$("#runPosts").value || 1})});
  toast(r.ok ? "▶ एजेंट्स काम पर लग गए!" : r.msg);
  $$(".tab")[0].click();
};
$("#stopBtn").onclick = async () => { await api("/api/stop", {method: "POST"}); toast("⏹ रोक रहा है…"); };
$("#aiCheck").onclick = async () => {
  const b = $("#aiCheck"); b.disabled = true; b.textContent = "⏳ चेक कर रहा है… (30 सेकंड तक)";
  try {
    const r = await api("/api/llm/check", {method: "POST"});
    $("#aiCheckOut").innerHTML = r.ok ? Object.entries(r.results).map(([n, x]) => `<div class="tl"><span class="st ${x.ok ? "published" : "failed"}">${x.ok ? "✅ चल रहा" : "❌ फेल"}</span>
      <span class="t"><b>${esc(n)}</b> ${x.ok ? "· मॉडल: " + esc(x.model || "") : ""}</span><span class="why" title="${esc(x.error || "")}">${esc((x.error || "").slice(0, 140))}</span></div>`).join("")
      : `<p class="err" style="color:var(--red)">${esc(r.error)}</p>`;
  } finally { b.disabled = false; b.textContent = "🧪 AI चेक करो — कौन सी key चल रही है"; }
};
$("#genKey").onclick = () => { $("#indexnow_key").value = [...crypto.getRandomValues(new Uint8Array(16))].map(b => b.toString(16).padStart(2, "0")).join(""); };

async function save(fields, extra, flag) {
  const data = {...extra};
  fields.forEach(k => { const el = $("#" + k); if (el) data[k] = el.type === "number" || el.tagName === "SELECT" && /^\d+$/.test(el.value) ? +el.value : el.value; });
  const r = await api("/api/settings", {method: "POST", body: JSON.stringify(data)});
  OV.settings = r.settings; fillForms(r.settings); renderSystem();
  $(flag).textContent = "✓ सेव हो गया"; setTimeout(() => $(flag).textContent = "", 2500); toast("💾 सेव हो गया");
}
$("#saveControl").onclick = () => save(CONTROL, {
  topic_source: $("input[name=topic_source]:checked")?.value || "trends_then_queue",
  languages: $$("#langBoxes input:checked").map(c => c.value),
  topic_queue: $("#topic_queue").value, blocked_keywords: $("#blocked_keywords").value,
}, "#savedControl");
$("#saveSite").onclick = () => save(SITE, {
  adsense_slots: {in_article_top: $("#slot_top").value.trim(), in_article_middle: $("#slot_mid").value.trim(), in_article_bottom: $("#slot_bot").value.trim()},
  custom_ads: Object.fromEntries(CA_KEYS.map(k => [k, $("#ca_" + k).value])),
  ads_txt_extra: $("#ads_txt_extra").value,
  social_profiles: $("#social_profiles").value,
}, "#savedSite");

loadOverview().then(() => { pollLive(); loadViews(); });
setInterval(loadOverview, 30000);
