const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname,
  '../vava-station/openwrt/luci-app-vava-agent/htdocs/luci-static/resources/vava-agent/clips.js'), 'utf8');
function nodes(root) {
  if (!root || typeof root !== 'object') return [];
  return [root, ...(root.children || []).flatMap(nodes)];
}
function text(root) { return typeof root === 'string' ? root : (root?.children || []).map(text).join(' '); }
function button(root, label) { return nodes(root).find(n => n.tag === 'button' && text(n) === label); }
async function setup(readonly = false) {
  let modal, generation = 7, failure, held, corrupt = false;
  const calls = [], urls = [], revoked = [], downloads = [], timers = [];
  const payload = Buffer.alloc(188 * 3, 0x47);
  let rows = Array.from({ length: 35 }, (_, i) => ({
    id: (35 - i).toString(16).padStart(16, '0'), slot: i % 2 ? 0 : 1, serial: i % 2 ? 'OLD-CAMERA' : 'CAMERA-B',
    clock_valid: i !== 1, unix_seconds: 1794484800 - i * 60, file_type: [5, 6, 7, 8, 0][i % 5],
    duration_ms: 5000, bytes: payload.length, encrypted: i % 2 === 0, trigger: 'pir_first_connect', format: 'mpegts-h264-aac'
  }));
  function E(tag, attrs = {}, children = []) {
    return { tag, attrs, value: attrs.value || '', disabled: !!attrs.disabled,
      children: Array.isArray(children) ? children : [children], listeners: {},
      replaceChildren(...children) { this.children = children; },
      addEventListener(name, fn) { this.listeners[name] = fn; },
      set textContent(value) { this.children = [value]; } };
  }
  const module = vm.runInNewContext(`(function() { ${source}\n })()`, {
    E, Date, Number, Uint8Array, JSON, Blob,
    baseclass: { extend: value => value },
    fs: { exec: async (helper, args) => {
      calls.push([helper, ...args]);
      if (held) await held;
      const error = failure;
      if (error) return { code: 1, stdout: JSON.stringify({ ok: false, error }) };
      let reply;
      if (helper.endsWith('record-delete')) {
        assert.equal(args[3], String(generation));
        rows = rows.filter(row => !(row.slot === +args[0] && row.serial === args[1] && row.id === args[2]));
        reply = { ok: true };
      } else if (args[0] === 'cameras') {
        reply = { ok: true, storage_generation: generation, total: 2,
          cameras: [{ slot: 0, serial: 'OLD-CAMERA', records: 17 }, { slot: 1, serial: 'CAMERA-B', records: 18 }] };
      } else {
        const camera = args[0] === 'camera', offset = camera ? 3 : 1;
        const cursor = args[offset], expected = +args[offset + 1], start = +args[offset + 2], end = +args[offset + 3];
        if (expected && expected !== generation) reply = { ok: false, error: 'storage_generation_conflict' };
        else {
          let filtered = rows.filter(row => (!camera || row.slot === +args[1] && row.serial === args[2]) &&
            (!end || row.clock_valid && row.unix_seconds >= start && row.unix_seconds < end));
          const total = filtered.length;
          if (cursor !== '0000000000000000') filtered = filtered.filter(row => row.id < cursor);
          const page = filtered.slice(0, 16), more = filtered.length > 16;
          reply = { ok: true, storage_generation: generation, total, has_more: more,
            next_before: more ? page.at(-1).id : '0000000000000000', records: page };
        }
      }
      return { code: reply.ok ? 0 : 1, stdout: JSON.stringify(reply) };
    }, exec_direct: async (helper, args, type) => {
      calls.push([helper, ...args, type]);
      assert.equal(helper, '/usr/libexec/vava-agent-records'); assert.equal(type, 'blob');
      return new Blob([corrupt ? payload.subarray(0, 100) : payload]);
    } },
    ui: { showModal: (title, children) => { modal = E('dialog', {}, [title, ...children]); }, hideModal: () => { modal = null; } },
    URL: { createObjectURL(blob) { urls.push(blob); return 'blob:clip'; }, revokeObjectURL(url) { revoked.push(url); } },
    document: { body: { appendChild() {} }, createElement() { return { click() { downloads.push(this.download); }, remove() {} }; } },
    setTimeout(fn) { timers.push(fn); }
  });
  const panel = module.create({ readonly: () => readonly });
  panel.setDevices([{ slot: 0, serial: 'NEW-CAMERA', profile: { name: '新门口' } },
    { slot: 1, serial: 'CAMERA-B', profile: { name: '<门廊>' } }]);
  await panel.load();
  return { root: panel.element, panel, calls, urls, revoked, downloads,
    get modal() { return modal; }, get rows() { return rows; },
    async click(label, root = panel.element) { const target = button(root, label); assert.ok(target, label); return target.attrs.click(); },
    fail(value) { failure = value; }, swap() { generation++; }, corrupt() { corrupt = true; },
    hold() { let release; held = new Promise(resolve => { release = resolve; }); return () => { held = null; release(); }; },
    async filter(value) { const select = nodes(panel.element).find(n => n.tag === 'select'); select.value = value; await select.listeners.change(); await new Promise(setImmediate); },
    async date(value) { const input = nodes(panel.element).find(n => n.tag === 'input'); input.value = value; await input.listeners.change(); await new Promise(setImmediate); },
    expireURLs() { timers.splice(0).forEach(fn => fn()); }
  };
}
test('standalone LuCI defaults to all clips with bounded pages, accurate event types and archived identities', async () => {
  const ui = await setup();
  assert.deepEqual(ui.calls[0], ['/usr/libexec/vava-agent-records', 'all', '0000000000000000', '0', '0', '0']);
  assert.equal(nodes(ui.root).filter(n => n.tag === 'tbody')[0].children.length, 16);
  for (const label of ['检测到移动', '检测到人形', '检测到人脸', '检测到人形与人脸', '检测类型未报告', '时间未确认', '加密', '普通'])
    assert.ok(text(ui.root).includes(label), label);
  const table = nodes(ui.root).find(n => n.tag === 'table');
  assert.match(text(table), /历史摄像头 OLD-CAMERA/); assert.doesNotMatch(text(table), /新门口/);
  assert.ok(nodes(table).some(n => n.tag === 'strong' && text(n) === '<门廊>'));
  await ui.click('下一页'); assert.match(text(ui.root), /第 2 页/);
  assert.deepEqual(ui.calls.at(-1).slice(-3), ['7', '0', '0']);
  await ui.click('上一页'); assert.match(text(ui.root), /第 1 页/);
  await ui.filter('0:OLD-CAMERA'); assert.equal(ui.calls.at(-2)[1], 'camera');
  assert.deepEqual(ui.calls.at(-2).slice(2, 4), ['0', 'OLD-CAMERA']);
  assert.match(text(nodes(ui.root).find(n => n.tag === 'table')), /OLD-CAMERA/);
  assert.doesNotMatch(text(nodes(ui.root).find(n => n.tag === 'table')), /CAMERA-B/);
});
test('deleting through LuCI confirms and sends archived SN, ID and generation, then closes and refreshes', async () => {
  const ui = await setup();
  await ui.filter('0:OLD-CAMERA');
  const old = ui.rows.find(r => r.serial === 'OLD-CAMERA');
  await ui.click('删除'); assert.match(text(ui.modal), /Server 或 NAS 的副本保留/);
  await ui.click('确认删除', ui.modal);
  assert.equal(ui.modal, null); assert.equal(ui.rows.some(r => r.id === old.id), false);
  assert.ok(ui.calls.some(call => call[0].endsWith('record-delete') &&
    call.slice(1).join('|') === ['0', 'OLD-CAMERA', old.id, '7'].join('|')));
  assert.match(text(ui.root), /第 1 页/);
});
test('read-only accounts retain listing and download without a deletion control', async () => {
  const ui = await setup(true);
  assert.equal(button(ui.root, '删除'), undefined);
  assert.ok(button(ui.root, '下载 TS'));
  await ui.click('下一页'); assert.match(text(ui.root), /第 2 页/);
});
test('medium change retains the stale page but disables actions until an explicit fresh query', async () => {
  const ui = await setup(); ui.swap();
  await ui.click('下一页');
  assert.match(text(ui.root), /存储介质已变化/); assert.match(text(ui.root), /保留旧列表/);
  assert.equal(button(ui.root, '下载 TS').attrs.disabled, true);
  assert.equal(button(ui.root, '删除').attrs.disabled, true);
  await ui.click('刷新列表'); assert.equal(button(ui.root, '删除').attrs.disabled, null);
});
test('a deletion denied by an active reader is not presented as success or an empty library', async () => {
  const ui = await setup(); await ui.click('删除'); ui.fail('record_in_use');
  await ui.click('确认删除', ui.modal);
  assert.match(text(ui.modal), /正在读取或传输/); assert.match(text(ui.modal), /刷新/);
  assert.equal(ui.rows.length, 35); assert.equal(button(ui.root, '删除').attrs.disabled, true);
  await ui.click('关闭', ui.modal); ui.fail(null); await ui.click('刷新列表');
  assert.equal(button(ui.root, '删除').attrs.disabled, null);
});
test('download uses authenticated binary transport with no filesystem path and releases browser object URLs', async () => {
  const ui = await setup(true); const row = ui.rows[0];
  await ui.click('下载 TS');
  assert.deepEqual(ui.calls.at(-1), ['/usr/libexec/vava-agent-records', 'download', '1', 'CAMERA-B', row.id, '7', 'blob']);
  assert.deepEqual(ui.downloads, [`CAMERA-B-${row.id}.ts`]); assert.equal(ui.urls.length, 1);
  ui.expireURLs(); assert.deepEqual(ui.revoked, ['blob:clip']);
  ui.corrupt(); await ui.click('下载 TS'); assert.equal(ui.downloads.length, 1);
  assert.match(text(ui.root), /片段不完整/);
});
test('date filtering is bounded to a local calendar day and uses explicit refresh, not polling', async () => {
  const ui = await setup(); const before = ui.calls.length;
  await ui.date('2026-11-13');
  const query = ui.calls[before], start = new Date(2026, 10, 13), end = new Date(2026, 10, 14);
  assert.deepEqual(query.slice(-2), [String(start / 1000), String(end / 1000)]);
  await ui.date('bad'); assert.match(text(ui.root), /请选择有效日期/);
  const total = ui.calls.length; await new Promise(setImmediate); assert.equal(ui.calls.length, total);
});
