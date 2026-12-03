/* 화면 연결: timer.js(PomodoroTimer)의 순수 로직을 DOM과 localStorage에 잇는다. */
(function () {
  'use strict';
  var T = window.PomodoroTimer;
  var KEYS = { settings: 'pomodoro.settings.v1', records: 'pomodoro.records.v1', state: 'pomodoro.state.v1' };
  var LABELS = { focus: '집중', short: '짧은 휴식', long: '긴 휴식' };

  function load(key) { try { return T.parseJSON(localStorage.getItem(key)); } catch (e) { return null; } }
  function save(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* 저장 불가 환경 */ } }

  var settings = T.sanitizeSettings(load(KEYS.settings));
  var records = T.sanitizeRecords(load(KEYS.records));
  var state = T.sanitizeState(load(KEYS.state), settings);
  // 복구한 값을 다시 저장해 깨진 저장값을 덮어쓴다.
  save(KEYS.settings, settings); save(KEYS.records, records); save(KEYS.state, state);

  var $ = function (id) { return document.getElementById(id); };
  var el = {
    phase: $('phase-label'), time: $('time'), cycle: $('cycle'), status: $('status'), task: $('task'),
    start: $('start'), reset: $('reset'), skip: $('skip'), clear: $('clear'),
    count: $('today-count'), minutes: $('today-minutes'), list: $('record-list'), empty: $('record-empty'),
    form: $('settings-form'), defaults: $('defaults')
  };

  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function hm(ts) { var d = new Date(ts); return pad(d.getHours()) + ':' + pad(d.getMinutes()); }
  function fmtMin(m) { return String(Math.round(m * 100) / 100); }

  function renderTimer() {
    var now = Date.now();
    var text = T.formatTime(T.remaining(state, now));
    el.time.textContent = text;
    el.phase.textContent = LABELS[state.phase];
    document.title = text + ' · ' + LABELS[state.phase];
    document.body.classList.toggle('rest', state.phase !== 'focus');
    el.start.textContent = state.status === 'running' ? '일시정지' : (state.status === 'paused' ? '계속' : '시작');
    el.start.setAttribute('aria-pressed', state.status === 'running' ? 'true' : 'false');
    el.cycle.textContent = '완료한 집중: ' + state.cycleCount + '회 (' + settings.longEvery + '회마다 긴 휴식)';
  }

  function renderRecords() {
    var stats = T.todayStats(records, Date.now());
    el.count.textContent = String(stats.count);
    el.minutes.textContent = fmtMin(stats.minutes);
    el.list.textContent = '';
    T.recentRecords(records, 10).forEach(function (r) {
      var li = document.createElement('li');
      var d = new Date(r.end);
      li.textContent = (d.getMonth() + 1) + '/' + d.getDate() + ' ' + hm(r.start) + '–' + hm(r.end) +
        ' · ' + fmtMin(r.minutes) + '분 · ' + (r.task || '(작업 이름 없음)');
      el.list.appendChild(li);
    });
    el.empty.hidden = records.length > 0;
    el.clear.disabled = records.length === 0;
  }

  function renderSettings() {
    el.form.elements.unit.value = settings.unit;
    el.form.elements.focus.value = settings.focus;
    el.form.elements.short.value = settings.short;
    el.form.elements.long.value = settings.long;
    el.form.elements.longEvery.value = settings.longEvery;
  }

  function announce(msg) { el.status.textContent = msg; }

  function commit() { save(KEYS.state, state); renderTimer(); }

  function loop() {
    var res = T.tick(state, settings, Date.now());
    if (res.completed) {
      state = res.state;
      if (res.record) { records.push(res.record); save(KEYS.records, records); renderRecords(); }
      announce(LABELS[res.completed] + ' 끝. 다음: ' + LABELS[state.phase]);
      commit();
    } else {
      renderTimer();
    }
  }

  function toggle() {
    var now = Date.now();
    if (state.status === 'running') { state = T.pause(state, now); announce('일시정지'); }
    else { state.task = el.task.value; state = T.start(state, now); announce(LABELS[state.phase] + ' 시작'); }
    commit();
  }
  function doReset() { state = T.reset(state, settings); announce('재설정'); commit(); }
  function doSkip() { state = T.skip(state, settings); announce('건너뜀. 다음: ' + LABELS[state.phase]); commit(); }

  el.start.addEventListener('click', toggle);
  el.reset.addEventListener('click', doReset);
  el.skip.addEventListener('click', doSkip);
  el.task.value = state.task || '';
  el.task.addEventListener('input', function () { state.task = el.task.value.slice(0, 100); save(KEYS.state, state); });
  el.clear.addEventListener('click', function () {
    if (!window.confirm('집중 기록을 모두 삭제할까요?')) return;
    records = []; save(KEYS.records, records); renderRecords(); announce('기록 삭제됨');
  });

  el.form.addEventListener('submit', function (e) {
    e.preventDefault();
    var f = el.form.elements;
    settings = T.sanitizeSettings({ unit: f.unit.value, focus: Number(f.focus.value), short: Number(f.short.value),
      long: Number(f.long.value), longEvery: Number(f.longEvery.value) });
    save(KEYS.settings, settings);
    renderSettings();
    // 진행 중이 아니면 새 길이를 바로 반영한다. 진행 중인 단계는 끝까지 기존 길이를 유지한다.
    if (state.status === 'idle') state = T.reset(state, settings);
    announce('설정 저장됨'); commit();
  });
  el.defaults.addEventListener('click', function () {
    settings = T.sanitizeSettings(null); save(KEYS.settings, settings); renderSettings();
    if (state.status === 'idle') state = T.reset(state, settings);
    announce('기본값으로 되돌림'); commit();
  });

  document.addEventListener('keydown', function (e) {
    var t = e.target;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'BUTTON' || t.tagName === 'SUMMARY' || t.isContentEditable)) return;
    if (e.code === 'Space') { e.preventDefault(); toggle(); }
    else if (e.key === 'r' || e.key === 'R') doReset();
    else if (e.key === 's' || e.key === 'S') doSkip();
  });

  // 다른 탭에서 바뀐 기록을 반영한다.
  window.addEventListener('storage', function (e) {
    if (e.key === KEYS.records) { records = T.sanitizeRecords(load(KEYS.records)); renderRecords(); }
  });
  document.addEventListener('visibilitychange', loop);

  renderSettings(); renderRecords(); loop();
  setInterval(loop, 250);
})();
