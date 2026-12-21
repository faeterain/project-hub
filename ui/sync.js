var TOKEN = "__TOKEN__";
var LOOK_KEY = "hub.look";
var DOC_FONT_KEY = "hub.doc.fontSize", DOC_FONT_STEPS = [12, 13, 14, 15, 16, 18, 20, 22, 24], DOC_FONT_DEFAULT = 15;
function currentLook(){
  return document.documentElement && document.documentElement.getAttribute("data-look") === "clear" ? "clear" : "default";
}
function applyLook(clear){
  var look = clear ? "clear" : "default";
  if (document.documentElement) document.documentElement.setAttribute("data-look", look);
  if (document.querySelectorAll) {
    document.querySelectorAll("dialog.viewer iframe").forEach(function(f){
      try { if (f.contentWindow) f.contentWindow.postMessage({hubLook:look}, "*"); } catch (e) {}
    });
  }
}
function currentDocFontSize(){
  try {
    var n = parseInt(localStorage.getItem(DOC_FONT_KEY), 10);
    if (n >= 12 && n <= 24) return n;
  } catch (e) {}
  return DOC_FONT_DEFAULT;
}
function setDocFontSize(px){
  var n = Math.min(24, Math.max(12, Math.round(px)));
  try { localStorage.setItem(DOC_FONT_KEY, String(n)); } catch (e) {}
  if (document.querySelectorAll) {
    document.querySelectorAll("dialog.viewer iframe").forEach(function(f){
      try { if (f.contentWindow) f.contentWindow.postMessage({hubFontSize:n}, "*"); } catch (e) {}
    });
  }
  return n;
}
try { applyLook(localStorage.getItem(LOOK_KEY) === "clear"); } catch (e) {}
var folders = [];
var openFolders = new Set(), folderProject, dragProject = null;
var DATA = [], projects = [], pins = [], pending = 0, warnings = [], pinnedFiles = [];
var previousSessions = new Map();
var sessionCache = new Map(), sessionRequests = new Map(), cacheEpoch = 0;
var views = {}, viewKey = "", viewSeq = 0, searchTimer, pendingView = null;
var counts = {docs:0, links:0}, countsKey = "", countsRequest = "", countsFilter = "";
var dataVersion = 0, pendingData = null, dragging = false, POLL_MS = window.HUB_POLL_MS || 5000;
var stale = false, loadSeq = 0, syncTimer = null, ticking = false, syncStopped = false, toastKind = null, hubDismissed = false, pointerDown = false, kbdNav = false, focusBeforeToast = null;
var STALE_MSG = "Hub không làm mới được dữ liệu, đang hiện bản cũ.";
var COLORS = {"Document":"#b26bff","MyOpp":"#ff8a3d","Task planner":"#4cc3ff","C-CodeX":"#7c8cff","ZP TH EDI":"#2fd4c0","Presale":"#ff8a3d","Web / Dojo":"#ff6fb5","Personal":"#ffd166","Chưa phân loại":"#777570"};
var state = {project:null, tab:"over", q:"", ext:"", sort:"date", open:null, from:"", to:"", tool:"", limit:30, range:"", allDocs:false, showDraft:false, oldOpen:false};
var nav = document.querySelector("nav"), main = document.querySelector("main");
var FILE_ICON = "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zm0 0v5h5";
var PIN_ICON = "M9 4h6l-1 6 4 4H6l4-4zM12 14v6";
var COPY_ICON = "M9 9h10v10H9zM5 15V5h10", CHECK_ICON = "M5 12l5 5 9-10";
var CHEVRON_ICON = "M9 6l6 6-6 6";
var SEARCH_ICON = "M21 21l-4.3-4.3M11 18a7 7 0 1 1 0-14 7 7 0 0 1 0 14z";
var BRAND_ICON = "M12 3L3 8l9 5 9-5-9-5zM3 13l9 5 9-5M3 18l9 5 9-5";
var MORE_ICON = "M6 12a.75.75 0 1 0 .01 0M12 12a.75.75 0 1 0 .01 0M18 12a.75.75 0 1 0 .01 0";
var CLOSE_ICON = "M18 6L6 18M6 6l12 12";
var SIDEBAR_ICON = "M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zM9 5v14";
var EXTERNAL_ICON = "M14 4h6v6M10 14L20 4M19 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h5";
var EXPAND_ICON = "M8 3H5a2 2 0 0 0-2 2v3M16 3h3a2 2 0 0 1 2 2v3M8 21H5a2 2 0 0 1-2-2v-3M16 21h3a2 2 0 0 0 2-2v-3";
var SHRINK_ICON = "M4 14h4v4M20 14h-4v4M4 10h4V6M20 10h-4V6";
var MINUS_ICON = "M5 12h14";
var PLUS_ICON = "M12 5v14M5 12h14";
var EMPTY_ICON = "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z";
var lastPinnedPath = "", justPinnedPath = "", pinFlashTimer = null, justOpenedId = null, toggledSession = null, toggledFolder = null, prevTabBounds = null, prevTabDir = 0, errSeq = 0;

function prefersMotion(){
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: no-preference)").matches;
}
function springProgress(stiffness, damping, mass, duration, steps){
  var w0 = Math.sqrt(stiffness / mass), zeta = damping / (2 * Math.sqrt(stiffness * mass)), out = [];
  for (var i = 0; i <= steps; i++) {
    var t = duration * i / steps, x;
    if (zeta < 1) {
      var wd = w0 * Math.sqrt(1 - zeta * zeta);
      x = 1 - Math.exp(-zeta * w0 * t) * (Math.cos(wd * t) + (zeta * w0 / wd) * Math.sin(wd * t));
    } else {
      x = 1 - Math.exp(-w0 * t) * (1 + w0 * t);
    }
    out.push(i === 0 ? 0 : i === steps ? 1 : x);
  }
  return out;
}
function animateChevron(chev, wasOpen){
  if (!chev || !prefersMotion() || typeof requestAnimationFrame !== "function") return;
  chev.classList.add(wasOpen ? "chev-from-open" : "chev-from-closed");
  requestAnimationFrame(function(){
    if (!chev.isConnected) return;
    chev.getBoundingClientRect();
    requestAnimationFrame(function(){
      chev.classList.remove("chev-from-open", "chev-from-closed");
    });
  });
}
function sortedSessions(items){ return items.slice().sort(function(a,b){ return b.end.localeCompare(a.end); }); }
async function loadAll(){
  for (var attempt = 0; attempt < 8; attempt++) {
    var meta = await api("/api/meta"), items = [], cursor = null, consistent = true;
    do {
      var page = await api("/api/sessions?limit=200" + (cursor === null ? "" : "&cursor=" + encodeURIComponent(cursor)));
      if (page.version !== meta.version) { consistent = false; break; }
      items = items.concat(page.items); cursor = page.next_cursor;
    } while (cursor !== null);
    if (consistent) return Object.assign({}, meta, {sessions:sortedSessions(items), clearCache:true});
  }
  throw new Error("Dữ liệu đang thay đổi, hãy thử lại");
}
async function changedData(){
  var delta = await api("/api/changes?since=" + encodeURIComponent(dataVersion));
  if (delta.reset || delta.changed.length > 20) return loadAll();
  var details = await Promise.all(delta.changed.map(function(id){ return api("/api/session/" + encodeURIComponent(id)); }));
  var meta = await api("/api/meta");
  if (meta.version !== delta.version || details.some(function(d){ return d.version !== delta.version; })) return loadAll();
  var ids = delta.changed.concat(delta.removed);
  var items = DATA.filter(function(s){ return !ids.includes(s.id); });
  details.forEach(function(d){ items = items.concat(d.summaries); });
  return Object.assign({}, meta, {sessions:sortedSessions(items), invalidIds:ids, details:details});
}
function listParams(query){
  var p = new URLSearchParams({project:state.project || "", from:state.from, to:state.to, tool:state.tool, drafts:state.showDraft ? "1" : "0"});
  if (query) {
    p.set("q", state.q);
    if (state.ext) p.set("ext", state.ext);
    if (state.sort && state.sort !== "date") p.set("sort", state.sort);
  }
  return p;
}
function viewBlocked(){
  return dragging || pointerDown || hasMainSelection() || !!document.querySelector("dialog[open]");
}
function displayViews(bodyOnly){
  if (viewBlocked()) { pendingView = true; return; }
  pendingView = null;
  var search = main.querySelector("input[type=search]");
  if (search && document.activeElement === search) {
    var box = main.querySelector("#results");
    if (box) { var sx = window.scrollX, sy = window.scrollY; renderBody(box); window.scrollTo(sx, sy); }
    return;
  }
  render(true);
}
function updateCounts(){
  main.querySelector("header .sub").textContent = sessions(state.project).length + " phiên · " + counts.docs + " tài liệu · " + counts.links + " link";
  main.querySelector('[data-tab="docs"]').textContent = "Tài liệu (" + counts.docs + ")";
  main.querySelector('[data-tab="links"]').textContent = "Link (" + counts.links + ")";
  var tabs = main.querySelector(".tabs");
  if (tabs && typeof syncTabIndicator === "function") syncTabIndicator(tabs, "counts");
}
function ensureViews(){
  var filter = listParams(true).toString(), key = filter + "|" + dataVersion;
  if (key !== viewKey) {
    viewKey = key; viewSeq++;
    Object.keys(views).forEach(function(k){
      if (views[k].filter !== filter) delete views[k];
      else views[k].dirty = true;
    });
  }
  // header and tab counts ignore the search box
  var totals = listParams(false).toString();
  if (countsFilter !== totals) {
    countsFilter = totals; countsKey = ""; counts = {docs:0, links:0};
  }
  if (searchTimer) return;
  var ck = totals + "|" + dataVersion;
  if (ck !== countsKey && ck !== countsRequest) {
    countsRequest = ck;
    var cp = listParams(false); cp.set("limit", "1");
    Promise.all([api("/api/docs?" + cp), api("/api/links?" + cp)]).then(function(r){
      if (ck !== listParams(false).toString() + "|" + dataVersion) return;
      if (r[0].version !== r[1].version) return;
      counts = {docs:r[0].total, links:r[1].total}; countsKey = ck; updateCounts();
    }).catch(function(){}).finally(function(){ if (countsRequest === ck) countsRequest = ""; });
  }
  var kind = state.tab === "over" ? "overview" : state.tab === "docs" ? "docs" : "links";
  requestView(kind, false);
  if (state.tab === "docs" && state.oldOpen) requestView("old", false);
}
function requestView(kind, more, target){
  var v = views[kind] || (views[kind] = {filter:listParams(true).toString(), items:[], total:0, old_total:0, dirty:true});
  var baseLimit = kind === "overview" ? 20 : 50;
  if (v.busy && v.busy.seq === viewSeq) {
    if (more && v.dirty) v.busy.target = v.items.length + baseLimit;
    return;
  }
  if (!more && !v.dirty) return;
  if (more && !target) target = v.items.length + baseLimit;
  var seq = viewSeq, key = viewKey, p = listParams(true);
  var cursor = more && !v.dirty ? v.next_cursor : null;
  if (more && cursor === null && !v.dirty) return;
  p.set("limit", cursor === null ? Math.min(200, Math.max(baseLimit, target || v.items.length)) : baseLimit);
  if (kind !== "links") p.set("old", kind === "old" ? "1" : "0");
  if (cursor !== null) p.set("cursor", cursor);
  var ticket = {seq:seq, target:target};
  v.busy = ticket;
  api((kind === "links" ? "/api/links?" : "/api/docs?") + p).then(function(r){
    if (seq !== viewSeq || key !== viewKey) return;
    if (cursor !== null && v.version !== r.version) { v.dirty = true; v.busy = null; requestView(kind, true, ticket.target); return; }
    var seen = new Set();
    v.items = (cursor === null ? r.items : v.items.concat(r.items)).filter(function(f){ var id = f.path || f.url; if (seen.has(id)) return false; seen.add(id); return true; });
    v.total = r.total; v.old_total = r.old_total || 0; v.exts = r.exts || v.exts || []; v.next_cursor = r.next_cursor; v.version = r.version; v.dirty = false; v.error = false;
    if (ticket.target > v.items.length && v.next_cursor && r.items.length) {
      v.busy = null; requestView(kind, true, ticket.target);
    }
    displayViews(true);
  }).catch(function(){ if (seq === viewSeq) { v.error = true; displayViews(); } }).finally(function(){ if (v.busy === ticket) v.busy = null; });
}
function moreButton(kind){
  var v = views[kind];
  if (!v || (!v.error && !v.next_cursor)) return null;
  return el("button", {text:v.error ? "Thử lại" : "Tải thêm", on:function(){ requestView(kind, !v.error || !v.dirty); }});
}
function moreRow(kind){
  var btn = moreButton(kind);
  return btn ? el("div", {class:"card-more"}, btn) : null;
}

function el(tag, attrs){
  var e = document.createElement(tag);
  for (var k in attrs || {}) { if (k === "text") e.textContent = attrs[k]; else if (k === "on") e.onclick = attrs[k]; else e.setAttribute(k, attrs[k]); }
  for (var i = 2; i < arguments.length; i++) if (arguments[i]) e.append(arguments[i]);
  return e;
}
function icon(d){
  var s = document.createElementNS("http://www.w3.org/2000/svg", "svg"), p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); p.setAttribute("d", d); s.append(p); return s;
}
function skel(w, h, cls){
  return el("span", {class:"skel" + (cls ? " " + cls : ""), style:"display:block;width:" + w + ";height:" + h, "aria-hidden":"true"});
}
function skeletonItems(n){
  var widths = ["62%", "78%", "54%", "70%"], out = [];
  for (var i = 0; i < n; i++) {
    out.push(el("div", {class:"skel-item", "aria-hidden":"true"}, skel(widths[i % widths.length], "13px"), skel("42%", "11px")));
  }
  return out;
}
function workspaceSkeleton(){
  var left = el("section", {class:"card"}, el("div", {class:"head"}, skel("130px", "14px"), skel("90px", "12px")));
  skeletonItems(4).forEach(function(item){ left.append(item); });
  var right = el("section", {class:"card"}, el("div", {class:"head"}, skel("110px", "14px")));
  skeletonItems(3).forEach(function(item){ right.append(item); });
  return el("div", {class:"loading-state", role:"status"},
    el("span", {class:"sr-only", text:"Đang đọc log…"}),
    el("div", {class:"skel-head", "aria-hidden":"true"},
      el("div", {style:"display:grid;gap:8px"}, skel("200px", "24px"), skel("160px", "12px")),
      el("div", {class:"tools"}, skel("240px", "36px"), skel("150px", "36px"))),
    el("div", {class:"skel-bar", "aria-hidden":"true"}, skel("110px", "32px"), skel("120px", "32px")),
    el("section", {class:"card skel-resume", "aria-hidden":"true"}, skel("180px", "12px"), skel("58%", "18px"), skel("42%", "13px")),
    el("div", {class:"skel-grid", "aria-hidden":"true"}, left, right));
}
function navSkeleton(){
  var list = el("div", {class:"nav-skel", "aria-hidden":"true"});
  ["78%", "64%", "86%", "56%", "72%"].forEach(function(w){ list.append(skel(w, "34px")); });
  return el("div", {}, el("div", {class:"brand"}, icon(BRAND_ICON), el("span", {text:"Project Hub"})), list);
}
function isViewLoading(kind){
  var v = views[kind];
  return !!(v && v.busy && v.dirty && !v.items.length && !v.error);
}
function when(iso){
  if (!iso) return "Không rõ ngày";
  var d = new Date(iso), now = new Date();
  var days = Math.round((new Date(now.toDateString()) - new Date(d.toDateString())) / 864e5);
  var hm = d.toTimeString().slice(0,5);
  if (days === 0) return "Hôm nay " + hm;
  if (days === 1) return "Hôm qua " + hm;
  return ("0"+d.getDate()).slice(-2) + "/" + ("0"+(d.getMonth()+1)).slice(-2) + " " + hm;
}
function day(d){ d = new Date(d); return d.getFullYear() + "-" + ("0"+(d.getMonth()+1)).slice(-2) + "-" + ("0"+d.getDate()).slice(-2); }
function inRange(from, to){ return (!state.from || day(to) >= state.from) && (!state.to || day(from) <= state.to); }
function lastDays(n){ var d = new Date(); d.setDate(d.getDate() - n + 1); return day(d); }
function dur(m){ return m < 60 ? m + " phút" : Math.floor(m/60) + "g " + (m%60) + "p"; }
function tok(n){ return n >= 1e6 ? (n/1e6).toFixed(1) + "M" : Math.round(n/1e3) + "k"; }
function base(p){ return p.split("/").pop(); }
function dir(p){ var a = p.split("/"); a.pop(); return a.join("/"); }
function match(){ var q = state.q.toLowerCase(); return Array.prototype.join.call(arguments, " ").toLowerCase().indexOf(q) >= 0; }

var params = new URLSearchParams(location.search);
state.from = params.get("from") || ""; state.to = params.get("to") || "";
if (state.from || state.to) state.range = "custom";
async function api(path, body, timeoutMs){
  if (timeoutMs === undefined && body === undefined) timeoutMs = 10000;
  var opts = {headers:{"X-Hub-Token":TOKEN}}, timer = null;
  if (body !== undefined) { opts.method = "POST"; opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  if (timeoutMs) {
    var ctrl = new AbortController();
    opts.signal = ctrl.signal;
    timer = setTimeout(function(){ ctrl.abort(); }, timeoutMs);
  }
  try {
    var response = await fetch(path, opts), data = {};
    try { data = await response.json(); } catch (e) { if (opts.signal && opts.signal.aborted) throw e; }
    if (!response.ok) {
      var err = new Error(data.error || "Không thể hoàn tất yêu cầu");
      err.status = response.status;
      throw err;
    }
    return data;
  } finally {
    if (timer) clearTimeout(timer);
  }
}
// count focus as reading only after keyboard navigation
document.addEventListener("keydown", function(e){
  if (e.key === "Tab" || e.key === "ArrowUp" || e.key === "ArrowDown" || e.key === "ArrowLeft" || e.key === "ArrowRight") kbdNav = true;
}, true);
document.addEventListener("pointerdown", function(e){
  kbdNav = false;
  if (e.button === 0) pointerDown = true;
}, true);
function clearPointer(){ pointerDown = false; setTimeout(maybeFlush, 0); }
window.addEventListener("pointerup", clearPointer);
window.addEventListener("pointercancel", clearPointer);
window.addEventListener("contextmenu", clearPointer);
window.addEventListener("pointermove", function(e){ if (e.buttons === 0 && pointerDown) clearPointer(); });
window.addEventListener("blur", clearPointer);
document.addEventListener("selectionchange", maybeFlush);
function describeFocus(ae){
  if (!ae || ae === document.body || ae === main || ae === nav) return null;
  var info = {node:ae};
  if (nav.contains(ae)) {
    info.in = "nav";
    if (ae.dataset && ae.dataset.proj) info.sel = '.proj[data-proj="' + CSS.escape(ae.dataset.proj) + '"]';
    else if (ae.dataset && ae.dataset.move) info.sel = '[data-move="' + CSS.escape(ae.dataset.move) + '"]';
    else if (ae.dataset && ae.dataset.toggle) info.sel = '[data-toggle="' + CSS.escape(ae.dataset.toggle) + '"]';
    else if (ae.dataset && ae.dataset.menu) info.sel = '[data-menu="' + CSS.escape(ae.dataset.menu) + '"]';
    else if (ae.classList && ae.classList.contains("newgroup")) info.sel = ".newgroup";
    else if (ae.classList && ae.classList.contains("newfolder")) info.sel = ".newfolder";
    else if (ae.classList && ae.classList.contains("look-toggle")) info.sel = ".look-toggle";
  } else if (main.contains(ae)) {
    info.in = "main";
    if (ae.type === "search") { info.sel = "input[type=search]"; info.start = ae.selectionStart; info.end = ae.selectionEnd; info.dir = ae.selectionDirection; }
    else if (ae.dataset && ae.dataset.id) info.sel = 'tr.s[data-id="' + CSS.escape(ae.dataset.id) + '"]';
    else if (ae.dataset && ae.dataset.rename) info.sel = '[data-rename="' + CSS.escape(ae.dataset.rename) + '"]';
    else if (ae.dataset && ae.dataset.tab) info.sel = '.tabs button[data-tab="' + CSS.escape(ae.dataset.tab) + '"]';
    else if (ae.getAttribute && ae.getAttribute("aria-label")) info.sel = ae.tagName.toLowerCase() + '[aria-label="' + CSS.escape(ae.getAttribute("aria-label")) + '"]';
    else if (ae.classList && ae.classList.contains("doc-name") && ae.title) info.sel = '.doc-name[title="' + CSS.escape(ae.title) + '"]';
    else if (ae.tagName === "BUTTON") info.text = ae.textContent;
  }
  return info;
}
function restoreFocus(info){
  if (!info) return false;
  var target = info.node && info.node.isConnected ? info.node : null;
  if (!target && info.in) {
    var root = info.in === "nav" ? nav : main;
    if (info.sel) target = root.querySelector(info.sel);
    else if (info.text !== undefined) target = Array.prototype.find.call(root.querySelectorAll("button"), function(b){ return b.textContent === info.text; }) || null;
  }
  if (!target) return false;
  target.focus({preventScroll:true});
  if (info.start !== null && info.start !== undefined && target.setSelectionRange) {
    try { target.setSelectionRange(info.start, info.end, info.dir || "none"); } catch (e) {}
  }
  return true;
}
document.addEventListener("focusin", function(e){
  var t = document.getElementById("toast");
  if (t && t.contains(e.target)) return;
  focusBeforeToast = describeFocus(e.target);
});
document.addEventListener("focusout", function(e){
  var t = document.getElementById("toast");
  if (!e.relatedTarget && (!t || !t.contains(e.target))) focusBeforeToast = null;
});
function hasMainSelection(){
  var sel = window.getSelection && window.getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount) return false;
  var r = sel.getRangeAt(0);
  return main.contains(r.startContainer) || main.contains(r.endContainer) || main.contains(r.commonAncestorContainer);
}
function isReading(){
  var ae = document.activeElement;
  var inMain = ae && ae !== main && main.contains(ae);
  var inNav = ae && ae !== nav && nav.contains(ae);
  return !!(document.querySelector("dialog[open]") || main.querySelector("tr.d, [data-copied]") || dragging || pointerDown ||
    main.querySelector("table:hover, .item:hover") || hasMainSelection() ||
    ((inMain || inNav) && ae.matches && ((kbdNav && ae.matches(":focus-visible")) || (inMain && ae.matches("input, select")))));
}
function mountToast(){
  var host = document.querySelector("dialog[open]") || document.body;
  ["toast", "error-toast"].forEach(function(id){
    var t = document.getElementById(id);
    if (t && t.parentElement !== host) host.append(t);
  });
}
function onDialogClose(dlg){
  var t = document.getElementById("toast");
  if (t && toastKind === "doc") hideToast("doc");
  else if (t && dlg.contains(t)) (document.querySelector("dialog[open]") || document.body).append(t);
  var et = document.getElementById("error-toast");
  if (et && dlg.contains(et)) (document.querySelector("dialog[open]") || document.body).append(et);
}
function showHubToast(){
  if (syncStopped || !pendingData || hubDismissed) return;
  showToast("Có cập nhật mới", [{text:"Cập nhật", on:flushPending}], "hub");
}
function hideToast(kind){
  if (kind === "error") {
    var et = document.getElementById("error-toast");
    if (et) et.remove();
    return;
  }
  var t = document.getElementById("toast");
  if (!t || (kind && toastKind !== kind)) return;
  var prev = toastKind;
  t.remove();
  toastKind = null;
  if (prev === "doc" && isReading()) showHubToast();
}
function showToast(text, actions, kind){
  kind = kind || "hub";
  if (kind === "error") {
    var prevErr = document.getElementById("error-toast");
    if (prevErr) prevErr.remove();
    var ebox = el("div", {id:"error-toast", role:"alert"}, el("span", {text:text}),
      el("button", {type:"button", class:"toast-close", "aria-label":"Đóng thông báo lỗi", title:"Đóng thông báo", on:function(){ hideToast("error"); }}, icon(CLOSE_ICON)));
    (document.querySelector("dialog[open]") || document.body).append(ebox);
    return;
  }
  var cur = document.getElementById("toast");
  if (kind === "hub" && cur) return;
  if (cur) cur.remove();
  toastKind = kind;
  var box = el("div", {id:"toast", role:"status"}, el("span", {text:text}));
  (actions || []).forEach(function(a){
    var fn = a.on === location.reload ? function(){ location.reload(); } : a.on;
    box.append(el("button", {class:"primary", text:a.text, on:fn}));
  });
  box.append(el("button", {class:"toast-close", "aria-label":"Đóng thông báo", title:"Đóng thông báo", on:function(){
    if (kind === "hub") hubDismissed = true;
    hideToast(kind);
    var close = document.querySelector("dialog.viewer[open] .vhead > button:last-child");
    if (close) close.focus({preventScroll:true});
  }}, icon(CLOSE_ICON)));
  (document.querySelector("dialog[open]") || document.body).append(box);
}
function updateNote(){
  var note = main.querySelector(".note");
  if (!warnings.length && !stale) { if (note) note.remove(); return; }
  if (!note) {
    note = el("div", {class:"note"});
    var hdr = main.querySelector("header");
    if (hdr) hdr.after(note); else main.prepend(note);
  }
  note.textContent = "";
  if (warnings.length) note.append(el("div", {text:warnings.join(" · ")}));
  if (stale) note.append(el("div", {text:STALE_MSG}));
}
function setStale(next){
  if (stale === next) return;
  stale = next;
  updateNote();
}
function applyData(data){
  // Any applied snapshot invalidates reads started against the previous one.
  loadSeq++;
  cacheEpoch++;
  sessionRequests.clear();
  sessionCache.forEach(function(d,id){ previousSessions.set(id,d); });
  if (data.clearCache) sessionCache.clear();
  (data.invalidIds || []).forEach(function(id){ sessionCache.delete(id); });
  (data.details || []).forEach(function(d){ sessionCache.set(d.id, d); });
  pinnedFiles = data.pinned || [];
  previousSessions.forEach(function(d,id){ if (!data.sessions.some(function(s){ return s.id === id; })) previousSessions.delete(id); });
  DATA = data.sessions; projects = data.projects; folders = data.folders || []; pins = data.pins; pending = data.pending; warnings = data.warnings;
  if (data.version !== undefined) dataVersion = data.version;
  if (!projects.includes(state.project)) state.project = projects[0] || null;
  if (state.open !== null && !sessions(state.project).some(function(s){ return s.id === state.open; })) state.open = null;
  render(true);
  document.querySelectorAll("dialog.viewer[open]").forEach(function(d){ if (d.refreshDrawer) d.refreshDrawer(); });
}
function flushPending(e){
  if (!pendingData && !pendingView) return;
  var data = pendingData, fromKeyboard = !!(e && e.type === "click" && e.detail === 0), savedFocus = focusBeforeToast;
  pendingData = null;
  hubDismissed = false;
  hideToast("hub");
  pendingView = null;
  if (data) applyData(data);
  else {
    render(true);
    document.querySelectorAll("dialog.viewer[open]").forEach(function(d){ if (d.refreshDrawer) d.refreshDrawer(); });
  }
  if (fromKeyboard && !restoreFocus(savedFocus)) {
    var fallback = document.querySelector("dialog[open]") || main;
    if (!fallback.hasAttribute("tabindex")) {
      fallback.setAttribute("tabindex", "-1");
      fallback.addEventListener("blur", function(){ fallback.removeAttribute("tabindex"); }, {once:true});
    }
    fallback.focus({preventScroll:true});
  }
}
function maybeFlush(){
  if (pendingData && !isReading()) flushPending();
  else if (pendingView && !viewBlocked()) displayViews();
}
function stopSync(){
  syncStopped = true;
  if (syncTimer) { clearInterval(syncTimer); syncTimer = null; }
  document.removeEventListener("visibilitychange", onVisibility);
}
async function syncTick(){
  if (syncStopped || document.hidden || ticking) return;
  ticking = true;
  var seq = loadSeq;
  try {
    var v = await api("/api/version", undefined, 10000);
    setStale(!!v.stale);
    if (v.version != dataVersion && (!pendingData || v.version != pendingData.version)) {
      var data = await changedData();
      if (seq !== loadSeq) return;
      if (isReading()) {
        pendingData = data;
        showHubToast();
      } else {
        pendingData = null;
        hubDismissed = false;
        hideToast("hub");
        applyData(data);
      }
    }
    ensureViews();
    maybeFlush();
  } catch (err) {
    if (err && err.status === 403) {
      stopSync();
      showToast("Hub đã khởi động lại", [{text:"Tải lại trang", on:function(){ location.reload(); }}], "restart");
    }
  } finally {
    ticking = false;
  }
}
function onVisibility(){
  if (!document.hidden) syncTick();
}
function startSync(){
  if (syncTimer || syncStopped) return;
  syncTimer = setInterval(syncTick, POLL_MS);
  document.addEventListener("visibilitychange", onVisibility);
}
async function load(){
  var seq = ++loadSeq;
  if (!DATA.length && main && typeof main.append === "function") {
    main.textContent = "";
    main.append(workspaceSkeleton());
    if (!projects.length && nav && typeof nav.append === "function") { nav.textContent = ""; nav.append(navSkeleton()); }
  }
  try {
    var data = await loadAll();
    if (state.open && data.sessions.some(function(s){ return s.id === state.open; })) {
      var detail = await api("/api/session/" + encodeURIComponent(state.open));
      if (detail.version === data.version) data.details = [detail];
    }
    if (seq !== loadSeq) return;
    pendingData = null; pendingView = null;
    hubDismissed = false;
    hideToast("hub");
    applyData(data);
  } catch (error) {
    if (seq !== loadSeq) return;
    if (!DATA.length) {
      main.textContent = "";
      if (!projects.length && nav && nav.querySelector && nav.querySelector(".nav-skel")) nav.textContent = "";
    }
    var oldError = main.querySelector(".load-error");
    if (oldError) oldError.remove();
    main.append(el("div", {class:"load-error"}, el("p", {text:"Không đọc được dữ liệu: " + error.message}), el("button", {class:"primary", text:"Thử lại", on:load})));
  }
}
async function change(path, body, onError){
  try { var result = await api(path, body); await load(); return result; }
  catch (error) {
    if (path === "/api/folder" && error.status === 404) await load();
    else if (onError) onError(error);
    else showToast("Không thể hoàn tất: " + error.message, [], "error");
    return null;
  }
}
function sessionDetail(s){
  if (sessionCache.has(s.id)) return Promise.resolve(sessionCache.get(s.id));
  if (sessionRequests.has(s.id)) return sessionRequests.get(s.id);
  var epoch = cacheEpoch;
  var req = api("/api/session/" + encodeURIComponent(s.id)).then(function(d){
    if (epoch !== cacheEpoch) return sessionDetail(s);
    sessionCache.set(s.id, d); return d;
  }).finally(function(){ if (sessionRequests.get(s.id) === req) sessionRequests.delete(s.id); });
  sessionRequests.set(s.id, req); return req;
}
function getSessionFiles(s){ return sessionDetail(s).then(function(d){ return d.files; }); }
function getSessionUrls(s){ return sessionDetail(s).then(function(d){ return d.urls; }); }
function projectFiles(){ return (views[state.tab === "over" ? "overview" : "docs"] || {items:[]}).items; }
function projectLinks(){ return (views.links || {items:[]}).items; }
function visible(s){ return inRange(s.start, s.end) && (!state.tool || s.tool === state.tool); }
function sessions(p){ return DATA.filter(function(s){ return s.project === p && visible(s); }); }
function collect(list, key, id, project, ignoreRange){
  var seen = {}, out = [];
  list.forEach(function(s){
    ((sessionCache.get(s.id) || {})[key] || []).forEach(function(x){
      if (!seen[x[id]] && (!project || x.project === project) && (key !== "files" || state.showDraft || !x.draft) && (ignoreRange || !x.at || !project || inRange(x.at, x.at))) {
        seen[x[id]] = 1; out.push(Object.assign({}, x, {session:s.title, session_id:s.id}));
      }
    });
  });
  return out.sort(function(a,b){ return b.at.localeCompare(a.at); });
}
function markCopied(btn){
  if (!btn) return;
  if (btn._copyTimer) clearTimeout(btn._copyTimer);
  if (btn.setAttribute) btn.setAttribute("data-copied", "1");
  if (btn.classList.contains("pin")) {
    btn.classList.remove("icon-pop");
    btn.replaceChildren(icon(CHECK_ICON));
    btn.classList.add("copied");
    if (btn.offsetWidth) btn.classList.add("icon-pop");
    btn._copyTimer = setTimeout(function(){
      btn.classList.remove("icon-pop", "copied");
      if (btn.removeAttribute) btn.removeAttribute("data-copied");
      btn.replaceChildren(icon(COPY_ICON));
      btn._copyTimer = null;
      if (typeof maybeFlush === "function") maybeFlush();
    }, 1200);
    return;
  }
  if (btn._copyLabel === undefined) {
    btn._copyLabel = btn.textContent;
    btn._copyMinW = btn.style.minWidth;
    var w = btn.getBoundingClientRect().width;
    if (w) btn.style.minWidth = Math.ceil(w) + "px";
  }
  btn.textContent = "Đã chép";
  if (prefersMotion()) {
    btn.classList.remove("btn-confirm");
    if (btn.offsetWidth) btn.classList.add("btn-confirm");
    btn.addEventListener("animationend", function(){ btn.classList.remove("btn-confirm"); }, {once:true});
  }
  btn._copyTimer = setTimeout(function(){
    btn.textContent = btn._copyLabel;
    btn.classList.remove("btn-confirm");
    if (btn.removeAttribute) btn.removeAttribute("data-copied");
    btn.style.minWidth = btn._copyMinW || "";
    btn._copyLabel = undefined;
    btn._copyMinW = undefined;
    btn._copyTimer = null;
    if (typeof maybeFlush === "function") maybeFlush();
  }, 1200);
}
function copy(text, btn){
  if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
    showManualCopy(text, btn);
    return;
  }
  try {
    Promise.resolve(navigator.clipboard.writeText(text)).then(
      function(){ markCopied(btn); },
      function(){ showManualCopy(text, btn); }
    );
  } catch (e) {
    showManualCopy(text, btn);
  }
}
function resumeButton(s, cls){
  var b = el("button", {class:cls || "", text:"Chép lệnh mở lại"});
  var cmd = {Claude:"claude --resume ", Codex:"codex resume ", agy:"agy --conversation "}[s.tool];
  b.onclick = function(e){ e.stopPropagation(); copy(cmd + s.id, b); };
  return b;
}
