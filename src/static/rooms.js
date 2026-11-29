// All rooms page: polls /api/rooms and redraws one card for each room, alarm order first.
"use strict";
const grid = document.getElementById("room-grid");
const FACTS = [["Temperature", "temp_text"], ["Humidity", "humidity_text"], ["Dust", "dust_text"], ["Occupancy", "occupancy_text"]];
const ONLINE_FOOT = {off: "Online access: off", starting: "Online access: starting", active: "Online: link active", failed: "Online access failed"};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}
function drawCard(room) {
  const card = element("a", "card room-card");
  card.href = room.url;
  card.dataset.tone = room.tone;
  card.dataset.roomId = room.id;
  const head = element("span", "room-head");
  head.append(element("span", "room-name", room.name));
  if (room.simulated) {
    const mark = element("span", "chip", "SIMULATED");
    mark.dataset.tone = "amber";
    head.append(mark);
  }
  const state = element("span", "chip room-state", room.state);
  state.dataset.tone = room.tone === "calm" ? "green" : room.tone;
  const facts = element("dl", "room-facts");
  for (const [label, key] of FACTS) {
    const row = element("div");
    row.append(element("dt", null, label), element("dd", null, room[key]));
    facts.append(row);
  }
  card.append(head, state, facts);
  return card;
}
let timer = null;
async function refresh() {
  clearTimeout(timer);
  let seconds = 5;
  try {
    const response = await fetch("/api/rooms", {cache: "no-store"});
    if (response.status === 401) {
      const notice = document.getElementById("signed-out");
      if (notice) notice.hidden = false;
      document.getElementById("rooms-note").textContent = "Signed out · sign in again";
      return;
    }
    if (!response.ok) throw new Error("Room data unavailable");
    const shown = document.getElementById("signed-out");
    if (shown) shown.hidden = true;
    const data = await response.json();
    seconds = data.timing.dashboard_refresh_s || seconds;
    if (data.rooms.length) grid.replaceChildren(...data.rooms.map(drawCard));
    const foot = document.getElementById("online-foot");
    if (foot && data.online) foot.textContent = ONLINE_FOOT[data.online.state] || ONLINE_FOOT.off;
    document.getElementById("rooms-note").textContent = "Rooms with alerts come first.";
  } catch (error) {
    document.getElementById("rooms-note").textContent = "Room data is not arriving. The cards may be old.";
  }
  timer = setTimeout(refresh, seconds * 1000);
}
refresh();
