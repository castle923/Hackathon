"use strict";

const byId = (id) => document.getElementById(id);
const pendingKey = "team-room-pairing";
const providerNames = { gemini: "Gemini", codex: "Codex", claude: "Claude Code" };
const roleNames = { main: "메인", planner: "Planner", builder: "빌더", reviewer: "리뷰어", tester: "Tester", docs: "Docs" };
const stages = {
  proposal: "제안", rebuttal: "반론", spec: "명세", work: "구현", review: "검토",
  test: "시험", docs: "문서 작성",
  accepted: "채택", blocked: "차단", cancelled: "중단", expired: "시간 만료",
};
const kindNames = {
  start: "실행 시작", proposal: "제안", rebuttal: "반론", spec: "합의 명세", delegate: "작업 배정",
  claim: "작업 시작", renew: "작업 갱신", submit: "구현 결과", candidate: "통합 후보",
  review: "독립 검토", reply: "검토 답변", revise: "수정 요청", decide: "최종 결정", stop: "중단", cancel: "취소",
  ask: "운영자에게 질문", answer: "운영자 답변", test_report: "테스터 검증 보고", docs_publish: "인수 문서 발행",
  input: "요청 병합", peer_review: "빌더 상호 검토", peer_done: "상호 검토 완료 · 개선 시작", reference: "Main 기준 구현",
};
const verdicts = { approve: "동의", block: "차단 의견", accepted: "채택", blocked: "차단" };
const errors = {
  invite_unavailable: "초대가 만료되었거나 이미 사용되었습니다. 운영자에게 새 초대를 요청하세요.",
  request_unavailable: "가입 요청이 만료되었거나 이미 처리되었습니다. 운영자에게 새 초대를 요청하세요.",
  seat_active: "이 좌석은 이미 사용 중입니다. 운영자에게 좌석 상태를 확인하세요.",
  seat_unavailable: "선택한 좌석을 다른 팀원이 선점했습니다. 빈 좌석을 다시 확인하세요.",
  invalid_name: "표시 이름은 1~80자의 읽을 수 있는 문자로 입력하세요.",
  invalid_team_origin: "팀원이 사용할 HTTPS 주소를 입력하세요. 주소에는 경로나 쿼리를 넣지 마세요.",
  admin_code_unavailable: "관리자 입장 코드가 만료되었거나 이미 사용되었습니다. 호스트에서 새 코드를 발급하세요.",
  local_admin_only: "호스트에서 주소의 호스트 이름이 127.0.0.1인 페이지를 열어 주세요.",
  invalid_run: "실행을 찾을 수 없습니다. 목록을 새로고침한 뒤 다시 고르세요.",
  run_closed: "이미 끝난 실행입니다. 목록을 새로고침하세요.",
  authentication_required: "이 브라우저의 연결을 다시 확인하세요.",
  leave_forbidden: "팀원 좌석에서만 나갈 수 있습니다.",
  invalid_leave: "나가기 요청을 처리할 수 없습니다. 새로고침한 뒤 다시 시도하세요.",
  seat_revoked_engine_cleanup_failed: "좌석 연결은 끊었지만 작업 정리에 실패했습니다. 호스트에게 알려 주세요.",
  internal_error: "서버에서 요청을 처리하지 못했습니다. 잠시 후 다시 시도하세요.",
};
const hashes = /^[a-f0-9]{64}$/;
const localAdmin = location.protocol === "http:" && location.hostname === "127.0.0.1";
const adminTokens = /^#admin=([A-Za-z0-9_-]{20,128})$/;
const agyConnectionKey = "flowroom-agy-connect";
const agyConnectionLifetime = 10 * 60 * 1000;
const agyExpiredMessage = "연결 요청이 만료되었습니다. 이 PC에서 Antigravity 연결 도구를 다시 실행하세요.";
const state = { seat: null, name: "", members: [], run: null, runs: [], tasks: [], events: [], activities: [], runners: [], questions: [], cursor: 0, loaded: false, catchingUp: true };
const rendered = new Map();
let pending = null;
let exchanging = false;
let enteringAdmin = false;
let reading = false;
let startRequest = null;
let agyConnection = null;
let agyApproval = null;
let agyExpired = false;
let mapSelection = "main";
let mapConnected = false;
let mapPreviewTimer = null;
const agentMap = byId("agent-map");
const mapWorld = agentMap?.querySelector(".map-world");
const mapCanvas = agentMap?.querySelector(".map-canvas");
const mapZoomLevel = byId("map-zoom-level");
const mapMotionToggle = byId("map-motion-toggle");
const reducedCameraMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const cameraMotionKey = "flowroom-camera-motion";
let cameraMotionPreference = null;
try { cameraMotionPreference = localStorage.getItem(cameraMotionKey); } catch { /* Follow the system preference. */ }
const cameraMotionEnabled = () => cameraMotionPreference === "on" ||
  (cameraMotionPreference !== "off" && !reducedCameraMotion.matches);
const mapNode = (id) => mapCanvas?.querySelector(`button[data-map-node="${id}"]`);
let camera = { scale: 1, x: 0, y: 0 };
let cameraGoal = { button: null, scale: 1 };
let cameraFrame = null;
let fitScale = 1;
agentMap.dataset.fitScale = "1";

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const button = byId("theme-swap");
  if (button) {
    const label = theme === "dark" ? "밝은 테마로 전환" : "어두운 테마로 전환";
    button.setAttribute("aria-label", label);
    button.title = label;
  }
  try { localStorage.setItem("flowroom-theme", theme); } catch { /* Theme remains available for this page. */ }
}

let initialTheme = "dark";
try { if (localStorage.getItem("flowroom-theme") === "light") initialTheme = "light"; } catch { /* Use the default. */ }
setTheme(initialTheme);
const paletteSelect = byId("theme-palette");
try {
  const saved = localStorage.getItem("flowroom-palette");
  if (Array.from(paletteSelect.options).some(option => option.value === saved)) paletteSelect.value = saved;
} catch { /* The initial palette also works without storage. */ }
document.documentElement.dataset.palette = paletteSelect.value;
paletteSelect.addEventListener("change", () => {
  document.documentElement.dataset.palette = paletteSelect.value;
  try { localStorage.setItem("flowroom-palette", paletteSelect.value); } catch { /* Keep the selection for this page. */ }
});
byId("theme-swap")?.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  if (document.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) document.startViewTransition(() => setTheme(next));
  else setTheme(next);
});

function setRoomView(view) {
  const room = byId("room-view");
  if (!room) return;
  room.dataset.view = view;
  byId("room-map-tab")?.setAttribute("aria-pressed", String(view === "map"));
  byId("room-activity-tab")?.setAttribute("aria-pressed", String(view === "activity"));
  const slot = byId("live-map-slot");
  if (slot) slot.hidden = view === "activity";
}

function switchRoomView(view) {
  if (byId("room-view")?.dataset.view === view) return;
  if (document.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) document.startViewTransition(() => setRoomView(view));
  else setRoomView(view);
}
byId("room-map-tab")?.addEventListener("click", () => switchRoomView("map"));
byId("room-activity-tab")?.addEventListener("click", () => switchRoomView("activity"));

function drawCamera(progress) {
  const { scale, x, y } = camera;
  mapWorld.style.setProperty("--map-scale", String(scale));
  mapWorld.style.setProperty("--map-x", `${x}px`);
  mapWorld.style.setProperty("--map-y", `${y}px`);
  const status = cameraGoal.button ? "focused" : "overview";
  if (agentMap.dataset.camera !== status) agentMap.dataset.camera = status;
  const percent = `${Math.round(scale * 100)}%`;
  if (mapZoomLevel && mapZoomLevel.textContent !== percent) mapZoomLevel.textContent = percent;
  window.dispatchEvent(new CustomEvent("flowroom-camera", { detail: { scale, x, y, target: mapSelection, progress } }));
}

function cameraPosition(button, scale) {
  return {
    scale,
    x: button ? (mapWorld.clientWidth / 2 - button.offsetLeft) * scale : 0,
    y: button ? (mapWorld.clientHeight / 2 - button.offsetTop) * scale : 0,
  };
}

function moveCamera(button = null, scale = 1, animated = true) {
  if (!mapWorld || !mapCanvas) return;
  cameraGoal = { button, scale };
  if (cameraFrame !== null) cancelAnimationFrame(cameraFrame);
  cameraFrame = null;
  agentMap.dataset.cameraMoving = "false";
  if (button && !mapCanvas.clientWidth) return;
  const destination = cameraPosition(button, scale);
  const origin = camera;
  if (!animated || !cameraMotionEnabled() ||
      (origin.scale === scale && origin.x === destination.x && origin.y === destination.y)) {
    camera = destination;
    drawCamera(1);
    return;
  }

  agentMap.dataset.cameraMoving = "true";
  let elapsed = 0, previous;
  const drawFrame = (time) => {
    // Resume from the visible frame when the browser has suspended painting.
    elapsed += previous === undefined ? 0 : Math.min(time - previous, 80);
    previous = time;
    const progress = Math.min(elapsed / 700, 1);
    const eased = progress * progress * (3 - 2 * progress);
    const target = cameraPosition(button, scale);
    camera = {
      scale: origin.scale + (scale - origin.scale) * eased,
      x: origin.x + (target.x - origin.x) * eased,
      y: origin.y + (target.y - origin.y) * eased,
    };
    if (progress === 1) {
      camera = target;
      cameraFrame = null;
      agentMap.dataset.cameraMoving = "false";
    } else cameraFrame = requestAnimationFrame(drawFrame);
    drawCamera(progress);
  };
  cameraFrame = requestAnimationFrame(drawFrame);
}

function fitCamera(animated = true) {
  moveCamera(null, fitScale, animated);
}

function changeZoom(delta) {
  const next = Math.round(Math.max(fitScale, Math.min(1.75, cameraGoal.scale + delta)) * 100) / 100;
  if (next === cameraGoal.scale) return;
  if (next === fitScale) return fitCamera();
  moveCamera(mapNode(mapSelection), next);
}

function syncCameraMotion() {
  const enabled = cameraMotionEnabled();
  if (!mapMotionToggle) return;
  agentMap.dataset.motionEnabled = String(enabled);
  if (!enabled) {
    for (const branch of agentMap.querySelectorAll(".is-connecting")) branch.classList.remove("is-connecting");
    for (const star of agentMap.querySelectorAll(".task-star.is-entering")) star.classList.remove("is-entering");
  }
  const changed = mapMotionToggle.getAttribute("aria-pressed") !== String(enabled);
  const label = enabled ? "지도 모션 켬" : "지도 모션 끔";
  if (mapMotionToggle.textContent !== label) mapMotionToggle.textContent = label;
  if (!changed) return;
  mapMotionToggle.setAttribute("aria-pressed", String(enabled));
  if (!enabled && cameraFrame !== null) moveCamera(cameraGoal.button, cameraGoal.scale, false);
  window.dispatchEvent(new Event("flowroom-motion"));
}

syncCameraMotion();
mapZoomLevel?.setAttribute("aria-live", "off");
mapMotionToggle?.addEventListener("click", () => {
  cameraMotionPreference = cameraMotionEnabled() ? "off" : "on";
  try { localStorage.setItem(cameraMotionKey, cameraMotionPreference); } catch { /* Apply for this page. */ }
  syncCameraMotion();
});
reducedCameraMotion.addEventListener("change", syncCameraMotion);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) syncCameraMotion();
});
// Each pair gives a star's distance along the route and its sideways offset.
const constellationBends = {
  1: [[.36, .055], [.72, -.025]],
  2: [[.41, -.05], [.68, .035]],
  3: [[.37, .045], [.70, -.04]],
  4: [[.43, -.04], [.74, .03]],
};
// Up to ten member seats; seats 5-10 are cloned from seat 1 so they share its model and markup.
const SEATS = Array.from({length: 10}, (_, index) => index + 1);
const seatLabel = (seat) => `Gemini ${String(seat).padStart(2, "0")}`;
for (const seat of SEATS.slice(4)) {
  constellationBends[seat] = constellationBends[(seat - 1) % 4 + 1];
  const node = mapWorld?.querySelector('[data-map-node="1"]');
  const branch = mapWorld?.querySelector('.constellation[data-branch="1"]');
  if (!node || !branch) break;
  const copy = node.cloneNode(true);
  copy.dataset.mapNode = String(seat);
  copy.querySelector(".node-copy strong").textContent = seatLabel(seat);
  node.parentElement.append(copy);
  const wire = branch.cloneNode(true);
  wire.dataset.branch = String(seat);
  wire.querySelector("[data-map-edge]").dataset.mapEdge = String(seat);
  branch.parentElement.insertBefore(wire, mapWorld.querySelector("#task-stars"));
}
let presentKey = null;
// Place the connected seats evenly on an ellipse around Main; empty seats stay hidden until someone joins.
let seatsPortrait = null;
function layoutSeats(present) {
  const key = present.join(",");
  // A tall (phone) map has no room beside Main, so seats spread further up and down to clear its planet and name.
  const portrait = mapCanvas.clientHeight > mapCanvas.clientWidth;
  if (key === presentKey && portrait === seatsPortrait) return;
  const joined = presentKey !== null && present.some((seat) => !presentKey.split(",").includes(String(seat)));
  presentKey = key;
  seatsPortrait = portrait;
  mapCanvas.dataset.seatCount = String(present.length);
  const width = mapCanvas.clientWidth, height = mapCanvas.clientHeight;
  const frame = mapCanvas.getBoundingClientRect();
  // What a node really draws: its star and name box can be wider than the button itself.
  const drawn = (node) => {
    const rects = [node, node.querySelector(".node-copy"), node.querySelector(".agent-model")].filter(Boolean).map((part) => part.getBoundingClientRect());
    const box = { left: Math.min(...rects.map((r) => r.left)), right: Math.max(...rects.map((r) => r.right)), top: Math.min(...rects.map((r) => r.top)), bottom: Math.max(...rects.map((r) => r.bottom)) };
    const own = rects[0];
    return { ...box, w: box.right - box.left, h: box.bottom - box.top, dx: (box.left + box.right - own.left - own.right) / 2, dy: (box.top + box.bottom - own.top - own.bottom) / 2 };
  };
  const main = drawn(mapNode("main"));
  present.forEach((seat, index) => {
    const angle = (-135 + index * 360 / present.length) * Math.PI / 180;
    const node = mapNode(String(seat));
    let left = 50 + Math.cos(angle) * 41;
    let top = 50 + Math.sin(angle) * (portrait ? 46 : 37);
    if (width && height) {
      const own = drawn(node);
      // Keep the whole star and its label inside the canvas; a seat straight below Main was cut off at the bottom edge.
      const clamp = () => {
        left = Math.min(100 - (own.w / 2 + 6 + own.dx) / width * 100, Math.max((own.w / 2 + 6 - own.dx) / width * 100, left));
        top = Math.min(100 - (own.h / 2 + 14 + own.dy) / height * 100, Math.max((own.h / 2 + 14 - own.dy) / height * 100, top));
      };
      clamp();
      // A seat beside Main on a narrow map lands on Main's name box: move it straight up or down until the boxes clear.
      const x = left / 100 * width + own.dx + frame.left, y = top / 100 * height + own.dy + frame.top;
      if (x + own.w / 2 > main.left - 6 && x - own.w / 2 < main.right + 6 && y + own.h / 2 > main.top - 6 && y - own.h / 2 < main.bottom + 6) {
        const below = Math.sin(angle) >= 0;
        const centre = below ? main.bottom + 6 + own.h / 2 : main.top - 6 - own.h / 2;
        top = (centre - own.dy - frame.top) / height * 100;
        clamp();
      }
    }
    node.style.left = `${left}%`;
    node.style.top = `${top}%`;
  });
  for (const seat of SEATS) {
    const on = present.includes(seat);
    mapNode(String(seat)).dataset.present = String(on);
    const wire = mapWorld.querySelector(`.constellation[data-branch="${seat}"]`);
    if (wire) wire.dataset.present = String(on);
  }
  if (joined && present.length) {
    const main = mapNode("main");
    main.dataset.welcome = "";
    setTimeout(() => delete main.dataset.welcome, 1200);
  }
  // Wires follow the stars while they glide to their new places.
  const started = performance.now();
  const follow = () => { layoutConstellations(); if (performance.now() - started < 1000) requestAnimationFrame(follow); };
  requestAnimationFrame(follow);
}
// Turning a phone or resizing the window can flip the map between wide and tall.
new ResizeObserver(() => {
  if (presentKey !== null) layoutSeats(presentKey ? presentKey.split(",").map(Number) : []);
}).observe(mapCanvas);
const demoStars = [
  {id: -7, assignee: 2, provider: "codex", title: "예시 · 화면 구현"},
  {id: -6, assignee: 3, provider: "claude", title: "예시 · 데이터 처리"},
  {id: -5, parent_id: -7, assignee: 2, provider: "claude", title: "예시 · 탐색 메뉴"},
  {id: -4, parent_id: -6, assignee: 3, provider: "codex", title: "예시 · 데이터 변환"},
  {id: -3, parent_id: -7, assignee: 2, provider: "codex", title: "예시 · 검색 화면"},
  {id: -2, parent_id: -6, assignee: 3, provider: "claude", title: "예시 · 입력 검증"},
  {id: -1, parent_id: -7, assignee: 2, provider: "claude", title: "예시 · 검색 결과 목록"},
].map(task => ({...task, status: "pending"}));

const LOOP_STAGES = [
  {key: "merge", title: "주제 병합", sub: "room_start ×N", color: "#4f7ee8", angle: -150},
  {key: "build", title: "병렬 Builder", sub: "builder-N/ 구현", color: "#2f9e6b", angle: -90},
  {key: "deep", title: "Main 기준 구현", sub: "sonnet · opus", color: "#e0533e", angle: -30},
  {key: "peer", title: "상호 검토", sub: "1→2→…→N→1", color: "#c2477a", angle: 30},
  {key: "verify", title: "통합 · 판정", sub: "main_put → 채점", color: "#4f7ee8", angle: 90},
  {key: "answer", title: "결과물", sub: "통합본 1개", color: "#7c7f88", angle: 150},
];
const TOOL_OF = {start: "room_start", input: "room_start", spec: "room_post · spec", delegate: "room_delegate", claim: "room_claim",
  submit: "room_submit", peer_review: "room_post · peer_review", candidate: "room_candidate", revise: "room_revise",
  decide: "room_decide", test_report: "room_test_report", ask: "room_ask"};
let loopDrawn = false;
function loopStage(run, events) {
  if (!run) return -1;
  if (run.stage === "accepted") return 5;
  if (["blocked", "cancelled", "expired"].includes(run.stage)) return -1;
  if (["review", "test", "docs"].includes(run.stage)) return 4;
  if (["spec", "proposal", "rebuttal"].includes(run.stage)) return 0;
  const round = run.round ?? 0;
  const inRound = (event) => (event.body?.round ?? round) === round;
  const peerDone = events.some((event) => event.kind === "peer_done" && inRound(event));
  const peerSeen = events.some((event) => event.kind === "peer_review" && inRound(event));
  if (peerSeen && !peerDone) return 3;
  return events.some((event) => event.kind === "delegate") ? 1 : 0;
}
function drawLoop() {
  const svg = byId("doc-loop");
  if (!svg || loopDrawn) return;
  loopDrawn = true;
  const ns = "http://www.w3.org/2000/svg";
  const make = (tag, attrs, parent = svg) => { const el = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); parent.append(el); return el; };
  make("ellipse", {class: "ring", cx: 340, cy: 150, rx: 250, ry: 112});
  const runner = make("circle", {class: "runner", r: 4});
  const motion = make("animateMotion", {dur: "9s", repeatCount: "indefinite", path: "M590 150 A250 112 0 1 1 90 150 A250 112 0 1 1 590 150"}, runner);
  motion.setAttribute("rotate", "auto");
  const hub = make("g", {class: "hub"});
  make("circle", {cx: 340, cy: 150, r: 46, fill: "var(--paper)", stroke: "var(--line)"}, hub);
  make("circle", {class: "hub-ring", cx: 340, cy: 150, r: 53, stroke: "var(--primary)", id: "doc-hub-ring"}, hub);
  make("text", {x: 340, y: 142, "text-anchor": "middle", "font-size": 18, fill: "var(--primary)"}, hub).textContent = "✦";
  const step = make("text", {x: 340, y: 167, "text-anchor": "middle", "font-size": 14, "font-weight": 700, id: "doc-hub-step"}, hub);
  step.textContent = "대기";
  for (const stage of LOOP_STAGES) {
    const x = 340 + Math.cos(stage.angle * Math.PI / 180) * 250, y = 150 + Math.sin(stage.angle * Math.PI / 180) * 112;
    const g = make("g", {class: "stage", "data-stage": stage.key});
    g.style.setProperty("--stage", stage.color);  // CSP blocks inline style attributes; CSSOM is allowed
    make("rect", {x: x - 80, y: y - 25, width: 160, height: 50, rx: 10}, g);
    make("circle", {cx: x - 64, cy: y - 8, r: 9, fill: stage.color, opacity: .18}, g);
    make("text", {x: x - 64, y: y - 3, "text-anchor": "middle", "font-size": 12, fill: stage.color}, g).textContent = String(LOOP_STAGES.indexOf(stage) + 1);
    make("text", {x: x - 50, y: y - 3}, g).textContent = stage.title;
    make("text", {x: x - 68, y: y + 16, class: "sub"}, g).textContent = stage.sub;
  }
}
function renderDoc(run, events, tasks, activities, live) {
  if (!byId("doc-loop")) return;
  drawLoop();
  const stage = live ? loopStage(run, events) : Math.floor(Date.now() / 2600) % LOOP_STAGES.length;
  // Once the run is closed Main's sub-agents are recalled, whatever its runner reported last.
  const mainBusy = live && run && !["accepted", "blocked", "cancelled", "expired"].includes(run.stage) && ((state.runners ?? []).some((r) => r.run_id === run.id && r.seat === 0 && r.state === "running")
    || activities.some((a) => a.seat === 0 && ["thinking", "working"].includes(a.state)));
  for (const g of byId("doc-loop").querySelectorAll(".stage")) {
    const index = LOOP_STAGES.findIndex((s) => s.key === g.dataset.stage);
    g.dataset.on = String(index === stage || (g.dataset.stage === "deep" && stage === 1 && mainBusy));
  }
  const current = LOOP_STAGES[stage];
  // Main's sub-agents: shown on the moons by the stage Main is in while its runner works (inferred, not reported by the CLI).
  const moonWork = !mainBusy ? null : {0: {opus: "요청 분석 보조"}, 1: {opus: "시험 항목 작성", sonnet: "기준 구현 작성"},
    2: {opus: "시험 항목 작성", sonnet: "기준 구현 작성"}, 3: {opus: "제출물 차이 분석", sonnet: "기준 구현 보강"},
    4: {opus: "통합본 실행·채점", sonnet: "통합본 코드 정리"}}[stage] ?? {};
  for (const name of ["opus", "sonnet"]) {
    const work = moonWork?.[name];
    const busy = Boolean(work) || !live;
    const text = work ?? (live ? (mainBusy ? "대기" : "대기") : {opus: "예시 · 시험", sonnet: "예시 · 구현"}[name]);
    for (const el of document.querySelectorAll(`.moon[data-moon="${name}"], .moon-chips [data-moon="${name}"]`)) {
      el.dataset.busy = String(busy);
      if (el.classList.contains("moon")) { el.dataset.motion = busy ? "working" : "waiting"; el.dataset.linked = String(Boolean(work)); }
    }
    const label = document.querySelector(`.moon-chips [data-moon="${name}"] [data-moon-status]`);
    if (label && label.textContent !== text) label.textContent = text;
  }
  byId("doc-hub-ring")?.setAttribute("stroke", current?.color ?? "var(--line)");
  const hubStep = byId("doc-hub-step");
  if (hubStep) hubStep.textContent = current ? `step ${String(stage + 1).padStart(2, "0")} · R${run?.round ?? 1}` : "대기";
  status("doc-loop-caption", !live ? "공개 예시 · 루프가 어떻게 도는지 살펴보세요" : run ? `실행 #${run.id} · ${current?.title ?? "종료됨"}` : "실행 대기");
  const connected = live ? SEATS.filter((seat) => seatHasBuilder(seat) && !seatLeft(seat)).length : 4;
  const joinedOnly = live ? SEATS.filter((seat) => memberName(seat) && !seatHasBuilder(seat)).length : 0;
  const models = {main: mainBusy ? "작업 중" : run ? "차례 대기" : "대기",
    build: `연결 ${connected} / ${SEATS.length}${joinedOnly ? ` · 입장만 ${joinedOnly}` : ""}${live && run ? ` · 제출 ${tasks.filter((t) => t.status === "done").length}/${tasks.length}` : ""}`,
    deep: mainBusy && [1, 2, 4].includes(stage) ? "기준 구현·시험 중" : "대기"};
  for (const card of document.querySelectorAll(".doc-model")) {
    card.querySelector("[data-model-state]").textContent = models[card.dataset.model];
    card.dataset.active = String({main: [0, 4], build: [1, 3], deep: [2]}[card.dataset.model].includes(stage));
  }
  const output = byId("doc-output");
  if (output) output.textContent = JSON.stringify(run ? {run: run.id, stage: run.stage, round: run.round ?? 0,
    builders: connected, submitted: `${tasks.filter((t) => t.status === "done").length}/${tasks.length}`,
    result: run.stage === "accepted" ? "Main 통합본 1개 (ZIP)" : "진행 중"} : {stage: "대기", builders: connected}, null, 2);
  const tools = byId("doc-tools");
  if (tools) {
    const recent = [...new Set(events.slice(-40).map((e) => TOOL_OF[e.kind]).filter(Boolean).reverse())].slice(0, 6);
    const latest = TOOL_OF[events.at(-1)?.kind];
    const list = recent.length ? recent : ["room_start", "room_delegate", "room_submit", "room_post · peer_review", "room_main_put", "room_decide"];
    tools.replaceChildren(...list.map((name) => { const li = element("li"); li.dataset.on = String(name === latest); li.append(element("span", name), element("span", recent.length ? "최근 사용" : "")); return li; }));
  }
}

// Moons travel a flat ellipse around the planet canvas, half a turn apart; the far half passes behind the planet.
(function orbitMoons() {
  const moons = [...document.querySelectorAll(".main-moons .moon")];
  if (!moons.length) return;
  let angle = 0, last = performance.now();
  function place(now) {
    const holder = document.querySelector(".main-moons");
    const planet = mapNode("main")?.querySelector("canvas.agent-model");
    if (holder && planet) {
      // Centre the orbit on the planet, which sits above the button's middle because the name tag is below it.
      holder.style.top = `${planet.offsetTop + planet.offsetHeight / 2}px`;
      const rx = planet.offsetWidth * 0.62, ry = planet.offsetHeight * 0.2;
      const moving = cameraMotionEnabled();
      const busy = moons.some((moon) => moon.dataset.busy === "true");
      if (moving) angle += (now - last) / 1000 * (busy ? 0.7 : 0.24);
      moons.forEach((moon, index) => {
        const a = moving ? angle + index * Math.PI : index * Math.PI + Math.PI;  // at rest: left and right of the planet
        moon.style.transform = `translate(calc(-50% + ${(Math.cos(a) * rx).toFixed(1)}px), calc(-50% + ${(Math.sin(a) * ry).toFixed(1)}px))`;
        moon.dataset.behind = String(moving && Math.sin(a) < -0.15);
      });
    }
    last = now;
    requestAnimationFrame(place);
  }
  requestAnimationFrame(place);
})();

function setFitScale(scale) {
  if (scale === fitScale) return;
  fitScale = scale;
  agentMap.dataset.fitScale = String(scale);
  if (!cameraGoal.button) fitCamera(!reducedCameraMotion.matches);
}

function layoutTaskStars(centers, obstacles) {
  const stars = Array.from(byId("task-stars").querySelectorAll(".task-star:not(.is-leaving)"));
  const width = mapWorld.clientWidth, height = mapWorld.clientHeight;
  const positions = new Map();
  let scale = 1 / (1 + stars.length * .085);
  for (const star of stars.sort((a, b) => Number(a.dataset.taskId) - Number(b.dataset.taskId))) {
    const {taskId, parentId, seat} = star.dataset;
    const parent = positions.get(parentId);
    const [x, y] = parent ? parent.end : centers.get(seat);
    const key = parentId || "seat-" + seat;
    const seed = ((Math.imul(Number(taskId), 2654435761) ^ Math.imul(Number(seat), 2246822519)) >>> 0) / 4294967296;
    const reach = Math.max(76, Math.min(155, width * .20));
    let best, bestCost = Infinity;
    // Try stable headings around the parent. Prefer open sky over labels or an existing branch.
    for (let i = 0; i < 24; i++) {
      const phase = (seed + i * .618034) % 1;
      const turn = .82 + 1.5 * ((phase * 2) % 1);
      const angle = parent ? parent.heading + (phase < .5 ? -turn : turn) : phase * 2 * Math.PI;
      const length = reach * (.79 + .48 * ((seed * 7.13 + i * .414214) % 1)) * (parent ? .72 : 1);
      const dx = Math.cos(angle) * length, dy = Math.sin(angle) * length;
      const end = [x + dx, y + dy];
      let cost = i * .45 + .16 * (Math.max(0, -end[0], end[0] - width) + Math.max(0, -end[1], end[1] - height));
      for (const box of obstacles) {
        if (!parent && box.model === seat) continue;
        for (const t of [.4, .7, 1]) {
          const px = x + t * dx, py = y + t * dy;
          const clearance = Math.max(box.left - px, px - box.right, box.top - py, py - box.bottom);
          cost += Math.max(0, 8 - clearance) * 3;
        }
      }
      for (const other of positions.values()) {
        cost += Math.max(0, 39 - Math.hypot(end[0] - other.end[0], end[1] - other.end[1])) * 3;
        if (other.key === key) cost += Math.max(0, Math.cos(angle - other.heading) - .30) * 140;
      }
      if (cost < bestCost) {
        bestCost = cost;
        best = {end, heading: angle, key};
      }
    }
    const {end} = best;
    positions.set(taskId, best);
    star.querySelector(".task-link").setAttribute("d", `M ${x} ${y} L ${end[0]} ${end[1]}`);
    star.querySelector(".task-point").setAttribute("transform", `translate(${end[0]} ${end[1]})`);
    scale = Math.min(scale, (width / 2 - 10) / Math.max(1, Math.abs(end[0] - width / 2)),
      (height / 2 - 10) / Math.max(1, Math.abs(end[1] - height / 2)));
  }
  setFitScale(Math.floor(scale * 100) / 100);
}

// Pull a star back into its seat: the branch retracts, then the star is removed.
function recallTaskStar(star) {
  if (!cameraMotionEnabled() || reducedCameraMotion.matches) return star.remove();
  star.classList.remove("is-entering");
  star.classList.add("is-leaving");
  const done = () => star.remove();
  star.querySelector(".task-link").addEventListener("animationend", done, {once: true});
  setTimeout(done, 900);
}

function renderTaskStars(tasks, recall = false) {
  const layer = byId("task-stars");
  const previous = new Map(Array.from(layer.querySelectorAll(".task-star:not(.is-leaving)"), star => [star.dataset.taskId, star]));
  let changed = false;
  for (const task of tasks) {
    const id = String(task.id);
    let star = previous.get(id);
    if (star) previous.delete(id);
    else {
      star = byId("task-star-template").content.querySelector(".task-star").cloneNode(true);
      Object.assign(star.dataset, {taskId: id, parentId: task.parent_id ?? "", seat: task.assignee});
      star.style.setProperty("--twinkle-delay", `-${(Math.abs(task.id) * 683) % 3400}ms`);
      star.style.setProperty("--twinkle-duration", `${2900 + Math.abs(task.id * 317) % 1700}ms`);
      star.classList.toggle("is-entering", cameraMotionEnabled() && !reducedCameraMotion.matches);
      layer.append(star);
      changed = true;
    }
    const phase = task.status === "claimed" && task.expires * 1000 <= Date.now() ? "expired" : task.status;
    if (star.dataset.status !== phase) {
      star.dataset.status = phase;
      star.querySelector("title").textContent = `${task.assignee}번 ${providerNames[task.provider]} · ${task.title} · ${({pending:"배정", claimed:"작업 중", done:"완료", expired:"임대 만료"})[phase] ?? phase}`;
    }
  }
  for (const star of previous.values()) recall ? recallTaskStar(star) : star.remove();
  if (!changed && !previous.size) return;
  mapCanvas.dataset.hasTasks = String(Boolean(tasks.length));
  mapCanvas.style.setProperty("--sky-opacity", String(Math.min(.95, .3 + tasks.length * .1)));
  byId("task-star-key").hidden = !tasks.length;
  if (tasks.length) layoutConstellations();
  else setFitScale(1);
}

function layoutConstellations() {
  const world = mapWorld.getBoundingClientRect();
  if (!world.width || !world.height) return;
  const toWorld = mapWorld.clientWidth / world.width;
  const obstacles = [];
  function modelCenter(id) {
    const node = mapNode(id);
    const rect = node.querySelector(".agent-model").getBoundingClientRect();
    for (const [bounds, model] of [[rect, id], [node.querySelector(".node-copy").getBoundingClientRect(), null]]) {
      obstacles.push({model, left: (bounds.left - world.left) * toWorld, right: (bounds.right - world.left) * toWorld,
        top: (bounds.top - world.top) * toWorld, bottom: (bounds.bottom - world.top) * toWorld});
    }
    return [(rect.left + rect.width / 2 - world.left) * toWorld,
      (rect.top + rect.height / 2 - world.top) * toWorld];
  }
  const [x, y] = modelCenter("main");
  const centers = new Map();
  for (const branch of mapWorld.querySelectorAll(".constellation")) {
    const id = branch.dataset.branch;
    const [endX, endY] = modelCenter(id);
    centers.set(id, [endX, endY]);
    const dx = endX - x, dy = endY - y;
    const points = [[x, y]];
    const stars = branch.querySelectorAll("circle");
    for (const [index, [along, sideways]] of constellationBends[id].entries()) {
      const starX = x + dx * along - dy * sideways;
      const starY = y + dy * along + dx * sideways;
      stars[index].setAttribute("cx", starX);
      stars[index].setAttribute("cy", starY);
      points.push([starX, starY]);
    }
    points.push([endX, endY]);
    const route = "M" + points.map(point => point.join(" ")).join(" L");
    for (const path of branch.querySelectorAll("path")) path.setAttribute("d", route);
  }
  layoutTaskStars(centers, obstacles);
}
if (mapCanvas) {
  const layout = new ResizeObserver(() => {
    layoutConstellations();
    if (mapCanvas.clientWidth && cameraFrame === null) moveCamera(cameraGoal.button, cameraGoal.scale, false);
  });
  layout.observe(mapCanvas);
  for (const node of mapWorld.querySelectorAll(".map-node")) layout.observe(node);
}
byId("map-zoom-in")?.addEventListener("click", () => changeZoom(.15));
byId("map-zoom-out")?.addEventListener("click", () => changeZoom(-.15));
byId("map-fit")?.addEventListener("click", () => fitCamera());
const mapHelp = byId("map-help-toggle");
const mapHint = byId("map-hint");
let helpPinned = false;
function showMapHelp(open) {
  mapHint.hidden = !open;
  mapHelp.setAttribute("aria-expanded", String(open));
  if (!open) helpPinned = false;
}
mapHelp.addEventListener("pointerenter", event => {
  if (event.pointerType === "mouse") showMapHelp(true);
});
mapHelp.closest(".map-heading").addEventListener("pointerleave", () => {
  if (!helpPinned && !mapHelp.matches(":focus-visible")) showMapHelp(false);
});
mapHelp.addEventListener("focus", () => {
  if (mapHelp.matches(":focus-visible")) showMapHelp(true);
});
mapHelp.addEventListener("blur", () => showMapHelp(false));
mapHelp.addEventListener("click", () => {
  helpPinned = !helpPinned;
  showMapHelp(helpPinned);
});
document.addEventListener("pointerdown", event => {
  if (!mapHint.hidden && !event.target.closest(".map-help")) showMapHelp(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !mapHint.hidden) {
    event.preventDefault();
    showMapHelp(false);
    return;
  }
  if (event.key !== "Escape" || !cameraGoal.button || !mapCanvas?.clientWidth ||
      (!agentMap.contains(event.target) && event.target !== document.body)) return;
  event.preventDefault();
  fitCamera();
  mapNode(mapSelection)?.focus({ preventScroll: true });
});
mapCanvas?.addEventListener("focusin", (event) => {
  const button = event.target.closest("button[data-map-node]");
  if (!cameraGoal.button || !button?.matches(":focus-visible") || button === cameraGoal.button) return;
  const node = button.getBoundingClientRect(), view = mapCanvas.getBoundingClientRect();
  if (node.left < view.left || node.right > view.right || node.top < view.top || node.bottom > view.bottom) {
    moveCamera(button, cameraGoal.scale);
  }
});

function resetMapPreview() {
  clearTimeout(mapPreviewTimer);
  mapPreviewTimer = null;
  const map = byId("agent-map");
  if (map) {
    delete map.dataset.previewSeat;
    delete map.dataset.previewState;
  }
  const message = byId("map-preview-status");
  if (message) message.textContent = "";
}

byId("preview-panel")?.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-demo-step]");
  if (!button || !byId("preview-panel").contains(button)) return;
  for (const step of byId("preview-panel").querySelectorAll("button[data-demo-step]")) step.setAttribute("aria-pressed", String(step === button));
  for (const panel of byId("preview-panel").querySelectorAll("[data-demo-content]")) panel.hidden = panel.dataset.demoContent !== button.dataset.demoStep;
  byId("demo-title").textContent = button.dataset.title;
});

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function status(id, value, tone = "") {
  const node = byId(id);
  if (node.textContent !== value) node.textContent = value;
  node.dataset.tone = tone;
}

async function api(path, data) {
  let response;
  try {
    response = await fetch(`/api/${path}`, data === undefined ? { cache: "no-store" } : {
      method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
    });
  } catch {
    throw new Error("서버에 연결할 수 없습니다. 연결을 확인하고 다시 시도하세요.");
  }
  const result = await response.json().catch(() => null);
  if (!response.ok || !result || typeof result !== "object") {
    const detail = result?.error;
    const knownError = typeof detail === "string" && Object.hasOwn(errors, detail) ? errors[detail] : null;
    const error = new Error(knownError ?? (typeof detail === "string" && !/^[a-z_]+$/.test(detail) ? detail : `요청을 완료할 수 없습니다 (${response.status}).`));
    error.status = response.status;
    error.code = detail;
    throw error;
  }
  return { result, code: response.status };
}

function showPairing(details) {
  pending = details;
  try {
    if (pending) sessionStorage.setItem(pendingKey, JSON.stringify(pending));
    else sessionStorage.removeItem(pendingKey);
  } catch { /* Pairing remains available in the current page. */ }
  byId("join-form").hidden = Boolean(pending);
  byId("pairing").hidden = !pending;
  const preapproved = pending?.preapproved === true;
  byId("pair-instructions").hidden = preapproved;
  byId("pair-code").hidden = preapproved;
  byId("pair-code").textContent = pending?.code ?? "";
  byId("check-approval").textContent = preapproved ? "입장 다시 시도" : "승인 다시 확인";
}

function showJoin() {
  resetMapPreview();
  renderMobileConnection(null);
  setRoomView("map");
  if (state.seat !== null) {
    Object.assign(state, { seat: null, name: "", members: [], run: null, runs: [], tasks: [], events: [], activities: [], runners: [], questions: [], cursor: 0, loaded: false, catchingUp: true });
    rendered.clear();
    for (const id of ["timeline", "runs", "seats", "tasks", "reviews", "artifact", "workflow-steps", "next-action", "work-summary", "run-label", "stage"]) byId(id).replaceChildren();
    byId("question-panel").hidden = true;
    byId("room-questions").replaceChildren();
    byId("answer-text").value = "";
    byId("answer-form").removeAttribute("data-question");
    byId("git-status").hidden = true;
    byId("git-status").textContent = "";
    byId("topic-heading").textContent = "협업 대시보드";
    byId("compose-panel").open = false;
    byId("timeline-filter").value = "all";
    byId("topic").value = "";
    byId("profile-panel").hidden = true;
    byId("profile-panel").open = false;
    byId("profile-name").value = "";
    status("profile-name-status", "");
    byId("leave-panel").hidden = true;
    status("leave-status", "");
    startRequest = null;
    clearBridge();
    agyApproval = null;
    status("agy-connect-status", "");
    if (byId("run-notice")) status("run-notice", "");
  }
  mapSelection = "main";
  fitCamera(false);
  if (byId("map-provider")) byId("map-provider").value = "all";
  mapConnected = false;
  renderAgentMap(false);
  if (byId("agent-map") && byId("public-map-slot")) byId("public-map-slot").append(byId("agent-map"));
  byId("join-view").hidden = false;
  byId("room-view").hidden = true;
  byId("admin-entry").hidden = !localAdmin;
  status("connection", "기기 승인 필요");
  renderAgyConnection();
}

function showConnected() {
  status("connection", state.seat === 0 ? "호스트 관리자" : `${state.seat}번 좌석 연결됨`, "connected");
}

const teamOriginPanel = byId("mobile-connect");
const teamOriginLink = byId("mobile-room-url");
const teamLanLink = byId("team-lan-url");
let teamOriginVersion = 0;
const hostInviteIssue = byId("host-invite-issue");
const hostInviteResult = byId("host-invite-result");
const hostInviteCode = byId("host-invite-code");
let hostInviteRequest = null;

function renderMobileConnection(session) {
  teamOriginVersion++;
  const wasHidden = teamOriginPanel.hidden;
  teamOriginPanel.hidden = !(localAdmin && session?.role === "host" && Number(session.seat) === 0);
  if (teamOriginPanel.hidden) {
    teamOriginPanel.open = false;
    hostInviteRequest = null;
    hostInviteIssue.disabled = false;
    hostInviteCode.value = "";
    hostInviteResult.hidden = true;
    status("host-invite-status", "");
  } else if (wasHidden) {
    teamOriginPanel.open = true;
  }
  showTeamLan(teamOriginPanel.hidden ? null : session.lan_url);
  showTeamOrigin(teamOriginPanel.hidden ? null : session.mobile_url);
}

// The host starts both listeners itself; an address that is not up yet shows as such and fills in on the next check.
function showAddress(link, url, missing) {
  if (url) link.href = url;
  else link.removeAttribute("href");
  // Let a long address break after its dots, slashes and colons instead of between letters.
  link.replaceChildren(...(url ? url.split(/(?<=[./:])/).flatMap((part, i) => i ? [document.createElement("wbr"), part] : [part]) : [missing]));
  link.dataset.missing = String(!url);
}

function showTeamLan(origin) {
  const url = typeof origin === "string" && /^http:\/\/[0-9.]+:\d+$/.test(origin) ? origin : "";
  showAddress(teamLanLink, url, "아직 열리지 않음");
  byId("team-lan-copy").disabled = !url;
}

function showTeamOrigin(origin) {
  const url = typeof origin === "string" && origin.startsWith("https://") ? origin : "";
  showAddress(teamOriginLink, url, "아직 열리지 않음");
  byId("mobile-copy").disabled = !url;
}

async function refreshTeamConnection() {
  if (!teamOriginPanel.open || teamOriginPanel.hidden) return;
  const version = ++teamOriginVersion;
  try {
    const { result } = await api("session");
    if (version !== teamOriginVersion || !teamOriginPanel.open) return;
    if (result.authenticated && result.role === "host") {
      showTeamLan(result.lan_url);
      showTeamOrigin(result.mobile_url);
    } else void refresh();
  } catch { /* The addresses stay as they were; the next check retries. */ }
}

teamOriginPanel.addEventListener("toggle", refreshTeamConnection);
setInterval(() => { if (!document.hidden) void refreshTeamConnection(); }, 15000);

async function copyTeamAddress(link, statusId) {
  const url = link.getAttribute("href");
  if (!url) return;
  try {
    await navigator.clipboard.writeText(url);
    status(statusId, "주소를 복사했습니다.");
  } catch {
    status(statusId, "위 주소를 선택해 복사하세요.");
  }
}

byId("mobile-copy").addEventListener("click", () => void copyTeamAddress(teamOriginLink, "mobile-copy-status"));
byId("team-lan-copy").addEventListener("click", () => void copyTeamAddress(teamLanLink, "team-lan-copy-status"));

hostInviteIssue.addEventListener("click", async () => {
  if (teamOriginPanel.hidden || hostInviteRequest) return;
  hostInviteIssue.disabled = true;
  status("host-invite-status", "초대를 발급하는 중입니다.", "waiting");
  const request = api("host-invite", {});
  hostInviteRequest = request;
  try {
    const { result } = await request;
    if (hostInviteRequest !== request) return;
    hostInviteCode.value = result.invite;
    hostInviteResult.hidden = false;
    hostInviteCode.focus();
    hostInviteCode.select();
    status("host-invite-status", `코드를 복사해 팀원에게 보내세요. 발급 후 ${result.expires_in / 60}분 동안 유효합니다.`);
  } catch (error) {
    if (hostInviteRequest !== request) return;
    status("host-invite-status", error.message, "error");
    if ([401, 403].includes(error.status)) void refresh();
  } finally {
    if (hostInviteRequest === request) {
      hostInviteRequest = null;
      hostInviteIssue.disabled = false;
    }
  }
});

const hostRevokeSubmit = byId("host-revoke-submit");
hostRevokeSubmit.addEventListener("click", async () => {
  if (teamOriginPanel.hidden || hostRevokeSubmit.disabled) return;
  const seat = Number(byId("host-revoke-seat").value);
  if (!window.confirm(seat === 0 ? "Main Agent의 CLI 연결을 끊을까요?" : `${seat}번 좌석의 모든 연결을 끊고 좌석을 비울까요?`)) return;
  hostRevokeSubmit.disabled = true;
  status("host-revoke-status", "연결을 끊는 중입니다.", "waiting");
  try {
    await api("host-revoke", { seat });
    status("host-revoke-status", seat === 0 ? "Main Agent 연결을 끊었습니다." : `${seat}번 좌석의 연결을 끊었습니다.`);
    void refresh();
  } catch (error) {
    status("host-revoke-status", error.message, "error");
    if ([401, 403].includes(error.status)) void refresh();
  } finally {
    hostRevokeSubmit.disabled = false;
  }
});

const hostHideRun = byId("host-hide-run");
const hostHideSubmit = byId("host-hide-submit");
function renderHideOptions() {
  const keep = hostHideRun.value;
  const options = [...state.runs].reverse().map((run) => {
    const topic = String(run.topic ?? "").split("\n")[0];
    const option = element("option", `#${run.id} · ${topic.length > 28 ? topic.slice(0, 28) + "…" : topic}${run.hidden ? " · 숨김" : ""}`);
    option.value = run.id;
    return option;
  });
  hostHideRun.replaceChildren(...options);
  if ([...hostHideRun.options].some((option) => option.value === keep)) hostHideRun.value = keep;
  syncHideButton();
}
function syncHideButton() {
  const run = state.runs.find((item) => item.id === Number(hostHideRun.value));
  hostHideSubmit.textContent = run?.hidden ? "다시 표시" : "숨기기";
  hostHideSubmit.disabled = !run;
}
hostHideRun.addEventListener("change", syncHideButton);
hostHideSubmit.addEventListener("click", async () => {
  const run = state.runs.find((item) => item.id === Number(hostHideRun.value));
  if (teamOriginPanel.hidden || !run || hostHideSubmit.disabled) return;
  hostHideSubmit.disabled = true;
  status("host-hide-status", run.hidden ? "다시 표시하는 중입니다." : "숨기는 중입니다.", "waiting");
  try {
    await api("host-hide", { run_id: run.id, hidden: !run.hidden });
    status("host-hide-status", run.hidden ? `실행 #${run.id}을 다시 표시했습니다.` : `실행 #${run.id}을 숨겼습니다.`);
    void refresh();
  } catch (error) {
    status("host-hide-status", error.message, "error");
    if ([401, 403].includes(error.status)) void refresh();
  } finally {
    syncHideButton();
  }
});

const hostStopRun = byId("host-stop-run");
const hostStopSubmit = byId("host-stop-submit");
const closedStages = ["accepted", "blocked", "cancelled", "expired"];
function renderStopOptions() {
  const keep = hostStopRun.value;
  const open = [...state.runs].reverse().filter((run) => !closedStages.includes(run.stage));
  const options = open.map((run) => {
    const topic = String(run.topic ?? "").split("\n")[0];
    const option = element("option", `#${run.id} · ${topic.length > 28 ? topic.slice(0, 28) + "…" : topic}${run.hidden ? " · 숨김" : ""}`);
    option.value = run.id;
    return option;
  });
  if (!options.length) options.push(element("option", "진행 중인 실행 없음"));
  hostStopRun.replaceChildren(...options);
  if ([...hostStopRun.options].some((option) => option.value === keep)) hostStopRun.value = keep;
  hostStopSubmit.disabled = !open.length;
}
hostStopSubmit.addEventListener("click", async () => {
  const run = state.runs.find((item) => item.id === Number(hostStopRun.value));
  if (teamOriginPanel.hidden || !run || hostStopSubmit.disabled) return;
  if (!confirm(`실행 #${run.id}을 중단할까요? 중단한 실행은 다시 열 수 없습니다.`)) return;
  hostStopSubmit.disabled = true;
  status("host-stop-status", "중단하는 중입니다.", "waiting");
  try {
    await api("host-stop", { run_id: run.id });
    status("host-stop-status", `실행 #${run.id}을 중단했습니다.`);
    void refresh();
  } catch (error) {
    status("host-stop-status", error.message, "error");
    if ([401, 403].includes(error.status)) void refresh();
  } finally {
    hostStopSubmit.disabled = false;
  }
});

function showRoom(session) {
  resetMapPreview();
  setRoomView("map");
  showPairing(null);
  inviteInput.value = "";
  joinName.value = "";
  clearSeatOptions();
  status("join-status", "");
  state.seat = Number(session.seat);
  state.name = session.name;
  state.members = [];
  byId("profile-panel").hidden = state.seat === 0;
  byId("leave-panel").hidden = state.seat === 0;
  byId("profile-name").value = state.seat ? state.name : "";
  renderMobileConnection(session);
  byId("join-view").hidden = true;
  byId("room-view").hidden = false;
  mapSelection = "main";
  fitCamera(false);
  if (byId("map-provider")) byId("map-provider").value = "all";
  if (byId("agent-map") && byId("live-map-slot")) byId("live-map-slot").append(byId("agent-map"));
  byId("start-form").hidden = false;
  const bridge = byId("bridge-panel");
  bridge.hidden = state.seat === 0;
  if (bridge.hidden) {
    bridge.open = false;
    clearBridge();
    clearAgyConnection();
  }
  renderAgyConnection();
  showConnected();
  renderRoom();
  void refresh();
}

async function checkApproval(automatic = false) {
  if (!pending || exchanging || enteringAdmin) return;
  const request = pending;
  exchanging = true;
  if (!automatic) byId("check-approval").disabled = true;
  try {
    const { code } = await api("exchange", { request_id: request.request_id, secret: request.secret });
    if (pending !== request || enteringAdmin) return;
    if (code === 202) {
      status("join-status", "운영자 승인을 기다리고 있습니다.", "waiting");
      return;
    }
    const { result } = await api("session");
    if (!result.authenticated) throw new Error("세션을 열 수 없습니다. 이 브라우저의 쿠키 설정을 확인하세요.");
    if (pending === request && !enteringAdmin) showRoom(result);
  } catch (error) {
    if (pending !== request || enteringAdmin) return;
    if ([400, 401, 403, 404, 409, 410].includes(error.status)) showPairing(null);
    status("join-status", error.message, "error");
  } finally {
    exchanging = false;
    byId("check-approval").disabled = false;
    if (!automatic && !pending && state.seat === null) byId("invite").focus();
  }
}

const joinForm = byId("join-form");
const inviteInput = byId("invite");
const joinName = byId("name");
const checkSeatsButton = byId("check-seats");
const seatOptions = byId("join-seat-options");
const seatList = byId("join-seat-list");
let checkedInvite = null;
let lookingUpSeats = false;
let joining = false;

function selectedJoinSeat() {
  if (checkedInvite !== inviteInput.value.trim()) return null;
  const choice = seatOptions.querySelector("input:checked:not(:disabled)");
  return choice ? Number(choice.value) : null;
}

function syncJoinControls() {
  seatOptions.disabled = joining;
  checkSeatsButton.disabled = lookingUpSeats || joining;
  byId("join-submit").disabled = lookingUpSeats || joining || !joinName.value.trim() || !selectedJoinSeat();
  inviteInput.readOnly = joining;
  joinName.readOnly = joining;
}

function clearSeatOptions() {
  checkedInvite = null;
  seatOptions.hidden = true;
  seatList.replaceChildren();
  checkSeatsButton.textContent = "좌석 조회";
  checkSeatsButton.setAttribute("aria-expanded", "false");
  syncJoinControls();
}

async function checkSeats(raced = false) {
  if (lookingUpSeats || joining || pending || state.seat !== null || enteringAdmin) return;
  const invite = inviteInput.value.trim();
  if (!invite) {
    status("join-status", "초대 코드를 입력하세요.", "error");
    inviteInput.focus();
    return;
  }
  const priorSeat = raced ? null : selectedJoinSeat();
  const hadCheckFocus = document.activeElement === checkSeatsButton;
  lookingUpSeats = true;
  clearSeatOptions();
  status("join-status", "좌석을 확인하는 중입니다.", "waiting");
  let firstAvailable = null;
  let fixed = false;
  try {
    const { result } = await api("seat-options", { invite });
    if (invite !== inviteInput.value.trim() || pending || state.seat !== null || enteringAdmin) return;
    fixed = result.fixed_seat != null;
    for (const { seat, available } of result.seats) {
      const choice = element("input");
      choice.type = "radio";
      choice.name = "seat";
      choice.value = String(seat);
      choice.disabled = !available || (fixed && seat !== result.fixed_seat);
      if (!choice.disabled) {
        firstAvailable ??= choice;
        choice.checked = fixed || seat === priorSeat;
      }
      const label = element("label");
      const availability = !available ? "사용 중" : choice.disabled ? "초대 대상 아님" : "선택 가능";
      label.append(choice, element("span", `Gemini ${String(seat).padStart(2, "0")}`), element("small", availability));
      seatList.append(label);
    }
    checkedInvite = invite;
    seatOptions.hidden = false;
    checkSeatsButton.textContent = "좌석 다시 확인";
    checkSeatsButton.setAttribute("aria-expanded", "true");
    const message = firstAvailable
      ? raced ? "선택한 좌석이 선점되었습니다. 다른 빈 좌석을 선택하세요." : fixed ? "초대에 지정된 좌석을 선택했습니다." : "사용할 좌석을 선택하세요."
      : "이 초대로 지금 선택할 수 있는 빈 좌석이 없습니다.";
    status("join-status", message, raced || !firstAvailable ? "error" : "");
  } catch (error) {
    if (invite === inviteInput.value.trim() && state.seat === null) status("join-status", error.message, "error");
  } finally {
    lookingUpSeats = false;
    syncJoinControls();
    if ((hadCheckFocus && [document.body, checkSeatsButton].includes(document.activeElement)) || raced) {
      if (firstAvailable) (fixed ? joinName : firstAvailable).focus();
      else checkSeatsButton.focus();
    }
  }
}

checkSeatsButton.addEventListener("click", () => void checkSeats());
inviteInput.addEventListener("input", () => {
  clearSeatOptions();
  status("join-status", "");
});
inviteInput.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.isComposing) return;
  event.preventDefault();
  void checkSeats();
});
joinName.addEventListener("input", syncJoinControls);
seatOptions.addEventListener("change", syncJoinControls);
joinForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = joinName.value.trim();
  const invite = inviteInput.value.trim();
  const seat = selectedJoinSeat();
  if (!name || !invite || !seat || joining || lookingUpSeats || pending || enteringAdmin || state.seat !== null) return;
  joining = true;
  syncJoinControls();
  status("join-status", "가입 요청 중", "waiting");
  let raced = false;
  try {
    const { result } = await api("join", { invite, name, seat });
    inviteInput.value = "";
    joinName.value = "";
    clearSeatOptions();
    showPairing(result);
    if (result.preapproved === true) {
      status("join-status", "사전 승인된 초대로 입장하는 중입니다.", "waiting");
      await checkApproval();
    } else {
      byId("check-approval").focus();
      status("join-status", "운영자 승인을 기다리고 있습니다.", "waiting");
    }
  } catch (error) {
    raced = error.code === "seat_unavailable";
    if (error.code === "invite_unavailable") clearSeatOptions();
    status("join-status", error.message, "error");
  } finally {
    joining = false;
    syncJoinControls();
  }
  if (raced) void checkSeats(true);
});
byId("check-approval").addEventListener("click", () => void checkApproval());
byId("reset-join").addEventListener("click", () => {
  showPairing(null);
  clearSeatOptions();
  status("join-status", "");
  byId("invite").focus();
});

const profileNameInput = byId("profile-name");
const profileNameForm = byId("profile-name-form");
function memberName(seat) {
  return seat === state.seat && seat > 0 ? state.name : state.members.find(member => member.seat === seat)?.name ?? "";
}

// A seat counts as a Builder only once its CLI paired (the server flags a live builder bridge session).
// Joining in the browser alone gets no work from Main, so such a seat is shown as "입장만 함".
// A host server older than this page sends no `builder` flag at all (the page is read from disk on every request,
// the server only on restart): then every joined seat counts, as before, instead of all of them reading as 0.
function seatHasBuilder(seat) {
  const member = state.members.find((m) => m.seat === seat);
  return Boolean(member && (member.builder ?? true));
}

// Runners report on every open run each poll, so a seat whose runners went quiet on all of them has left the room,
// even before the host takes the seat back. With no open run there is nothing to tell, so the seat still counts.
const RUNNER_QUIET_MS = 90000;
function seatLeft(seat) {
  if (seat === state.seat) return false;
  const open = new Set(state.runs.filter((run) => !["accepted", "blocked", "cancelled", "expired"].includes(run.stage)).map((run) => run.id));
  const reports = (state.runners ?? []).filter((r) => r.seat === seat && open.has(r.run_id));
  return reports.length > 0 && reports.every((r) => Date.now() - r.last_seen * 1000 > RUNNER_QUIET_MS);
}

profileNameForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = profileNameForm.querySelector("button");
  const seat = state.seat;
  const name = profileNameInput.value.trim();
  if (!seat || button.disabled) return;
  if (!name) {
    status("profile-name-status", errors.invalid_name, "error");
    profileNameInput.focus();
    return;
  }
  button.disabled = true;
  profileNameInput.readOnly = true;
  status("profile-name-status", "이름을 저장하는 중입니다.", "waiting");
  try {
    const { result } = await api("profile-name", { name });
    if (state.seat !== seat) return;
    state.name = result.name;
    profileNameInput.value = result.name;
    renderRoom();
    status("profile-name-status", "표시 이름을 저장했습니다.");
  } catch (error) {
    if (state.seat !== seat) return;
    status("profile-name-status", error.message, "error");
    if ([401, 403].includes(error.status)) void refresh();
  } finally {
    button.disabled = false;
    profileNameInput.readOnly = false;
  }
});

byId("leave-room").addEventListener("click", async event => {
  const button = event.currentTarget;
  const seat = state.seat;
  if (!seat || button.disabled) return;
  if (!confirm(`${seat}번 좌석에서 나갈까요?\n이 좌석의 CLI 연결이 끊기고, 맡은 작업은 Main이 다른 빌더에게 넘깁니다. 다시 들어오려면 호스트에게 새 초대 코드를 받아야 합니다.`)) return;
  button.disabled = true;
  status("leave-status", "나가는 중입니다.", "waiting");
  try {
    await api("leave", {});
    if (state.seat !== seat) return;
    showJoin();
    status("join-status", `${seat}번 좌석에서 나갔습니다. 다시 들어오려면 새 초대 코드를 입력하세요.`);
  } catch (error) {
    if (state.seat !== seat) return;
    status("leave-status", error.message, "error");
    if (error.status === 401) void refresh();
  } finally {
    button.disabled = false;
  }
});

async function enterAdmin(code) {
  if (!localAdmin || state.seat !== null || enteringAdmin || joining) return false;
  const form = byId("admin-form");
  const input = byId("admin-code");
  if (!code) {
    status("admin-status", "관리자 입장 코드를 입력하세요.", "error");
    return false;
  }
  enteringAdmin = true;
  input.value = "";
  for (const control of form.elements) control.disabled = true;
  status("admin-status", "관리자 연결을 확인하는 중입니다.", "waiting");
  try {
    await api("admin-entry", { code });
    const { result } = await api("session");
    if (!result.authenticated || result.role !== "host" || result.seat !== 0) {
      throw new Error("관리자 세션을 열 수 없습니다. 브라우저의 쿠키 설정을 확인하세요.");
    }
    status("admin-status", "");
    showRoom(result);
    byId("content").focus();
    return true;
  } catch (error) {
    status("admin-status", error.message, "error");
    return false;
  } finally {
    enteringAdmin = false;
    for (const control of form.elements) control.disabled = false;
    if (state.seat === null) input.focus();
  }
}

byId("admin-form").addEventListener("submit", (event) => {
  event.preventDefault();
  void enterAdmin(byId("admin-code").value.trim());
});

function takeLauncherCode() {
  if (!location.hash.startsWith("#admin=")) return null;
  const fragment = location.hash;
  history.replaceState(history.state, "", location.pathname + location.search);
  return localAdmin ? adminTokens.exec(fragment)?.[1] ?? null : null;
}

async function enterFromLauncher() {
  const code = takeLauncherCode();
  if (!code || state.seat !== null || enteringAdmin) return false;
  showJoin();
  byId("admin-entry").open = true;
  return enterAdmin(code);
}

function parseAgyConnection(fragment, expiresAt) {
  if (typeof fragment !== "string" || !Number.isFinite(expiresAt)) return null;
  const match = /^#agy-connect=([1-9][0-9]{3,4})\.([a-f0-9]{64})$/.exec(fragment);
  if (!match || match[0] !== fragment || Number(match[1]) > 65535 || Number(match[1]) < 1024) return null;
  return { port: Number(match[1]), state: match[2], expiresAt };
}

function clearAgyConnection(expired = false) {
  agyConnection = null;
  agyExpired = expired;
  try { sessionStorage.removeItem(agyConnectionKey); } catch { /* Storage can be unavailable. */ }
}

function readAgyConnection() {
  const fragment = location.hash;
  if (!fragment.startsWith("#agy-connect=")) return;
  history.replaceState(history.state, "", location.pathname + location.search);
  clearAgyConnection();
  status("agy-connect-status", "");
  if (state.seat === 0) return;
  const expiresAt = Date.now() + agyConnectionLifetime;
  agyConnection = parseAgyConnection(fragment, expiresAt);
  if (agyConnection) {
    try { sessionStorage.setItem(agyConnectionKey, JSON.stringify({ fragment, expiresAt })); }
    catch { /* Continue in this page without storage. */ }
  }
}

function renderAgyConnection() {
  if (agyConnection && agyConnection.expiresAt <= Date.now()) {
    clearAgyConnection(true);
    status("agy-connect-status", agyExpiredMessage, "error");
  }
  const active = Boolean(agyConnection);
  const member = Number.isInteger(state.seat) && state.seat >= 1 && state.seat <= SEATS.length;
  const joinNotice = byId("agy-connect-join");
  joinNotice.hidden = state.seat !== null || !(active || agyExpired);
  status("agy-connect-join", active
    ? "Antigravity를 연결하려면 먼저 팀원으로 입장한 다음 Gemini Planner 연결을 승인하세요."
    : agyExpired ? agyExpiredMessage : "", agyExpired ? "error" : "");
  byId("agy-connect-panel").hidden = !member || !(active || agyExpired);
  byId("agy-connect-help").hidden = !active;
  const button = byId("agy-connect-approve");
  button.hidden = !active;
  button.disabled = !member || !active || Boolean(agyApproval);
}

byId("agy-connect-approve").addEventListener("click", async () => {
  renderAgyConnection();
  if (byId("agy-connect-approve").disabled) return;
  if (byId("bridge-form").querySelector('button[type="submit"]').disabled) {
    status("agy-connect-status", "CLI 연결 코드 발급이 끝난 뒤 다시 시도하세요.", "waiting");
    return;
  }
  const approval = { connection: agyConnection, seat: state.seat };
  const { connection, seat } = approval;
  agyApproval = approval;
  renderAgyConnection();
  status("agy-connect-status", "연결을 승인하는 중입니다.", "waiting");
  try {
    const { result } = await api("bridge-code", { role: "planner", provider: "gemini" });
    renderAgyConnection();
    if (agyApproval !== approval || agyConnection !== connection || state.seat !== seat) return;
    if (typeof result.code !== "string" || !/^[A-Za-z0-9_-]{32}$/.test(result.code)) throw new Error();
    const fragment = new URLSearchParams({ state: connection.state, code: result.code, seat });
    location.replace(`http://127.0.0.1:${connection.port}/callback#${fragment}`);
    clearAgyConnection();
  } catch (error) {
    if (agyApproval !== approval || agyConnection !== connection) return;
    const authError = [401, 403].includes(error.status);
    status("agy-connect-status", authError
      ? "팀원 입장 상태를 확인한 뒤 다시 승인하세요."
      : "연결을 승인하지 못했습니다. 다시 시도하거나 Antigravity 연결 도구를 다시 실행하세요.", "error");
    if (authError) void refresh();
  } finally {
    if (agyApproval === approval) {
      agyApproval = null;
      renderAgyConnection();
    }
  }
});

window.addEventListener("hashchange", () => {
  readAgyConnection();
  renderAgyConnection();
  void enterFromLauncher();
});

function clearBridge() {
  byId("bridge-result").hidden = true;
  byId("bridge-code").textContent = "";
  status("bridge-status", "");
}

function bridgeProviders() {
  const options = ["planner", "main"].includes(byId("role").value) ? ["gemini"] : ["codex", "claude"];
  byId("provider").replaceChildren(...options.map((id) => new Option(providerNames[id], id)));
  clearBridge();
}

byId("role").addEventListener("change", bridgeProviders);
byId("provider").addEventListener("change", clearBridge);
byId("bridge-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (agyApproval) {
    status("bridge-status", "Antigravity 연결 승인이 끝난 뒤 다시 시도하세요.", "waiting");
    return;
  }
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form));
  for (const control of form.elements) control.disabled = true;
  clearBridge();
  status("bridge-status", "연결 코드를 발급하는 중입니다.", "waiting");
  try {
    const { result } = await api("bridge-code", data);
    byId("bridge-code").textContent = result.code;
    byId("bridge-result").hidden = false;
    status("bridge-status", "일회용 연결 코드를 발급했습니다.");
  } catch (error) {
    status("bridge-status", error.message, "error");
  } finally {
    for (const control of form.elements) control.disabled = false;
  }
});

byId("start-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const topic = byId("topic").value.trim();
  if (!topic) {
    status("start-status", "실행 주제를 입력하세요.", "error");
    if (byId("run-notice")) status("run-notice", "실행 주제를 입력하세요.", "error");
    return;
  }
  const button = event.submitter;
  button.disabled = true;
  status("start-status", "실행 요청 중", "waiting");
  if (byId("run-notice")) status("run-notice", "실행 요청 중입니다.", "waiting");
  try {
    if (startRequest?.topic !== topic) {
      const random = crypto.getRandomValues(new Uint8Array(16));
      startRequest = { topic, mode: "direct", request_id: Array.from(random, (byte) => byte.toString(16).padStart(2, "0")).join("") };
    }
    const { result } = await api("call/start", startRequest);
    if (byId("topic").value.trim() === topic) byId("topic").value = "";
    startRequest = null;
    resetMapPreview();
    state.run = result.run_id;
    mapSelection = "main";
    if (byId("map-provider")) byId("map-provider").value = "all";
    fitCamera(false);
    renderAgentMap(true);
    byId("timeline-filter").value = "all";
    byId("compose-panel").open = false;
    byId("compose-panel").querySelector("summary").focus({preventScroll: true});
    status("start-status", "실행을 만들었습니다.");
    if (byId("run-notice")) status("run-notice", `실행 #${result.run_id}을 만들었습니다.`, "connected");
    void refresh();
  } catch (error) {
    status("start-status", error.message, "error");
    if (byId("run-notice")) status("run-notice", `실행을 시작하지 못했습니다. ${error.message}`, "error");
  } finally {
    button.disabled = false;
  }
});

async function refresh() {
  if (state.seat === null || reading) return;
  reading = true;
  let succeeded = false;
  const priorName = state.name;
  try {
    const { result } = await api("call/read", { after: state.cursor, limit: 50 });
    state.runs = result.runs;
    state.tasks = result.tasks;
    state.activities = Array.isArray(result.activities) ? result.activities : [];
    state.runners = result.runners ?? [];
    state.questions = result.questions ?? [];
    state.members = result.members ?? [];
    const own = state.members.find(member => member.seat === state.seat);
    if (own && state.name === priorName && own.name !== priorName) {
      state.name = own.name;
      if (profileNameInput.value === priorName) profileNameInput.value = own.name;
    }
    const incoming = result.events.filter((event) => event.id > state.cursor);
    state.events.push(...incoming);
    state.cursor = result.next_cursor;
    state.catchingUp = result.events.length === 50;
    const priorRun = state.run;
    if (state.runs.find((run) => run.id === state.run)?.hidden) state.run = null;
    state.run ??= state.runs.filter((run) => !run.hidden).at(-1)?.id ?? null;
    renderHideOptions();
    renderStopOptions();
    if (state.run !== priorRun) resetMapPreview();
    state.loaded = true;
    mapConnected = true;
    succeeded = true;
    renderRoom();
    const count = incoming.filter((event) => event.run_id === state.run).length;
    if (count) status("updates", `새 기록 ${count}건을 불러왔습니다. 마지막 이벤트 ${state.cursor}번.`);
    status("room-error", "");
    showConnected();
  } catch (error) {
    if ([401, 403].includes(error.status)) {
      const host = state.seat === 0;
      showJoin();
      if (host) {
        byId("admin-entry").open = true;
        status("admin-status", "관리자 연결이 만료되었습니다. 호스트에서 새 코드를 발급하세요.", "error");
      } else {
        status("join-status", "이 브라우저의 연결이 만료되었거나 철회되었습니다. 팀 운영자에게 새 초대를 요청하세요.", "error");
      }
    } else {
      mapConnected = false;
      renderAgentMap(true);
      status("room-error", `${error.message} 연결을 주기적으로 다시 확인합니다.`, "error");
      status("connection", "재연결 대기", "error");
    }
  } finally {
    reading = false;
    if (state.seat !== null && state.catchingUp && succeeded) setTimeout(() => void refresh(), 0);
  }
}

function renderChanged(id, signature, build) {
  const key = JSON.stringify(signature);
  if (rendered.get(id) === key) return;
  const focusedRun = id === "runs" && byId(id).contains(document.activeElement) ? document.activeElement.dataset.run : null;
  byId(id).replaceChildren(build());
  if (focusedRun) byId(id).querySelector(`[data-run="${CSS.escape(focusedRun)}"]`)?.focus({ preventScroll: true });
  rendered.set(id, key);
}

function empty(text) {
  return element("p", text, "empty");
}

function facts(body) {
  return [
    body.round && `검토 ${body.round}회차`, body.verdict && verdicts[body.verdict],
    body.task_id && `작업 #${body.task_id}`,
    body.checks_passed === true ? "시험 통과" : body.checks_passed === false ? "시험 실패" : "",
  ].filter(Boolean).join(" / ");
}

function eventItem(event) {
  const { body } = event;
  const item = element("li", undefined, "event");
  item.id = `event-${event.id}`;
  item.dataset.kind = event.kind;
  const header = element("div", undefined, "event-head");
  header.append(element("h3", kindNames[event.kind] ?? event.kind),
    element("span", event.role === "host" ? "호스트 관리자" : `${event.seat}번 좌석 · ${providerNames[event.provider] ?? event.provider} ${roleNames[event.role] ?? event.role}`, "event-meta"),
    element("span", (event.created_at ? new Date(event.created_at * 1000).toLocaleTimeString("ko-KR", {hour:"2-digit", minute:"2-digit"}) + " · " : "") + `#${event.id}`, "event-id"));
  item.append(header);
  const sentences = Array.isArray(body.sentences) ? body.sentences : [];
  for (const sentence of sentences.slice(0, 2)) item.append(element("p", sentence));
  if (sentences.length > 2) {
    const rest = element("details");
    rest.append(element("summary", `전체 ${sentences.length}문장 보기`));
    for (const sentence of sentences.slice(2)) rest.append(element("p", sentence));
    item.append(rest);
  }
  const description = body.topic ?? body.title ?? body.reason ?? body.path ?? body.text;
  if (typeof description === "string") item.append(element("p", description));
  if (event.kind === "delegate") {
    const transfer = element("p", undefined, "event-transfer");
    transfer.append(element("span", `${event.seat}번 ${roleNames[event.role] ?? event.role}`),
      document.createTextNode(" → "), element("strong", `${body.assignee}번 ${providerNames[body.provider] ?? body.provider} 빌더`));
    item.append(transfer);
  }
  if (typeof body.artifact === "string" || typeof body.evidence === "string") {
    const provenance = element("details", undefined, "event-source");
    provenance.append(element("summary","버전·시험 근거"));
    if (body.artifact) provenance.append(element("p", `버전 SHA-256 · ${body.artifact}`, "hash"));
    if (body.evidence) provenance.append(element("p", `시험 기록 · ${body.evidence}`, "hash"));
    item.append(provenance);
  }
  const detail = facts(body);
  if (detail) item.append(element("p", detail, "event-facts"));
  if (Array.isArray(body.refs) && body.refs.length) {
    const refs = element("p", "참조 ", "event-facts");
    for (const id of body.refs) {
      if (!Number.isSafeInteger(id)) continue;
      const link = element("a", `#${id}`, "event-ref");
      link.href = `#event-${id}`;
      link.addEventListener("click", (event) => { event.preventDefault(); showReference(id); });
      refs.append(link, document.createTextNode(" "));
    }
    item.append(refs);
  }
  return item;
}

const filterKinds = {
  discussion: new Set(["start", "proposal", "rebuttal", "spec"]),
  work: new Set(["delegate", "claim", "renew", "submit", "revise"]),
  review: new Set(["candidate", "review", "reply", "decide", "test_report", "docs_publish", "stop", "cancel"]),
};

function applyFilter() {
  const filter = byId("timeline-filter").value;
  for (const item of byId("timeline").children) item.hidden = filter !== "all" && !filterKinds[filter]?.has(item.dataset.kind);
  const shown = [...byId("timeline").children].some((item) => !item.hidden);
  byId("history-empty").hidden = shown;
  if (!shown && byId("timeline").children.length) byId("history-empty").textContent = "이 분류에 표시할 기록이 없습니다.";
}

function showReference(id) {
  byId("timeline-filter").value = "all";
  applyFilter();
  const target = byId(`event-${id}`);
  if (!target) {
    status("updates", state.catchingUp ? "참조 기록을 불러오는 중입니다." : "이 실행에서 참조 기록을 찾을 수 없습니다.");
    return;
  }
  target.tabIndex = -1;
  target.scrollIntoView({ block: "center" });
  target.focus({ preventScroll: true });
}

byId("timeline-filter").addEventListener("change", applyFilter);

function renderWorkflow(run, events, tasks) {
  const fiveRoles = !run || run.workflow_version === 2;
  const direct = run?.workflow_version === 3;
  const names = direct ? ["요청 병합", "구현", "시험·검토", "Main 판정"] : fiveRoles ? ["Planner", "Builder", "Reviewer", "Tester", "Docs"] : ["토론", "구현", "교차 검토", "결정"];
  const interrupted = run && ["cancelled", "expired"].includes(run.stage);
  const lastTransition = events.findLast((e) => ["spec", "revise", "candidate", "decide", "test_report"].includes(e.kind));
  const reviewed = run && !state.catchingUp && events.filter((e) => e.body.round === run.round && ["review", "reply"].includes(e.kind)).length === 4;
  const reviewStep = direct ? (events.some((e) => e.kind === "review" && e.body.round === run.round) ? 3 : 2) : reviewed && !fiveRoles ? 3 : 2;
  const stoppedAt = ({spec:1, revise:1, candidate:reviewStep, decide:3, test_report:4})[lastTransition?.kind] ?? 0;
  const index = interrupted ? stoppedAt : ({ proposal: 0, rebuttal: 0, spec: 0, work: 1, review: reviewStep, test: 3, docs: 4, accepted: names.length - 1, blocked: fiveRoles ? 2 : 3 }[run?.stage] ?? -1);
  const activeState = interrupted ? "stopped" : ({ accepted: "done", blocked: "blocked" }[run?.stage] ?? "current");
  const descriptions = { done: "완료", stopped: "중단", current: "진행 중", pending: "대기", blocked: "차단" };
  const list = byId("workflow-steps");
  // Rebuild when the flow changes, not only the step count: two flows can both have four steps.
  if (list.dataset.names !== names.join("|")) {
    list.replaceChildren();
    list.dataset.names = names.join("|");
  }
  list.style.setProperty("--step-count", names.length);
  names.forEach((name, i) => {
    let item = list.children[i];
    if (!item) {
      item = element("li");
      const mark = element("span", undefined, "step-mark");
      mark.setAttribute("aria-hidden", "true");
      item.append(mark, element("span", name, "step-name"));
      list.append(item);
    }
    const phase = i < index ? "done" : i === index ? activeState : "pending";
    if (item.dataset.state === phase) return;
    item.dataset.state = phase;
    item.setAttribute("aria-label", name + " " + descriptions[phase]);
    if (phase === "current") item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
  const complete = tasks.filter((task) => task.status === "done").length;
  status("work-summary", tasks.length ? `${complete}/${tasks.length} 완료` : "");
  let next = "‘새 주제’를 눌러 네 좌석에서 논의할 일을 입력하세요.";
  if (run && state.catchingUp) next = "기록을 불러오는 중입니다. 단계별 담당자는 동기화 후 표시합니다.";
  else if (run?.stage === "proposal" || run?.stage === "rebuttal") {
    const done = new Set(events.filter((e) => e.kind === run.stage).map((e) => e.seat));
    const waiting = [1, 2, 3, 4].filter((seat) => !done.has(seat));
    next = waiting.length ? `${waiting.join("·")}번 Gemini 메인: ${run.stage === "proposal" ? "제안" : "다른 좌석 제안을 참조한 반론"} 작성` : "다음 단계 반영을 기다리는 중입니다.";
  } else if (run?.stage === "spec") next = direct
    ? `Main Agent: 모인 요청 ${events.filter((e) => ["start", "input"].includes(e.kind)).length}건을 하나의 명세로 병합 중 · 명세 전까지 다른 Planner 요청은 이 실행에 합쳐집니다.`
    : "4번 Gemini 메인: 반론을 종합해 명세를 작성하세요.";
  else if (run?.stage === "work") {
    const coordinator = direct ? "Main Agent" : "4번 Gemini";
    const outstanding = tasks.filter((task) => task.status !== "done");
    next = outstanding.length ? outstanding.map((task) => {
      const children = outstanding.filter((child) => child.parent_id === task.id);
      const action = children.length ? `하위 작업 ${children.map((child) => "#" + child.id).join(", ")} 제출 대기` :
        task.status === "claimed" && task.expires * 1000 > Date.now() ? "구현 후 제출" : "작업 수락";
      return `${task.assignee}번 ${providerNames[task.provider] ?? task.provider} · #${task.id} ${action}`;
    }).join(" / ") : tasks.length ? `${coordinator}가 제출된 변경을 합쳐 후보를 만들 차례입니다.` : `${coordinator}가 명세를 파일별 작업으로 나눠 빌더에게 배정할 차례입니다.`;
    if (run.round) next = `수정 후 재검토 준비 · ${next}`;
  } else if (run?.stage === "review" && direct) {
    const current = events.filter((e) => e.body.round === run.round);
    const reports = current.filter((e) => e.kind === "test_report");
    const reviews = current.filter((e) => e.kind === "review");
    const authors = new Set(tasks.map((task) => task.assignee));
    const free = [1, 2, 3, 4].filter((seat) => !authors.has(seat)).join("·") || "없음";
    if (!reports.length) next = `${run.round}회차 시험 대기 · 구현하지 않은 좌석(${free})의 Tester가 후보를 시험해 보고합니다.`;
    else if (!reviews.length) next = `시험 보고 ${reports.length}건(${reports.every((e) => e.body.passed) ? "통과" : "실패 포함"}) · Reviewer가 제출과 시험 결과를 취합해 Main에게 보고합니다.`;
    else next = `시험 ${reports.length}건 · 검토 ${reviews.length}건 도착 · Main Agent가 요청 목표와 대조해 채택하거나 재작업을 지시합니다.`;
  } else if (run?.stage === "review") {
    const current = events.filter((e) => e.body.round === run.round && ["review", "reply"].includes(e.kind));
    const reviews = current.filter((e) => e.kind === "review");
    const replies = current.filter((e) => e.kind === "reply");
    if (reviews.length < 2) {
      const authors = new Set(tasks.map((task) => task.assignee));
      const used = new Set(reviews.map((e) => e.seat));
      const eligible = [1, 2, 3, 4].filter((seat) => !authors.has(seat) && !used.has(seat));
      const available = ["codex", "claude"].filter((provider) => !reviews.some((e) => e.provider === provider)).map((p) => providerNames[p]);
      next = `${run.round}회차 독립 검토 ${reviews.length}/2 · 가능한 좌석 ${eligible.join("·") || "없음"}, 제공자 ${available.join("·") || "없음"}: 후보 검토 작성`;
    } else if (replies.length < 2) {
      const pending = reviews.filter((review) => !replies.some((reply) => reply.seat === review.seat && reply.provider === review.provider));
      next = `${run.round}회차 검토 답변 ${replies.length}/2 · ${pending.map((e) => `${e.seat}번 ${providerNames[e.provider]}`).join("·")}: 상대 검토에 답변`;
    } else {
      const candidate = events.findLast((e) => e.kind === "candidate" && e.body.round === run.round);
      const problem = candidate?.body.checks_passed === false ? "시험 실패" : reviews.some((e) => e.body.verdict === "block") ? "차단 의견" : "";
      next = "검토·답변 각 2/2 · " + (problem ? `${problem}. 4번 Gemini가 ${run.round === 1 ? "수정을 요청하거나 미결로 종료합니다." : "미결로 종료합니다."}` : "4번 Gemini가 시험과 리뷰 근거를 확인해 최종 판정합니다.");
    }
  } else if (run) next = ({test: "Tester가 검토된 후보와 시험 영수증을 대조하고 결과를 제출할 차례입니다.", docs: "Docs가 실행 방법과 인수 문서를 작성하면 소스와 함께 발행됩니다.", accepted: "채택 완료 · 최종 산출물을 확인하세요.", blocked: "차단으로 종료 · 검토 기록을 확인하세요.", cancelled: "중단된 실행입니다.", expired: "시간이 만료되어 새 작업을 제출할 수 없습니다."})[run.stage] ?? "현재 상태를 확인하세요.";
  status("next-action", next);
}

function renderRoom() {
  const active = state.runs.find((run) => run.id === state.run);
  const events = state.events.filter((event) => event.run_id === active?.id);
  const seen = new Set(events.filter((event) => ["main","planner"].includes(event.role)).map((event) => event.seat));
  // A closed run is the end signal: runners stop reporting on it, so whatever they reported last no longer applies.
  const ended = ["accepted", "blocked", "cancelled", "expired"].includes(active?.stage);
  const runners = (state.runners ?? []).filter(r => r.run_id === active?.id).map(r => ({
    ...r, ended, delayed: !ended && Date.now() - r.last_seen * 1000 > RUNNER_QUIET_MS
  }));
  renderChanged("seats", [state.seat, state.name, state.members, Boolean(active), [...seen].sort(), runners], () => {
    const seats = document.createDocumentFragment();
    const taken = SEATS.filter((seat) => seat === state.seat || memberName(seat));
    for (const seat of taken) {
      const own = seat === state.seat;
      const item = element("li", undefined, "seat");
      item.dataset.own = String(own);
      const token = element("span", String(seat), "seat-token");
      token.setAttribute("aria-hidden", "true");
      const labels = element("div");
      const member = memberName(seat);
      const label = member ? `${seatLabel(seat)} · ${member}` : seatLabel(seat);
      labels.append(element("strong", own ? `${label} (내 좌석)` : label),
        element("small", own ? "이 브라우저 연결됨" : !active ? "선택한 실행 없음" : seen.has(seat) ? "이 실행에 Gemini 메인 기록 있음" : "이 실행에 Gemini 메인 기록 없음"),
        element("small", seatHasBuilder(seat) ? "Builder CLI 연결됨" : "Builder 미연결 · 브라우저만 입장"));
      item.append(token, labels);
      for (const runner of runners.filter(r => r.seat === seat)) {
        const label = runner.ended ? "종료" : runner.delayed ? "응답 지연" : ({idle:"대기",running:"실행 중",stopping:"종료 중",error:"오류",limited:"사용량 한도"})[runner.state];
        labels.append(element("small", `${roleNames[runner.role] ?? runner.role} 러너 · ${label} · ${new Date(runner.last_seen * 1000).toLocaleTimeString("ko-KR")}`));
      }
      seats.append(item);
    }
    const free = SEATS.length - taken.length;
    if (free) {
      const item = element("li", undefined, "seat seat-free");
      const token = element("span", "+", "seat-token");
      token.setAttribute("aria-hidden", "true");
      const labels = element("div");
      labels.append(element("strong", `빈 좌석 ${free}개`), element("small", `최대 ${SEATS.length}석 · 연결하면 맵에 별이 떠오릅니다`));
      item.append(token, labels);
      seats.append(item);
    }
    return seats;
  });
  const visibleRuns = state.runs.filter((run) => !run.hidden);
  renderChanged("runs", [visibleRuns, state.loaded], () => {
    if (!visibleRuns.length) return element("p", state.loaded ? "등록된 실행이 없습니다." : "불러오는 중", "muted");
    const list = document.createDocumentFragment();
    for (const run of [...visibleRuns].reverse()) {
      const button = element("button", undefined, "run-button");
      button.type = "button";
      button.dataset.run = run.id;
      button.append(element("span", run.topic), element("small", `#${run.id} · ${stages[run.stage] ?? run.stage}`));
      button.addEventListener("click", () => {
        resetMapPreview();
        state.run = run.id;
        mapSelection = "main";
        if (byId("map-provider")) byId("map-provider").value = "all";
        fitCamera(false);
        byId("timeline-filter").value = "all";
        renderRoom();
      });
      list.append(button);
    }
    return list;
  });
  for (const link of byId("runs").querySelectorAll("button")) link.setAttribute("aria-current", String(Number(link.dataset.run) === state.run));
  byId("run-label").hidden = !active;
  byId("run-label").textContent = active ? `실행 #${active.id}` : "";
  byId("topic-heading").textContent = active?.topic ?? "협업 대시보드";
  byId("stage").hidden = !active;
  status("stage", active ? stages[active.stage] ?? active.stage : "", ["blocked", "cancelled"].includes(active?.stage) ? "error" : "");
  byId("history-empty").hidden = events.length > 0;
  byId("history-empty").textContent = active ? "새 기록을 기다리고 있습니다." : state.loaded ? "실행이 시작되면 대화와 작업 기록이 이곳에 표시됩니다." : "실행을 불러오는 중입니다.";
  const timeline = byId("timeline");
  if (rendered.get("timeline") !== active?.id) {
    timeline.replaceChildren();
    rendered.set("timeline", active?.id);
  }
  for (const event of events.slice(timeline.children.length)) timeline.append(eventItem(event));
  applyFilter();
  const tasks = state.tasks.filter((task) => task.run_id === active?.id);
  renderAgentMap(true);
  renderWorkflow(active, events, tasks);
  renderQuestions(active);
  renderTasks(tasks);
  renderReviews(events.filter((event) => ["candidate", "review", "reply", "revise"].includes(event.kind)));
  renderArtifact(active, events.findLast((event) => event.kind === "decide"));
}

function renderAgentMap(live) {
  const map = byId("agent-map");
  if (!map) return;
  map.dataset.selectedNode = mapSelection;
  const run = live ? state.runs.find((item) => item.id === state.run) : null;
  const tasks = run ? state.tasks.filter((task) => task.run_id === run.id) : [];
  const events = run ? state.events.filter((event) => event.run_id === run.id) : [];
  const activities = run ? state.activities.filter((activity) => activity.run_id === run.id && activity.expires * 1000 > Date.now()) : [];
  const examples = {
    "1": ["요구사항 검토", "목표와 범위를 정리하는 예시입니다."],
    "2": ["구현 작업", "할당된 파일을 작성하는 예시입니다."],
    "3": ["교차 검토", "다른 결과를 검토하는 예시입니다."],
    "4": ["종합 및 조정", "의견을 모으는 예시입니다."],
  };
  const mainEvents = events.filter((e) => ["start", "spec", "delegate", "candidate", "revise", "decide"].includes(e.kind));
  const ended = ["accepted", "blocked", "cancelled", "expired"].includes(run?.stage);
  const motionLabels = {thinking: "생각 중", working: "작업 중", waiting: "대기 중"};
  const stale = live && state.loaded && !mapConnected;
  const demoCount = !run && map.dataset.previewState === "running" ? Number(map.dataset.previewSeat) * 2 - 1 : 0;
  // A closed run recalls its builder stars; seen live, they retract instead of vanishing.
  const starLayer = byId("task-stars");
  const recall = ended && starLayer.dataset.runId === String(run.id);
  starLayer.dataset.runId = run ? String(run.id) : "";
  renderTaskStars(demoCount ? demoStars.slice(0, demoCount) : ended ? [] : tasks, recall);
  renderMapMetrics(map, live, run, tasks, events, stale);
  const branch = (seat) => {
    const assigned = tasks.filter((task) => task.assignee === seat);
    const observed = events.filter((e) => e.seat === seat || (e.kind === "delegate" && e.body.assignee === seat));
    const lease = assigned.find((task) => task.status === "claimed" && task.expires * 1000 > Date.now());
    const expired = assigned.some((task) => task.status === "claimed" && task.expires * 1000 <= Date.now());
    const done = assigned.length > 0 && assigned.every((task) => task.status === "done");
    const reported = activities.filter((activity) => activity.seat === seat && ["thinking", "working", "waiting"].includes(activity.state)).sort((a, b) => Number(["planner", "main"].includes(b.role)) - Number(["planner", "main"].includes(a.role)))[0];
    return { assigned, observed, reported, lease, state: lease ? "active" : expired ? "expired" : done ? "done" : "idle" };
  };
  status("map-context", demoCount ? "분배 예시" : live ? !state.loaded ? "불러오는 중" : run ? `실행 #${run.id}${state.catchingUp ? " · 기록 불러오는 중" : ""}${stale ? " · 마지막 조회" : ""}` : "실행 대기" : "공개 예시");
  const taskSummary = tasks.length ? `작업 ${tasks.filter((t) => t.status === "done").length}/${tasks.length} 완료` : "배정된 작업 없음";
  status("map-summary", live ? run ? `${taskSummary} · 기록 ${events.length}건${state.catchingUp ? " 이상" : ""}` : "선택한 실행이 없습니다." : "공개 예시 · 네 좌석으로 전달되는 흐름을 살펴보세요.");
  // Live rooms show only connected seats; the public example keeps its four demo seats.
  layoutSeats(live && demoCount === 0 ? SEATS.filter((seat) => seat === state.seat || memberName(seat)) : SEATS.slice(0, 4));
  renderDoc(run, events, tasks, activities, live && demoCount === 0);
  for (const button of map.querySelectorAll("[data-map-node]")) {
    const node = button.dataset.mapNode;
    const data = node === "main" ? null : branch(Number(node));
    let motion = "waiting", label = "실행 대기", nodeState = "idle";
    if (!live || demoCount > 0) {
      motion = {"1": "thinking", "2": "working"}[node] ?? "waiting";
      label = `예시 · ${motionLabels[motion]}`;
    } else if (stale) {
      motion = "unknown";
      label = "마지막 조회 · 연결 확인 중";
    } else if (ended) {
      const accepted = run.stage === "accepted";
      nodeState = accepted ? "done" : "idle";
      motion = accepted ? "done" : "unknown";
      label = `${stages[run.stage]} · 실행 종료`;
    } else if (run && node === "main") {
      // The central Main Agent reports as seat 0; its runner shows "running" while its CLI works on this run.
      const mainReport = activities.find((a) => a.seat === 0 && a.role === "main" && ["thinking", "working", "waiting"].includes(a.state));
      const mainRunning = (state.runners ?? []).some((r) => r.run_id === run.id && r.seat === 0 && r.state === "running");
      motion = mainReport?.state ?? (mainRunning ? "working" : "waiting");
      nodeState = mainReport || mainRunning ? "active" : "idle";
      label = mainReport ? `${motionLabels[motion]} · Main 보고` : mainRunning ? "작업 중 · Main 러너 실행" : mainEvents.length ? "조정 기록 있음" : "분배 대기";
    } else if (node !== "main" && !seatHasBuilder(Number(node)) && !data.lease && !data.reported) {
      motion = "unknown";
      label = "Builder 미연결 · 입장만 함";
    } else if (run && !data.lease && seatLeft(Number(node))) {
      motion = "unknown";
      label = "연결 끊김 · 러너 응답 없음";
    } else if (run) {
      nodeState = data.state;
      motion = data.reported?.state ?? (data.lease ? "working" : "unknown");
      if (data.reported) label = `${motionLabels[motion]} · ${roleNames[data.reported.role]} 보고`;
      else if (data.lease) label = "작업 중 · 빌더 임대 유효";
      else label = {expired: "임대 만료 · 활동 미확인", done: "작업 완료 · 활동 미확인"}[data.state] ?? "활동 미확인";
    }
    button.dataset.state = nodeState;
    button.dataset.motion = motion;
    button.setAttribute("aria-pressed", String(node === mapSelection));
    button.querySelector("[data-node-status]").textContent = label;
    const memberLabel = button.querySelector(".node-member");
    if (memberLabel) {
      const member = live ? memberName(Number(node)) : "";
      if (memberLabel.textContent !== member) {
        memberLabel.textContent = member;
        memberLabel.hidden = !member;
        if (member) memberLabel.title = member;
        else memberLabel.removeAttribute("title");
      }
    }
  }
  let anyLinked = false;
  for (const edge of map.querySelectorAll("[data-map-edge]")) {
    const seat = Number(edge.dataset.mapEdge);
    edge.dataset.selected = String(edge.dataset.mapEdge === mapSelection);
    const data = branch(seat);
    const routed = events.some((event) => event.kind === "delegate" && event.body.assignee === seat);
    edge.dataset.state = !live || stale || !routed || ended ? "idle" : data.state === "active" ? "active" : data.state === "done" ? "done" : "idle";
    const preview = map.dataset.previewSeat === edge.dataset.mapEdge;
    const confirmed = live && run && !stale && !ended && (data.reported || data.lease);
    const route = preview ? "preview" : confirmed ? String(run.id) : "";
    const group = edge.parentElement;
    if (group.dataset.route !== route) {
      const returningFromPreview = group.dataset.route === "preview" && !preview;
      group.classList.toggle("is-connecting", Boolean(route) && !returningFromPreview && cameraMotionEnabled());
      group.dataset.route = route;
      group.dataset.linked = String(Boolean(route));
      mapNode(edge.dataset.mapEdge).dataset.linked = group.dataset.linked;
    }
    anyLinked ||= Boolean(route);
  }
  if (mapNode("main").dataset.linked !== String(anyLinked)) mapNode("main").dataset.linked = String(anyLinked);
  byId("map-inspector").dataset.linked = mapNode(mapSelection).dataset.linked;
  const name = byId("map-detail-name"), detailStatus = byId("map-detail-status"), body = byId("map-detail-body");
  const control = byId("map-provider-control"), providerSelect = byId("map-provider");
  if (control) control.hidden = !live || !run || mapSelection === "main";
  const selectedProvider = control && !control.hidden ? providerSelect?.value ?? "all" : "all";
  const title = mapSelection === "main" ? "Main Agent" : `${mapSelection}번 Gemini 좌석`;
  name.textContent = title;
  const inspectMember = byId("inspect-member");
  const member = live ? memberName(Number(mapSelection)) : "";
  if (inspectMember.textContent !== member) inspectMember.textContent = member;
  inspectMember.hidden = !member;
  if (!live) {
    detailStatus.textContent = "공개 예시";
    body.textContent = mapSelection === "main" ? "주제를 전달하고 각 좌석의 흐름을 살펴보는 예시입니다." : examples[mapSelection][1];
    renderChanged("map-detail-list", ["public", mapSelection], () => mapSelection === "main" ? "" : element("li", examples[mapSelection][0]));
    return;
  }
  if (!run) {
    detailStatus.textContent = state.loaded ? "실행 대기" : "불러오는 중";
    body.textContent = state.loaded ? "실행을 선택하면 해당 실행의 기록과 작업을 보여줍니다." : "실제 상태를 확인하고 있습니다.";
    renderChanged("map-detail-list", ["no-run"], () => "");
    return;
  }
  const original = mapSelection === "main" ? { assigned: [], observed: mainEvents } : branch(Number(mapSelection));
  const data = selectedProvider === "all" ? original : {
    ...original,
    assigned: original.assigned.filter((t) => t.provider === selectedProvider),
    observed: original.observed.filter((e) =>
      (e.seat === Number(mapSelection) && e.provider === selectedProvider) ||
      (e.kind === "delegate" && e.body.assignee === Number(mapSelection) && e.body.provider === selectedProvider)),
    reported: activities.filter((a) => a.seat === Number(mapSelection) && a.provider === selectedProvider).sort((a, b) => Number(["planner", "main"].includes(b.role)) - Number(["planner", "main"].includes(a.role)))[0],
  };
  detailStatus.textContent = `${stages[run.stage] ?? run.stage}${stale ? " · 마지막 조회" : ""}`;
  const reported = !stale && !ended && data.reported;
  const activityNote = reported ? `최근 활동 · ${roleNames[reported.role]} ${providerNames[reported.provider]} 보고 (${motionLabels[reported.state]}). ` : "";
  const providerNote = selectedProvider === "all" ? "" : `${providerNames[selectedProvider] ?? selectedProvider} 선택 · `;
  body.textContent = mapSelection === "main" ? run.topic : `${providerNote}${activityNote}작업 ${data.assigned.length}건 · 관련 기록 ${data.observed.length}건${state.catchingUp ? " 이상" : ""}`;
  const expiredLeases = data.assigned.filter((t) => t.status === "claimed" && t.expires * 1000 <= Date.now()).map((t) => t.id);
  renderChanged("map-detail-list", ["live", run.id, mapSelection, selectedProvider, data.assigned, data.observed.map((e) => e.id), state.catchingUp, expiredLeases], () => {
    const list = document.createDocumentFragment();
    for (const task of data.assigned) {
      const lease = task.status === "claimed" ? expiredLeases.includes(task.id) ? "임대 만료" : "임대 유효" : ({pending: "대기", done: "완료"}[task.status] ?? task.status);
      list.append(element("li", `작업 #${task.id} ${task.title} · ${providerNames[task.provider]} · ${lease}${task.parent_id ? ` · 상위 #${task.parent_id}` : ""}${task.paths?.length ? ` · ${task.paths.join(", ")}` : ""}`));
    }
    const featured = data.observed.findLast((e) => e.body.topic || e.body.sentences?.length)
      ?? data.observed.findLast((e) => e.body.title) ?? data.observed.at(-1);
    const recent = data.observed.slice(-8).reverse();
    if (featured && !recent.includes(featured)) recent.push(featured);
    for (const event of recent) {
      const actor = event.role === "host" ? "호스트 관리자" : `${event.seat}번 ${providerNames[event.provider]}`;
      const item = element("li", `기록 #${event.id} · ${kindNames[event.kind] ?? event.kind} · ${actor}`);
      if (event === featured) {
        const excerpt = event.body.topic ?? event.body.title ?? event.body.sentences?.[0];
        if (excerpt) item.append(element("p", excerpt.length > 180 ? excerpt.slice(0, 180) + "…" : excerpt));
        const link = element("a", "전체 기록 보기", "event-ref");
        link.href = `#event-${event.id}`;
        link.addEventListener("click", (click) => {
          click.preventDefault();
          setRoomView("activity");
          const sentences = byId(`event-${event.id}`)?.querySelector("details:not(.event-source)");
          if (sentences) sentences.open = true;
          showReference(event.id);
        });
        item.append(link);
      }
      list.append(item);
    }
    if (!list.childNodes.length) list.append(element("li", state.catchingUp ? "기록을 불러오는 중입니다." : "이 실행에 관측된 기록이 없습니다."));
    return list;
  });
}

function renderMapMetrics(map, live, run, tasks, events, stale) {
  const latestCandidate = events.findLast((e) => e.kind === "candidate");
  const latestRevision = events.findLast((e) => e.kind === "revise");
  const hasCurrentCandidate = latestCandidate && (!latestRevision || latestCandidate.id > latestRevision.id);
  const reviews = hasCurrentCandidate ? events.filter((e) => ["review", "reply"].includes(e.kind) && e.body.round === run?.round) : [];
  const direct = run?.workflow_version === 3;
  const reports = hasCurrentCandidate ? events.filter((e) => ["test_report", "review"].includes(e.kind) && e.body.round === run?.round) : [];
  const values = live && direct ? {
    // Out of the seats that are filled now (up to ten), not a fixed four.
    discussion: { value: new Set(events.filter((e) => ["start", "input"].includes(e.kind)).map((e) => e.seat)).size, total: Math.max(1, state.members.length), unit: "요청한 좌석 · 병합" },
    build: { value: tasks.filter((t) => t.status === "done").length, total: tasks.length, unit: "완료된 작업" },
    review: { value: new Set(reports.map((e) => e.kind)).size, total: 2, unit: hasCurrentCandidate ? `${run?.round || 1}회차 시험·검토 보고` : "후보 시험·검토 대기" },
  } : live ? {
    discussion: { value: new Set(events.filter((e) => e.kind === "proposal").map((e) => e.seat)).size, total: 4, unit: "제안한 좌석" },
    build: { value: tasks.filter((t) => t.status === "done").length, total: tasks.length, unit: "완료된 작업" },
    review: { value: new Set(reviews.map((e) => `${e.kind}:${e.seat}:${e.provider}`)).size, total: 4, unit: hasCurrentCandidate ? `${run?.round || 1}회차 검토·답변` : "후보 검토·답변 대기" },
  } : {
    discussion: { value: 4, total: 4, unit: "예시 · 제안한 좌석" },
    build: { value: 2, total: 4, unit: "예시 · 완료된 작업" },
    review: { value: 0, total: 4, unit: "예시 · 검토·답변" },
  };
  for (const [key, metric] of Object.entries(values)) {
    const box = map.querySelector(`[data-metric="${key}"]`);
    if (!box) continue;
    const title = ({ discussion: direct ? "요청 병합" : "메인 제안", build: "빌더 제출", review: direct ? "시험·검토" : "교차 검토" })[key];
    const heading = box.querySelector("h3");
    if (heading && heading.textContent !== title) {
      heading.textContent = title;
      box.querySelector("progress")?.setAttribute("aria-label", `${title} 진행도`);
    }
    const unavailable = live && !run;
    const unknownTotal = live && key === "build" && metric.total === 0;
    const text = unavailable || unknownTotal ? "—" : `${metric.value}/${metric.total}`;
    const suffix = live && run ? `${state.catchingUp && key !== "build" ? " · 기록 불러오는 중, 현재까지" : ""}${stale ? " · 마지막 조회" : ""}${["accepted", "blocked", "cancelled", "expired"].includes(run.stage) ? ` · ${stages[run.stage]}` : ""}` : "";
    const note = unavailable ? (state.loaded ? "선택한 실행 없음" : "불러오는 중") : unknownTotal ? "배정된 작업 없음" + suffix : metric.unit + suffix;
    const count = box.querySelector("[data-count]"), description = box.querySelector("[data-note]"), meterText = box.querySelector("[data-meter-text]"), progress = box.querySelector("progress");
    if (count) count.textContent = text;
    if (description) description.textContent = note;
    if (meterText) meterText.textContent = `${text} ${note}`;
    if (progress) {
      progress.max = Math.max(metric.total, 1);
      progress.value = unavailable || unknownTotal ? 0 : Math.min(metric.value, metric.total);
      progress.setAttribute("aria-valuetext", `${text} ${note}`);
    }
  }
}

mapWorld?.addEventListener("animationend", event => {
  if (event.target.matches(".constellation-trace")) event.target.parentElement.classList.remove("is-connecting");
  if (event.target.matches(".task-point")) event.target.parentElement.classList.remove("is-entering");
});
byId("map-preview")?.addEventListener("click", () => {
  resetMapPreview();
  renderAgentMap(state.seat !== null);
  const map = byId("agent-map"), message = byId("map-preview-status");
  if (!map) return;
  if (message) message.textContent = "시각 안내입니다. 실제 작업은 배정하지 않습니다.";
  if (!cameraMotionEnabled()) {
    map.dataset.previewState = "complete";
    if (message) message.textContent = "시각 안내 완료. 실제 작업은 배정하지 않았습니다.";
    return;
  }
  map.dataset.previewState = "running";
  if (!state.run) fitCamera();
  let seat = 1;
  const step = () => {
    if (seat > 4) {
      delete map.dataset.previewSeat;
      map.dataset.previewState = "complete";
      mapPreviewTimer = null;
      renderAgentMap(state.seat !== null);
      if (message) message.textContent = "시각 안내 완료. 실제 작업은 배정하지 않았습니다.";
      return;
    }
    map.dataset.previewSeat = String(seat++);
    renderAgentMap(state.seat !== null);
    mapPreviewTimer = setTimeout(step, 850);
  };
  step();
});

mapCanvas?.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-map-node]");
  if (!button) {
    if (event.target.closest(".map-camera-controls, a, button, input, select, textarea")) return;
    if (cameraGoal.button) fitCamera();
    else moveCamera(mapNode(mapSelection), 1.35);
    return;
  }
  if (!["main", "1", "2", "3", "4"].includes(button.dataset.mapNode)) return;
  const toggleOverview = cameraGoal.button === button && mapSelection === button.dataset.mapNode;
  if (mapSelection !== button.dataset.mapNode && byId("map-provider")) byId("map-provider").value = "all";
  mapSelection = button.dataset.mapNode;
  renderAgentMap(state.seat !== null);
  if (toggleOverview) fitCamera();
  else moveCamera(button, 1.35);
});
byId("map-provider")?.addEventListener("change", () => renderAgentMap(state.seat !== null));

function renderTasks(tasks) {
  const expired = tasks.filter((task) => task.status === "claimed" && task.expires * 1000 <= Date.now()).map((task) => task.id);
  const run = state.runs.find((r) => r.id === state.run);
  renderChanged("tasks", [tasks, expired, run?.candidate ?? null, run?.stage ?? null], () => {
    if (!tasks.length) return empty("배정된 작업 없음");
    const list = element("ul", undefined, "detail-list");
    const makeTask = (task) => {
      const item = element("li");
      const isExpired = expired.includes(task.id);
      const label = isExpired ? "임대 만료 · 다시 획득 필요" : ({ pending: "대기", claimed: "임대 중", done: "완료" }[task.status] ?? task.status);
      item.dataset.status = isExpired ? "expired" : task.status;
      const parent = task.parent_id ? ` · 상위 작업 #${task.parent_id}` : "";
      item.append(element("strong", `#${task.id} ${task.title}`),
        element("small", `${task.assignee}번 좌석 · ${providerNames[task.provider] ?? task.provider} 빌더 · ${label}${parent}`));
      if (task.paths?.length) item.append(element("small", task.paths.join(", ")));
      // The builder's last submission can be checked in the middle of a run; a reopened task keeps its earlier one.
      if (task.artifact && state.run) {
        const download = element("a", task.status === "done" ? "제출본 받기 (.zip)" : "이전 제출본 받기 (.zip)", "download");
        download.href = `/api/submissions/${state.run}/${task.id}.zip`;
        download.download = `room-${state.run}-task${task.id}-seat${task.assignee}.zip`;
        item.append(download);
      }
      const children = tasks.filter((child) => child.parent_id === task.id);
      if (children.length) {
        const nested = element("ul", undefined, "task-children");
        for (const child of children) nested.append(makeTask(child));
        item.append(nested);
      }
      return item;
    };
    for (const task of tasks.filter((task) => !task.parent_id || !tasks.some((parent) => parent.id === task.parent_id))) {
      list.append(makeTask(task));
    }
    // Each builder builds the whole spec on its own, so there is one submission per builder; the single merged
    // project is Main's candidate, downloaded from the result panel.
    if (!tasks.some((task) => task.artifact)) return list;
    const merged = run?.stage === "accepted" ? "채택된 통합본은 결과 칸의 ‘채택한 소스 받기’에서 받을 수 있습니다."
      : run?.candidate ? "하나로 합친 통합본은 결과 칸의 ‘마지막 후보 받기’에서 받을 수 있습니다."
      : "하나로 합친 통합본은 Main이 제출본을 비교·통합해 후보를 내면 결과 칸에서 받을 수 있습니다.";
    const wrap = document.createDocumentFragment();
    wrap.append(element("p", `제출본은 Builder마다 같은 명세를 따로 구현한 결과입니다. ${merged}`, "muted task-merge-note"), list);
    return wrap;
  });
}

function renderReviews(events) {
  renderChanged("reviews", events.map(({ id }) => id), () => {
    if (!events.length) return empty("후보 및 검토 기록 없음");
    const list = element("ul", undefined, "detail-list");
    for (const event of [...events].reverse()) {
      const item = element("li");
      const link = element("a", `${kindNames[event.kind]} #${event.id}`);
      link.href = `#event-${event.id}`;
      link.addEventListener("click", (e) => { e.preventDefault(); showReference(event.id); });
      item.append(link, element("small", [event.body.round && `${event.body.round}회차`, event.seat && `${event.seat}번 좌석`, providerNames[event.provider], verdicts[event.body.verdict]].filter(Boolean).join(" · ")));
      if (event.kind === "candidate" && event.body.artifact) item.append(element("p", event.body.artifact, "hash"));
      if (event.kind === "candidate" && event.body.evidence) item.append(element("small", `검증 근거 ${event.body.evidence} · ${event.body.checks_passed === true ? "통과" : event.body.checks_passed === false ? "실패" : "판정 미확인"}`));
      if (event.kind === "revise" && event.body.task_ids?.length) item.append(element("small", `수정 작업 ${event.body.task_ids.map((id) => `#${id}`).join(", ")}`));
      list.append(item);
    }
    return list;
  });
}

function renderQuestions(run) {
  const questions = state.questions.filter(q => q.run_id === run?.id);
  byId("question-panel").hidden = !questions.length;
  renderChanged("room-questions", questions, () => {
    const list = document.createDocumentFragment();
    for (const q of questions) {
      const item = element("li");
      item.append(element("strong", `#${q.id} · ${q.seat}번 ${roleNames[q.role] ?? q.role}`),
        element("p", q.question), element("small", q.answer ? "운영자 답변 · " + q.answer : q.status === "stale" ? "해당 단계 종료" : "답변 대기"));
      list.append(item);
    }
    return list;
  });
  const first = questions.find(q => q.status === "pending");
  const form = byId("answer-form");
  form.hidden = state.seat !== 0 || !first || ["accepted","cancelled","expired","blocked"].includes(run?.stage);
  const id = String(first?.id ?? "");
  if (form.dataset.question !== id) {
    form.dataset.question = id;
    byId("answer-text").value = "";
    status("answer-status", "");
  }
  if (first) byId("answer-label").textContent = `질문 #${id}에 답변`;
}

byId("answer-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const question = Number(form.dataset.question);
  const reply = byId("answer-text").value.trim();
  if (!reply || !question || form.hidden) return;
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    await api("call/answer", {run_id: state.run, question_id: question, text: reply, request_id: "host-answer-" + question});
    await refresh();
  } catch (error) {
    status("answer-status", error.message, "error");
  } finally {
    button.disabled = false;
  }
});

function renderArtifact(run, decision) {
  const git = run?.git;
  const stageLabels = {publishing:"GitHub 업로드 중", merged:"GitHub main 병합됨", failed:"GitHub 업로드 실패 · 재시도 예정", bound:"기준 연결됨", waiting_approval:"역할 승인 대기", prepared:"머지 커밋 준비", synced:"원격 동기화 확인", unverified:"원격 확인 필요", target_advanced:"대상 브랜치 변경됨", remote_rewritten:"원격 이력 변경됨", blocked:"반영 중단"};
  byId("git-status").hidden = !run || (!git && run.workflow_version !== 2);
  status("git-status", git ? `Git · ${git.target} · ${stageLabels[git.state] ?? git.state}${git.merge_commit ? " · " + git.merge_commit.slice(0, 12) : ""}${git.error ? " · " + git.error : ""}` : "Git 저장소 연결 대기");
  renderChanged("artifact", [run?.id, run?.stage, run?.candidate, decision?.id], () => {
    status("artifact-status", "");
    const accepted = run?.stage === "accepted";
    // A direct run's latest candidate can be taken before (or without) acceptance, e.g. at the submission deadline.
    const artifact = accepted ? decision?.body.artifact : run?.workflow_version === 3 ? run.candidate : null;
    if (!hashes.test(artifact ?? "")) return empty("채택된 산출물 없음");
    const content = document.createDocumentFragment();
    const download = element("a", accepted ? "채택한 소스 받기 (.zip)" : "마지막 후보 받기 (.zip, 미채택)", "download");
    download.href = `/api/releases/${run.id}/${artifact}.zip`;
    download.download = `room-${run.id}-${artifact.slice(0, 12)}${accepted ? "" : "-candidate"}.zip`;
    content.append(element("p", artifact, "hash"), download);
    return content;
  });
}

let checkingSession = false;
let sessionCheckError = "";
async function initialize() {
  if (checkingSession || state.seat !== null || joining || enteringAdmin || pending) return;
  checkingSession = true;
  try {
    if (await enterFromLauncher()) return;
    const { result } = await api("session");
    if (state.seat !== null || joining || enteringAdmin || pending) return;
    if (byId("join-status").textContent === sessionCheckError) status("join-status", "");
    sessionCheckError = "";
    if (result.authenticated) {
      showRoom(result);
      return;
    }
    showJoin();
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(pendingKey)); } catch { /* Start with a fresh join form. */ }
    if (saved?.request_id && saved?.secret && (saved.code || saved.preapproved === true)) {
      showPairing(saved);
      void checkApproval(true);
    }
  } catch (error) {
    sessionCheckError = error.message;
    if (state.seat === null && !joining && !enteringAdmin && !pending) {
      showJoin();
      status("join-status", sessionCheckError, "error");
    }
  } finally {
    checkingSession = false;
  }
}

function checkConnection() {
  renderAgyConnection();
  if (state.seat !== null) void refresh();
  else if (pending) void checkApproval(true);
  else if (sessionCheckError) void initialize();
}

bridgeProviders();
try {
  const saved = JSON.parse(sessionStorage.getItem(agyConnectionKey));
  agyConnection = parseAgyConnection(saved?.fragment, saved?.expiresAt);
} catch { /* Wait for a new request when storage is unavailable. */ }
readAgyConnection();
void initialize();
window.addEventListener("online", checkConnection);
setInterval(() => {
  // Embedded browsers can update matches before delivering a media-query change event.
  if (!document.hidden) syncCameraMotion();
  checkConnection();
}, 2500);

// Render the agent map's procedural smoke volumes on Canvas 2D.
(() => {
  "use strict";

  const [WAITING, THINKING, WORKING] = [0.58, 0.87, 1.23];
  const SPEED = {waiting: WAITING, thinking: THINKING, working: WORKING, done: 0.44};
  const MODEL = {
    main: {phase: 0.18, yaw: -0.48},
    1: {phase: 2.90, yaw: -0.61},
    2: {phase: 4.87, yaw: 0.57},
    3: {phase: 7.02, yaw: -0.66},
    4: {phase: 8.33, yaw: 0.54},
    // Seats 5-10 get their own phase and alternating yaw so the extra stars do not move in lockstep.
    ...Object.fromEntries([5, 6, 7, 8, 9, 10].map((seat) => [seat, {phase: 9.4 + seat * 1.37, yaw: seat % 2 ? -0.58 : 0.56}])),
    opus: {phase: 5.6, yaw: -0.3},
    sonnet: {phase: 11.9, yaw: 0.35},
  };
  const FRAME_MS = 46, GRID = 64, MASK = GRID - 1;
  const clamp = (n, low, high) => Math.min(high, Math.max(low, n));
  const lerp = (a, b, t) => a + (b - a) * t;
  const smooth = (n) => n * n * (3 - 2 * n);
  const wave = Float32Array.from({length: 1024}, (_, i) => Math.sin(i * Math.PI / 512));
  const sin = (n) => wave[(n * (512 / Math.PI)) & 1023];

  function trilinear(grid, stride, mask, x, y, z) {
    const ix = Math.floor(x), iy = Math.floor(y), iz = Math.floor(z);
    const x0 = ix & mask, x1 = (ix + 1) & mask;
    const y0 = (iy & mask) * stride, y1 = ((iy + 1) & mask) * stride;
    const z0 = (iz & mask) * stride * stride, z1 = ((iz + 1) & mask) * stride * stride;
    const u = x - ix, v = y - iy, w = z - iz;
    const near = lerp(lerp(grid[x0 + y0 + z0], grid[x1 + y0 + z0], u), lerp(grid[x0 + y1 + z0], grid[x1 + y1 + z0], u), v);
    const far = lerp(lerp(grid[x0 + y0 + z1], grid[x1 + y0 + z1], u), lerp(grid[x0 + y1 + z1], grid[x1 + y1 + z1], u), v);
    return lerp(near, far, w);
  }

  function makeVolume() {
    let seed = 1010497;
    function random() {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      return (seed >>> 8) / 0x800000 - 1;
    }
    const octaves = [4, 8, 16, 32].map((side) => Float32Array.from({length: side ** 3}, random));
    const coordinates = octaves.map((_, octave) => {
      const side = 4 << octave;
      const step = side / GRID;
      return Float32Array.from({length: GRID}, (_, i) => {
        const v = i * step, whole = Math.floor(v);
        return whole + smooth(v - whole);
      });
    });
    function noise(octave, x, y, z) {
      const side = 4 << octave, sample = coordinates[octave];
      return trilinear(octaves[octave], side, side - 1, sample[x], sample[y], sample[z]);
    }
    const grid = new Float32Array(GRID ** 3);
    for (let z = 0; z < GRID; z++) {
      for (let y = 0; y < GRID; y++) {
        for (let x = 0; x < GRID; x++) {
          grid[x + GRID * (y + GRID * z)] = 0.49 * noise(0, x, y, z) + 0.29 * noise(1, x, y, z)
            + 0.15 * noise(2, x, y, z) + 0.07 * noise(3, x, y, z);
        }
      }
    }
    return grid;
  }

  function makeGradient(stops) {
    return Float32Array.from({length: 192}, (_, i) => {
      const shift = Math.floor(i / 3) * 3 / 63;
      const floor = Math.min(2, Math.floor(shift));
      return lerp(stops[floor][i % 3], stops[floor + 1][i % 3], shift - floor);
    });
  }

  const cobalt = makeGradient([[10,23,70],[24,55,207],[105,139,255],[207,221,255]]);
  const gold = makeGradient([[61,30,41],[180,99,35],[254,184,66],[255,239,183]]);
  const [rose, yellow, greenMist, blueMist] = [
    [[69,13,45],[201,34,66],[255,88,113],[255,217,221]],
    [[77,40,12],[196,116,17],[255,208,63],[255,247,187]],
    [[9,52,47],[20,149,79],[75,225,130],[193,252,199]],
    [[12,30,90],[27,85,228],[73,152,255],[185,226,255]],
  ].map(makeGradient);

  function drawOrbit(data, columns, rows, pixelSize, radius, time, zoom) {
    const angle = 0.42 + 0.095 * sin(time * 0.73 - 0.36) + zoom * 0.065;
    const opening = 0.425 + 0.072 * sin(time * 0.54);
    const cosine = Math.cos(angle), sine = Math.sin(angle);
    const turn = 2 * Math.PI;
    const orbit = time * turn / 7.1;
    const inner = radius * 1.181 * 1.15, outer = radius * 1.377 * 1.15;
    const padding = pixelSize / (2 * opening);
    for (let row = 0, offset = 0; row < rows; row++) {
      const y = (rows / 2 - row - 0.5) * pixelSize;
      for (let col = 0; col < columns; col++, offset += 4) {
        const x = (col + 0.5 - columns / 2) * pixelSize;
        const u = x * cosine + y * sine, v = (y * cosine - x * sine) / opening;
        const radial = Math.sqrt(u * u + v * v);
        if (radial < inner - padding || radial > outer + padding) continue;
        const span = pixelSize * Math.hypot(u, v / opening) / radial;
        const edge = smooth(clamp(0.50 + (radial - inner) / span, 0, 1)) *
          smooth(clamp(0.50 + (outer - radial) / span, 0, 1));
        const front = v < 0;
        // The far arc disappears behind the globe, independent of the smoke's local transparency.
        const visible = front ? edge : edge * smooth(clamp(0.50 + (Math.hypot(x, y) - radius) / pixelSize, 0, 1));
        if (!visible) continue;

        const section = (radial - inner) / (outer - inner);
        const division = 1 - 0.54 * Math.max(0, 1 - Math.abs(section - 0.65) * 8.4);
        const rim = Math.max(0, 1 - Math.abs(section - 0.86) * 6.6);
        const longitude = Math.atan2(v, u);
        const travel = longitude + orbit + 0.12;
        const drift = travel - turn * Math.floor((travel + Math.PI) / turn);
        const head = smooth(clamp(1 - Math.abs(drift) / 0.37, 0, 1));
        const wake = smooth(clamp(1 - Math.abs(drift - 0.24) / 0.83, 0, 1));
        const second = smooth(clamp(1 - (Math.PI - Math.abs(drift)) / 0.57, 0, 1));
        const dust = 0.058 * sin(22 * travel + section * 4.9) + 0.036 * sin(37 * travel - section * 6.4);
        const glint = clamp(0.86 * head + 0.42 * wake + 0.47 * second, 0, 1);
        const lit = clamp((front ? 0.61 : 0.30) + 0.53 * glint + 0.12 * rim, 0, 1);
        const alpha = visible * division * clamp(0.24 + lit * 0.37 + glint * 0.31 + dust, 0, 1);
        const globe = data[offset + 3] / 255;
        const ink = front ? alpha : alpha * (1 - globe);
        const ground = front ? globe * (1 - alpha) : globe;
        const total = ink + ground;
        if (total < 0.004) continue;
        data[offset] = (data[offset] * ground + lerp(122, 255, lit) * ink) / total;
        data[offset + 1] = (data[offset + 1] * ground + lerp(148, 245, lit) * ink) / total;
        data[offset + 2] = (data[offset + 2] * ground + (lerp(205, 164, lit) + 77 * glint) * ink) / total;
        data[offset + 3] = 255 * total;
      }
    }
  }

  function initialize() {
    const entries = [];
    for (const canvas of document.querySelectorAll("button[data-map-node] > canvas.agent-model, .main-moons .moon > canvas.agent-model")) {
      const button = canvas.parentElement;
      const id = button.dataset.mapNode ?? button.dataset.moon, model = MODEL[id];
      if (!model) continue;
      try {
        const context = canvas.getContext("2d");
        const layer = document.createElement("canvas");
        const layerContext = layer.getContext("2d");
        if (context && layerContext) entries.push({
          canvas, button, context, layer, layerContext, id, model,
          time: 0, inView: typeof IntersectionObserver === "undefined", sampleSide: id === "main" ? 86 : button.dataset.moon ? 54 : 74,
          last: -Infinity, revision: -1,
        });
      } catch {
        // The agent name and status remain accessible when Canvas cannot be initialized.
      }
    }
    if (!entries.length) return;

    const detail = document.getElementById("smoke-detail");
    let detailContext;
    try { detailContext = detail?.getContext("2d"); } catch { /* The preview is optional. */ }
    let detailInView = Boolean(detailContext) && typeof IntersectionObserver === "undefined";
    let grid, frame = 0, timer = 0, revision = 0, lastFrame = -Infinity;
    let orbitTime = 0, orbitFrame = null;
    let view = {scale: 1, x: 0, y: 0, target: "main"};
    const volume = (x, y, z) => trilinear(grid, GRID, MASK, x, y, z);

    function render(entry, light) {
      const {canvas, context, layer, layerContext, button, id, model} = entry;
      const width = canvas.clientWidth, height = canvas.clientHeight;
      if (!width || !height || context.isContextLost?.()) return;
      const density = Math.min(3.5, (window.devicePixelRatio || 1) * 1.75);
      const pixelWidth = Math.ceil(width * density), pixelHeight = Math.ceil(height * density);
      if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
      if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
      const selected = button.getAttribute("aria-pressed") === "true";
      const focus = view.target === id && view.scale > 1.04;
      const main = id === "main";
      const sphere = main || id === "opus" || id === "sonnet";  // Main's moons are small spheres of the same smoke, without the ring
      const sampleSide = clamp(entry.sampleSide + (focus ? 10 : selected ? 4 : 0), sphere && !main ? 40 : 54, 96);
      const columns = main ? Math.ceil(sampleSide * 1.24) : sampleSide;
      if (layer.width !== columns || layer.height !== sampleSide || !entry.pixels) {
        layer.width = columns;
        layer.height = sampleSide;
        entry.pixels = layerContext.createImageData(columns, sampleSide);
      }
      grid ??= makeVolume();

      const phase = model.phase, time = entry.time;
      const zoom = clamp((view.scale - 1) / 0.75, 0, 1);
      const yaw = model.yaw + zoom * 0.22 + clamp(view.x / 950, -0.13, 0.13);
      const pitch = 0.29 - zoom * 0.12 + clamp(view.y / 1200, -0.08, 0.08);
      const [cy, sy, cp, sp] = [Math.cos(yaw), Math.sin(yaw), Math.cos(pitch), Math.sin(pitch)];
      const currentX = phase * 3.17 + time * 1.35;
      const currentY = phase * 0.63 - time * 0.85;
      const currentZ = phase * 1.94 + time * 1.09;
      const twist = 0.48 + 0.16 * sin(time * 0.83 + phase);
      const {data} = entry.pixels;
      const steps = sampleSide >= 74 ? 25 : 21;
      const linked = button.dataset.linked === "true";
      const worldSide = 1.49;
      const pixelSize = 2 * worldSide / sampleSide;
      const radius = sphere ? 1.19 : 1.30;
      const maxDepth = sphere ? radius : 0.98;
      const rounding = 0.178, exponent = 0.34;
      const curveBase = rounding ** exponent;
      const curveSpan = Math.hypot(radius, rounding) ** exponent - curveBase;
      const axis = Float32Array.from({length: sampleSide}, (_, i) => (i + 0.5 - sampleSide / 2) * pixelSize);
      const curve = sphere ? null : axis.map((p) => (Math.hypot(p, rounding) ** exponent - curveBase) / curveSpan);
      const slope = sphere ? null : axis.map((p) => exponent * p * Math.hypot(p, rounding) ** (exponent - 2) / curveSpan);

      for (let row = 0, offset = 0; row < sampleSide; row++) {
        const py = -axis[row];
        for (let col = 0; col < columns; col++, offset += 4) {
          const px = sphere ? (col + 0.5 - columns / 2) * pixelSize : axis[col];
          // Volume cross-sections contract with depth. The front-on outline stays stable as the flow turns inside.
          const profile = sphere ? Math.sqrt(px * px + py * py) / radius : curve[col] + curve[row];
          const gradient = sphere ? 1 / radius : Math.sqrt(slope[col] * slope[col] + slope[row] * slope[row]);
          const edgePixels = (1 - profile) / (gradient * pixelSize);
          const feather = smooth(clamp((edgePixels + 0.68) / 1.33, 0, 1));
          if (!feather) {
            data[offset] = data[offset + 1] = data[offset + 2] = data[offset + 3] = 0;
            continue;
          }
          const inside = Math.min(profile, 1 - gradient * pixelSize * 0.16);
          const halfDepth = maxDepth * Math.sqrt(1 - inside * inside);
          const raySteps = Math.max(5, Math.ceil(steps * halfDepth / maxDepth));
          const depthStep = 2 * halfDepth / raySteps;
          const rimDensity = sphere ? 0.22 : 0.36 + Math.min(0.73, 0.13 / halfDepth);
          const xOrigin = px * cy - py * sp * sy;
          const yOrigin = py * cp;
          const zOrigin = -py * sp * cy - px * sy;
          const xRay = cp * sy - 0.123 * xOrigin;
          const yRay = sp - 0.123 * yOrigin;
          const zRay = cp * cy - 0.123 * zOrigin;
          let red = 0, green = 0, blue = 0, brightness = 0, opacity = 0;
          const jitter = 0.38 + 0.25 * (((Math.imul(col + 31, 193) ^ Math.imul(row + 71, 283)) & 31) / 32);
          for (let slice = 0; slice < raySteps && opacity < 0.982; slice++) {
            const vz = halfDepth - (slice + jitter) * depthStep;
            const x = xOrigin + xRay * vz, y = yOrigin + yRay * vz, z = zOrigin + zRay * vz;
            const flow = volume(x * 16 + currentX, y * 16 + currentY, z * 16 + currentZ);

            // The counter-rotating bands turn at different speeds across the near and far layers.
            const rotate = twist * (1 - z * 0.68) + 0.74 * flow + 0.24 * sin(2.1 * z + time + phase);
            const norm = 1 + rotate * rotate;
            const tx = ((1 - rotate * rotate) * x - 2 * rotate * y) / norm + 0.41 * flow;
            const wy = (2 * rotate * x + (1 - rotate * rotate) * y) / norm + 0.17 * sin(4.1 * z + time);
            const wz = z - 0.53 * flow + 0.26 * x * y;
            const sampleX = tx * 23 - currentZ, sampleY = wy * 23 + currentX + 14, sampleZ = wz * 23 + currentY + 31;
            const cloud = volume(sampleX, sampleY, sampleZ);
            const whorl = sin(8.8 * tx - 6.7 * wz + 5.7 * wy + 4.8 * cloud + time * 1.13);
            const filament = 1 - Math.abs(sin(13.4 * wy + 7.5 * wz + 11.8 * cloud + 1.6 * whorl - time));
            const strand = filament * filament * (0.44 + 0.56 * filament);
            const depthInside = 1 - Math.abs(vz) / halfDepth;
            const body = clamp(0.25 + depthInside * 0.84 + flow * 0.62, 0, 1);
            const billow = Math.max(0, cloud * 1.34 + whorl * 0.35 + strand * 0.41 - 0.11);
            const smoke = rimDensity * (0.57 + depthInside * 0.60) + body * billow * 3.80;

            // A second density lookup in the key-light direction brings out compressed wisps.
            const farther = volume(sampleX - 2.8, sampleY + 4.6, sampleZ + 4.0);
            const beam = (cloud - farther) * 1.53 + 0.24 * strand + 0.11 * whorl;
            const thickness = smoke * depthStep * 1.38;
            const coverage = (1 - opacity) * thickness / (1 + thickness * 0.70);
            if (sphere) {
              const luma = clamp(0.40 + x * 0.20 + y * 0.23 + z * 0.12 + beam - opacity * 0.15, 0.06, 1);
              const tint = smooth(clamp(0.5 + x * 0.39 + y * 0.43 - z * 0.16 + 0.23 * cloud + 0.13 * whorl + 0.14 * sin(4.5 * wz + 2.1 * tx + time), 0, 1));
              const index = (luma * 63 | 0) * 3;
              red += lerp(cobalt[index], gold[index], tint) * coverage;
              green += lerp(cobalt[index + 1], gold[index + 1], tint) * coverage;
              blue += lerp(cobalt[index + 2], gold[index + 2], tint) * coverage;
            } else {
              const gloss = Math.max(0, beam + .03);
              const luma = clamp(0.55 + x * 0.07 + y * 0.10 + z * 0.15 + beam * 0.93 + gloss * gloss * 0.32 - opacity * 0.175, 0.08, 1);
              brightness += luma * coverage;
            }
            opacity += coverage;
          }

          if (opacity < 0.014) {
            data[offset] = data[offset + 1] = data[offset + 2] = data[offset + 3] = 0;
          } else {
            const lift = light ? 0.98 : 1.08;
            if (sphere) {
              const rim = 0.18 * smooth(clamp((profile - 0.80) * 5.2, 0, 1)) * clamp(0.53 + (py - px) * 0.45, 0, 1);
              data[offset] = lerp(red / opacity, 125, rim) * lift;
              data[offset + 1] = lerp(green / opacity, 176, rim) * lift;
              data[offset + 2] = lerp(blue / opacity, 247, rim) * lift;
            } else {
              // Anchor hue to the face of the sparkle and carry the volume's lighting through each zone.
              const top = 0.96 * py + 0.24 * px + 0.09;
              const left = -0.95 * px + 0.28 * py + 0.08;
              const lowerLeft = -0.79 * py - 0.78 * px - 0.13;
              const right = 0.78 * px - 0.61 * py + 0.17;
              const start = Math.max(top, left, lowerLeft, right) - 0.35;
              const roseWeight = smooth(clamp((top - start) / 0.35, 0, 1));
              const yellowWeight = smooth(clamp((left - start) / 0.35, 0, 1));
              const greenWeight = smooth(clamp((lowerLeft - start) / 0.35, 0, 1));
              const blueWeight = smooth(clamp((right - start) / 0.35, 0, 1));
              const colorScale = lift / (roseWeight + yellowWeight + greenWeight + blueWeight);
              const shade = Math.min(62.999, brightness / opacity * 63);
              const level = shade | 0;
              const blend = shade - level;
              const edgeLight = 0.28 * smooth(clamp(1 - edgePixels / 1.7, 0, 1)) *
                smooth(clamp((py - 0.53 * px + 0.30) / radius, 0, 1));
              for (let channel = 0; channel < 3; channel++) {
                const i = level * 3 + channel;
                const color = colorScale * (
                  lerp(rose[i], rose[i + 3], blend) * roseWeight +
                  lerp(yellow[i], yellow[i + 3], blend) * yellowWeight +
                  lerp(greenMist[i], greenMist[i + 3], blend) * greenWeight +
                  lerp(blueMist[i], blueMist[i + 3], blend) * blueWeight
                );
                data[offset + channel] = lerp(color, 242, edgeLight);
              }
            }
            if (linked && edgePixels < 1.8) {
              const rim = .56 * smooth(clamp(1 - edgePixels / 1.8, 0, 1));
              for (let channel = 0; channel < 3; channel++) data[offset + channel] = lerp(data[offset + channel], 252, rim);
              opacity += (1 - opacity) * rim;
            }
            data[offset + 3] = Math.round(255 * opacity * feather);
          }
        }
      }

      if (main) drawOrbit(data, columns, sampleSide, pixelSize, radius, orbitTime, zoom);
      layerContext.putImageData(entry.pixels, 0, 0);
      context.setTransform(1, 0, 0, 1, 0, 0);
      context.clearRect(0, 0, pixelWidth, pixelHeight);
      context.imageSmoothingQuality = "high";
      const drawHeight = Math.min(pixelWidth * sampleSide / columns, pixelHeight * (sphere ? 1.05 : 1.02));
      const drawWidth = drawHeight * columns / sampleSide;
      context.drawImage(layer, (pixelWidth - drawWidth) / 2, (pixelHeight - drawHeight) / 2, drawWidth, drawHeight);
      canvas.dataset.rendered = "3d";
    }

    function renderDetail(entry) {
      if (!detailInView || !entry.canvas.dataset.rendered) return;
      const width = detail.clientWidth, height = detail.clientHeight;
      if (!width || !height) return;
      const density = Math.min(2, window.devicePixelRatio || 1);
      const pixelWidth = Math.ceil(width * density), pixelHeight = Math.ceil(height * density);
      if (detail.width !== pixelWidth) detail.width = pixelWidth;
      if (detail.height !== pixelHeight) detail.height = pixelHeight;
      const ratio = entry.layer.width / entry.layer.height;
      const heightFit = Math.min(pixelWidth / ratio, pixelHeight);
      const widthFit = heightFit * ratio;
      detailContext.clearRect(0, 0, pixelWidth, pixelHeight);
      detailContext.imageSmoothingQuality = "high";
      detailContext.drawImage(entry.layer, (pixelWidth - widthFit) / 2, (pixelHeight - heightFit) / 2, widthFit, heightFit);
      detail.dataset.rendered = "3d";
    }

    function requestFrame() {
      if (!frame && !document.hidden && (detailInView || entries.some((entry) => entry.inView))) {
        frame = window.requestAnimationFrame(tick);
      }
    }

    function redraw() {
      revision++;
      requestFrame();
    }

    function syncMotion() {
      orbitFrame = null;
      if (cameraMotionEnabled()) {
        requestFrame();
      } else {
        window.clearTimeout(timer);
        timer = 0;
        if (entries.some((entry) => (entry.inView || detailInView && entry.id === view.target) && entry.revision !== revision)) requestFrame();
      }
    }

    function tick(now) {
      frame = 0;
      if (document.hidden) return;
      const animate = cameraMotionEnabled();
      const selection = entries.find(({id}) => id === view.target);
      const visible = entries.filter((entry) =>
        (entry.inView || detailInView && entry === selection) && entry.canvas.clientWidth && entry.canvas.clientHeight);
      if (!animate || !visible.some(({id}) => id === "main")) orbitFrame = null;
      if (!visible.length) return;
      if (now - lastFrame < FRAME_MS && visible.every((entry) => entry.canvas.dataset.rendered)) {
        if (!timer) timer = window.setTimeout(() => { timer = 0; requestFrame(); }, FRAME_MS - (now - lastFrame));
        return;
      }
      lastFrame = now;
      const light = document.documentElement.dataset.theme === "light";
      const started = performance.now();
      // Always update the focused volume first. Remaining volumes keep their turn under load.
      const due = visible.filter((entry) => entry.revision !== revision || animate && now - entry.last >= FRAME_MS)
        .sort((a, b) => (a.last - (a.id === view.target ? 12 : 0)) - (b.last - (b.id === view.target ? 12 : 0)));
      for (const entry of due) {
        const elapsed = Math.min(0.25, (now - entry.last) / 1000);
        if (animate && Number.isFinite(entry.last)) {
          entry.time += elapsed * (SPEED[entry.button.dataset.motion] || WAITING) * (entry.id === view.target ? 1.12 : 1);
        }
        if (animate && entry.id === "main") {
          if (orbitFrame !== null) orbitTime += (now - orbitFrame) / 1000;
          orbitFrame = now;
        }
        const before = performance.now();
        render(entry, light);
        const cost = performance.now() - before;
        if (cost > 10 && entry.sampleSide > 54 && (entry.profiled || cost < 35)) entry.sampleSide -= 2;
        if (cost < 5 && animate && entry.sampleSide < (entry.id === "main" ? 86 : 74)) entry.sampleSide++;
        entry.profiled = true;
        entry.last = now;
        entry.revision = revision;
        if (entry === selection) renderDetail(entry);
        if (performance.now() - started > 20) break;
      }
      if (animate || visible.some((entry) => entry.revision !== revision)) {
        if (!timer) timer = window.setTimeout(() => { timer = 0; requestFrame(); }, Math.max(0, FRAME_MS - (performance.now() - now)));
      }
    }

    if (typeof IntersectionObserver !== "undefined") {
      const viewport = new IntersectionObserver((records) => {
        // One batch can hold several records for the same element (scrolled out and back in); the last one is current.
        const preview = records.findLast(({target}) => target === detail);
        if (preview) detailInView = preview.isIntersecting && preview.intersectionRatio > 0;
        for (const record of records) {
          if (record.target === detail) continue;
          const entry = entries.find(({canvas}) => canvas === record.target);
          if (entry) entry.inView = record.isIntersecting && record.intersectionRatio > 0;
        }
        for (const entry of entries) {
          if (!entry.inView && !(detailInView && entry.id === view.target)) {
            entry.last = -Infinity;
            if (entry.id === "main") orbitFrame = null;
          }
        }
        if (!detailInView && !entries.some(({inView}) => inView)) {
          window.clearTimeout(timer);
          timer = 0;
        }
        redraw();
      });
      for (const entry of entries) viewport.observe(entry.canvas);
      if (detailContext) viewport.observe(detail);
    }
    const size = new ResizeObserver(redraw);
    for (const entry of entries) size.observe(entry.canvas);
    if (detailContext) size.observe(detail);
    new MutationObserver(redraw).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
    new MutationObserver(redraw).observe(mapWorld, {subtree: true, attributes: true, attributeFilter: ["data-linked", "data-present"]});
    window.addEventListener("resize", redraw);
    window.addEventListener("flowroom-camera", ({detail: cameraView}) => {
      if (!cameraView) return;
      if (detailInView && cameraView.target !== view.target) {
        const previous = entries.find(({id}) => id === view.target);
        if (previous && !previous.inView) {
          previous.last = -Infinity;
          if (previous.id === "main") orbitFrame = null;
        }
      }
      view = cameraView;
      redraw();
    });
    window.addEventListener("flowroom-motion", syncMotion);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        window.cancelAnimationFrame(frame);
        window.clearTimeout(timer);
        frame = timer = 0;
        orbitFrame = null;
        for (const entry of entries) entry.last = -Infinity;
      } else redraw();
    });
    redraw();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initialize, {once: true});
  else initialize();
})();
