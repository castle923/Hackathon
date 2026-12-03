/* 뽀모도로 순수 로직 (DOM 없음). 브라우저에서는 window.PomodoroTimer, Node에서는 require로 사용. */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PomodoroTimer = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var PHASES = ['focus', 'short', 'long'];
  var DEFAULT_SETTINGS = Object.freeze({ focus: 25, short: 5, long: 15, unit: 'min', longEvery: 4 });

  function isPosInt(v, max) {
    return typeof v === 'number' && isFinite(v) && Math.floor(v) === v && v >= 1 && v <= max;
  }

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  /* 깨진 설정값은 항목별로 기본값으로 되돌린다. */
  function sanitizeSettings(raw) {
    var s = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
    return {
      focus: isPosInt(s.focus, 600) ? s.focus : DEFAULT_SETTINGS.focus,
      short: isPosInt(s.short, 600) ? s.short : DEFAULT_SETTINGS.short,
      long: isPosInt(s.long, 600) ? s.long : DEFAULT_SETTINGS.long,
      unit: s.unit === 'sec' ? 'sec' : 'min',
      longEvery: isPosInt(s.longEvery, 12) ? s.longEvery : DEFAULT_SETTINGS.longEvery
    };
  }

  function durationMs(phase, settings) {
    var s = sanitizeSettings(settings);
    return s[phase] * (s.unit === 'sec' ? 1000 : 60000);
  }

  function createState(settings) {
    return withPhase({ task: '' }, 'focus', settings, 0);
  }

  function remaining(state, now) {
    if (state.status === 'running') return Math.max(0, state.endAt - now);
    return state.remainingMs;
  }

  /* 집중 완료 횟수(cycleCount)를 기준으로 다음 단계를 정한다. */
  function nextPhase(phase, cycleCount, settings) {
    var s = sanitizeSettings(settings);
    if (phase !== 'focus') return 'focus';
    return cycleCount > 0 && cycleCount % s.longEvery === 0 ? 'long' : 'short';
  }

  function withPhase(state, phase, settings, cycleCount) {
    var ms = durationMs(phase, settings);
    return { phase: phase, status: 'idle', remainingMs: ms, totalMs: ms,
      endAt: null, startedAt: null, cycleCount: cycleCount, task: state.task };
  }

  function start(state, now) {
    if (state.status === 'running') return state;
    var next = Object.assign({}, state);
    next.status = 'running';
    next.endAt = now + state.remainingMs;
    if (state.startedAt == null) next.startedAt = now;
    return next;
  }

  function pause(state, now) {
    if (state.status !== 'running') return state;
    var next = Object.assign({}, state);
    next.status = 'paused';
    next.remainingMs = Math.max(0, state.endAt - now);
    next.endAt = null;
    return next;
  }

  /* 재설정: 현재 단계를 처음 길이로 되돌린다. 기록하지 않는다. */
  function reset(state, settings) {
    return withPhase(state, state.phase, settings, state.cycleCount);
  }

  /* 건너뛰기: 기록 없이 다음 단계로 간다. 건너뛴 집중은 주기 횟수에 넣지 않는다. */
  function skip(state, settings) {
    var p = state.phase === 'focus' ? 'short' : 'focus';
    return withPhase(state, p, settings, state.cycleCount);
  }

  /*
   * 시간 경과 처리. 종료 시각이 지났으면 다음 단계(대기 상태)로 전환한다.
   * 집중이 끝까지 완료된 경우에만 record를 돌려준다. 끝 시각은 실제 종료 예정 시각(endAt)을 쓴다.
   * 시작 시각은 처음 시작한 시각(startedAt)이고, 없거나 endAt보다 뒤면 endAt - 단계 길이.
   */
  function tick(state, settings, now) {
    if (state.status !== 'running' || now < state.endAt) return { state: state, record: null, completed: null };
    var finished = state.phase;
    var record = null;
    var count = state.cycleCount;
    if (finished === 'focus') {
      count += 1;
      // 진행 중 설정이 바뀌어도 이 단계가 시작될 때의 길이로 기록한다.
      var ms = state.totalMs > 0 ? state.totalMs : durationMs('focus', settings);
      var begin = isNum(state.startedAt) && state.startedAt <= state.endAt ? state.startedAt : state.endAt - ms;
      record = { task: (state.task || '').trim().slice(0, 100), start: begin,
        end: state.endAt, minutes: Math.round(ms / 600) / 100 };
    }
    var p = nextPhase(finished, count, settings);
    return { state: withPhase(state, p, settings, count), record: record, completed: finished };
  }

  function isValidRecord(r) {
    return r && typeof r === 'object' && typeof r.task === 'string' &&
      typeof r.start === 'number' && isFinite(r.start) &&
      typeof r.end === 'number' && isFinite(r.end) && r.end >= r.start &&
      typeof r.minutes === 'number' && isFinite(r.minutes) && r.minutes >= 0;
  }

  /* 배열이 아니면 빈 배열, 항목 중 깨진 것은 버린다. */
  function sanitizeRecords(raw) {
    if (!Array.isArray(raw)) return [];
    return raw.filter(isValidRecord).map(function (r) {
      return { task: r.task, start: r.start, end: r.end, minutes: r.minutes };
    });
  }

  function sanitizeState(raw, settings) {
    var base = createState(settings);
    if (!raw || typeof raw !== 'object' || PHASES.indexOf(raw.phase) < 0) return base;
    var full = durationMs(raw.phase, settings);
    // 저장된 totalMs가 있으면 그 값을 쓴다(실행 중 설정을 바꿔도 기록 길이가 유지된다).
    // 상한은 설정 최댓값(600분). 조작된 저장값이 터무니없는 기록 길이를 만들지 못하게 한다.
    var total = isNum(raw.totalMs) && raw.totalMs > 0 && raw.totalMs <= 600 * 60000 ? raw.totalMs : full;
    var st = withPhase({ task: typeof raw.task === 'string' ? raw.task.slice(0, 100) : '' }, raw.phase, settings,
      isPosInt(raw.cycleCount, 100000) ? raw.cycleCount : 0);
    if (raw.status === 'running' && isNum(raw.endAt) && isNum(raw.startedAt)) {
      st.status = 'running'; st.endAt = raw.endAt; st.startedAt = raw.startedAt; st.totalMs = total;
      st.remainingMs = Math.min(total, Math.max(0, raw.endAt - raw.startedAt));
    } else if (raw.status === 'paused' && isNum(raw.remainingMs) && raw.remainingMs >= 0 && raw.remainingMs <= total) {
      st.status = 'paused'; st.remainingMs = raw.remainingMs; st.totalMs = total;
      st.startedAt = isNum(raw.startedAt) ? raw.startedAt : null;
    }
    return st;
  }

  /* JSON 문자열을 읽고, 파싱 실패 시 null을 돌려준다(호출 측에서 sanitize로 기본값 복구). */
  function parseJSON(text) {
    if (typeof text !== 'string') return null;
    try { return JSON.parse(text); } catch (e) { return null; }
  }

  function sameLocalDay(a, b) {
    var x = new Date(a), y = new Date(b);
    return x.getFullYear() === y.getFullYear() && x.getMonth() === y.getMonth() && x.getDate() === y.getDate();
  }

  /* 오늘(로컬 시간 기준, 종료 시각 기준) 완료 횟수와 총 집중 분. */
  function todayStats(records, now) {
    var count = 0, minutes = 0;
    sanitizeRecords(records).forEach(function (r) {
      if (sameLocalDay(r.end, now)) { count += 1; minutes += r.minutes; }
    });
    return { count: count, minutes: Math.round(minutes * 100) / 100 };
  }

  function recentRecords(records, n) {
    return sanitizeRecords(records).slice().sort(function (a, b) { return b.end - a.end; }).slice(0, n || 10);
  }

  function formatTime(ms) {
    var total = Math.ceil(Math.max(0, ms) / 1000);
    var m = Math.floor(total / 60), s = total % 60;
    return (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
  }

  return {
    DEFAULT_SETTINGS: DEFAULT_SETTINGS, PHASES: PHASES,
    sanitizeSettings: sanitizeSettings, sanitizeRecords: sanitizeRecords, sanitizeState: sanitizeState,
    parseJSON: parseJSON, durationMs: durationMs, createState: createState, remaining: remaining,
    nextPhase: nextPhase, start: start, pause: pause, reset: reset, skip: skip, tick: tick,
    todayStats: todayStats, recentRecords: recentRecords, formatTime: formatTime
  };
});
