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
  if (document.startViewTransition) document.startViewTransition(() => setTheme(next));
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
  if (document.startViewTransition) document.startViewTransition(() => setRoomView(view));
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
  if (!animated ||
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

mapZoomLevel?.setAttribute("aria-live", "off");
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
  {key: "merge", title: "주제 병합", sub: "room_start ×N", color: "#3b82f6", at: [387, 388], how: "여러 사람이 낸 주제를 Main이 하나의 명세로 합칩니다"},
  {key: "build", title: "병렬 Builder", sub: "builder-N/ 구현", color: "#f59e0b", at: [566, 342], how: "Builder들이 같은 명세를 각자 동시에 구현합니다"},
  {key: "deep", title: "Main 기준 구현", sub: "sonnet · opus", color: "#f97316", at: [746, 388], how: "그동안 Main도 서브에이전트와 기준 구현을 만듭니다"},
  {key: "peer", title: "상호 검토", sub: "1→2→…→N→1", color: "#ec4899", at: [746, 481], how: "Builder들이 서로의 구현을 돌아가며 검토합니다"},
  {key: "verify", title: "통합 · 판정", sub: "main_put → 채점", color: "#a855f7", at: [566, 528], how: "Main이 좋은 부분을 합치고 실행해 채점합니다"},
  {key: "answer", title: "결과물", sub: "통합본 1개", color: "#06b6d4", at: [387, 481], how: "합격한 통합본 하나를 결과물로 내보냅니다"},
];
const TOOL_OF = {start: "room_start", input: "room_start", spec: "room_post · spec", delegate: "room_delegate", claim: "room_claim",
  submit: "room_submit", peer_review: "room_post · peer_review", candidate: "room_candidate", revise: "room_revise",
  decide: "room_decide", test_report: "room_test_report", ask: "room_ask"};
let loopDrawn = false;
const LOOP_STEP_MS = 3200;  // as long as one pass of the light in style.css
let demoStage = 0, stepDemo = null;
function loopStage(run, events, tasks) {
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
  return events.some((event) => event.kind === "delegate") ? 1 : mainAlone(tasks) ? 2 : 0;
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
  stepDemo = live ? null : () => renderDoc(run, events, tasks, activities, live);
  const stage = live ? loopStage(run, events, tasks) : demoStage;
  // Once the run is closed Main's sub-agents are recalled, whatever its runner reported last.
  const mainBusy = live && run && !["accepted", "blocked", "cancelled", "expired"].includes(run.stage) && ((state.runners ?? []).some((r) => r.run_id === run.id && r.seat === 0 && r.state === "running")
    || activities.some((a) => a.seat === 0 && ["thinking", "working"].includes(a.state)));
  for (const g of byId("doc-loop").querySelectorAll(".stage")) {
    const index = LOOP_STAGES.findIndex((s) => s.key === g.dataset.stage);
    g.dataset.on = String(index === stage || (g.dataset.stage === "deep" && stage === 1 && mainBusy));
  }
  // The light runs from the current step to the next one; a finished run goes nowhere.
  byId("doc-loop").querySelectorAll(".runner").forEach((runner, index) => { runner.dataset.on = String(index === stage && !(live && stage === 5)); });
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
  status("doc-loop-caption", !live ? `예시 ${stage + 1}/${LOOP_STAGES.length} · ${current.how}` : run ? `실행 #${run.id} · ${current?.title ?? "종료됨"}` : "실행 대기");
  const connected = live ? SEATS.filter((seat) => seatHasBuilder(seat) && !seatLeft(seat)).length : 4;
  const joinedOnly = live ? SEATS.filter((seat) => memberName(seat) && !seatHasBuilder(seat)).length : 0;
  const models = {main: mainBusy ? "작업 중" : run ? "차례 대기" : "대기",
    build: `연결 ${connected} / ${SEATS.length}${joinedOnly ? ` · 입장만 ${joinedOnly}` : ""}${live && run ? ` · 제출 ${tasks.filter((t) => t.status === "done").length}/${tasks.length}` : ""}`,
    deep: mainBusy && [1, 2, 4].includes(stage) ? "기준 구현·시험 중" : "대기"};
  for (const card of document.querySelectorAll(".doc-model")) {
    const active = {main: [0, 4], build: [1, 3], deep: [2]}[card.dataset.model].includes(stage);
    card.querySelector("[data-model-state]").textContent = !live && active && card.dataset.model !== "build" ? "예시 · 작업 중" : models[card.dataset.model];
    card.dataset.active = String(active);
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

// The example loop walks through its steps while someone looks at it.
setInterval(() => {
  if (!stepDemo || document.hidden || !byId("doc-loop").getClientRects().length) return;
  demoStage = (demoStage + 1) % LOOP_STAGES.length;
  stepDemo();
}, LOOP_STEP_MS);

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
      const busy = moons.some((moon) => moon.dataset.busy === "true");
      angle += (now - last) / 1000 * (busy ? 0.7 : 0.24);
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
  if (!cameraGoal.button) fitCamera();
}

function layoutTaskStars(centers, obstacles) {
  const stars = Array.from(byId("task-stars").querySelectorAll(".task-star:not(.is-leaving)"));
  const width = mapWorld.clientWidth, height = mapWorld.clientHeight;
  const positions = new Map();
  let scale = 1 / (1 + stars.length * .04);
  const size = Math.max(1, Math.min(1.8, Math.min(width, height) / 430));  // a large map gets larger stars
  for (const star of stars.sort((a, b) => Number(a.dataset.taskId) - Number(b.dataset.taskId))) {
    const {taskId, parentId, seat} = star.dataset;
    const parent = positions.get(parentId);
    const [x, y] = parent ? parent.end : centers.get(seat);
    const key = parentId || "seat-" + seat;
    const seed = ((Math.imul(Number(taskId), 2654435761) ^ Math.imul(Number(seat), 2246822519)) >>> 0) / 4294967296;
    const reach = Math.max(76, Math.min(155 * size, width * .20));
    // The first star of a branch stands clear of its own seat, however large that is drawn.
    const body = obstacles.find((box) => box.model === seat), clear = parent ? 0 : (body.right - body.left) / 2 + 20 * size;
    let best, bestCost = Infinity;
    // Try stable headings around the parent. Prefer open sky over labels or an existing branch.
    for (let i = 0; i < 24; i++) {
      const phase = (seed + i * .618034) % 1;
      const turn = .82 + 1.5 * ((phase * 2) % 1);
      const angle = parent ? parent.heading + (phase < .5 ? -turn : turn) : phase * 2 * Math.PI;
      const length = Math.max(clear, reach * (.79 + .48 * ((seed * 7.13 + i * .414214) % 1)) * (parent ? .72 : 1));
      const dx = Math.cos(angle) * length, dy = Math.sin(angle) * length;
      const end = [x + dx, y + dy];
      let cost = i * .45 + .16 * (Math.max(0, -end[0], end[0] - width) + Math.max(0, -end[1], end[1] - height));
      for (const box of obstacles) {
        if (!parent && box.model === seat) continue;
        for (const t of [.4, .7, 1]) {
          const px = x + t * dx, py = y + t * dy;
          const clearance = Math.max(box.left - px, px - box.right, box.top - py, py - box.bottom);
          cost += Math.max(0, 22 * size - clearance) * 3;
        }
      }
      for (const other of positions.values()) {
        cost += Math.max(0, 50 * size - Math.hypot(end[0] - other.end[0], end[1] - other.end[1])) * 3;
        if (other.key === key) cost += Math.max(0, Math.cos(angle - other.heading) - .30) * 140;
      }
      if (cost < bestCost) {
        bestCost = cost;
        best = {end, heading: angle, key};
      }
    }
    const {end} = best;
    positions.set(taskId, best);
    for (const line of star.querySelectorAll(".task-link, .task-flow")) line.setAttribute("d", `M ${x} ${y} L ${end[0]} ${end[1]}`);
    star.querySelector(".task-point").setAttribute("transform", `translate(${end[0]} ${end[1]}) scale(${size.toFixed(2)})`);
    scale = Math.min(scale, (width / 2 - 22 * size) / Math.max(1, Math.abs(end[0] - width / 2)),
      (height / 2 - 22 * size) / Math.max(1, Math.abs(end[1] - height / 2)));
  }
  setFitScale(Math.floor(scale * 100) / 100);
}

// Pull a star back into its seat: the branch retracts, then the star is removed.
function recallTaskStar(star) {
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
      star.classList.add("is-entering");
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

// Same rule as the engine: with no task and no builder runner heard for five minutes, Main builds alone.
const mainAlone = (tasks) => !tasks.length && !(state.runners ?? []).some((r) => r.role === "builder" && Date.now() - r.last_seen * 1000 < 300000);
// Direct runs are judged by Main itself: "main-review" means no separate test receipt exists, not that a test failed.
const checksPassed = (body) => body.evidence === "main-review" && !body.checks_passed ? undefined : body.checks_passed;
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
    checksPassed(body) === true ? "시험 통과" : checksPassed(body) === false ? "시험 실패" : "",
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
    }).join(" / ") : tasks.length ? `${coordinator}가 제출된 변경을 합쳐 후보를 만들 차례입니다.` : direct && mainAlone(tasks) ? "연결된 Builder가 없어 Main Agent가 혼자 구현하고 시험합니다."
      : `${coordinator}가 명세를 파일별 작업으로 나눠 빌더에게 배정할 차례입니다.`;
    if (run.round) next = `수정 후 재검토 준비 · ${next}`;
  } else if (run?.stage === "review" && direct) {
    const current = events.filter((e) => e.body.round === run.round);
    const reports = current.filter((e) => e.kind === "test_report");
    const reviews = current.filter((e) => e.kind === "review");
    const authors = new Set(tasks.map((task) => task.assignee));
    const free = [1, 2, 3, 4].filter((seat) => !authors.has(seat)).join("·") || "없음";
    if (!tasks.length) next = `${run.round}회차 판정 · Main Agent가 혼자 만든 후보를 직접 실행해 보고 채택하거나 고칩니다.`;
    else if (!reports.length) next = `${run.round}회차 시험 대기 · 구현하지 않은 좌석(${free})의 Tester가 후보를 시험해 보고합니다.`;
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
      group.classList.toggle("is-connecting", Boolean(route) && !returningFromPreview);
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
      if (event.kind === "candidate" && event.body.evidence) item.append(element("small", event.body.evidence === "main-review" ? "검증 근거 · Main Agent가 직접 확인" : `검증 근거 ${event.body.evidence} · ${event.body.checks_passed === true ? "통과" : event.body.checks_passed === false ? "실패" : "판정 미확인"}`));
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
  checkConnection();
}, 2500);

// Draw the agent map's planet, moons and astrolabes, and the sky behind the whole page, on Canvas 2D.
(() => {
  "use strict";

  const [WAITING, THINKING, WORKING] = [0.4, 0.95, 1.9];
  const SPEED = {waiting: WAITING, thinking: THINKING, working: WORKING, done: 0.3};
  const FRAME_MS = 40, TAU = Math.PI * 2;
  const rgba = (color, alpha) => `rgba(${color[0]},${color[1]},${color[2]},${alpha})`;

  // Pictures taken from the approved design: the sky, four astrolabes and the unrolled surfaces of the balls. The server hands out only the four page files and its CSP refuses data: images,
  // so the pictures travel in this file and are decoded from memory.
  const ART = {
    sky: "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",
    planet: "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",
    seat1: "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",
    seat2: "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",
    seat3: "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",
    seat4: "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",
    violet: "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",
    earth: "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",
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
    for (let seat = 1; seat <= 10; seat++) {
      const dot = document.createElement("canvas"), pen = dot.getContext("2d", {willReadFrequently: true});
      dot.width = dot.height = 1;
      if (seat > 4) pen.filter = `hue-rotate(${seat < 9 ? 70 : 150}deg)`;
      pen.fillStyle = rgba(LIGHTS[(seat - 1) % 4], 1);
      pen.fillRect(0, 0, 1, 1);
      seatLight[seat] = [...pen.getImageData(0, 0, 1, 1).data.slice(0, 3)];
    }
    // The same surface in the cool light of the loop's ball: teal at the pole, violet towards the south.
    const cool = document.createElement("canvas"), paint = cool.getContext("2d");
    cool.width = art.planet.width;
    cool.height = art.planet.height;
    paint.filter = "grayscale(1) blur(2px) contrast(0.42) brightness(1.5)";
    paint.drawImage(art.planet, 0, 0);
    paint.filter = "none";
    paint.globalCompositeOperation = "multiply";
    const light = paint.createLinearGradient(0, 0, 0, cool.height);
    for (const [at, color] of [[0, "#b4f0ff"], [0.28, "#86cfe6"], [0.45, "#7f93d0"], [0.62, "#9166c8"], [1, "#7a4fb0"]]) light.addColorStop(at, color);
    paint.fillStyle = light;
    paint.fillRect(0, 0, cool.width, cool.height);
    art.cool = cool;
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
  // Density and colour of each ring from the inside out: [distance, r, g, b, opacity].
  const RINGS = {
    main: [[0.649,206,210,217,0.12],[0.652,227,227,233,0.15],[0.655,249,245,250,0.19],[0.6575,252,252,252,0.19],[0.66,255,255,255,0.19],[0.663,255,255,255,0.2],[0.666,255,255,255,0.21],[0.669,244,245,246,0.19],[0.672,247,246,250,0.19],[0.675,246,244,243,0.18],[0.678,245,242,236,0.18],[0.681,245,239,228,0.18],[0.684,246,236,221,0.18],[0.687,228,221,196,0.16],[0.69,232,227,189,0.16],[0.6925,241,237,204,0.19],[0.695,251,247,219,0.21],[0.698,230,233,212,0.26],[0.701,208,218,204,0.31],[0.704,186,184,179,0.44],[0.707,149,137,141,0.52],[0.71,144,137,138,0.61],[0.713,138,137,134,0.7],[0.716,138,135,134,0.79],[0.719,138,133,135,0.87],[0.722,140,135,136,0.91],[0.725,130,126,126,0.85],[0.7275,131,129,128,0.87],[0.73,133,132,129,0.88],[0.733,135,136,131,0.9],[0.736,137,141,133,0.91],[0.739,139,142,134,0.92],[0.742,140,142,135,0.93],[0.745,131,131,125,0.87],[0.748,134,132,125,0.91],[0.751,137,136,129,0.93],[0.754,139,139,132,0.95],[0.757,143,144,136,0.97],[0.76,148,149,141,0.97],[0.7625,142,140,132,0.9],[0.765,148,144,136,0.92],[0.768,154,150,140,0.93],[0.771,160,156,144,0.95],[0.774,166,161,149,0.97],[0.777,172,165,155,0.97],[0.78,178,171,160,0.97],[0.783,168,161,151,0.91],[0.786,172,167,154,0.93],[0.789,177,172,157,0.94],[0.792,182,177,164,0.96],[0.795,188,183,170,0.97],[0.7975,192,186,174,0.97],[0.8,180,174,162,0.9],[0.803,182,176,163,0.92],[0.806,185,178,164,0.93],[0.809,183,176,162,0.95],[0.812,181,175,161,0.97],[0.815,180,174,161,0.97],[0.818,179,173,160,0.97],[0.821,168,161,149,0.91],[0.824,172,165,152,0.93],[0.827,176,169,157,0.94],[0.83,181,173,163,0.96],[0.8325,183,175,165,0.97],[0.835,185,178,166,0.97],[0.838,168,163,152,0.9],[0.841,166,163,152,0.92],[0.844,169,165,155,0.93],[0.847,172,168,159,0.95],[0.85,175,172,164,0.97],[0.853,179,177,169,0.97],[0.856,181,179,174,0.97],[0.859,169,167,164,0.91],[0.862,168,166,163,0.93],[0.865,166,165,161,0.94],[0.8675,152,152,152,0.9],[0.87,138,138,142,0.86],[0.873,164,161,159,0.63],[0.876,175,170,161,0.35],[0.879,196,188,166,0.3],[0.882,218,206,172,0.26],[0.885,216,210,177,0.27],[0.888,214,214,182,0.28],[0.891,188,190,171,0.41],[0.894,162,165,159,0.55],[0.897,142,146,142,0.6],[0.9,135,140,138,0.71],[0.9025,136,141,142,0.78],[0.905,136,142,145,0.86],[0.908,138,141,147,0.85],[0.911,140,141,149,0.84],[0.914,131,131,136,0.73],[0.917,134,132,136,0.71],[0.92,141,140,143,0.65],[0.923,147,147,150,0.6],[0.926,151,151,155,0.58],[0.929,156,155,159,0.57],[0.932,162,159,162,0.55],[0.935,154,149,152,0.48],[0.9375,160,157,159,0.46],[0.94,167,165,166,0.44],[0.943,170,168,170,0.44],[0.946,172,171,173,0.44],[0.949,172,170,174,0.46],[0.952,157,155,159,0.44],[0.955,159,159,162,0.45],[0.958,160,164,164,0.46],[0.961,161,164,164,0.48],[0.964,162,165,165,0.5],[0.967,166,170,170,0.5],[0.97,170,175,176,0.49],[0.9725,156,159,163,0.46],[0.975,157,157,165,0.48],[0.978,163,166,172,0.46],[0.981,169,176,179,0.44],[0.984,168,173,176,0.47],[0.987,166,171,174,0.5],[0.99,156,160,161,0.45],[0.993,160,164,164,0.44],[0.996,167,172,178,0.43],[0.999,174,179,192,0.41],[1.002,173,175,184,0.44],[1.005,171,170,176,0.47],[1.0075,189,192,206,0.4],[1.01,190,196,218,0.31],[1.013,196,198,224,0.21],[1.016,203,201,230,0.12],[1.019,176,182,213,0.1],[1.022,149,162,195,0.07],[1.025,140,157,188,0.06],[1.028,120,138,165,0.05],[1.031,118,136,164,0.05],[1.034,115,133,163,0.05],[1.037,112,130,166,0.05],[1.04,108,128,170,0.05],[1.0425,108,129,175,0.05],[1.045,107,131,179,0.05],[1.048,98,120,163,0.05],[1.051,97,120,163,0.05],[1.054,100,122,168,0.05],[1.057,103,124,173,0.05]],
    core: [[0.66,159,201,194,0.18],[0.663,155,192,189,0.21],[0.666,151,184,185,0.25],[0.669,146,178,180,0.28],[0.672,141,171,175,0.32],[0.675,139,169,177,0.34],[0.678,136,166,178,0.37],[0.681,129,156,168,0.33],[0.684,132,160,172,0.32],[0.687,135,164,174,0.32],[0.69,138,169,176,0.32],[0.6925,146,177,184,0.3],[0.695,154,186,192,0.28],[0.698,152,183,186,0.23],[0.701,163,196,196,0.21],[0.704,154,183,183,0.26],[0.707,145,169,170,0.31],[0.71,138,160,165,0.37],[0.713,130,151,159,0.43],[0.716,125,145,155,0.51],[0.719,109,128,138,0.54],[0.722,106,124,135,0.64],[0.725,102,120,132,0.74],[0.7275,105,121,134,0.82],[0.73,107,121,137,0.89],[0.733,110,125,140,0.94],[0.736,104,118,132,0.89],[0.739,109,122,137,0.91],[0.742,113,126,142,0.93],[0.745,118,130,146,0.95],[0.748,122,135,151,0.97],[0.751,124,138,152,0.97],[0.754,127,140,154,0.97],[0.757,119,131,143,0.91],[0.76,122,133,145,0.93],[0.7625,124,136,148,0.94],[0.765,126,139,151,0.96],[0.768,130,143,155,0.97],[0.771,133,147,158,0.97],[0.774,126,139,149,0.9],[0.777,130,143,154,0.92],[0.78,136,148,158,0.93],[0.783,141,152,162,0.95],[0.786,145,156,166,0.97],[0.789,149,160,170,0.97],[0.792,152,164,174,0.97],[0.795,143,155,163,0.91],[0.7975,144,155,165,0.93],[0.8,144,156,167,0.94],[0.803,145,158,169,0.96],[0.806,147,159,171,0.97],[0.809,148,161,173,0.97],[0.812,136,149,160,0.9],[0.815,138,151,163,0.92],[0.818,140,153,166,0.93],[0.821,142,156,168,0.95],[0.824,145,158,170,0.97],[0.827,148,161,174,0.97],[0.83,151,164,177,0.97],[0.8325,140,152,164,0.91],[0.835,141,153,167,0.93],[0.838,138,150,164,0.94],[0.841,135,148,162,0.96],[0.844,128,142,157,0.97],[0.847,121,135,151,0.97],[0.85,107,121,137,0.82],[0.853,103,118,135,0.75],[0.856,106,122,137,0.7],[0.859,109,126,138,0.65],[0.862,113,130,143,0.62],[0.865,118,134,149,0.59],[0.8675,123,141,151,0.55],[0.87,118,136,141,0.45],[0.873,121,139,146,0.45],[0.876,123,142,150,0.45],[0.879,119,137,150,0.52],[0.882,115,133,150,0.59],[0.885,114,132,149,0.64],[0.888,103,121,136,0.61],[0.891,105,123,139,0.61],[0.894,107,125,141,0.62],[0.897,109,129,146,0.6],[0.9,111,133,150,0.58],[0.9025,115,137,153,0.56],[0.905,119,141,157,0.55],[0.908,113,134,148,0.47],[0.911,118,138,153,0.45],[0.914,119,142,157,0.45],[0.917,120,146,161,0.44],[0.92,123,150,165,0.43],[0.923,127,155,169,0.42],[0.926,120,148,160,0.36],[0.929,124,154,164,0.35],[0.932,127,157,168,0.35],[0.935,131,160,171,0.35],[0.9375,135,164,176,0.35],[0.94,139,168,181,0.34],[0.943,139,169,181,0.35],[0.946,128,156,167,0.33],[0.949,130,158,170,0.33],[0.952,133,161,172,0.34],[0.955,136,165,176,0.34],[0.958,139,168,180,0.34],[0.961,142,173,184,0.33],[0.964,133,162,173,0.29],[0.967,137,165,176,0.29],[0.97,140,169,179,0.29],[0.9725,140,168,181,0.31],[0.975,141,168,183,0.33],[0.978,147,174,188,0.32],[0.981,153,179,192,0.32],[0.984,144,170,182,0.27],[0.987,147,176,188,0.26],[0.99,152,185,197,0.21],[0.993,158,193,206,0.16],[0.996,137,173,184,0.12],[0.999,116,152,160,0.08],[1.002,97,128,133,0.06],[1.005,89,117,119,0.04],[1.0075,80,108,105,0.03],[1.01,72,98,90,0.02],[1.013,65,90,84,0.01],[1.016,57,81,77,0.0],[1.019,53,79,73,0.0],[1.022,44,70,64,0.0],[1.025,40,69,61,0.0],[1.028,36,68,59,0.0],[1.031,31,67,55,0.0],[1.034,27,67,52,0.0],[1.037,28,68,53,0.0],[1.04,27,62,50,0.0],[1.0425,26,62,50,0.0],[1.045,25,61,49,0.0],[1.048,25,61,50,0.0],[1.051,25,61,51,0.0],[1.054,24,62,51,0.0],[1.057,23,62,52,0.0]]
  };
  // Thin light just outside the edge of a ball.
  function halo(context, x, y, radius, color, alpha) {
    const light = context.createRadialGradient(x, y, radius * 0.97, x, y, radius * 1.16);
    light.addColorStop(0, rgba(color, alpha));
    light.addColorStop(0.3, rgba(color, alpha * 0.32));
    light.addColorStop(1, rgba(color, 0));
    context.fillStyle = light;
    context.beginPath();
    context.arc(x, y, radius * 1.16, 0, TAU);
    context.fill();
  }
  // One half of a flat ring seen at an angle. The outline is computed, so nothing of the picture behind it comes along.
  function ringHalf(context, {profile, x, y, radius, flat, tilt, front}) {
    const inner = profile[0][0], outer = profile.at(-1)[0];
    context.save();
    context.translate(x, y);
    context.rotate(tilt);
    context.scale(1, flat);
    const paint = context.createRadialGradient(0, 0, 0, 0, 0, radius * outer);
    for (const [at, red, green, blue, alpha] of profile) paint.addColorStop(at / outer, rgba([red, green, blue], alpha));
    context.fillStyle = paint;
    context.beginPath();
    context.arc(0, 0, radius * outer, front ? 0 : Math.PI, front ? Math.PI : TAU);
    context.arc(0, 0, radius * inner, front ? Math.PI : TAU, front ? 0 : Math.PI, true);
    context.fill();
    context.restore();
  }
  // A turning ball: for each pixel the place on the unrolled surface and the light are worked out once per size,
  // then every frame only reads the surface further along.
  function makeBall({texture, lean, tilt, period, rim, ambient}) {
    const canvas = document.createElement("canvas"), context = canvas.getContext("2d", {willReadFrequently: true});
    let size = 0, source, columns, rows, pixels, image, place, row, shade, edge;
    const load = () => {
      const sheet = document.createElement("canvas"), pen = sheet.getContext("2d", {willReadFrequently: true});
      columns = sheet.width = 1024;
      rows = sheet.height = 512;
      pen.imageSmoothingQuality = "high";
      pen.drawImage(texture(), 0, 0, columns, rows);
      source = pen.getImageData(0, 0, columns, rows).data;
    };
    const measure = () => {
      canvas.width = canvas.height = size;
      image = context.createImageData(size, size);
      pixels = image.data;
      place = new Float32Array(size * size);
      row = new Uint16Array(size * size);
      shade = new Float32Array(size * size);
      edge = new Float32Array(size * size);
      const radius = size / 2, sine = Math.sin(tilt), cosine = Math.cos(tilt), leanSine = Math.sin(lean), leanCosine = Math.cos(lean);
      for (let j = 0, n = 0; j < size; j++) for (let i = 0; i < size; i++, n++) {
        const px = (i + 0.5 - radius) / (radius - 1), py = (j + 0.5 - radius) / (radius - 1), distance = Math.hypot(px, py);
        pixels[n * 4 + 3] = 255 * Math.min(1, Math.max(0, (1 - distance) * (radius - 1) + 0.5));
        if (!pixels[n * 4 + 3]) continue;
        const squeeze = Math.min(1, 0.999 / distance), u = (px * cosine + py * sine) * squeeze, up = -(py * cosine - px * sine) * squeeze;
        const depth = Math.sqrt(Math.max(0, 1 - u * u - up * up)), y = up * leanCosine + depth * leanSine, z = depth * leanCosine - up * leanSine;
        place[n] = Math.atan2(u, z) / period * columns;
        row[n] = Math.min(rows - 1, (0.5 - Math.asin(Math.max(-1, Math.min(1, y))) / Math.PI) * rows);
        const lit = Math.max(0, px * 0.22 - py * 0.5 + depth * 0.84);
        shade[n] = ambient + (1.12 - ambient) * lit ** 0.8;
        edge[n] = 1.5 * (1 - depth) ** 2.6 * (0.45 + 0.55 * Math.max(0, -py * 0.8 - px * 0.15 + 0.45));
      }
    };
    return (target, x, y, radius, turn) => {
      if (!source) load();
      const wanted = Math.min(420, Math.max(16, Math.ceil(radius * 2)));
      if (wanted !== size) { size = wanted; measure(); }
      const shift = ((turn / period % 1) + 1) * columns + columns;
      for (let n = 0, o = 0; n < place.length; n++, o += 4) {
        if (!pixels[o + 3]) continue;
        const from = (row[n] * columns + ((place[n] + shift) | 0) % columns) * 4, light = shade[n], blue = edge[n];
        pixels[o] = source[from] * light + rim[0] * blue;
        pixels[o + 1] = source[from + 1] * light + rim[1] * blue;
        pixels[o + 2] = source[from + 2] * light + rim[2] * blue;
      }
      context.putImageData(image, 0, 0);
      target.drawImage(canvas, x - radius, y - radius, radius * 2, radius * 2);
    };
  }
  const WRAP = 116 * Math.PI / 180, SMALL_WRAP = Math.PI / 2;  // how much of the globe one unrolled picture covers
  const mainBall = {texture: () => art.planet, lean: 0.4, tilt: -0.342, period: WRAP, rim: [120, 200, 255], ambient: 0.2};
  const paintMain = makeBall(mainBall);
  const paintCore = makeBall({...mainBall, texture: () => art.cool, tilt: -0.3, rim: [150, 200, 255], ambient: 0.34});
  const paintMoon = {opus: makeBall({texture: () => art.violet, lean: 0.2, tilt: 0.2, period: SMALL_WRAP, rim: [205, 150, 255], ambient: 0.3}),
    sonnet: makeBall({texture: () => art.earth, lean: 0.2, tilt: 0.3, period: SMALL_WRAP, rim: [140, 210, 255], ambient: 0.3})};
  // Every picture fills its canvas; `unit` is one pixel of the design.
  function drawPlanet(entry, context, width, height, orbit) {
    const unit = width / 310, x = 155.5 * unit, y = 95 * unit;
    glow(context, x, y, 95 * unit, [84, 170, 255], 0.3 + 0.08 * Math.sin(entry.time * 1.6));
    const ring = {profile: RINGS.main, x, y: y + 3 * unit, radius: 150 * unit, flat: 0.342, tilt: -0.378};
    ringHalf(context, {...ring, front: false});
    halo(context, x, y, 71 * unit, [96, 184, 255], 0.75);
    paintMain(context, x, y, 71 * unit, -entry.time * 0.22);
    ringHalf(context, {...ring, front: true});
    riders(context, {x, y: y + 3 * unit, rx: 128 * unit, ry: 44 * unit, tilt: -0.378, count: 5, turn: orbit * 0.32, size: 0.95 * unit, color: [255, 236, 200], hidden: 74 * unit});
  }
  function drawMoon(entry, context, width, height) {
    const violet = entry.id === "opus";
    glow(context, width / 2, height / 2, width * 0.5, violet ? [176, 96, 255] : [84, 180, 255], 0.4 + 0.1 * Math.sin(entry.time * 2));
    paintMoon[entry.id](context, width / 2, height / 2, width * 0.37, -entry.time * 0.3);
  }
  const LIGHTS = [[118, 198, 255], [255, 170, 110], [184, 150, 255], [104, 220, 232]];
  const seatLight = {};  // filled with the pictures, so seats 5 to 10 shine in their own tint
  // An icosahedron: the cut gem that turns in the middle of every seat star.
  const GOLD = (1 + Math.sqrt(5)) / 2;
  const GEM = [[-1, GOLD, 0], [1, GOLD, 0], [-1, -GOLD, 0], [1, -GOLD, 0], [0, -1, GOLD], [0, 1, GOLD], [0, -1, -GOLD], [0, 1, -GOLD], [GOLD, 0, -1], [GOLD, 0, 1], [-GOLD, 0, -1], [-GOLD, 0, 1]]
    .map((corner) => corner.map((part) => part / Math.hypot(1, GOLD)));
  const FACETS = [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]];
  function gem(context, x, y, radius, turn, color) {
    const [s, c, ls, lc] = [Math.sin(turn), Math.cos(turn), Math.sin(0.5), Math.cos(0.5)];
    const corners = GEM.map(([a, b, d]) => { const u = a * c + d * s, w = d * c - a * s; return [u, b * lc - w * ls, b * ls + w * lc]; });
    context.lineWidth = radius * 0.035;
    context.lineJoin = "round";
    context.strokeStyle = "rgba(255,255,255,.5)";
    for (const facet of FACETS) {
      const [p, q, r] = facet.map((corner) => corners[corner]);
      const depth = (p[2] + q[2] + r[2]) / 3;
      if (depth <= 0) continue;
      const lit = Math.max(0, -(p[0] + q[0] + r[0]) * 0.2 - (p[1] + q[1] + r[1]) * 0.22 + depth * 0.45);
      context.fillStyle = rgba(color.map((part) => Math.round(Math.min(255, part * (0.62 + 0.6 * lit) + 255 * lit ** 2 * 0.55))), 0.94);
      context.beginPath();
      for (const [u, v] of [p, q, r]) context.lineTo(x + u * radius, y + v * radius);
      context.closePath();
      context.fill();
      context.stroke();
    }
  }
  // One half of a hoop that turns about its own tilted axis, with a light running along it.
  function hoop(context, {x, y, radius, turn, tilt, color, width, front}) {
    const flat = Math.cos(turn), lower = (Math.sin(turn) * flat > 0) === front;
    context.save();
    context.translate(x, y);
    context.rotate(tilt);
    context.strokeStyle = rgba(color, front ? 0.95 : 0.4);
    context.lineWidth = width;
    context.beginPath();
    context.ellipse(0, 0, radius, radius * Math.abs(flat), 0, lower ? 0 : Math.PI, lower ? Math.PI : TAU);
    context.stroke();
    const at = turn * 2.3, u = Math.cos(at) * radius, v = Math.sin(at) * radius * flat;
    if ((Math.sin(at) * Math.sin(turn) > 0) === front) {
      glow(context, u, v, width * 5, color, 0.9);
      context.fillStyle = "#fff";
      context.beginPath();
      context.arc(u, v, width * 1.1, 0, TAU);
      context.fill();
    }
    context.restore();
  }
  // The painted globe sways while everything around and inside it is drawn afresh: rays, two hoops, the gem, waves and embers.
  function drawAstrolabe(entry, context, width, height) {
    const kind = (Number(entry.id) - 1) % 4, light = seatLight[entry.id], pale = light.map((part) => Math.round(part + (255 - part) * 0.55));
    const state = entry.button.dataset.motion, busy = state === "working", time = entry.time + kind * 3.1;
    const unit = width / 156, x = 78 * unit, y = (66 + 1.4 * Math.sin(time * 1.9)) * unit, pulse = 0.5 + 0.5 * Math.sin(time * 2.6);
    glow(context, x, y, 64 * unit, light, 0.24 + 0.16 * pulse + (busy ? 0.2 : 0));
    const hoops = [{radius: 55 * unit, turn: time * 1.25, tilt: 0.55 + kind * 0.4}, {radius: 49 * unit, turn: 1 - time * 1.6, tilt: -0.75 + kind * 0.4}]
      .map((ring) => ({...ring, x, y, color: pale, width: 1.3 * unit}));
    for (const ring of hoops) hoop(context, {...ring, front: false});
    context.save();
    context.translate(x, y);
    context.rotate(0.07 * Math.sin(time * 1.1));
    const breath = 0.95 + 0.02 * pulse;
    context.scale(breath, breath);
    context.drawImage(art[`seat${entry.id}`], -78 * unit, -66 * unit, width, height);
    context.restore();
    context.globalCompositeOperation = "lighter";
    const rays = [8, 12, 10, 8][kind];
    for (let i = 0; i < rays; i++) {
      const angle = time * (kind % 2 ? -0.35 : 0.35) + i * TAU / rays, reach = (52 + 11 * Math.sin(time * 1.7 + i * 2.4)) * unit;
      const beam = context.createLinearGradient(x, y, x + Math.cos(angle) * reach, y + Math.sin(angle) * reach);
      beam.addColorStop(0.15, rgba(pale, busy ? 0.8 : 0.55));
      beam.addColorStop(1, rgba(light, 0));
      context.fillStyle = beam;
      context.beginPath();
      context.moveTo(x + Math.cos(angle - 0.16) * 14 * unit, y + Math.sin(angle - 0.16) * 14 * unit);
      context.lineTo(x + Math.cos(angle) * reach, y + Math.sin(angle) * reach);
      context.lineTo(x + Math.cos(angle + 0.16) * 14 * unit, y + Math.sin(angle + 0.16) * 14 * unit);
      context.fill();
    }
    glow(context, x, y, 30 * unit, light, 0.4 + 0.35 * pulse);
    // Waves leave the gem; a working seat sends more of them.
    for (let i = 0, waves = busy ? 3 : 1; i < waves; i++) {
      const grown = (time * 0.45 + i / waves) % 1;
      context.strokeStyle = rgba(pale, 0.7 * (1 - grown) ** 1.5);
      context.lineWidth = 1.6 * unit * (1 - grown);
      context.beginPath();
      context.arc(x, y, (16 + 44 * grown) * unit, 0, TAU);
      context.stroke();
    }
    for (let i = 0, embers = busy ? 16 : 8; i < embers; i++) {
      const way = (time * 0.32 + i * 0.618) % 1, angle = i * 2.4 + way * 1.5, far = (20 + 42 * way) * unit;
      context.fillStyle = rgba(pale, Math.sin(way * Math.PI) * 0.95);
      context.beginPath();
      context.arc(x + Math.cos(angle) * far, y + Math.sin(angle) * far, (0.7 + (i % 3) * 0.3) * unit, 0, TAU);
      context.fill();
    }
    context.globalCompositeOperation = "source-over";
    gem(context, x, y, 15 * (0.96 + 0.07 * pulse) * unit, time * 1.5, light);
    for (const ring of hoops) hoop(context, {...ring, front: true});
    riders(context, {x, y, rx: 64 * unit, ry: 23 * unit, tilt: 0, count: busy ? 6 : 3, turn: time * 0.9, size: 1.1 * unit, color: light, hidden: 40 * unit});
  }

  function initialize() {
    const sky = document.getElementById("space");
    let coreTime = 0, coreLast = 0, coreFrame = 0;
    const drawCore = () => {
      const core = document.getElementById("loop-core"), context = core?.getContext("2d");
      if (!context || !art.cool) return;
      const unit = core.width / 172, x = 84 * unit, y = 56 * unit;
      context.clearRect(0, 0, core.width, core.height);
      glow(context, x, y, 54 * unit, [120, 170, 255], 0.34);
      const orbits = [[60, 22, 0.72], [62, 18, -1.12]], ring = {profile: RINGS.core, x: x + unit, y, radius: 85 * unit, flat: 0.25, tilt: -0.3};
      const thin = (front) => {
        for (const [rx, ry, tilt] of orbits) {
          context.strokeStyle = `rgba(190,215,255,${front ? 0.32 : 0.6})`;
          context.lineWidth = 0.8 * unit;
          context.beginPath();
          context.ellipse(x, y, rx * 0.92 * unit, ry * unit, tilt, front ? 0 : Math.PI, front ? Math.PI : TAU);
          context.stroke();
        }
      };
      thin(false);
      ringHalf(context, {...ring, front: false});
      halo(context, x, y, 39.5 * unit, [150, 190, 255], 0.6);
      paintCore(context, x, y, 39.5 * unit, -coreTime * 0.12);
      thin(true);
      ringHalf(context, {...ring, front: true});
    };
    const turnCore = (now) => {
      coreFrame = 0;
      if (document.hidden || !document.getElementById("loop-core")?.getClientRects().length) return;
      if (now - coreLast >= FRAME_MS) {
        coreTime += Math.min(0.25, (now - coreLast) / 1000);
        coreLast = now;
        drawCore();
      }
      coreFrame = requestAnimationFrame(turnCore);
    };
    // The loop is usually hidden; a slow check starts its ball again when it comes back.
    setInterval(() => { if (!coreFrame && art.cool) coreFrame = requestAnimationFrame(turnCore); }, 500);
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
      if (!width || !height || !art.planet || context.isContextLost?.()) return;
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

    function tick(now) {
      frame = 0;
      if (document.hidden) return;
      const selection = entries.find(({id}) => id === view.target);
      const visible = entries.filter((entry) =>
        (entry.inView || detailInView && entry === selection) && entry.canvas.clientWidth && entry.canvas.clientHeight);
      if (!visible.some(({id}) => id === "main")) orbitFrame = null;
      if (!visible.length) return;
      if (now - lastFrame < FRAME_MS && visible.every((entry) => entry.canvas.dataset.rendered)) {
        if (!timer) timer = window.setTimeout(() => { timer = 0; requestFrame(); }, FRAME_MS - (now - lastFrame));
        return;
      }
      lastFrame = now;
      const started = performance.now();
      // Always update the focused model first. The others keep their turn under load.
      const due = visible.filter((entry) => entry.revision !== revision || now - entry.last >= FRAME_MS)
        .sort((a, b) => (a.last - (a.id === view.target ? 12 : 0)) - (b.last - (b.id === view.target ? 12 : 0)));
      for (const entry of due) {
        const elapsed = Math.min(0.25, (now - entry.last) / 1000);
        if (Number.isFinite(entry.last)) {
          entry.time += elapsed * (SPEED[entry.button.dataset.motion] || WAITING) * (entry.id === view.target ? 1.12 : 1);
        }
        if (entry.id === "main") {
          if (orbitFrame !== null) orbitTime += (now - orbitFrame) / 1000;
          orbitFrame = now;
        }
        render(entry);
        entry.last = now;
        entry.revision = revision;
        if (entry === selection) renderDetail(entry);
        if (performance.now() - started > 20) break;
      }
      if (!timer) timer = window.setTimeout(() => { timer = 0; requestFrame(); }, Math.max(0, FRAME_MS - (performance.now() - now)));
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
