function shakeField(inp){
  if (!inp || !prefersMotion()) return;
  inp.classList.remove("field-shake");
  void inp.offsetWidth;
  inp.classList.add("field-shake");
  inp.addEventListener("animationend", function(){ inp.classList.remove("field-shake"); }, {once:true});
}
function showManualCopy(text, opener){
  var openDlg = document.querySelector("dialog[open]");
  var inp = el("input", {type:"text", readonly:"", "aria-label":"Nội dung cần chép"});
  inp.value = text;
  inp.onclick = function(){ inp.select(); };
  if (openDlg) {
    var box = openDlg.querySelector(".copy-fallback");
    if (!box) {
      box = el("div", {class:"copy-fallback"});
      openDlg.append(box);
    }
    box.textContent = "";
    box.append(el("label", {class:"field"}, el("span", {text:"Không truy cập được clipboard, hãy chép thủ công:"}), inp));
    inp.focus();
    inp.select();
    return;
  }
  var focus = describeFocus(opener || document.activeElement);
  var dlg = el("dialog", {"aria-label":"Chép thủ công"},
    el("h2", {text:"Chép thủ công"}),
    el("div", {class:"copy-fallback"}, el("label", {class:"field"}, el("span", {text:"Trình duyệt chặn clipboard. Hãy chép nội dung bên dưới:"}), inp)),
    el("div", {class:"row-actions dlg-actions"}, el("button", {type:"button", text:"Đóng", on:function(){ dlg.close(); }})));
  dlg.addEventListener("close", function(){
    dlg.remove();
    onDialogClose(dlg);
    restoreFocus(focus);
    maybeFlush();
  });
  document.body.append(dlg);
  dlg.showModal();
  mountToast();
  inp.focus();
  inp.select();
}
function openRegroup(e){
  var focus = describeFocus((e && e.currentTarget) || document.activeElement);
  var dlg = el("dialog", {"aria-label":"Gom nhóm lại bằng agent"});
  var briefNote = el("span", {class:"sub", text:"Đang tính ước tính…"});
  var fullNote = el("span", {class:"sub", text:"Đang tính ước tính…"});
  function opt(value, title, noteEl, checked){
    var r = el("input", {type:"radio", name:"mode", value:value});
    r.checked = checked;
    r.onchange = function(){ mode = value; };
    return el("label", {class:"opt"}, r, el("span", {text:title}), noteEl);
  }
  var mode = "brief", reqSeq = 0;
  var from = el("input", {type:"date", "aria-label":"Đọc từ ngày"}), to = el("input", {type:"date", "aria-label":"Đọc đến ngày"});
  from.value = state.from; to.value = state.to;
  var count = el("div"), errBox = el("div", {role:"alert"});
  var copyBtn = el("button", {class:"primary", text:"Chép lệnh", disabled:true, on:function(){
    var cmd = "/project-hub gom" + (from.value ? " --from " + from.value : "") + (to.value ? " --to " + to.value : "") + (mode === "full" ? " --full" : "");
    copy(cmd, copyBtn);
  }});
  var opts = el("div", {},
    opt("brief", "Đọc tóm tắt từng phiên (nên dùng)", briefNote, true),
    opt("full", "Đọc toàn bộ nội dung", fullNote, false));
  var retry = el("button", {type:"button", text:"Thử lại", on:update});
  async function update(){
    retry.hidden = true;
    briefNote.textContent = fullNote.textContent = "";
    errBox.textContent = "";
    from.removeAttribute("aria-invalid");
    to.removeAttribute("aria-invalid");
    var seq = ++reqSeq;
    if (from.value && to.value && from.value > to.value) {
      from.setAttribute("aria-invalid", "true");
      to.setAttribute("aria-invalid", "true");
      shakeField(from);
      shakeField(to);
      copyBtn.disabled = true;
      count.textContent = "";
      count.append(el("p", {text:"Khoảng ngày chưa hợp lệ trên mọi project."}));
      briefNote.textContent = "Hãy chỉnh lại ngày bắt đầu và kết thúc.";
      fullNote.textContent = "Hãy chỉnh lại ngày bắt đầu và kết thúc.";
      errBox.textContent = "Từ ngày không được lớn hơn đến ngày.";
      return;
    }
    copyBtn.disabled = true;
    count.textContent = "";
    count.append(el("p", {text:"Đang tính số phiên trên mọi project (theo ngày UTC)…"}));
    briefNote.replaceChildren(skel("72%", "12px", "skel-line"));
    fullNote.replaceChildren(skel("64%", "12px", "skel-line"));
    var qs = new URLSearchParams();
    if (from.value) qs.set("from", from.value);
    if (to.value) qs.set("to", to.value);
    try {
      var res = await api("/api/regroup-preview?" + qs.toString());
      if (!dlg.open || seq !== reqSeq) return;
      var unknownNote = res.unknown_count ? " (" + res.unknown_count + " phiên thiếu ước tính token)" : "";
      count.textContent = "";
      count.append(el("p", {text:"Agent sẽ đọc " + res.count + " phiên chưa gán trên mọi project trong khoảng UTC này" + (res.unknown_count ? ", trong đó có " + res.unknown_count + " phiên thiếu dữ liệu ước tính token." : ".")}));
      briefNote.textContent = "Khoảng " + tok(res.brief_tokens) + " token" + unknownNote + ". Phiên nào chưa rõ mới đọc kỹ.";
      fullNote.textContent = "Khoảng " + tok(res.full_tokens) + " token" + unknownNote + ". Chậm và tốn quota.";
      copyBtn.disabled = false;
    } catch (err) {
      if (!dlg.open || seq !== reqSeq) return;
      count.textContent = "";
      briefNote.textContent = fullNote.textContent = "";
      retry.hidden = false;
      errBox.textContent = "Không tính được phạm vi gom nhóm: " + (err && err.message ? err.message : "Lỗi kết nối");
    }
  }
  from.onchange = to.onchange = update;
  dlg.append(el("h2", {text:"Gom nhóm lại bằng agent"}),
    el("p", {class:"sub dlg-sub", text:"Áp dụng cho mọi project (loại phiên đã gán và sub-agent). Ngày kết thúc phiên tính theo UTC. 00:00 UTC là 07:00 giờ Việt Nam."}),
    el("div", {class:"range dlg-range"}, el("span", {text:"Từ (UTC)"}), from, el("span", {text:"đến (UTC)"}), to, el("span", {text:"(để trống là tất cả)"})),
    count, errBox, retry, opts,
    el("div", {class:"row-actions dlg-actions"}, copyBtn, el("button", {type:"button", text:"Đóng", on:function(){ dlg.close(); }})));
  dlg.onclose = function(){ onDialogClose(dlg); dlg.remove(); restoreFocus(focus); maybeFlush(); };
  document.body.append(dlg); dlg.showModal(); mountToast();
  update();
}
function validateFolderName(name, excludeId, created){
  if (!name) return "Hãy nhập tên thư mục.";
  if (name.length > 60) return "Tên thư mục tối đa 60 ký tự.";
  if (created && created.name === name) return "";
  if (folders.some(function(f){ return f.id !== excludeId && f.name.toLowerCase() === name.toLowerCase(); })) return "Tên thư mục đã tồn tại.";
  return "";
}
function nameForm(opts){
  var inp = el("input", {type:"text", autofocus:""});
  if (opts.maxlength) inp.setAttribute("maxlength", String(opts.maxlength));
  inp.value = opts.value || "";
  var errBox = el("div", {id:"field-err-" + (++errSeq), role:"alert"});
  var saveBtn = el("button", {type:"submit", class:"primary", text:opts.submitText || "Lưu"});
  var cancelBtn = el("button", {type:"button", text:opts.cancelText || "Hủy", on:opts.onCancel});
  var form = el("form", {}, el("label", {class:"field"}, el("span", {text:opts.label || "Tên"}), inp), errBox, el("div", {class:"row-actions"}, saveBtn, cancelBtn));
  var busy = false;
  function setError(msg){
    errBox.textContent = msg || "";
    if (msg) {
      inp.setAttribute("aria-invalid", "true");
      inp.setAttribute("aria-describedby", errBox.id);
      shakeField(inp);
    } else {
      inp.removeAttribute("aria-invalid");
      inp.removeAttribute("aria-describedby");
    }
  }
  form.onsubmit = async function(e){
    e.preventDefault();
    if (busy) return;
    busy = true; saveBtn.disabled = true; setError("");
    try {
      var ok = await opts.save(inp.value.trim(), setError);
      if (ok && opts.onDone) opts.onDone();
    } catch (err) {
      setError(err && err.message ? err.message : "Không thể hoàn tất yêu cầu");
    } finally {
      busy = false; saveBtn.disabled = false;
    }
  };
  return {form:form, inp:inp, setError:setError, focus:function(){ inp.focus(); inp.select(); }};
}
function nameDialog(opts){
  var focus = describeFocus(opts.opener || document.activeElement);
  var dlg = el("dialog", {"aria-label":opts.title}, el("h2", {text:opts.title}));
  function close(){ dlg.close(); }
  var nf = nameForm(Object.assign({}, opts, {onCancel:close, onDone:close}));
  dlg.append(nf.form);
  dlg.addEventListener("close", function(){
    dlg.remove();
    onDialogClose(dlg);
    restoreFocus(focus);
    maybeFlush();
  });
  document.body.append(dlg);
  dlg.showModal();
  mountToast();
  nf.focus();
  return dlg;
}
function renameButton(s){
  var b = el("button", {text:"Đổi tên", "data-rename":s.id, on:function(e){
    e.stopPropagation();
    nameDialog({title:"Đổi tên phiên", label:"Tên phiên", value:s.title, opener:b, save:async function(name, setError){
      if (!name) { setError("Hãy nhập tên phiên."); return false; }
      if (name === s.title) return true;
      var msg = "";
      var res = await change("/api/rename", {id:s.id, title:name}, function(err){ msg = err.message; });
      if (!res) { setError(msg || "Không thể đổi tên phiên"); return false; }
      return true;
    }});
  }});
  return b;
}
function moveSelect(s){
  var sel = el("select", {"aria-label":"Chuyển sang nhóm"});
  projects.forEach(function(p){ var o = el("option", {value:p, text:p}); if (p === s.project) o.selected = true; sel.append(o); });
  sel.onclick = function(e){ e.stopPropagation(); };
  sel.onchange = function(){ change("/api/move", {id:s.id, project:sel.value}); };
  return sel;
}
async function openApply(){
  var focus = describeFocus(document.activeElement);
  var dlg = el("dialog", {"aria-label":"Đưa vào cây history của Claude Code"});
  var content = el("div", {}, el("p", {class:"sub", role:"status", text:"Đang đọc thay đổi…"}), skel("84%", "12px", "skel-line"), skel("62%", "12px", "skel-line"));
  var actions = el("div", {class:"row-actions dlg-actions"}, el("button", {text:"Đóng", on:function(){ dlg.close(); }}));
  function titleOf(id){ var s = DATA.find(function(x){ return x.id === id; }); return s ? s.title : id; }
  dlg.append(el("h2", {text:"Đưa vào cây history của Claude Code"}), content, actions);
  dlg.onclose = function(){ onDialogClose(dlg); dlg.remove(); restoreFocus(focus); maybeFlush(); }; document.body.append(dlg); dlg.showModal(); mountToast();
  try {
    var preview = await api("/api/apply-preview"); content.textContent = "";
    content.append(el("p", {text:"Tên ghi vào Claude Code: " + preview.claude_count}),
      el("p", {text:(preview.ide_running ? "Chuyển nhóm chờ IDE đóng: " : "Chuyển nhóm trong IDE: ") + preview.ide_count}),
      el("p", {class:"sub", text:"Tên chỉ lưu tại Hub: " + preview.local_count}),
      el("p", {text:preview.ide_running ? "Hãy thoát Antigravity IDE để ghi nhóm; tên phiên vẫn có thể ghi ngay." : "Nhóm sẽ được sao lưu trước khi ghi."}));
    preview.renames.forEach(function(x){ content.append(el("p", {class:"sub", text:"Đổi tên thành “" + x.title + "”"})); });
    preview.moves.forEach(function(x){ content.append(el("p", {class:"sub", text:"Chuyển “" + titleOf(x.id) + "” sang " + x.project})); });
    actions.prepend(el("button", {class:"primary", text:"Áp dụng", on:async function(){
      var button = this; button.disabled = true;
      try { var result = await api("/api/apply", {}); content.textContent = ""; button.remove();
        content.append(el("p", {text:"Đã đổi tên " + result.renamed + " · Đã xếp nhóm " + result.grouped}),
          el("p", {text:result.backup ? "Bản sao lưu: " + result.backup : ""}));
        result.skipped.forEach(function(x){ content.append(el("p", {text:x})); });
        await load();
      } catch (e) { content.append(el("p", {text:"Không áp dụng được: " + e.message})); button.disabled = false; }
    }}));
  } catch (e) { content.textContent = "Không đọc được thay đổi: " + e.message; }
}
function folderDialog(title, opener){
  var focus = describeFocus(opener), dlg = el("dialog", {class:"folder-dialog", "aria-label":title}, el("h2", {text:title}));
  var actions = el("div", {class:"row-actions"});
  function close(){ dlg.close(); }
  function setView(heading){
    dlg.textContent = "";
    dlg.setAttribute("aria-label", heading);
    dlg.append(el("h2", {text:heading}));
    for (var i = 1; i < arguments.length; i++) if (arguments[i]) dlg.append(arguments[i]);
  }
  function showName(opts){
    var nf = nameForm(Object.assign({}, opts, {onCancel:opts.onCancel || close, onDone:close}));
    setView(opts.title, nf.form);
    nf.focus();
    return nf;
  }
  dlg.addEventListener("close", function(){
    dlg.remove();
    onDialogClose(dlg);
    restoreFocus(focus);
    maybeFlush();
  });
  document.body.append(dlg);
  dlg.showModal();
  mountToast();
  return {dlg:dlg, actions:actions, close:close, clearFocus:function(){ focus = null; }, setView:setView, showName:showName, finish:function(){
    actions.append(el("button", {text:"Đóng", on:close}));
    dlg.append(actions);
  }};
}
function moveProject(project, opener){
  var ui = folderDialog("Chuyển vào thư mục", opener), current = projectFolder(project), created = null;
  var select = el("select", {"aria-label":"Thư mục"}, el("option", {value:"", text:"Không thư mục"}));
  folders.forEach(function(f){ select.append(el("option", {value:f.id, text:f.name})); });
  select.append(el("option", {value:"__new__", text:"Thư mục mới…"}));
  select.value = current ? current.id : "";
  var errBox = el("div", {role:"alert"});
  ui.dlg.append(el("div", {class:"sub", text:project}), select, errBox);
  select.onchange = function(){
    if (select.value !== "__new__") return;
    ui.showName({title:"Tạo thư mục mới", label:"Tên thư mục mới", maxlength:60, submitText:"Chuyển", save:async function(name, setError){
      var invalid = validateFolderName(name, null, created);
      if (invalid) { setError(invalid); return false; }
      var id = created && created.name === name ? created.id : null;
      if (!id) {
        var msg = "";
        var res = await change("/api/folder", {op:"create", name:name}, function(err){ msg = err.message; });
        if (!res) { setError(msg || "Không tạo được thư mục"); return false; }
        id = res.id;
        created = {id:id, name:name};
      }
      var assignErr = "";
      var assigned = await assignFolder(project, id, function(err){ assignErr = err.message; });
      if (!assigned) { setError(assignErr || "Không chuyển được vào thư mục"); return false; }
      return true;
    }});
  };
  var submit = el("button", {text:"Chuyển", on:async function(){
    errBox.textContent = "";
    var id = select.value || null;
    submit.disabled = true;
    var assignErr = "";
    var assigned = await assignFolder(project, id, function(err){ assignErr = err.message; });
    submit.disabled = false;
    if (assigned) ui.close();
    else errBox.textContent = assignErr || "Không chuyển được vào thư mục";
  }});
  ui.actions.append(submit);
  ui.finish();
  select.focus();
}
function folderMenu(folder, opener){
  var ui = folderDialog("Tùy chọn thư mục", opener);
  ui.dlg.append(el("div", {class:"sub", text:folder.name}));
  ui.actions.append(el("button", {text:"Đổi tên", on:function(){
    ui.showName({title:"Đổi tên thư mục", label:"Tên thư mục", maxlength:60, value:folder.name, save:async function(name, setError){
      var invalid = validateFolderName(name, folder.id, null);
      if (invalid) { setError(invalid); return false; }
      if (name === folder.name) return true;
      var msg = "";
      var res = await change("/api/folder", {op:"rename", id:folder.id, name:name}, function(err){ msg = err.message; });
      if (!res) { setError(msg || "Không đổi tên được thư mục"); return false; }
      return true;
    }});
  }}), el("button", {text:"Xóa thư mục", on:function(){
    var errBox = el("div", {role:"alert"});
    var confirmBtn = el("button", {class:"danger-btn", text:"Xác nhận xóa", on:async function(){
      confirmBtn.disabled = true; errBox.textContent = "";
      var msg = "";
      var res = await change("/api/folder", {op:"delete", id:folder.id}, function(err){ msg = err.message; });
      confirmBtn.disabled = false;
      if (res) {
        ui.clearFocus();
        ui.close();
        var nf = nav.querySelector(".newfolder");
        if (nf) nf.focus();
      } else {
        errBox.textContent = msg || "Không xóa được thư mục";
      }
    }});
    var cancelBtn = el("button", {type:"button", text:"Hủy", on:ui.close});
    ui.setView("Xóa thư mục",
      el("p", {text:"Xóa thư mục “" + folder.name + "”? Các project trong thư mục này sẽ chuyển về Không thư mục."}),
      errBox,
      el("div", {class:"row-actions"}, confirmBtn, cancelBtn));
    cancelBtn.focus();
  }}));
  ui.finish();
  ui.actions.querySelector("button").focus();
}
