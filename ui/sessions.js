function pinned(path){ return pins.some(function(p){ return p.path === path && p.project === state.project; }); }
function pinButton(f){
  var on = pinned(f.path), label = (on ? "Bỏ ghim " : "Ghim ") + base(f.path);
  var popping = on && justPinnedPath === f.path;
  if (popping) justPinnedPath = "";
  var b = el("button", {class:"pin" + (popping ? " pin-pop" : ""), title:on ? "Bỏ ghim" : "Ghim", "aria-label":label, "aria-pressed":String(on)}, icon(PIN_ICON));
  b.onclick = async function(e){
    e.stopPropagation();
    if (!on) {
      lastPinnedPath = justPinnedPath = f.path;
      clearTimeout(pinFlashTimer);
      pinFlashTimer = setTimeout(function(){ lastPinnedPath = ""; justPinnedPath = ""; }, 650);
    }
    var res = await change("/api/pin", {project:state.project, path:f.path, on:!on});
    if (!res && lastPinnedPath === f.path) lastPinnedPath = justPinnedPath = "";
  };
  return b;
}
function urlButton(f){
  var b = el("button", {class:"pin", title:"Chép đường dẫn", "aria-label":"Chép đường dẫn của " + base(f.path)}, icon(COPY_ICON));
  b.onclick = function(e){
    e.stopPropagation();
    copy(f.path, b);
  };
  return b;
}
function pinnedCard(){
  var paths = pins.filter(function(p){ return p.project === state.project; }).map(function(p){ return p.path; });
  var mine = pinnedFiles.filter(function(f){ return f.project === state.project && paths.includes(f.path) && (state.showDraft || !f.draft); });
  var card = el("section", {class:"card pins"}, el("div", {class:"head"}, el("h2", {text:"Đã ghim"}), el("span", {class:"sub", text:mine.length ? mine.length + " tài liệu" : ""})));
  mine.forEach(function(p){
    var item = fileItem(p);
    if (lastPinnedPath && p.path === lastPinnedPath) item.classList.add("pin-flash");
    card.append(item);
  });
  if (!mine.length) card.append(el("div", {class:"hint"}, icon(PIN_ICON), el("span", {text:"Bấm hình ghim ở một tài liệu để giữ nó ở đây."})));
  return card;
}
function docList(files, sessionId){
  var docs = files.filter(function(f){ return state.showDraft || !f.draft; }).slice().sort(function(a,b){ return (!!a.old - !!b.old) || b.at.localeCompare(a.at); });
  var box = el("div");
  (state.allDocs ? docs : docs.slice(0, 5)).forEach(function(f){
    box.append(el("div", {class:"doc" + (f.old ? " old" : "")}, icon(FILE_ICON),
      el("button", {class:"doc-name clip", title:f.short, text:base(f.path), on:function(e){ e.stopPropagation(); openViewer(f, sessionId); }}),
      el("span", {class:"where clip", text:f.old ? f.old : dir(f.short).split("/").slice(-2).join("/")}), urlButton(f), pinButton(f)));
  });
  if (docs.length > 5) box.append(el("button", {class:"doc-more", text:state.allDocs ? "Thu gọn" : "Xem thêm " + (docs.length - 5) + " tài liệu", on:function(e){ e.stopPropagation(); state.allDocs = !state.allDocs; render(true); }}));
  return box;
}
function fileItem(f, canMark){
  var act = el("span", {class:"act"}, urlButton(f), pinButton(f));
  if (canMark === true) act.append(el("button", {text:f.old ? "Đánh dấu mới nhất" : "Đánh dấu cũ", on:function(){ change("/api/doc-state", {path:f.path, state:f.old ? "current" : "old"}); }}));
  return el("div", {class:"item" + (f.old ? " old" : ""), "data-path":f.path},
    el("button", {class:"name doc-name", text:base(f.path), title:"Xem " + f.short, on:function(){ openViewer(f); }}),
    el("div", {class:"meta clip", text:when(f.at) + (f.session ? " · " + f.session : "") + " · " + (f.old ? f.old : dir(f.short))}), act);
}
function linkItem(u){
  var b = el("button", {text:"Chép"}); b.onclick = function(){ copy(u.url, b); };
  return el("div", {class:"item"},
    el("a", {class:"name clip", href:/^https?:\/\//i.test(u.url) ? u.url : "#", target:"_blank", rel:"noreferrer noopener", text:u.url.replace(/^https?:\/\//,"")}),
    el("div", {class:"meta clip", text:when(u.at) + " · " + u.session}), el("span", {class:"act"}, b));
}
function liveDot(){
  return el("span", {class:"live-dot", title:"Đang làm việc", "aria-label":"Đang làm việc", role:"img"});
}
function resumeDocs(s, compact){
  var docs = (s.last_files || []).filter(function(f){ return state.showDraft || !f.draft; });
  if (!docs.length) return null;
  var limit = compact ? 2 : 5;
  var list = el("div", {class:"resume-doc-list"});
  docs.slice(0, limit).forEach(function(f){
    list.append(el("button", {type:"button", class:"resume-doc" + (f.old ? " old" : ""), title:"Xem " + f.short, on:function(){ openViewer(f, s.id); }},
      icon(FILE_ICON), el("span", {class:"clip", text:base(f.path)})));
  });
  if (docs.length > limit) {
    list.append(el("button", {type:"button", class:"resume-doc-more", text:"+" + (docs.length - limit) + " khác", on:function(){
      if (state.tab !== "over") state.tab = "over";
      state.open = s.id;
      state.allDocs = true;
      render(true);
      var row = main.querySelector('tr.s[data-id="' + CSS.escape(s.id) + '"]');
      if (row && row.scrollIntoView) row.scrollIntoView({block:"nearest", behavior:"smooth"});
    }}));
  }
  if (compact) return list;
  return el("div", {class:"resume-docs"}, el("span", {class:"resume-docs-label", text:"Tài liệu lượt gần nhất"}), list);
}
function sessionTable(list){
  var body = el("tbody");
  function rowFor(s, i){
    var chev = el("span", {class:"chev", "data-chevron":"", "aria-hidden":"true"}, icon(CHEVRON_ICON));
    if (toggledSession && toggledSession.id === s.id) animateChevron(chev, toggledSession.wasOpen);
    var first = el("td", {}, el("div", {class:"sess-head"}, chev, el("div", {class:"sess-title", text:s.title}), s.running ? liveDot() : null),
      el("div", {class:"sub sess-meta"}, el("span", {class:"sess-when", text:when(s.end) + (s.model ? " · " + s.model : "")}), el("span", {class:"badge", text:s.tool}), i === 0 && !state.q ? el("span", {class:"tag", text:"Mới nhất"}) : null));
    var nFiles = state.showDraft ? s.n_files : s.n_files - s.n_drafts;
    var row = el("tr", {class:"s", tabindex:"0", "data-id":s.id, "aria-expanded":String(state.open === s.id)}, first,
      el("td", {class:"mono", text:s.minutes ? dur(s.minutes) : "·"}), el("td", {class:"mono", text:s.tokens ? tok(s.tokens) : "·"}),
      el("td", {class:"mono", text:s.turns ? String(s.turns) : "·"}), el("td", {class:"mono", text:nFiles ? String(nFiles) : "·"}));
    row.onclick = function(){
      var opening = state.open !== s.id;
      toggledSession = {id:s.id, wasOpen:!opening};
      state.open = opening ? s.id : null;
      state.allDocs = false;
      justOpenedId = opening ? s.id : null;
      render(true);
      if (!opening) maybeFlush();
    };
    row.onkeydown = function(e){ if (e.key === "Enter" || e.key === " ") { e.preventDefault(); row.onclick(); } };
    body.append(row);
    if (state.open === s.id) {
      var box = el("td", {colspan:"5"});
      if (s.last) box.append(el("p", {class:"said-line"}, el("span", {text:"Bạn hỏi lần cuối"}), document.createTextNode("“" + s.last + "”")));
      var foot = el("div", {class:"foot"}, resumeButton(s), renameButton(s), el("label", {}, el("span", {text:"Nhóm"}), moveSelect(s)));
      box.append(foot);
      var detail = el("tr", {class:justOpenedId === s.id ? "d detail-in" : "d"}, box);
      justOpenedId = null;
      body.append(detail);
      var cached = sessionCache.get(s.id) || previousSessions.get(s.id);
      var sk = null;
      if (cached && cached.files.length) box.insertBefore(docList(cached.files, s.id), foot);
      else if (!cached && nFiles > 0) {
        sk = el("div", {class:"skel-docs", "aria-hidden":"true"}, skel("48%", "12px"), skel("66%", "12px"));
        box.insertBefore(sk, foot);
      }
      var freshCache = sessionCache.has(s.id);
      getSessionFiles(s).then(function(fs){
        if (!detail.isConnected || state.open !== s.id) return;
        if (sk) { sk.remove(); sk = null; }
        if (cached) { if (!freshCache) displayViews(); return; }
        if (fs && fs.length) box.insertBefore(docList(fs, s.id), foot);
      }).catch(function(){
        if (!detail.isConnected) return;
        if (sk) { sk.remove(); sk = null; }
        box.insertBefore(el("button", {text:"Thử lại", on:function(){ render(true); }}), foot);
      });
    }
  }
  list.forEach(rowFor);
  justOpenedId = null;
  toggledSession = null;

  var head = el("tr");
  ["Phiên","Thời lượng","Token","Lượt","File"].forEach(function(h){ head.append(el("th", {text:h, scope:"col"})); });
  return el("table", {}, el("thead", {}, head), body);
}
function heatmap(list){
  var perDay = {};
  list.forEach(function(s){ var k = new Date(s.end).toDateString(); perDay[k] = (perDay[k] || 0) + 1; });
  var max = Math.max.apply(null, [1].concat(Object.keys(perDay).map(function(k){ return perDay[k]; })));
  var cells = el("div", {class:"cells", role:"img"}), today = new Date(), active = 0;
  var start = new Date(today); start.setDate(today.getDate() - 83 - ((today.getDay() + 6) % 7));
  for (var d = new Date(start); d <= today; d.setDate(d.getDate() + 1)) {
    var m = perDay[d.toDateString()] || 0, c = el("span", {title:d.getDate() + "/" + (d.getMonth()+1) + ": " + (m ? m + " phiên" : "nghỉ")});
    if (m) { active++; c.style.background = "rgba(var(--heat)," + (0.3 + 0.7 * Math.sqrt(m / max)).toFixed(2) + ")"; }
    cells.append(c);
  }
  cells.setAttribute("aria-label", active + " ngày có làm trong 12 tuần");
  var legend = el("div", {class:"heat-legend", "aria-hidden":"true"},
    el("span", {text:"Ít"}),
    el("i", {style:"background:var(--heat-0)"}),
    el("i", {style:"background:rgba(var(--heat),.3)"}),
    el("i", {style:"background:rgba(var(--heat),.5)"}),
    el("i", {style:"background:rgba(var(--heat),.75)"}),
    el("i", {style:"background:rgba(var(--heat),1)"}),
    el("span", {text:"Nhiều"}));
  return el("section", {class:"card"}, el("div", {class:"head"}, el("h2", {text:"Hoạt động 12 tuần"}), el("span", {class:"sub", text:active + " ngày có làm"})),
    el("div", {class:"heat"}, cells, el("div", {class:"heat-foot"}, el("div", {class:"sub", text:"Ô càng sáng, ngày đó càng nhiều phiên"}), legend)));
}
function hasActiveFilters(){
  return !!(state.q || state.from || state.to || state.tool || state.ext);
}
function resetFilters(){
  state.q = ""; state.from = ""; state.to = ""; state.range = ""; state.tool = ""; state.ext = ""; state.open = null;
  clearTimeout(searchTimer); searchTimer = null;
  viewSeq++; viewKey = "";
  render();
}
function emptyState(title, hint, showReset, iconPath){
  return el("div", {class:"empty"},
    el("div", {class:"empty-icon", "aria-hidden":"true"}, icon(iconPath || (showReset ? SEARCH_ICON : EMPTY_ICON))),
    el("div", {class:"empty-title", text:title}),
    hint ? el("div", {class:"empty-hint", text:hint}) : null,
    showReset ? el("button", {type:"button", text:"Xóa bộ lọc", on:resetFilters}) : null);
}
function section(title, count, nodes, opts){
  var s = el("section", {class:"card"}, el("div", {class:"head"}, el("h2", {text:title}), el("span", {class:"sub", text:count})));
  if (opts && opts.loading) {
    s.setAttribute("aria-busy", "true");
    skeletonItems(4).forEach(function(n){ s.append(n); });
  } else if (opts && opts.error && !nodes.length) {
    var errBox = emptyState("Không tải được danh sách.", "Kiểm tra kết nối với server cục bộ rồi thử lại.", false);
    errBox.append(el("button", {type:"button", text:"Thử lại", on:function(){ requestView(opts.retryKind, false); }}));
    s.append(errBox);
  } else if (nodes.length) {
    nodes.forEach(function(n){ s.append(n); });
  } else {
    s.append(emptyState((opts && opts.emptyTitle) || "Không có gì khớp.", opts && opts.emptyHint, !!(opts && opts.showReset)));
  }
  return s;
}
function renderBody(box){
  var all = sessions(state.project);
  var list = all.filter(function(s){ return match(s.title, s.last); });
  var files = projectFiles(true);
  var fresh = files, old = (views.old || {items:[]}).items;
  var current = views[state.tab === "over" ? "overview" : "docs"] || {total:0, old_total:0, exts:[]};
  var links = projectLinks();
  box.setAttribute("role", "tabpanel");
  box.setAttribute("aria-labelledby", "tab-" + state.tab);
  box.textContent = "";
  if (state.tab === "over") {
    var filtered = !!(state.q || state.from || state.to || state.tool);
    var left = el("section", {class:"card"}, el("div", {class:"head"}, el("h2", {text:"Phiên làm việc"}), el("span", {class:"sub", text:state.q ? list.length + " khớp" : "Bấm vào phiên để xem chi tiết"})),
      list.length ? sessionTable(list.slice(0, state.limit)) : emptyState(filtered ? "Không có phiên nào khớp." : "Chưa có phiên làm việc nào.", filtered ? "Thử từ khóa khác hoặc đặt lại bộ lọc." : "Bắt đầu phiên mới hoặc chuyển phiên khác vào project này.", filtered));
    if (list.length > state.limit) left.append(el("div", {class:"item"}, el("button", {text:"Xem thêm (còn " + (list.length - state.limit) + " phiên)", on:function(){ state.limit += 50; render(true); }})));
    var more = el("button", {text:"Xem tất cả " + current.total + " tài liệu", on:function(){ state.tab = "docs"; render(); }});
    var unpinned = state.q ? fresh : fresh.filter(function(f){ return !pinned(f.path); });
    var right = el("div", {class:"side"}, pinnedCard(), section("Tài liệu mới nhất", state.q ? current.total + " khớp" : "", unpinned.map(function(f){ return fileItem(f); }).concat(current.total > 0 ? [el("div", {class:"item"}, more)] : []), {
      loading:isViewLoading("overview"),
      error:!!(views.overview && views.overview.error),
      retryKind:"overview",
      emptyTitle:filtered ? "Không có tài liệu nào khớp." : "Chưa có tài liệu nào.",
      emptyHint:filtered ? "Thử từ khóa khác hoặc xóa bộ lọc." : "",
      showReset:filtered
    }), heatmap(all));
    box.append(el("div", {class:"grid"}, left, right));
  } else if (state.tab === "docs") {
    var filteredDocs = hasActiveFilters();
    var mark = function(f){ return fileItem(f, true); };
    var rest = state.q ? fresh : fresh.filter(function(f){ return !pinned(f.path); });
    var secTitle = state.q ? "Kết quả tìm kiếm" : "Mới nhất";
    var secCount = state.q ? current.total + " khớp" : current.total + " file";
    var s = section(secTitle, secCount, rest.map(mark), {
      loading:isViewLoading("docs"),
      error:!!(views.docs && views.docs.error),
      retryKind:"docs",
      emptyTitle:filteredDocs ? "Không có tài liệu nào khớp." : "Chưa có tài liệu nào.",
      emptyHint:filteredDocs ? "Thử đổi đuôi file, từ khóa hoặc xóa bộ lọc." : "Các file tạo ra trong phiên sẽ tự hiện ở đây.",
      showReset:filteredDocs
    });
    if (moreButton("docs")) s.append(moreRow("docs"));
    if (current.old_total) {
      var d = el("details", {}, el("summary", {text:"Cũ (" + current.old_total + " file)"}));
      d.open = state.oldOpen;
      d.ontoggle = function(){ state.oldOpen = d.open; if (d.open) requestView("old", false); };
      if (state.oldOpen && isViewLoading("old")) skeletonItems(2).forEach(function(n){ d.append(n); });
      else old.forEach(function(f){ d.append(mark(f)); });
      if (moreButton("old")) d.append(moreRow("old"));
      s.append(d);
    }
    var draft = el("input", {type:"checkbox"}); draft.checked = state.showDraft;
    draft.onchange = function(){ state.showDraft = draft.checked; render(true); };
    var extList = (current.exts && current.exts.length ? current.exts : []).slice();
    if (state.ext && extList.indexOf(state.ext) < 0) extList.push(state.ext);
    var extOpts = [["", "Mọi đuôi"]].concat(extList.sort().map(function(x){ return [x, x]; }));
    var extSel = pick("Lọc đuôi file", state.ext, extOpts, function(v){ state.ext = v; });
    var sortSel = pick("Sắp xếp tài liệu", state.sort, [["date", "Mới nhất"], ["name", "Theo tên"]], function(v){ state.sort = v; });
    var controls = el("div", {class:"doc-controls"}, extSel, sortSel, el("label", {class:"draft-toggle"}, draft, document.createTextNode(" Hiện cả file nháp")));
    box.append(controls, pinnedCard(), s);
  } else {
    var filteredLinks = hasActiveFilters();
    var lTotal = (views.links || {total:0}).total;
    var sectionLinks = section("Link", state.q ? lTotal + " khớp" : lTotal + " link", links.map(linkItem), {
      loading:isViewLoading("links"),
      error:!!(views.links && views.links.error),
      retryKind:"links",
      emptyTitle:filteredLinks ? "Không có link nào khớp." : "Chưa có link nào.",
      emptyHint:filteredLinks ? "Thử từ khóa khác hoặc xóa bộ lọc." : "Các URL bạn chia sẻ trong phiên sẽ hiện ở đây.",
      showReset:filteredLinks
    });
    if (moreButton("links")) sectionLinks.append(moreRow("links"));
    box.append(sectionLinks);
  }
}
function dateInput(label, key){
  var i = el("input", {type:"date", "aria-label":label}); i.value = state[key];
  i.onchange = function(){ state[key] = i.value; state.open = null; render(); };
  return i;
}
function pick(label, value, options, change){
  var s = el("select", {"aria-label":label});
  options.forEach(function(o){ var x = el("option", {value:o[0], text:o[1]}); if (o[0] === value) x.selected = true; s.append(x); });
  s.onchange = function(){ change(s.value); state.open = null; render(); };
  return s;
}
function filterBar(){
  var bar = el("div", {class:"filters"});
  bar.append(pick("Khoảng thời gian", state.range, [["","Mọi lúc"],["1","Hôm nay"],["7","7 ngày qua"],["30","30 ngày qua"],["custom","Chọn khoảng ngày"]], function(v){
    state.range = v;
    if (v !== "custom") { state.from = v ? lastDays(+v) : ""; state.to = ""; }
  }));
  if (state.range === "custom") bar.append(el("span", {text:"Từ"}), dateInput("Từ ngày", "from"), el("span", {text:"đến"}), dateInput("Đến ngày", "to"));
  bar.append(pick("Công cụ", state.tool, [["","Mọi công cụ"],["Claude","Claude"],["Codex","Codex"],["agy","agy"]], function(v){ state.tool = v; }));
  if (pending) bar.append(el("button", {class:"apply", text:"Đưa " + pending + " thay đổi vào cây history", on:openApply}));
  return bar;
}
function captureTabBounds(){
  var tabs = main && main.querySelector && main.querySelector(".tabs");
  if (!tabs) return null;
  var ind = tabs.querySelector(".tab-indicator");
  var active = tabs.querySelector('button[aria-selected="true"]');
  if (ind && typeof ind.getBoundingClientRect === "function" && typeof tabs.getBoundingClientRect === "function") {
    var tr = tabs.getBoundingClientRect(), ir = ind.getBoundingClientRect();
    if (ir.width > 0) return {left:ir.left - tr.left, width:ir.width};
  }
  if (active && active.offsetWidth) return {left:active.offsetLeft, width:active.offsetWidth};
  return null;
}
function syncTabIndicator(tabs, animateFrom){
  if (!tabs || typeof tabs.querySelector !== "function") return;
  var active = tabs.querySelector('button[aria-selected="true"]');
  var ind = tabs.querySelector(".tab-indicator");
  if (!active || !ind || !active.offsetWidth) return;
  tabs.classList.add("has-indicator");
  var x = active.offsetLeft, w = active.offsetWidth;
  if (animateFrom === "counts") {
    if (ind._targetX === x && ind._targetW === w) return;
    animateFrom = ind._anim ? captureTabBounds() : null;
  }
  ind._targetX = x;
  ind._targetW = w;
  if (ind._anim) { ind._anim.cancel(); ind._anim = null; }
  ind.style.width = w + "px";
  ind.style.transform = "translateX(" + x + "px)";
  if (animateFrom && animateFrom.width > 0 && prefersMotion() && typeof ind.animate === "function") {
    var fromScale = animateFrom.width / w;
    var frames = springProgress(460, 34, 1, 0.32, 18).map(function(p){
      var lx = animateFrom.left + (x - animateFrom.left) * p;
      var sx = fromScale + (1 - fromScale) * p;
      return {transform:"translateX(" + lx.toFixed(2) + "px) scaleX(" + sx.toFixed(4) + ")"};
    });
    ind._anim = ind.animate(frames, {duration:320, easing:"linear"});
    ind._anim.onfinish = ind._anim.oncancel = function(){ ind._anim = null; };
  }
}
function render(preserve){
  ensureViews();
  var sy = 0, sx = 0, nt = 0, nl = 0, focusInfo = null;
  if (preserve) {
    sy = window.scrollY; sx = window.scrollX; nt = nav.scrollTop; nl = nav.scrollLeft;
    var ae = document.activeElement;
    if (ae && (main.contains(ae) || nav.contains(ae))) focusInfo = describeFocus(ae);
    var det = main.querySelector("details");
    if (det) state.oldOpen = det.open;
  }
  nav.textContent = ""; main.textContent = "";
  renderNav();
  var all = sessions(state.project), files = projectFiles(true), links = projectLinks();
  var search = el("input", {type:"search", placeholder:"Tìm phiên, file, link", "aria-label":"Tìm trong project"});
  search.value = state.q;
  var searchWrap = el("div", {class:"search-wrap" + (state.q ? " has-value" : "")}, icon(SEARCH_ICON), search, el("kbd", {class:"kbd-hint", "aria-hidden":"true", text:"⌘K"}));
  var regroup = el("button", {text:"Gom nhóm lại bằng agent", on:openRegroup});
  var titleRow = el("div", {class:"title-row"},
    state.project ? el("i", {class:"proj-dot", style:"--c:" + (COLORS[state.project] || "#888"), "aria-hidden":"true"}) : null,
    el("h1", {text:state.project}));
  main.append(el("header", {}, el("div", {}, titleRow,
    el("div", {class:"sub"})),
    el("div", {class:"tools"}, searchWrap, regroup)));
  updateNote();
  main.append(filterBar());

  var s = all[0];
  if (s) {
    if (state.tab === "over") {
      main.append(el("section", {class:"card resume"},
        el("div", {class:"resume-body"},
          el("div", {class:"sub resume-eyebrow"}, s.running ? liveDot() : null,
            el("span", {text:"Làm tiếp từ đây · phiên mới nhất · " + s.tool + " · " + when(s.end)}),
            s.running ? el("span", {class:"live-label", text:"· Đang làm việc"}) : null),
          el("div", {class:"title", text:s.title}),
          el("div", {class:"said", text:s.last ? "Bạn hỏi lần cuối: “" + s.last + "”" : ""}),
          resumeDocs(s, false))));
    } else {
      main.append(el("section", {class:"card resume compact"},
        el("div", {class:"title resume-compact-title"}, s.running ? liveDot() : null, el("span", {text:"Làm tiếp: " + s.title})),
        resumeDocs(s, true)));
    }
  }
  var tabDefs = [["over","Tổng quan"],["docs","Tài liệu"],["links","Link"]];
  var tabs = el("div", {class:"tabs", role:"tablist"});
  tabDefs.forEach(function(t, ti){
    var active = state.tab === t[0];
    tabs.append(el("button", {
      id:"tab-" + t[0], role:"tab", "data-tab":t[0],
      "aria-selected":String(active), "aria-controls":"results",
      tabindex:active ? "0" : "-1", text:t[1],
      on:function(){
        if (state.tab !== t[0]) {
          prevTabBounds = captureTabBounds();
          prevTabDir = ti > tabDefs.findIndex(function(x){ return x[0] === state.tab; }) ? 1 : -1;
        }
        state.tab = t[0];
        render();
      }
    }));
  });
  tabs.append(el("span", {class:"tab-indicator", "aria-hidden":"true"}));
  tabs.onkeydown = function(e){
    var idx = tabDefs.findIndex(function(t){ return t[0] === state.tab; });
    var next = -1;
    if (e.key === "ArrowRight") next = (idx + 1) % tabDefs.length;
    else if (e.key === "ArrowLeft") next = (idx - 1 + tabDefs.length) % tabDefs.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = tabDefs.length - 1;
    if (next < 0) return;
    e.preventDefault();
    if (state.tab !== tabDefs[next][0]) { prevTabBounds = captureTabBounds(); prevTabDir = next > idx ? 1 : -1; }
    state.tab = tabDefs[next][0];
    render();
    var tb = main.querySelector('.tabs button[data-tab="' + state.tab + '"]');
    if (tb) tb.focus({preventScroll:true});
  };
  var box = el("div", {id:"results", role:"tabpanel", "aria-labelledby":"tab-" + state.tab});
  search.oninput = function(){
    state.q = search.value; viewSeq++; viewKey = "";
    searchWrap.classList.toggle("has-value", !!state.q);
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function(){ searchTimer = null; ensureViews(); updateCounts(); renderBody(main.querySelector("#results")); }, 150);
  };
  main.append(tabs, box);
  updateCounts();
  var animateFrom = prevTabBounds;
  prevTabBounds = null;
  syncTabIndicator(tabs, animateFrom);
  renderBody(box);
  if (prevTabDir && prefersMotion()) box.className = prevTabDir > 0 ? "tab-enter-next" : "tab-enter-prev";
  prevTabDir = 0;
  if (preserve) {
    if (focusInfo) restoreFocus(focusInfo);
    nav.scrollTop = nt; nav.scrollLeft = nl;
    window.scrollTo(sx, sy);
  }
}
document.addEventListener("keydown", function(e){
  if (document.querySelector("dialog[open]")) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    var search = main.querySelector("input[type=search]");
    if (search) { e.preventDefault(); search.focus(); search.select(); }
  } else if (e.key === "Escape" && !e.isComposing && state.q) {
    e.preventDefault();
    state.q = ""; viewSeq++; viewKey = "";
    clearTimeout(searchTimer); searchTimer = null;
    var s = main.querySelector("input[type=search]");
    if (s) { s.value = ""; if (s.parentElement) s.parentElement.classList.remove("has-value"); }
    ensureViews(); updateCounts();
    var box = main.querySelector("#results");
    if (box) renderBody(box);
  }
});
if (typeof addEventListener === "function") {
  addEventListener("resize", function(){
    var tabs = main && main.querySelector && main.querySelector(".tabs");
    if (tabs) syncTabIndicator(tabs, null);
  });
}
if (typeof window.matchMedia === "function") {
  var motionMq = window.matchMedia("(prefers-reduced-motion: no-preference)");
  if (motionMq && typeof motionMq.addEventListener === "function") {
    motionMq.addEventListener("change", function(){
      if (!motionMq.matches) {
        var ind = main && main.querySelector && main.querySelector(".tab-indicator");
        if (ind && ind._anim) { ind._anim.cancel(); ind._anim = null; }
      }
    });
  }
}
load().then(startSync);
