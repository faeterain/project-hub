function buildDrawer(project, currentPath, sessionId){
  var drawer = el("div", {class:"vdrawer", "aria-label":"Danh sách file", hidden:""});
  drawer.currentPath = currentPath;
  drawer.sessionId = sessionId;
  var all = DATA.filter(function(s){ return s.project === project; });
  var list = sessions(project);
  if (!list.some(function(s){ return s.id === sessionId; })) list = all;
  list = list.slice().sort(function(a,b){ return b.end.localeCompare(a.end); });
  list.forEach(function(s){
    var count = state.showDraft ? s.n_files : s.n_files - s.n_drafts;
    if (!count) return;
    var block = el("details", {"data-session":s.id}, el("summary", {},
      el("span", {text:s.title}), el("span", {class:"sub", text:when(s.end) + " · " + count + " file"})));
    var loaded = false;
    function populate(){
      if (loaded || !block.open) return;
      loaded = true;
      var cached = sessionCache.get(s.id) || previousSessions.get(s.id);
      var freshCache = sessionCache.has(s.id);
      function showFiles(fs){
        block.querySelectorAll("p, button, .skel-drawer").forEach(function(n){ n.remove(); });
        fs.filter(function(f){ return state.showDraft || !f.draft; }).forEach(function(f){
          block.append(el("button", {text:base(f.path), title:f.short || f.path, "data-path":f.path,
            "aria-current":String(drawer.currentPath === f.path && drawer.sessionId === s.id),
            on:function(){ switchDoc(f, s.id); }}));
        });
      }
      if (cached) showFiles(cached.files);
      else block.append(el("div", {class:"skel-drawer", "aria-hidden":"true"}, skel("78%", "12px"), skel("58%", "12px")));
      getSessionFiles(s).then(function(fs){
        if (!drawer.isConnected) return;
        if (!freshCache) {
          var path = block.contains(document.activeElement) && document.activeElement.dataset.path;
          showFiles(fs);
          if (path) {
            var same = Array.from(block.querySelectorAll("button")).find(function(b){ return b.dataset.path === path; });
            (same || block.querySelector("summary")).focus({preventScroll:true});
          }
        }
        if (drawer.focusCurrent) {
          var current = drawer.focusPath ? Array.from(drawer.querySelectorAll("button[data-path]")).find(function(b){ return b.dataset.path === drawer.focusPath && b.closest("details").dataset.session === drawer.focusSession; }) : drawer.querySelector('button[aria-current="true"]');
          if (current) { current.focus({preventScroll:true}); drawer.focusCurrent = false; }
        }
      }).catch(function(){ loaded = false; block.querySelectorAll(".skel-drawer").forEach(function(n){ n.remove(); }); block.append(el("button", {text:"Thử lại", on:populate})); });
    }
    block.addEventListener("toggle", populate);
    if (s.id === sessionId) { block.open = true; populate(); }
    drawer.append(block);
  });
  return drawer;
}
function switchDoc(f, sessionId){
  var dlg = document.querySelector("dialog.viewer[open]");
  if (dlg && dlg.switchDoc) dlg.switchDoc(f, sessionId);
}
function openViewer(f, sessionId){
  var owners = DATA.filter(function(s){ return s.id === (sessionId || f.session_id); });
  var owner = owners.find(function(s){ return s.project === state.project; }) || owners.find(function(s){ return s.project === f.project; }) || owners[0];
  if (!owner) owner = DATA.filter(function(s){ return ((sessionCache.get(s.id) || {}).files || []).some(function(x){ return x.path === f.path; }); })
    .sort(function(a,b){ return b.end.localeCompare(a.end); })[0];
  sessionId = owner ? owner.id : null;
  var project = owner ? owner.project : state.project;
  var name = base(f.path), content = el("div", {class:"vcontent"});
  var body = el("div", {class:"vbody"}, content);
  function viewerIconBtn(cls, label, path, onClick){
    return el("button", {type:"button", class:cls, "aria-label":label, title:label, on:onClick},
      icon(path), el("span", {class:"sr-only", text:label}));
  }
  var drawer = buildDrawer(project, f.path, sessionId), drawerTimer, drawerRaf = 0, drawerCloseTimer = 0, finishClose = null, buttonOpened = false, drawerOpen = false;
  var drawerButton = viewerIconBtn("vicon", "Danh sách file", SIDEBAR_ICON, function(){
    if (!drawerOpen) openDrawer(true); else closeDrawer(false);
  });
  drawerButton.setAttribute("aria-expanded", "false");
  body.append(el("div", {class:"vedge", "aria-hidden":"true"}), drawer);
  function cancelDrawerClose(){
    clearTimeout(drawerCloseTimer);
    drawerCloseTimer = 0;
    if (finishClose) {
      drawer.removeEventListener("transitionend", finishClose);
      finishClose = null;
    }
  }
  function openDrawer(focus){
    clearTimeout(drawerTimer);
    cancelAnimationFrame(drawerRaf);
    cancelDrawerClose();
    var wasHidden = drawer.hidden;
    if (!drawerOpen) buttonOpened = !!focus;
    drawerOpen = true;
    drawer.inert = false;
    drawer.classList.remove("closing");
    drawerButton.setAttribute("aria-expanded", "true");
    if (wasHidden && prefersMotion()) {
      drawer.classList.add("opening");
      drawer.hidden = false;
      drawer.getBoundingClientRect();
      drawerRaf = requestAnimationFrame(function(){
        if (drawerOpen) drawer.classList.remove("opening");
      });
    } else {
      drawer.hidden = false;
      drawer.classList.remove("opening");
    }
    if (focus) {
      drawer.focusCurrent = true;
      var current = drawer.querySelector('button[aria-current="true"]');
      if (current) { current.closest("details").open = true; current.focus({preventScroll:true}); drawer.focusCurrent = false; }
    }
  }
  function closeDrawer(restore){
    clearTimeout(drawerTimer);
    cancelAnimationFrame(drawerRaf);
    cancelDrawerClose();
    var wasOpen = drawerOpen;
    drawerOpen = false;
    drawer.focusCurrent = false;
    drawerButton.setAttribute("aria-expanded", "false");
    if (restore || drawer.contains(document.activeElement)) drawerButton.focus({preventScroll:true});
    if (drawer.hidden || !wasOpen || !prefersMotion()) {
      drawer.classList.remove("opening", "closing");
      drawer.inert = false;
      drawer.hidden = true;
      return;
    }
    drawer.inert = true;
    drawer.classList.remove("opening");
    drawer.classList.add("closing");
    var done = function(){
      cancelDrawerClose();
      if (drawerOpen) return;
      drawer.classList.remove("closing");
      drawer.inert = false;
      drawer.hidden = true;
    };
    finishClose = function(e){
      if (e.target === drawer && e.propertyName === "clip-path") done();
    };
    drawer.addEventListener("transitionend", finishClose);
    drawerCloseTimer = setTimeout(done, 190);
  }
  function wireDrawer(edge){
    edge.addEventListener("mouseenter", function(){ openDrawer(false); });
    edge.addEventListener("mouseleave", function(){ drawerTimer = setTimeout(function(){
      if (!buttonOpened || !drawer.contains(document.activeElement)) closeDrawer(false);
    }, 300); });
  }
  wireDrawer(body.querySelector(".vedge")); wireDrawer(drawer);
  var decBtn = viewerIconBtn("vicon", "Giảm cỡ chữ", MINUS_ICON, function(){ stepFont(-1); });
  var fontValBtn = el("button", {type:"button", class:"vfont-val mono", title:"Đặt lại cỡ chữ mặc định (15px)", "aria-label":"Đặt lại cỡ chữ mặc định", on:function(){
    setDocFontSize(DOC_FONT_DEFAULT);
    syncFontUi(true);
  }});
  var incBtn = viewerIconBtn("vicon", "Tăng cỡ chữ", PLUS_ICON, function(){ stepFont(1); });
  var fontGroup = el("div", {class:"vgroup vfont", role:"group", "aria-label":"Cỡ chữ", hidden:""}, decBtn, fontValBtn, incBtn);
  function syncFontUi(pulse){
    var sz = currentDocFontSize();
    fontValBtn.textContent = sz + "px";
    fontValBtn.setAttribute("aria-label", "Cỡ chữ " + sz + "px, bấm để đặt lại mặc định");
    decBtn.disabled = sz <= DOC_FONT_STEPS[0];
    incBtn.disabled = sz >= DOC_FONT_STEPS[DOC_FONT_STEPS.length - 1];
    if (pulse && prefersMotion()) {
      fontValBtn.classList.remove("btn-confirm");
      if (fontValBtn.offsetWidth) fontValBtn.classList.add("btn-confirm");
      fontValBtn.addEventListener("animationend", function(){ fontValBtn.classList.remove("btn-confirm"); }, {once:true});
    }
  }
  function stepFont(dir){
    var cur = currentDocFontSize(), best = 0;
    for (var i = 1; i < DOC_FONT_STEPS.length; i++) {
      if (Math.abs(DOC_FONT_STEPS[i] - cur) < Math.abs(DOC_FONT_STEPS[best] - cur)) best = i;
    }
    var nextIdx = Math.min(DOC_FONT_STEPS.length - 1, Math.max(0, best + dir));
    setDocFontSize(DOC_FONT_STEPS[nextIdx]);
    syncFontUi(true);
  }
  syncFontUi(false);
  var actGroup = el("div", {class:"vgroup vacts", role:"group", "aria-label":"Tác vụ xem"},
    drawerButton,
    viewerIconBtn("vicon", "Mở bằng app", EXTERNAL_ICON, openInApp),
    viewerIconBtn("vicon venter", "Toàn màn hình", EXPAND_ICON, enterFs),
    viewerIconBtn("vicon vexit", "Thoát toàn màn hình", SHRINK_ICON, exitFs));
  var close = viewerIconBtn("vicon vclose", "Đóng", CLOSE_ICON, function(){ dlg.close(); });
  var dlg = el("dialog", {class:"viewer", "aria-label":name},
    el("div", {class:"vhead"}, el("div", {}, el("h2", {class:"clip", text:name}), el("div", {class:"sub clip", text:f.short})),
      fontGroup, actGroup, close),
    body);
  dlg.refreshDrawer = function(){
    cancelDrawerClose();
    var hidden = !drawerOpen, focused = drawer.contains(document.activeElement), top = drawer.scrollTop;
    var active = document.activeElement;
    var opened = Array.from(drawer.querySelectorAll("details[open]")).map(function(d){ return d.dataset.session; });
    var next = buildDrawer(project, f.path, sessionId);
    next.hidden = hidden;
    next.focusPath = focused && active.dataset.path;
    next.focusCurrent = focused && !!next.focusPath;
    next.focusSession = focused && active.closest("details") ? active.closest("details").dataset.session : null;
    next.querySelectorAll("details").forEach(function(d){ d.open = opened.includes(d.dataset.session); });
    drawer.replaceWith(next); drawer = next; wireDrawer(drawer); drawer.scrollTop = top;
    if (focused && !next.focusPath) {
      var summary = Array.from(drawer.querySelectorAll("details")).find(function(d){ return d.dataset.session === next.focusSession; });
      (summary ? summary.querySelector("summary") : drawerButton).focus({preventScroll:true});
    }
  };
  var timer, onMessage, stampTimer, viewSeq = 0, loadedStamp = null, stampBusy = false, loading = false;
  dlg.prepend(el("div", {class:"vtop", "aria-hidden":"true"}));
  var fsLeftAt = -Infinity;
  function enterFs(){
    dlg.classList.remove("fs-armed");
    dlg.classList.add("fs");
    if (document.fullscreenEnabled && dlg.requestFullscreen) {
      try { Promise.resolve(dlg.requestFullscreen()).catch(function(){}); } catch (e) {}
    }
    dlg.tabIndex = -1;
    dlg.focus({preventScroll:true});
  }
  function exitFs(){
    dlg.classList.remove("fs", "fs-armed");
    if (document.fullscreenElement === dlg) {
      try { Promise.resolve(document.exitFullscreen()).catch(function(){}); } catch (e) {}
    }
  }
  function fullscreenChanged(){
    if (!document.fullscreenElement && dlg.classList.contains("fs")) {
      dlg.classList.remove("fs", "fs-armed");
      fsLeftAt = performance.now();
    }
  }
  function escapeStep(){
    if (drawerOpen) { closeDrawer(true); return true; }
    if (dlg.classList.contains("fs")) { exitFs(); return true; }
    return false;
  }
  dlg.addEventListener("pointermove", function(){
    if (dlg.classList.contains("fs")) dlg.classList.add("fs-armed");
  });
  dlg.addEventListener("keydown", function(e){
    if (e.key !== "Escape") return;
    if (escapeStep()) e.preventDefault();
  });
  dlg.addEventListener("cancel", function(e){
    if (escapeStep() || performance.now() - fsLeftAt < 150) e.preventDefault();
  });
  function onFrameKey(e){
    var frame = body.querySelector("iframe");
    if (!dlg.open || !frame || e.source !== frame.contentWindow || !e.data || e.data.hubKey !== "Escape") return;
    if (!escapeStep()) dlg.close();
  }
  document.addEventListener("fullscreenchange", fullscreenChanged);
  addEventListener("message", onFrameKey);
  var notifiedStamps = new Set();
  async function fileStamp(){
    try { return await api("/api/file-stamp?path=" + encodeURIComponent(f.path), undefined, 10000); }
    catch (e) { return null; }
  }
  function stampKey(s){ return s ? s.mtime_ns + ":" + s.size : null; }
  async function checkStamp(){
    if (!dlg.open || document.hidden || loading || stampBusy || syncStopped) return;
    stampBusy = true;
    var seq = viewSeq;
    try {
      var stamp = stampKey(await fileStamp());
      if (!dlg.open || seq !== viewSeq || !stamp) return;
      if (!loadedStamp) { loadedStamp = stamp; return; }
      if (stamp === loadedStamp || notifiedStamps.has(stamp)) return;
      notifiedStamps.add(stamp);
      showToast("Tài liệu đã đổi", [{text:"Tải lại", on:reload}], "doc");
    } finally { stampBusy = false; }
  }
  dlg.switchDoc = function(next, nextSession){
    ++viewSeq;
    stopWaiting();
    f = next;
    sessionId = nextSession || next.session_id || sessionId;
    name = base(f.path);
    loadedStamp = null;
    notifiedStamps.clear();
    dlg.querySelectorAll(".vnote, .verror").forEach(function(n){ n.remove(); });
    hideToast("doc");
    dlg.querySelector("h2").textContent = name;
    dlg.querySelector(".vhead .sub").textContent = f.short || f.path;
    dlg.setAttribute("aria-label", name);
    drawer.currentPath = f.path;
    drawer.sessionId = sessionId;
    drawer.querySelectorAll("button[data-path]").forEach(function(b){
      b.setAttribute("aria-current", String(b.dataset.path === f.path && b.closest("details").dataset.session === sessionId));
    });
    say("Đang mở tài liệu…", "status");
    load(false);
  };
  function reload(){
    stopWaiting();
    dlg.querySelectorAll(".vnote, .verror").forEach(function(n){ n.remove(); });
    hideToast("doc");
    close.focus({preventScroll:true});
    load(false);
  }
  function stopWaiting(){ clearTimeout(timer); removeEventListener("message", onMessage); }
  function say(text, role){
    content.textContent = "";
    if (role === "status") {
      content.append(el("div", {class:"vloading"},
        skel("56%", "18px"), skel("100%", "12px"), skel("92%", "12px"), skel("74%", "12px"),
        el("p", {class:"sub", role:"status", text:text})));
    } else {
      content.append(el("p", {class:"sub", role:role, text:text}));
    }
  }
  // closing frees the viewer's memory once the real app has the file
  function openInApp(){
    dlg.querySelectorAll(".verror").forEach(function(n){ n.remove(); });
    api("/api/open", {path:f.path}).then(function(){ dlg.close(); }).catch(function(e){
      if (!dlg.open) return;
      var note = el("div", {class:"verror", role:"alert"},
        el("span", {text:"Không mở được tài liệu: " + e.message}),
        el("button", {type:"button", class:"toast-close", "aria-label":"Đóng thông báo lỗi", on:function(){ note.remove(); }}, icon(CLOSE_ICON)));
      dlg.insertBefore(note, body);
    });
  }
  async function load(fallback){
    var seq = ++viewSeq;
    loading = true;
    try {
      var stamp = stampKey(await fileStamp());
      if (!dlg.open || seq !== viewSeq) return;
      var r = await api("/api/view", {path:f.path, fallback:fallback});
      if (!dlg.open || seq !== viewSeq) return;
      loadedStamp = stamp;
      var isDoc = r.kind === "markdown" || r.kind === "text";
      fontGroup.hidden = !isDoc;
      var frame = {src:isDoc ? r.url + "#look=" + currentLook() + "&fs=" + currentDocFontSize() : r.url, title:name};
      // A PDF viewer does not start inside a sandboxed frame
      // Every other kind stays isolated
      if (r.kind !== "pdf") frame.sandbox = "allow-scripts allow-popups allow-popups-to-escape-sandbox";
      var view = r.kind === "image" ? el("img", {src:r.url, alt:name}) : el("iframe", frame);
      if (isDoc) {
        view.addEventListener("load", function(){
          try { if (view.contentWindow) view.contentWindow.postMessage({hubLook:currentLook(), hubFontSize:currentDocFontSize()}, "*"); } catch (e) {}
        });
      }
      content.textContent = "";
      if (fallback) dlg.insertBefore(el("p", {class:"vnote sub", role:"status", text:"Đang xem bản dự phòng (Quick Look), màu và chi tiết có thể khác."}), body);
      content.append(view);
      if (r.kind === "slides") awaitSlides(view);
    } catch (e) {
      if (dlg.open && seq === viewSeq) { fontGroup.hidden = true; say("Không xem được: " + e.message, "alert"); }
    } finally {
      if (seq === viewSeq) loading = false;
    }
  }
  function awaitSlides(view){
    // dialog.close() fires its event later, so a message or the timer can still land after closing
    function useFallback(){ stopWaiting(); if (!dlg.open) return; say("Đang mở bản dự phòng…", "status"); load(true); }
    onMessage = function(e){
      if (e.source !== view.contentWindow || !e.data) return;
      if (e.data.pptx === "ok") stopWaiting();
      else if (e.data.pptx === "failed") useFallback();
    };
    addEventListener("message", onMessage);
    timer = setTimeout(useFallback, 20000);
  }
  dlg.onclose = function(){
    exitFs();
    document.removeEventListener("fullscreenchange", fullscreenChanged);
    removeEventListener("message", onFrameKey);
    ++viewSeq;
    clearInterval(stampTimer);
    clearTimeout(drawerTimer);
    cancelAnimationFrame(drawerRaf);
    cancelDrawerClose();
    stopWaiting();
    onDialogClose(dlg);
    dlg.remove();
    maybeFlush();
  };
  document.body.append(dlg); dlg.showModal(); mountToast(); close.focus();
  say("Đang mở tài liệu…", "status");
  load(false);
  stampTimer = setInterval(checkStamp, POLL_MS);
}
