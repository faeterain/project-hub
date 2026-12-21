function collapsedFolders(){
  try {
    var value = JSON.parse(localStorage.getItem("hub.folders.collapsed") || "[]");
    return Array.isArray(value) && value.every(function(id){ return typeof id === "string"; }) ? value : [];
  } catch (e) { return []; }
}
function setCollapsed(id, on){
  var ids = collapsedFolders().filter(function(x){ return x !== id; });
  if (on) ids.push(id);
  try { localStorage.setItem("hub.folders.collapsed", JSON.stringify(ids)); } catch (e) {}
}
function projectFolder(project){
  return folders.find(function(f){ return f.projects.includes(project); }) || null;
}
function clearDrops(){
  nav.querySelectorAll(".drop-highlight").forEach(function(t){ t.classList.remove("drop-highlight"); });
}
function dropTarget(target, id){
  target.ondragover = function(e){
    if (!dragging || !dragProject) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    target.classList.add("drop-highlight");
  };
  target.ondragleave = function(e){
    if (!target.contains(e.relatedTarget)) target.classList.remove("drop-highlight");
  };
  target.ondrop = function(e){
    e.preventDefault();
    var project = dragProject;
    clearDrops();
    if (project) assignFolder(project, id);
  };
}
async function assignFolder(project, id, onError){
  var current = projectFolder(project);
  if ((current ? current.id : null) === id) return {ok:true};
  if (id !== null) openFolders.add(id);
  return await change("/api/folder", {op:"assign", project:project, folder_id:id}, onError);
}
function projectRow(p){
  var list = sessions(p);
  var b = el("button", {class:"proj" + (p === state.project ? " on" : ""), title:p, draggable:"true", style:"--c:" + (COLORS[p] || "#888"), "data-proj":p, "aria-current":String(p === state.project)},
    el("i"), el("span", {class:"clip", text:p}), el("span", {class:"when", text:list.length ? when(list[0].end) : "Không có phiên"}), el("span", {class:"n mono", text:String(list.length)}));
  b.onclick = function(){ state.project = p; state.open = null; state.q = ""; state.ext = ""; state.limit = 30; render(); };
  b.ondragstart = function(e){
    dragging = true;
    dragProject = p;
    b.classList.add("dragging");
    e.dataTransfer.setData("text/plain", p);
    e.dataTransfer.effectAllowed = "move";
  };
  b.ondragend = function(){
    dragging = false;
    dragProject = null;
    b.classList.remove("dragging");
    clearDrops();
    maybeFlush();
  };
  var move = el("button", {class:"move-project", "data-move":p, "aria-label":"Chuyển vào thư mục"}, icon(MORE_ICON));
  move.onclick = function(){ moveProject(p, move); };
  return el("div", {class:"proj-row"}, b, move);
}
function renderNav(){
  if (folderProject !== state.project) {
    folderProject = state.project;
    var current = projectFolder(state.project);
    if (current) openFolders.add(current.id);
  }
  var clear = !!document.documentElement && document.documentElement.getAttribute("data-look") === "clear";
  var look = el("button", {class:"look-toggle", type:"button", role:"switch", "aria-checked":String(clear), "aria-label":"Style Clear", title:"Style Clear (sáng)"});
  look.onclick = function(){
    var on = look.getAttribute("aria-checked") !== "true";
    applyLook(on);
    try { localStorage.setItem(LOOK_KEY, on ? "clear" : "default"); } catch (e) {}
    look.setAttribute("aria-checked", String(on));
    // the indicator is placed from measured tab bounds, which differ per look
    var tabs = main.querySelector(".tabs");
    if (tabs) syncTabIndicator(tabs, null);
  };
  nav.append(el("div", {class:"brand"}, icon(BRAND_ICON), el("span", {text:"Project Hub"}), look));
  folders.forEach(function(f){
    var members = projects.filter(function(p){ return f.projects.includes(p); });
    var open = openFolders.has(f.id) || !collapsedFolders().includes(f.id);
    var total = members.reduce(function(n, p){ return n + sessions(p).length; }, 0);
    var group = el("div", {class:"folder", "data-folder":f.id});
    var chev = el("span", {"data-folder-chevron":"", "aria-hidden":"true"}, icon(CHEVRON_ICON));
    if (toggledFolder && toggledFolder.id === f.id) animateChevron(chev, toggledFolder.wasOpen);
    var toggle = el("button", {class:"folder-toggle", title:f.name, "data-toggle":f.id, "aria-expanded":String(open)},
      chev, el("span", {class:"clip", text:f.name}), el("span", {class:"mono", text:String(total)}));
    toggle.onclick = function(){
      toggledFolder = {id:f.id, wasOpen:open};
      openFolders.delete(f.id);
      setCollapsed(f.id, open);
      render(true);
    };
    var menu = el("button", {class:"folder-menu", "data-menu":f.id, "aria-label":"Tùy chọn thư mục"}, icon(MORE_ICON));
    menu.onclick = function(){ folderMenu(f, menu); };
    group.append(el("div", {class:"folder-head"}, toggle, menu));
    if (open) {
      var content = el("div", {class:"folder-projects" + (toggledFolder && toggledFolder.id === f.id && !toggledFolder.wasOpen ? " folder-in" : "")});
      members.forEach(function(p){ content.append(projectRow(p)); });
      if (!members.length) content.append(el("div", {class:"folder-empty", text:"Trống"}));
      group.append(content);
    }
    dropTarget(group, f.id);
    nav.append(group);
  });
  toggledFolder = null;
  var ungrouped = el("div", {class:"ungrouped", "aria-label":"Không thư mục"});
  projects.filter(function(p){ return !projectFolder(p); }).forEach(function(p){ ungrouped.append(projectRow(p)); });
  dropTarget(ungrouped, null);
  nav.append(ungrouped);
  var newProj = el("button", {class:"newgroup", text:"+ Project mới", on:function(){
    nameDialog({title:"Tạo project mới", label:"Tên project", value:"", opener:newProj, save:async function(name, setError){
      if (!name) { setError("Hãy nhập tên project."); return false; }
      if (projects.some(function(p){ return p.toLowerCase() === name.toLowerCase(); })) { setError("Tên project đã tồn tại."); return false; }
      var msg = "";
      var res = await change("/api/project", {name:name}, function(err){ msg = err.message; });
      if (!res) { setError(msg || "Không tạo được project"); return false; }
      state.project = name; state.open = null; state.q = ""; state.limit = 30; render();
      return true;
    }});
  }});
  var newFolder = el("button", {class:"newfolder", text:"+ Thư mục", on:function(){
    nameDialog({title:"Tạo thư mục mới", label:"Tên thư mục", maxlength:60, value:"", opener:newFolder, save:async function(name, setError){
      var invalid = validateFolderName(name, null, null);
      if (invalid) { setError(invalid); return false; }
      var msg = "";
      var res = await change("/api/folder", {op:"create", name:name}, function(err){ msg = err.message; });
      if (!res) { setError(msg || "Không tạo được thư mục"); return false; }
      return true;
    }});
  }});
  nav.append(el("div", {class:"nav-actions"}, newProj, newFolder));
}
