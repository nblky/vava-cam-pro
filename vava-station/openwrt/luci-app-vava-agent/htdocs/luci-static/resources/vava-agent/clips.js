'use strict';
'require baseclass';
'require fs';
'require ui';

var readHelper = '/usr/libexec/vava-agent-records';
var deleteHelper = '/usr/libexec/vava-agent-record-delete';
var zero = '0000000000000000';
var errors = {
  storage_generation_conflict: '存储介质已变化，请刷新列表后再操作。',
  storage_changed_or_unavailable: '存储暂不可用，请检查挂载并刷新列表。',
  storage_catalog_unavailable: '录像索引暂不可用，请等待恢复后刷新。',
  camera_identity_changed: '这台历史摄像头的存储记录已变化，请刷新列表。',
  storage_worker_busy: '存储正在处理其他请求，请稍后重试。',
  record_in_use: '片段正在读取或传输，请稍后再删除。',
  recording_active: '片段尚在录制，请等待录制完成。',
  record_not_found: '片段已不存在，请刷新列表。',
  record_delete_io_failed: '删除未完成，请检查磁盘并刷新列表确认。',
  archive_index_failed: '索引提交未完成，请检查磁盘并等待索引恢复。'
};
function message(error) { return errors[error] || error || '未收到有效结果，请确认 Agent 正在运行。'; }
function request(helper, args) {
  return fs.exec(helper, args).then(function(result) {
    var reply;
    try { reply = JSON.parse(result.stdout); } catch (e) {}
    if (result.code !== 0 || !reply || !reply.ok) throw new Error(message(reply && reply.error));
    return reply;
  });
}
function validIdentity(row) {
  return row && Number.isInteger(row.slot) && row.slot >= 0 && row.slot < 4 &&
    /^[A-Za-z0-9_.:-]{1,31}$/.test(row.serial) && /^[0-9a-f]{16}$/.test(row.id);
}
function detection(row) {
  return ({ 5: '检测到移动', 6: '检测到人形', 7: '检测到人脸', 8: '检测到人形与人脸' })[row.file_type] ||
    (row.trigger === 'manual' ? '诊断片段' : '检测类型未报告');
}
function timestamp(row) {
  return row.clock_valid && Number.isFinite(row.unix_seconds) ?
    new Date(row.unix_seconds * 1000).toLocaleString() : '时间未确认';
}
function dayRange(value) {
  if (!value) return ['0', '0'];
  var parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!parts) throw new Error('请选择有效日期。');
  var year = +parts[1], month = +parts[2] - 1, day = +parts[3];
  var start = new Date(year, month, day), end = new Date(year, month, day + 1);
  if (start.getFullYear() !== year || start.getMonth() !== month || start.getDate() !== day || start.getTime() < 0)
    throw new Error('请选择有效日期。');
  return [String(start.getTime() / 1000), String(end.getTime() / 1000)];
}

return baseclass.extend({
  create: function(options) {
    var devices = [], owners = [], ownerPage = 0, ownerTotal = 0;
    var page = 0, cursors = [zero], generation = 0, result = null, busy = false, valid = false;
    var camera = E('select', { 'class': 'cbi-input-select', 'aria-label': '筛选摄像头', value: '' });
    var date = E('input', { type: 'date', 'class': 'cbi-input-text', 'aria-label': '筛选日期' });
    var feedback = E('p', { role: 'status', 'aria-live': 'polite' }, '正在读取事件短片…');
    var list = E('div', { style: 'overflow-x:auto' });
    var summary = E('span');
    function readonly() { return !!options.readonly(); }
    function name(row) {
      var current = devices.find(function(d) { return d.slot === row.slot && d.serial === row.serial; });
      return current ? (current.profile && current.profile.name || '摄像头 ' + (row.slot + 1)) : '历史摄像头';
    }
    function ownerKey(row) { return row.slot + ':' + row.serial; }
    function drawOwners() {
      var selected = camera.value || '', choices = owners.slice();
      devices.forEach(function(d) {
        if (!choices.some(function(o) { return ownerKey(o) === ownerKey(d); })) choices.push(d);
      });
      // Preserve the selected archive even if a refresh or another owner page omits it.
      if (selected && !choices.some(function(o) { return ownerKey(o) === selected; })) {
        var split = selected.indexOf(':');
        choices.push({ slot: Number(selected.slice(0, split)), serial: selected.slice(split + 1) });
      }
      camera.replaceChildren.apply(camera, [E('option', { value: '' }, '全部摄像头')].concat(choices.map(function(o) {
        return E('option', { value: ownerKey(o) }, name(o) + ' · ' + o.serial);
      })));
      camera.value = selected;
      more.disabled = busy || owners.length >= ownerTotal || ownerPage >= 63;
    }
    function controls() {
      camera.disabled = date.disabled = refresh.disabled = busy;
      previous.disabled = busy || !valid || page === 0;
      next.disabled = busy || !valid || !result || !result.has_more;
      more.disabled = busy || owners.length >= ownerTotal || ownerPage >= 63;
    }
    function draw() {
      controls();
      summary.textContent = result ? '第 ' + (page + 1) + ' 页 · 共 ' + result.total + ' 段' : '';
      var rows = result && result.records || [];
      if (!rows.length) { list.replaceChildren(E('p', {}, result ? '当前筛选没有事件短片。' : '尚未载入列表。')); return; }
      var body = rows.map(function(row) {
        var identity = validIdentity(row), disabled = busy || !valid || !identity;
        var actions = [E('button', { type: 'button', 'class': 'cbi-button', disabled: disabled || null,
          click: function() { return download(row); } }, '下载 TS')];
        if (!readonly()) actions.push(' ', E('button', { type: 'button', 'class': 'cbi-button cbi-button-negative', disabled: disabled || null,
          click: function() { return confirmDelete(row); } }, '删除'));
        return E('tr', { 'class': 'tr' }, [
          E('td', { 'class': 'td' }, [E('strong', {}, name(row)), E('div', {}, row.serial)]),
          E('td', { 'class': 'td' }, timestamp(row)),
          E('td', { 'class': 'td' }, detection(row)),
          E('td', { 'class': 'td' }, Number.isFinite(row.duration_ms) ? (row.duration_ms / 1000).toFixed(1) + ' 秒' : '未知'),
          E('td', { 'class': 'td' }, Number.isFinite(row.bytes) ? (row.bytes / 1048576).toFixed(2) + ' MiB' : '未知'),
          E('td', { 'class': 'td' }, row.encrypted ? '加密' : '普通'),
          E('td', { 'class': 'td' }, [E('div', {}, actions), E('details', {}, [E('summary', {}, '详情'),
            E('p', {}, '片段 ID：' + row.id), E('p', {}, '归档路径：' + (row.archive_path || '旧版目录')),
            E('p', {}, '结束原因：' + (row.end_reason || '未报告'))])])
        ]);
      });
      list.replaceChildren(E('table', { 'class': 'table cbi-section-table' }, [
        E('thead', {}, E('tr', { 'class': 'tr' }, ['摄像头', '时间', '检测类别', '时长', '大小', '存储格式', '操作'].map(function(t) {
          return E('th', { 'class': 'th' }, t);
        }))), E('tbody', {}, body)
      ]));
    }
    function loadOwners(reset) {
      var requestedPage = reset ? 0 : ownerPage + 1;
      return request(readHelper, ['cameras', String(requestedPage)]).then(function(reply) {
        if (reply.storage_generation !== generation) throw new Error(errors.storage_generation_conflict);
        if (!Array.isArray(reply.cameras)) throw new Error('无效的摄像头归档列表。');
        ownerPage = requestedPage; ownerTotal = reply.total;
        owners = (reset ? [] : owners).concat(reply.cameras).filter(function(o, index, all) {
          return all.findIndex(function(other) { return ownerKey(other) === ownerKey(o); }) === index;
        });
        drawOwners();
      });
    }
    function load(reset, direction) {
      if (busy) return Promise.resolve();
      var target = reset ? 0 : page + (direction || 0), cursor = reset ? zero : cursors[target];
      if (target < 0 || !cursor || (!reset && !valid)) return Promise.resolve();
      var range;
      try { range = dayRange(date.value); } catch (e) { feedback.textContent = e.message; return Promise.resolve(); }
      var selected = camera.value, args = ['all'];
      if (selected) {
        var split = selected.indexOf(':');
        args = ['camera', selected.slice(0, split), selected.slice(split + 1)];
      }
      args = args.concat([cursor, String(reset ? 0 : generation)], range);
      busy = true; draw(); feedback.textContent = '正在读取事件短片…';
      return request(readHelper, args).then(function(reply) {
        if (!Array.isArray(reply.records) || !Number.isSafeInteger(reply.storage_generation) || reply.storage_generation <= 0 ||
            !/^[0-9a-f]{16}$/.test(reply.next_before)) throw new Error('无效的片段索引响应。');
        result = reply; generation = reply.storage_generation; page = target;
        if (reset) cursors = [zero];
        cursors[page + 1] = reply.next_before; valid = true;
        feedback.textContent = '基站 TF / USB 事件短片；每页最多 16 段。';
        return reset ? loadOwners(true) : null;
      }).catch(function(e) {
        valid = false;
        feedback.textContent = e.message + (result ? ' 当前保留旧列表，请刷新后操作。' : '');
      }).finally(function() { busy = false; draw(); });
    }
    function confirmDelete(row) {
      if (readonly() || busy || !valid || !validIdentity(row)) return;
      var expectedGeneration = generation, deleting = false, feedback = E('p', { role: 'status' });
      var close = E('button', { type: 'button', 'class': 'cbi-button', click: function() { if (!deleting) ui.hideModal(); } }, '取消');
      var confirm = E('button', { type: 'button', 'class': 'cbi-button cbi-button-negative', click: function() {
        if (deleting || readonly() || busy || !valid || generation !== expectedGeneration) return;
        deleting = busy = true; close.disabled = confirm.disabled = true; draw(); feedback.textContent = '正在删除并更新录像索引…';
        return request(deleteHelper, [String(row.slot), row.serial, row.id, String(expectedGeneration)]).then(function() {
          ui.hideModal(); busy = false;
          return load(true);
        }).catch(function(e) {
          valid = false; feedback.textContent = e.message + ' 请关闭对话框并刷新，核对片段是否仍在。';
        }).finally(function() { deleting = busy = false; close.disabled = false; close.textContent = '关闭'; draw(); });
      } }, '确认删除');
      ui.showModal('删除事件短片', [E('p', {}, name(row) + ' · ' + row.serial), E('p', {}, timestamp(row) + ' · ' + detection(row)),
        E('p', {}, '片段 ID：' + row.id), E('p', {}, '仅删除本基站上的这一片段并更新 vava.idx。已上传到 Server 或 NAS 的副本保留；尚未完成的上传或备份可能因失去原片而失败。此操作无法撤销。'),
        feedback, E('div', { 'class': 'right' }, [close, ' ', confirm])]);
    }
    function download(row) {
      if (busy || !valid || !validIdentity(row)) return;
      if (row.format !== 'mpegts-h264-aac' || !Number.isSafeInteger(row.bytes) || row.bytes <= 0 || row.bytes > 64 * 1048576) {
        feedback.textContent = '此入口支持不超过 64 MiB 的标准事件 TS；其他片段请使用维护工具。'; return;
      }
      if (typeof fs.exec_direct !== 'function') { feedback.textContent = '当前 LuCI 缺少二进制下载接口，请更新 luci-base 和 cgi-io。'; return; }
      busy = true; draw(); feedback.textContent = '正在调取片段到当前浏览器…';
      return fs.exec_direct(readHelper, ['download', String(row.slot), row.serial, row.id, String(generation)], 'blob').then(function(blob) {
        if (blob.size !== row.bytes) throw new Error('调取失败或片段不完整，未保存文件。请刷新后重试。');
        return blob.slice(0, 1).arrayBuffer().then(function(first) {
          if (new Uint8Array(first)[0] !== 0x47) throw new Error('调取结果不是有效的 TS 片段，未保存文件。');
          var url = URL.createObjectURL(blob), link = document.createElement('a');
          link.href = url; link.download = row.serial + '-' + row.id + '.ts';
          document.body.appendChild(link);
          try { link.click(); } finally { link.remove(); setTimeout(function() { URL.revokeObjectURL(url); }, 30000); }
          feedback.textContent = '已交给浏览器下载。加密片段已认证解密，可用支持 H.264 / AAC 的播放器打开。';
        });
      }).catch(function(e) { feedback.textContent = e.message || '片段调取失败，请检查连接后重试。'; })
        .finally(function() { busy = false; draw(); });
    }
    var refresh = E('button', { type: 'button', 'class': 'cbi-button cbi-button-action', click: function() { return load(true); } }, '刷新列表');
    var more = E('button', { type: 'button', 'class': 'cbi-button', click: function() {
      if (busy || owners.length >= ownerTotal || ownerPage >= 63 || !valid) return;
      busy = true; draw();
      return loadOwners(false).catch(function(e) { valid = false; feedback.textContent = e.message; })
        .finally(function() { busy = false; draw(); });
    } }, '更多历史摄像头');
    var previous = E('button', { type: 'button', 'class': 'cbi-button', click: function() { return load(false, -1); } }, '上一页');
    var next = E('button', { type: 'button', 'class': 'cbi-button', click: function() { return load(false, 1); } }, '下一页');
    camera.addEventListener('change', function() { return load(true); });
    date.addEventListener('change', function() { return load(true); });
    var element = E('div', {}, [E('h3', {}, '事件短片'),
      E('p', {}, '无需部署 Server。默认显示全部摄像头，包括取消配对后保留的录像。日期按当前浏览器时区筛选；未校时片段仅在“全部日期”下显示。'),
      E('div', { style: 'display:flex;flex-wrap:wrap;gap:.5em;align-items:center' }, [camera, date, refresh, more]), feedback, list,
      E('div', { style: 'display:flex;flex-wrap:wrap;gap:.75em;align-items:center' }, [previous, summary, next]),
      E('p', {}, '下载保持原编码，不在路由器上转码或生成明文临时文件。此页暂不提供浏览器通用回放和缩略图；可下载后播放，或通过 Server 回放。')]);
    drawOwners(); draw();
    return { element: element, load: function() { return load(true); }, setDevices: function(value) {
      var changed = JSON.stringify(devices) !== JSON.stringify(value.map(function(d) { return { slot: d.slot, serial: d.serial, profile: d.profile }; }));
      devices = value.map(function(d) { return { slot: d.slot, serial: d.serial, profile: d.profile }; });
      if (changed) { drawOwners(); if (!busy) draw(); }
    } };
  }
});
