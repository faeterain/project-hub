"""Exercise fetch orchestration without a browser or listening socket."""
import shutil
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("node"), "Node is needed for JavaScript checks")
class PageFetchTests(unittest.TestCase):
    def run_js(self, body):
        source = (Path(__file__).resolve().parents[1] / "page.html").read_text()
        script = source.split("<script>")[1].split("</script>")[0]
        script = script.replace("load().then(startSync);", "")
        harness = """
const assert = require('node:assert/strict');
global.window = global;
global.location = {search:''};
global.addEventListener = () => {};
global.document = {querySelector:() => ({querySelector:() => null}), addEventListener:() => {}};
"""
        result = subprocess.run(["node"], input=harness + script + "\n(async () => {\n" + body +
                                "\n})().catch(e => { console.error(e); process.exitCode = 1; });",
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_view_replies_are_quiet_and_flush_while_expanded(self):
        self.run_js("""
let blocked = false, draws = 0;
document.querySelector = () => blocked ? {} : null;
hasMainSelection = () => false;
isReading = () => true; // expanded row, focus or hover still holds sync data
render = preserve => { assert.equal(preserve, true); draws++; };
showHubToast = () => { throw new Error('view reply raised toast'); };
displayViews();
assert.equal(draws, 1);
for (const reason of ['pointer', 'drag', 'selection', 'dialog']) {
  pointerDown = reason === 'pointer'; dragging = reason === 'drag';
  hasMainSelection = () => reason === 'selection'; blocked = reason === 'dialog';
  displayViews();
  assert.equal(pendingView, true);
  assert.equal(draws, 1);
  pointerDown = dragging = blocked = false; hasMainSelection = () => false;
  maybeFlush();
  assert.equal(pendingView, null);
  assert.equal(draws, 2);
  draws = 1;
}
""")

    def test_applied_snapshot_invalidates_inflight_load_and_sync(self):
        self.run_js("""
const snapshot = version => ({version, sessions:[{id:'a',end:'1'}], projects:['P'], pins:[], pending:0, warnings:[]});
render = () => {}; hideToast = () => {}; setStale = () => {};
ensureViews = () => {}; isReading = () => false;
document.querySelectorAll = () => [];
DATA = snapshot(1).sessions; dataVersion = 1;
let finishLoad;
loadAll = () => new Promise(resolve => { finishLoad = resolve; });
const loading = load();
api = async () => ({version:3});
changedData = async () => snapshot(3);
await syncTick();
assert.equal(dataVersion, 3);
finishLoad(snapshot(2));
await loading;
assert.equal(dataVersion, 3, 'older load overwrote sync');
let finishDelta;
api = async () => ({version:4});
changedData = () => new Promise(resolve => { finishDelta = resolve; });
const syncing = syncTick();
await Promise.resolve();
applyData(snapshot(5));
finishDelta(snapshot(4));
await syncing;
assert.equal(dataVersion, 5, 'delta applied against a replaced baseline');
""")

    def test_session_walk_restarts_on_version_change(self):
        self.run_js("""
let calls = [];
let replies = [
  {version:1}, {version:1, items:[{id:'discard',end:'3'}], next_cursor:'200'},
  {version:2, items:[], next_cursor:null}, {version:2},
  {version:2, items:[{id:'older',end:'1'}], next_cursor:'200'},
  {version:2, items:[{id:'newer',end:'2'}], next_cursor:null}
];
api = async path => { calls.push(path); return replies.shift(); };
const result = await loadAll();
assert.deepEqual(result.sessions.map(s => s.id), ['newer','older']);
assert.equal(result.version, 2);
assert.equal(calls.filter(p => p === '/api/meta').length, 2);
assert.ok(calls.every(p => !p.includes('/api/data')));
""")

    def test_incremental_sync_replaces_every_summary_of_changed_id(self):
        self.run_js("""
DATA = [{id:'a',project:'P'}, {id:'a',project:'Q'}, {id:'b'}, {id:'keep',end:'0'}];
dataVersion = 10;
let paths = [];
api = async path => {
  paths.push(path);
  if (path.startsWith('/api/changes')) return {version:11, reset:false, changed:['a'], removed:['b']};
  if (path === '/api/meta') return {version:11};
  return {version:11,id:'a',files:[],urls:[],summaries:[{id:'a',project:'New',end:'2'}]};
};
const result = await changedData();
assert.deepEqual(result.sessions.map(s => s.id), ['a','keep']);
assert.equal(result.sessions[0].project, 'New');
assert.deepEqual(result.invalidIds, ['a','b']);
assert.deepEqual(paths, ['/api/changes?since=10','/api/session/a','/api/meta']);
""")

    def test_session_cache_coalesces_and_retries(self):
        self.run_js("""
let resolve, calls = 0;
api = () => { calls++; return new Promise(r => { resolve = r; }); };
const files = getSessionFiles({id:'a'}), urls = getSessionUrls({id:'a'});
assert.equal(calls, 1);
resolve({files:[{path:'/a.md'}],urls:[{url:'https://example.test'}]});
assert.equal((await files)[0].path, '/a.md');
assert.equal((await urls)[0].url, 'https://example.test');
await getSessionFiles({id:'a'});
assert.equal(calls, 1);
sessionCache.clear();
api = async () => { calls++; throw new Error('offline'); };
await assert.rejects(getSessionFiles({id:'a'}));
assert.equal(sessionRequests.size, 0);
api = async () => { calls++; return {files:[],urls:[]}; };
assert.deepEqual(await getSessionFiles({id:'a'}), []);
assert.equal(calls, 3);
""")

    def test_failed_next_page_can_retry_without_losing_items(self):
        self.run_js("""
const settle = () => new Promise(r => setImmediate(r));
displayViews = () => {};
el = (_tag, attrs) => attrs;
viewSeq = 1; viewKey = 'key';
views.docs = {items:[{path:'/first.md'}],total:2,next_cursor:'1',version:1,dirty:false};
api = async () => { throw new Error('offline'); };
requestView('docs',true);
await settle();
assert.deepEqual(views.docs.items.map(f => f.path), ['/first.md']);
assert.equal(views.docs.error,true);
assert.equal(views.docs.busy,null);
let path;
api = async p => { path = p; return {version:1,items:[{path:'/second.md'}],total:2,next_cursor:null}; };
const retry = moreButton('docs');
assert.equal(retry.text,'Thử lại');
retry.on();
await settle();
assert.ok(path.includes('cursor=1'));
assert.deepEqual(views.docs.items.map(f => f.path), ['/first.md','/second.md']);
""")

    def test_focused_search_survives_expanded_hovered_reply(self):
        self.run_js("""
const input = {}, box = {};
document.activeElement = input;
document.querySelector = () => null;
main.querySelector = sel => sel === 'input[type=search]' ? input : sel === '#results' ? box : {};
window.scrollTo = () => {};
let draws = 0;
renderBody = node => { assert.equal(node,box); draws++; };
render = () => assert.fail('replaced focused search');
displayViews(true);
pointerDown = true;
displayViews(true);
pointerDown = false;
maybeFlush();
assert.equal(draws,2);
""")

    def test_failed_reload_replaces_retry(self):
        self.run_js("""
DATA = [{id:'a'}];
const errors = [];
main.append = (...nodes) => errors.push(...nodes);
main.querySelector = sel => errors.find(e => '.' + e.attrs.class === sel);
el = (tag,attrs,...children) => ({tag,attrs,children,remove(){ errors.splice(errors.indexOf(this),1); }});
loadAll = async () => { throw new Error('offline'); };
await load();
await load();
assert.equal(errors.length,1);
assert.equal(errors[0].children[1].attrs.text,'Thử lại');
assert.equal(errors[0].children[1].attrs.on,load);
""")

    def test_project_and_filter_clear_views_before_replies(self):
        self.run_js("""
api = () => new Promise(() => {});
state.project = 'P'; state.tab = 'docs';
ensureViews();
for (const change of [{project:'Q'}, {tool:'Codex'}, {q:'abc'}]) {
  for (const kind of ['docs','links','old','overview']) {
    requestView(kind,false);
    Object.assign(views[kind], {items:[{path:'/old'}],total:4,old_total:2,next_cursor:'1'});
  }
  counts = {docs:4,links:3};
  Object.assign(state,change);
  ensureViews();
  // counts ignore the search box, so a new query keeps them
  assert.deepEqual(counts, change.q ? {docs:4,links:3} : {docs:0,links:0});
  assert.deepEqual(views.docs.items,[]);
  assert.equal(views.docs.total,0);
  assert.equal(views.docs.old_total,0);
  assert.ok(!views.docs.next_cursor);
  assert.ok(!views.links && !views.old && !views.overview);
}
""")

    def test_sync_retains_pages_and_more_recovers_version_mismatch(self):
        self.run_js("""
const settle = () => new Promise(r => setImmediate(r));
let version = 1, limits = [];
state.tab = 'docs'; dataVersion = 1;
displayViews = updateCounts = () => {};
api = async path => {
  const p = new URL(path,'http://local').searchParams;
  const start = Number(p.get('cursor')), limit = Number(p.get('limit'));
  if (limit !== 1) limits.push(limit);
  const items = Array.from({length:limit},(_,i) => ({path:version + '/' + (start+i)}));
  return {items,total:500,old_total:5,version,next_cursor:String(start+limit)};
};
ensureViews(); await settle();
requestView('docs',true); await settle();
version = dataVersion = 2;
ensureViews();
assert.equal(views.docs.items.length,100);
assert.equal(views.docs.total,500);
assert.equal(views.docs.old_total,5);
assert.equal(counts.docs,500);
await settle();
assert.deepEqual(limits,[50,50,100]);
assert.equal(views.docs.items.length,100);
version++;
requestView('docs',true); await settle();
assert.equal(views.docs.items.length,150);
assert.ok(views.docs.items.every(f => f.path.startsWith('3/')));
requestView('docs',true); await settle();
version++;
requestView('docs',true); await settle();
assert.equal(views.docs.items.length,250);
assert.ok(limits.every(n => n <= 200));
dataVersion = version;
ensureViews(); await settle();
assert.equal(limits.at(-1),200);
""")

    def test_late_query_and_mixed_version_pagination(self):
        self.run_js("""
const settle = () => new Promise(r => setImmediate(r));
let responses = [], draws = 0;
displayViews = () => { draws++; };
api = path => new Promise(resolve => responses.push({path,resolve}));
state.project = 'P'; viewSeq = 1; viewKey = 'old'; state.q = 'old';
requestView('docs',false);
viewSeq = 2; viewKey = 'new'; state.q = 'new';
requestView('docs',false);
responses[1].resolve({version:2,items:[{path:'/new.md'}],total:2,next_cursor:'1'});
await settle();
responses[0].resolve({version:1,items:[{path:'/old.md'}],total:1,next_cursor:null});
await settle();
assert.deepEqual(views.docs.items.map(f => f.path), ['/new.md']);
assert.equal(draws, 1);
requestView('docs',true);
assert.ok(responses[2].path.includes('cursor=1'));
responses[2].resolve({version:3,items:[{path:'/mixed.md'}],total:1,next_cursor:null});
await settle();
assert.equal(responses.length, 4);
assert.ok(!responses[3].path.includes('cursor='));
assert.deepEqual(views.docs.items.map(f => f.path), ['/new.md']);
responses[3].resolve({version:3,items:[{path:'/restarted.md'}],total:1,next_cursor:null});
await settle();
assert.deepEqual(views.docs.items.map(f => f.path), ['/restarted.md']);
""")


if __name__ == "__main__":
    unittest.main()
