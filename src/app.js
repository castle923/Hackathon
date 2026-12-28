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
  byId("room-loop-tab").setAttribute("aria-pressed", String(view === "loop"));
  byId("room-activity-tab")?.setAttribute("aria-pressed", String(view === "activity"));
  if (view !== "activity") agentMap.dataset.panel = view;
  const slot = byId("live-map-slot");
  if (slot) slot.hidden = view === "activity";
}

function switchRoomView(view) {
  if (byId("room-view")?.dataset.view === view) return;
  if (document.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) document.startViewTransition(() => setRoomView(view));
  else setRoomView(view);
}
byId("room-map-tab")?.addEventListener("click", () => switchRoomView("map"));
byId("room-loop-tab").addEventListener("click", () => switchRoomView("loop"));
byId("room-activity-tab")?.addEventListener("click", () => switchRoomView("activity"));

// Public pages: the agent map, the loop and the entry form each fill the window instead of stacking down a long page.
const publicTabs = [...document.querySelectorAll("[data-public-page]")];
const entryJump = document.querySelector(".entry-jump");
function setPublicPage(page) {
  byId("join-view").dataset.page = page;
  if (page !== "join") agentMap.dataset.panel = page;
  for (const tab of publicTabs) tab.setAttribute("aria-pressed", String(tab.dataset.publicPage === page));
  if (page === "join") entryJump.setAttribute("aria-current", "page");
  else entryJump.removeAttribute("aria-current");
}
for (const tab of publicTabs) tab.addEventListener("click", () => {
  if (location.hash === "#join-title") history.replaceState(null, "", location.pathname + location.search);
  setPublicPage(tab.dataset.publicPage);
});
entryJump.addEventListener("click", () => setPublicPage("join"));
window.addEventListener("hashchange", () => { if (location.hash === "#join-title") setPublicPage("join"); });
if (location.hash === "#join-title") setPublicPage("join");
// Floating rail panels close like menus.
document.addEventListener("keydown", (event) => {
  const open = event.key === "Escape" && event.target.closest?.("details[name=rail-pop][open], .compose-panel[open]");
  if (!open) return;
  open.open = false;
  open.querySelector("summary").focus();
});
document.addEventListener("pointerdown", (event) => {
  if (!window.matchMedia("(min-width: 901px) and (min-height: 560px)").matches) return;
  for (const panel of document.querySelectorAll("details[name=rail-pop][open]")) if (!panel.contains(event.target)) panel.open = false;
});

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
// Where the two stars of each route stand: share of the way from Main to the seat, and offset to its side.
const constellationBends = {
  1: [[0.363, 0.122], [0.752, 0.099]],
  2: [[0.426, -0.128], [0.732, -0.078]],
  3: [[0.373, 0.038], [0.7, -0.051]],
  4: [[0.423, -0.039], [0.728, 0.041]],
};
// Dashed side stars around each route, in the same coordinates; they carry no data.
const constellationSides = {
  1: [[[0.752, 0.099], [0.612, -0.003], [0.363, 0.122]]],
  2: [[[0.426, -0.128], [0.664, -0.173], [0.732, -0.078], [0.63, 0.004], [0.426, -0.128]], [[0.63, 0.004], [0.669, 0.071]]],
  3: [[[0.373, 0.038], [0.565, -0.099], [0.7, -0.051], [0.603, 0.061], [0.373, 0.038]], [[0.7, -0.051], [0.671, -0.125], [0.738, -0.15]]],
  4: [[[0.423, -0.039], [0.595, 0.08], [0.728, 0.041], [0.641, -0.093], [0.423, -0.039]], [[0.595, 0.08], [0.632, 0.135]], [[0.641, -0.093], [0.607, -0.136], [0.523, -0.088]]],
};
// Up to ten member seats; seats 5-10 are cloned from seat 1 so they share its model and markup.
const SEATS = Array.from({length: 10}, (_, index) => index + 1);
const seatLabel = (seat) => `Gemini ${String(seat).padStart(2, "0")}`;
for (const seat of SEATS.slice(4)) {
  constellationBends[seat] = constellationBends[(seat - 1) % 4 + 1];
  constellationSides[seat] = constellationSides[(seat - 1) % 4 + 1];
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
let seatsSize = "";
// Five seats or more on a wide map stand in two staggered columns beside Main, clockwise from the top left, so no star or name box meets another.
function seatColumn(index, count) {
  const right = Math.ceil(count / 2), onRight = index > 0 && index <= right;
  const size = onRight ? right : count - right;
  const row = onRight ? index - 1 : index === 0 ? 0 : count - index;
  const outer = size === 5 ? row % 2 === 0 : row % 2 === 1;
  const inset = size === 2 ? 15 : outer ? 9 : size === 3 ? 21 : 26;
  return [onRight ? 100 - inset : inset, size === 2 ? 22 + row * 54 : 12 + row * 74 / (size - 1)];
}
function layoutSeats(present) {
  const key = present.join(",");
  // A tall (phone) map has no room beside Main, so seats spread further up and down to clear its planet and name.
  const portrait = mapCanvas.clientHeight > mapCanvas.clientWidth;
  const size = `${mapCanvas.clientWidth}x${mapCanvas.clientHeight}`;
  if (key === presentKey && portrait === seatsPortrait && size === seatsSize) return;
  seatsSize = size;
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
  // A seat may still be growing in, so its settled size comes from layout boxes, which transforms do not change.
  const settled = (node) => {
    const parts = [node.querySelector(".node-copy"), node.querySelector(".agent-model")].filter(Boolean);
    const edge = (own, pick) => Math.max(own, ...parts.map(pick));
    const left = -edge(0, (part) => -part.offsetLeft), right = edge(node.offsetWidth, (part) => part.offsetLeft + part.offsetWidth);
    const top = -edge(0, (part) => -part.offsetTop), bottom = edge(node.offsetHeight, (part) => part.offsetTop + part.offsetHeight);
    return { w: right - left, h: bottom - top, dx: (left + right - node.offsetWidth) / 2, dy: (top + bottom - node.offsetHeight) / 2 };
  };
  const main = drawn(mapNode("main"));
  present.forEach((seat, index) => {
    const angle = (-135 + index * 360 / present.length) * Math.PI / 180;
    const node = mapNode(String(seat));
    let left = 50 + Math.cos(angle) * (portrait ? 41 : 44);
    let top = 50 + Math.sin(angle) * (portrait ? 46 : 37);
    if (present.length === 4 && !portrait) [left, top] = [[18.3, 25.2], [79.9, 25.2], [79.9, 80.8], [18.3, 80.8]][index];
    if (present.length > 4 && width > height * 1.4) [left, top] = seatColumn(index, present.length);
    if (width && height) {
      const own = settled(node);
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
  {key: "merge", title: "주제 병합", sub: "room_start ×N", color: "#3b82f6", at: [387, 388]},
  {key: "build", title: "병렬 Builder", sub: "builder-N/ 구현", color: "#f59e0b", at: [566, 342]},
  {key: "deep", title: "Main 기준 구현", sub: "sonnet · opus", color: "#f97316", at: [746, 388]},
  {key: "peer", title: "상호 검토", sub: "1→2→…→N→1", color: "#ec4899", at: [746, 481]},
  {key: "verify", title: "통합 · 판정", sub: "main_put → 채점", color: "#a855f7", at: [566, 528]},
  {key: "answer", title: "결과물", sub: "통합본 1개", color: "#06b6d4", at: [387, 481]},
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
  // Coordinates are those of the design, so the ring of steps keeps its proportions at every size.
  const defs = make("defs", {});
  for (const [id, size] of [["loop-arrow", 5.2], ["loop-chevron", 4.6]]) {
    const arrow = make("marker", {id, viewBox: "0 0 10 10", refX: id === "loop-arrow" ? 8 : 5, refY: 5, markerWidth: size, markerHeight: size, orient: "auto"}, defs);
    make("path", {class: "arrow", d: id === "loop-arrow" ? "M0 0L10 5L0 10Z" : "M0 0L10 5L0 10L3.5 5Z"}, arrow);
  }
  make("path", {class: "loop-dashes", d: "M424 306C426 380 462 455 503 507M626 362C664 410 700 470 710 560"});
  const holder = make("foreignObject", {x: 480, y: 379, width: 172, height: 112});
  const globe = document.createElement("canvas");
  globe.id = "loop-core";
  globe.width = 688;
  globe.height = 448;
  holder.append(globe);
  window.dispatchEvent(new CustomEvent("flowroom-core"));
  const hub = make("g", {class: "hub"});
  make("text", {x: 566, y: 428, "text-anchor": "middle", "font-size": 13}, hub).textContent = "✦";
  make("text", {x: 566, y: 449, "text-anchor": "middle", "font-size": 11.5, "font-weight": 700, id: "doc-hub-step"}, hub).textContent = "대기";
  // Each arrow leaves the edge of one box and stops at the next, in stage order, with a chevron halfway.
  for (const [x1, y1, cx, cy, x2, y2] of [[441, 368, 466, 354, 497, 347], [634, 347, 664, 352, 688, 366], [754, 410, 761, 435, 754, 459],
    [694, 503, 668, 518, 636, 525], [499, 524, 471, 518, 449, 505], [381, 460, 373, 437, 378, 411]]) {
    const middle = [(x1 + 2 * cx + x2) / 4, (y1 + 2 * cy + y2) / 4];
    make("path", {class: "ring", d: `M${x1} ${y1}Q${(x1 + cx) / 2} ${(y1 + cy) / 2} ${middle.join(" ")}`, "marker-end": "url(#loop-chevron)"});
    make("path", {class: "ring", d: `M${middle.join(" ")}Q${(cx + x2) / 2} ${(cy + y2) / 2} ${x2} ${y2}`, "marker-end": "url(#loop-arrow)"});
    make("path", {class: "runner", d: `M${x1} ${y1}Q${cx} ${cy} ${x2} ${y2}`, pathLength: 1});
  }
  LOOP_STAGES.forEach((stage, index) => {
    const [x, y] = stage.at;
    const g = make("g", {class: "stage", "data-stage": stage.key});
    g.style.setProperty("--stage", stage.color);  // CSP blocks inline style attributes; CSSOM is allowed
    make("rect", {x: x - 66.5, y: y - 21, width: 133, height: 42, rx: 5}, g);
    make("circle", {class: "badge", cx: x - 53, cy: y - 7, r: 7.5}, g);
    make("text", {x: x - 53, y: y - 3.2, "text-anchor": "middle", class: "number"}, g).textContent = String(index + 1);
    make("text", {x: x - 41, y: y - 2.6}, g).textContent = stage.title;
    make("text", {x: x - 56, y: y + 13, class: "sub"}, g).textContent = stage.sub;
  });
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
  byId("builder-gauge").value = connected;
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
      const rx = planet.offsetWidth * 0.619, ry = planet.offsetHeight * 0.253, lean = -0.117;
      holder.style.setProperty("--orbit-x", `${rx}px`);
      holder.style.setProperty("--orbit-y", `${ry}px`);
      const moving = cameraMotionEnabled();
      const busy = moons.some((moon) => moon.dataset.busy === "true");
      if (moving) angle += (now - last) / 1000 * (busy ? 0.7 : 0.24);
      moons.forEach((moon, index) => {
        const a = angle + 0.32 + index * Math.PI;  // starts with opus right, sonnet left of the planet
        const u = Math.cos(a) * rx, v = Math.sin(a) * ry;
        moon.style.transform = `translate(calc(-50% + ${(u * Math.cos(lean) - v * Math.sin(lean)).toFixed(1)}px), calc(-50% + ${(u * Math.sin(lean) + v * Math.cos(lean)).toFixed(1)}px))`;
        moon.dataset.behind = String(Math.sin(a) < -0.4);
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
    const at = ([along, sideways]) => [x + dx * along - dy * sideways, y + dy * along + dx * sideways];
    const [near, far] = constellationBends[id].map(at);
    branch.querySelectorAll(".constellation-star").forEach((star, index) => {
      star.setAttribute("cx", [near, far][index][0]);
      star.setAttribute("cy", [near, far][index][1]);
    });
    const route = "M" + [[x, y], near, far, [endX, endY]].map(point => point.join(" ")).join(" L");
    for (const path of branch.querySelectorAll("path:not(.constellation-side, .constellation-sparks)")) path.setAttribute("d", route);
    const sides = constellationSides[id].map((line) => line.map(at));
    const unit = Math.hypot(dx, dy) / 360;
    const dot = ([px, py], size) => `M${px} ${py - size}L${px + size * .16} ${py - size * .16}L${px + size} ${py}L${px + size * .16} ${py + size * .16}L${px} ${py + size}L${px - size * .16} ${py + size * .16}L${px - size} ${py}L${px - size * .16} ${py - size * .16}Z`;
    branch.querySelector(".constellation-side").setAttribute("d", sides.map((line) => "M" + line.map((point) => point.join(" ")).join("L")).join(""));
    const [blue, gold] = branch.querySelectorAll(".constellation-sparks");
    const goldStar = {1: near, 2: far, 3: null, 0: far}[id % 4];
    blue.setAttribute("d", [near, far].filter((point) => point !== goldStar).map((point) => dot(point, unit * 11)).join("") + sides.flat().map((point) => dot(point, unit * 4.5)).join(""));
    gold.setAttribute("d", goldStar ? dot(goldStar, unit * 12) : "");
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
  if (pending) setPublicPage("join");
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
  setPublicPage(state.seat !== null || pending ? "join" : byId("join-view").dataset.page);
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
    // On a desktop window this panel floats over the map, so it waits for a click.
    teamOriginPanel.open = !window.matchMedia("(min-width: 901px) and (min-height: 560px)").matches;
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
  setRoomView(byId("room-view").dataset.view ?? "map");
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
  setPublicPage("join");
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
  const noticeHidden = state.seat !== null || !(active || agyExpired);
  if (joinNotice.hidden && !noticeHidden) setPublicPage("join");
  joinNotice.hidden = noticeHidden;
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
  byId("next-action").title = next;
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
        element("small", own ? "이 브라우저 연결됨" : !active ? "선택한 실행 없음" : seen.has(seat) ? "이 실행에 Gemini 메인 기록 있음" : "이 실행에 Gemini 메인 기록 없음", "seat-record"),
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
  byId("topic-heading").title = active?.topic ?? "";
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
  status("map-summary", live ? run ? `${taskSummary} · 기록 ${events.length}건${state.catchingUp ? " 이상" : ""}` : "선택한 실행이 없습니다." : "공개 예시 · 각 에이전트로 전달되는 흐름을 살펴보세요.");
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
    button.querySelector("[data-node-status]").title = label;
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
    body.textContent = mapSelection === "main" ? "주제를 전달받고 각 워커의 흐름을 살펴보는 메인 에이전트입니다." : examples[mapSelection][1];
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
    discussion: { value: 4, total: 4, unit: "예시 · 제안 완료" },
    build: { value: 2, total: 4, unit: "예시 · 완료된 작업" },
    review: { value: 0, total: 4, unit: "예시 · 검토 대기" },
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
  renderChanged("tasks", [tasks, expired], () => {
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
    return list;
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
      status("connection", "서버에 연결할 수 없음", "error");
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

// Draw the agent map's planet, moons and astrolabes, and the sky behind the whole page, on Canvas 2D.
(() => {
  "use strict";

  const [WAITING, THINKING, WORKING] = [0.4, 0.95, 1.9];
  const SPEED = {waiting: WAITING, thinking: THINKING, working: WORKING, done: 0.3};
  const FRAME_MS = 40, TAU = Math.PI * 2;
  const rgba = (color, alpha) => `rgba(${color[0]},${color[1]},${color[2]},${alpha})`;

  // Artwork cut from the approved design. The server hands out only the four page files and its CSP refuses data: images,
  // so the pictures travel in this file and are decoded from memory.
  const ART = {
    sky: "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",
    main: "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",
    seat1: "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",
    seat2: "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",
    seat3: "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",
    seat4: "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",
    violet: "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",
    earth: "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",
    core: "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",
  };
  const art = {};
  const decodeArt = () => Promise.all(Object.entries(ART).map(async ([name, data]) => {
    art[name] = await createImageBitmap(new Blob([Uint8Array.from(atob(data), (letter) => letter.charCodeAt(0))], {type: "image/webp"}));
  })).then(() => {
    // Seats 5 to 10 reuse the four pictures in other colours, so ten seats stay distinguishable.
    for (let seat = 5; seat <= 10; seat++) {
      const source = art[`seat${(seat - 1) % 4 + 1}`], tinted = document.createElement("canvas"), context = tinted.getContext("2d");
      tinted.width = source.width;
      tinted.height = source.height;
      context.filter = `hue-rotate(${seat < 9 ? 70 : 150}deg)`;
      context.drawImage(source, 0, 0);
      art[`seat${seat}`] = tinted;
    }
  });

  // The sky is painted once at a fixed size; CSS scales it to cover the window.
  function paintSky(canvas) {
    const width = canvas.width = 1920, height = canvas.height = 1080, context = canvas.getContext("2d");
    if (!context) return;
    context.imageSmoothingQuality = "high";
    context.drawImage(art.sky, 0, 0, width, height);
    let seed = 20261;
    const random = () => (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296;
    for (let i = 0; i < 1300; i++) {
      const size = 0.35 + random() ** 9 * 1.5, tone = random();
      context.fillStyle = tone < 0.12 ? "#ffd9a8" : tone < 0.3 ? "#a9d3ff" : "#eef3ff";
      context.globalAlpha = 0.14 + random() * 0.5;
      context.beginPath();
      context.arc(random() * width, random() * height, size, 0, TAU);
      context.fill();
    }
    context.globalAlpha = 1;
    // The bright stars of the design, at the same places.
    for (const [x, y, size, color] of [[108, 978, 8, "#7fd4ff"], [1400, 227, 8, "#cfe6ff"], [491, 263, 7, "#ffd18a"], [742, 934, 10, "#ffd18a"], [1495, 663, 6, "#ffb487"], [1600, 187, 6, "#cfe6ff"], [250, 685, 6, "#cfe6ff"], [1662, 578, 6, "#a5c8ff"]]) {
      glow(context, x, y, size * 1.6, [160, 200, 255], 0.35);
      spark(context, x, y, size, color);
    }
    canvas.dataset.rendered = "true";
  }

  function glow(context, x, y, radius, color, alpha) {
    const light = context.createRadialGradient(x, y, 0, x, y, radius);
    light.addColorStop(0, rgba(color, alpha));
    light.addColorStop(0.45, rgba(color, alpha * 0.32));
    light.addColorStop(1, rgba(color, 0));
    context.fillStyle = light;
    context.fillRect(x - radius, y - radius, radius * 2, radius * 2);
  }
  function spark(context, x, y, size, color) {
    context.fillStyle = color;
    context.beginPath();
    for (let i = 0; i < 8; i++) {
      const reach = i % 2 ? size * 0.16 : size, angle = i * Math.PI / 4;
      context.lineTo(x + Math.cos(angle) * reach, y + Math.sin(angle) * reach);
    }
    context.fill();
  }
  // Lights that travel along a tilted ellipse; the far half passes behind the body.
  function riders(context, {x, y, rx, ry, tilt, count, turn, size, color, hidden}) {
    for (let i = 0; i < count; i++) {
      const a = turn + i * TAU / count, u = Math.cos(a) * rx, v = Math.sin(a) * ry;
      if (v < 0 && Math.abs(u) < hidden) continue;
      const px = x + u * Math.cos(tilt) - v * Math.sin(tilt), py = y + u * Math.sin(tilt) + v * Math.cos(tilt);
      glow(context, px, py, size * 4, color, 0.85);
      context.fillStyle = "#fff";
      context.beginPath();
      context.arc(px, py, size, 0, TAU);
      context.fill();
    }
  }
  // Every picture fills its canvas; `unit` is one pixel of the design.
  function drawPlanet(entry, context, width, height, orbit) {
    const unit = width / 310, x = 155.5 * unit, y = 95 * unit;
    glow(context, x, y, 95 * unit, [84, 170, 255], 0.3 + 0.08 * Math.sin(entry.time * 1.6));
    context.drawImage(art.main, 0, 0, width, height);
    riders(context, {x: x - unit, y: y + unit, rx: 128 * unit, ry: 41 * unit, tilt: -0.32, count: 5, turn: orbit * 0.32, size: 0.95 * unit, color: [255, 236, 200], hidden: 74 * unit});
  }
  function drawMoon(entry, context, width, height) {
    const violet = entry.id === "opus";
    glow(context, width / 2, height / 2, width * 0.5, violet ? [176, 96, 255] : [84, 180, 255], 0.4 + 0.1 * Math.sin(entry.time * 2));
    context.drawImage(violet ? art.violet : art.earth, 0, 0, width, height);
  }
  const LIGHTS = [[118, 198, 255], [255, 170, 110], [184, 150, 255], [104, 220, 232]];
  function drawAstrolabe(entry, context, width, height) {
    const kind = (Number(entry.id) - 1) % 4, light = LIGHTS[kind], busy = entry.button.dataset.motion === "working";
    const unit = width / 156, x = 78 * unit, y = 66 * unit, pulse = 0.5 + 0.5 * Math.sin(entry.time * 2.2 + kind * 1.7);
    glow(context, x, y, 66 * unit, light, 0.2 + 0.14 * pulse + (busy ? 0.18 : 0));
    context.drawImage(art[`seat${entry.id}`], 0, 0, width, height);
    context.globalCompositeOperation = "lighter";
    glow(context, x, y, 24 * unit, light, 0.14 + 0.26 * pulse);
    context.globalCompositeOperation = "source-over";
    riders(context, {x, y, rx: 64 * unit, ry: 23 * unit, tilt: 0, count: busy ? 6 : 2, turn: entry.time * 0.7 + kind, size: 0.9 * unit, color: light, hidden: 40 * unit});
  }

  function initialize() {
    const sky = document.getElementById("space");
    const drawCore = () => {
      const core = document.getElementById("loop-core"), context = core?.getContext("2d");
      if (!context || !art.core) return;
      context.clearRect(0, 0, core.width, core.height);
      context.imageSmoothingQuality = "high";
      context.drawImage(art.core, 0, 0, core.width, core.height);
    };
    window.addEventListener("flowroom-core", drawCore);
    const entries = [];
    for (const canvas of document.querySelectorAll("button[data-map-node] > canvas.agent-model, .main-moons .moon > canvas.agent-model")) {
      const button = canvas.parentElement, id = button.dataset.mapNode ?? button.dataset.moon;
      const context = canvas.getContext("2d");
      // Without Canvas the agent name and status remain accessible.
      if (context) entries.push({canvas, button, context, id,
        time: 0, inView: typeof IntersectionObserver === "undefined", last: -Infinity, revision: -1});
    }
    if (!entries.length) return;

    const detail = document.getElementById("smoke-detail"), detailContext = detail?.getContext("2d");
    let detailInView = Boolean(detailContext) && typeof IntersectionObserver === "undefined";
    let frame = 0, timer = 0, revision = 0, lastFrame = -Infinity;
    let orbitTime = 0, orbitFrame = null;
    let view = {scale: 1, x: 0, y: 0, target: "main"};

    function render(entry) {
      const {canvas, context, id} = entry;
      const width = canvas.clientWidth, height = canvas.clientHeight;
      if (!width || !height || !art.main || context.isContextLost?.()) return;
      const density = Math.min(2.5, (window.devicePixelRatio || 1) * Math.max(1, view.scale) * 1.15);
      const pixelWidth = Math.ceil(width * density), pixelHeight = Math.ceil(height * density);
      if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
      if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
      context.clearRect(0, 0, pixelWidth, pixelHeight);
      context.imageSmoothingQuality = "high";
      if (id === "main") drawPlanet(entry, context, pixelWidth, pixelHeight, orbitTime);
      else if (id === "opus" || id === "sonnet") drawMoon(entry, context, pixelWidth, pixelHeight);
      else drawAstrolabe(entry, context, pixelWidth, pixelHeight);
      canvas.dataset.rendered = "3d";
    }

    function renderDetail({canvas}) {
      if (!detailInView || !canvas.dataset.rendered) return;
      const width = detail.clientWidth, height = detail.clientHeight;
      if (!width || !height) return;
      const density = Math.min(2, window.devicePixelRatio || 1);
      const pixelWidth = Math.ceil(width * density), pixelHeight = Math.ceil(height * density);
      if (detail.width !== pixelWidth) detail.width = pixelWidth;
      if (detail.height !== pixelHeight) detail.height = pixelHeight;
      const ratio = canvas.width / canvas.height;
      const heightFit = Math.min(pixelWidth / ratio, pixelHeight) * 0.94, widthFit = heightFit * ratio;
      detailContext.clearRect(0, 0, pixelWidth, pixelHeight);
      detailContext.imageSmoothingQuality = "high";
      detailContext.drawImage(canvas, (pixelWidth - widthFit) / 2, (pixelHeight - heightFit) / 2, widthFit, heightFit);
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
      const started = performance.now();
      // Always update the focused model first. The others keep their turn under load.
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
        render(entry);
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
    // Without the pictures the name, status and node symbols remain.
    decodeArt().then(() => {
      if (sky) paintSky(sky);
      drawCore();
      redraw();
    }, () => {});
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", initialize, {once: true});
  else initialize();
})();
