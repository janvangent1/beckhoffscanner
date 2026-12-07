"use strict";

const TRACE_WINDOW_MS = 10000;

const state = {
  mode: "direct",
  preview: false,
  selected: null,
  slaves: [],
  signature: "",
  editing: false,
  nics: [],
  packetDriver: false,
  plot: false,
  traces: {},
  recording: false,
  log: [],
  checks: loadChecks(),
  modules: null,
  moduleOrder: "",
  moduleToken: 0,
  channelKeys: {},
  keySignature: "",
  watched: null,
};

const errorBox = document.getElementById("error");
const banner = document.getElementById("banner");
const slaveBody = document.getElementById("slaves");
const emptyNote = document.getElementById("empty");
const channelList = document.getElementById("channel-list");
const channelNote = document.getElementById("channel-note");
const channelTitle = document.getElementById("channel-title");

document.getElementById("tab-ads").addEventListener("click", () => setMode("ads"));
document.getElementById("tab-direct").addEventListener("click", () => setMode("direct"));
document.getElementById("tab-map").addEventListener("click", () => showMap());
document.getElementById("tab-modules").addEventListener("click", () => showCatalog());
document.getElementById("module-search").addEventListener("input", renderCatalog);
document.getElementById("module-housing").addEventListener("change", renderCatalog);
document.getElementById("module-group").addEventListener("change", renderCatalog);
document.getElementById("ads-connect").addEventListener("click", () => connectAds().catch(showError));
document.getElementById("ads-disconnect").addEventListener("click", () => post("/api/ads/disconnect").then(applyStatus).catch(showError));
document.getElementById("preview").addEventListener("click", () => togglePreview().catch(showError));
document.getElementById("adapters-refresh").addEventListener("click", () => loadAdapters().catch(showError));
document.getElementById("direct-scan").addEventListener("click", () => scanDirect().catch(showError));
document.getElementById("direct-start").addEventListener("click", () => startDirect().catch(showError));
document.getElementById("direct-stop").addEventListener("click", () => post("/api/direct/stop").then(applyStatus).catch(showError));
document.getElementById("adapter").addEventListener("change", () => onAdapterChanged().catch(showError));
document.getElementById("nic-static").addEventListener("click", () => setNicAddress(false).catch(showError));
document.getElementById("nic-dhcp").addEventListener("click", () => setNicAddress(true).catch(showError));
document.getElementById("nic-driver").addEventListener("click", () => installPacketDriver().catch(showError));
document.getElementById("nic-details").addEventListener("toggle", () => updateNicLayout());
document.getElementById("direct-arm").addEventListener("click", () => armDirect().catch(showError));
document.getElementById("live-plot").addEventListener("click", () => toggleLivePlot());
document.getElementById("record-log").addEventListener("click", () => toggleRecord());
document.getElementById("download-log").addEventListener("click", () => downloadLog());
document.getElementById("print-check").addEventListener("click", () => printChecklist().catch(showError));

channelList.addEventListener("focusin", (event) => {
  if (event.target instanceof HTMLInputElement && event.target.type === "range") {
    state.editing = true;
  }
});
channelList.addEventListener("focusout", () => {
  state.editing = false;
});

loadSettings().catch(showError);
refreshStatus().catch(showError);
loadAdapters().catch(() => {});
setInterval(() => refreshStatus().catch(showError), 1000);
setInterval(() => refreshSlaves().catch(showError), 1000);
setInterval(() => refreshChannels().catch(showError), 250);

function selectTab(activeId) {
  for (const id of ["tab-direct", "tab-ads", "tab-map", "tab-modules"]) {
    const tab = document.getElementById(id);
    const on = id === activeId;
    tab.classList.toggle("active", on);
    tab.setAttribute("aria-selected", on ? "true" : "false");
  }
}

function showMap() {
  document.getElementById("panel-ads").hidden = true;
  document.getElementById("panel-direct").hidden = true;
  document.getElementById("panel-map").hidden = false;
  document.getElementById("panel-modules").hidden = true;
  document.getElementById("workspace").hidden = false;
  selectTab("tab-map");
  renderMap();
}

function showCatalog() {
  document.getElementById("panel-ads").hidden = true;
  document.getElementById("panel-direct").hidden = true;
  document.getElementById("panel-map").hidden = true;
  document.getElementById("panel-modules").hidden = false;
  document.getElementById("workspace").hidden = true;
  selectTab("tab-modules");
  loadCatalog().catch(showError);
}

async function loadCatalog() {
  if (state.modules) {
    renderCatalog();
    return;
  }
  const response = await fetch("/static/module_catalog.json", { headers: { Accept: "application/json" } });
  if (!response.ok) {
    throw new Error("The module list could not be loaded.");
  }
  state.modules = await response.json();
  const groups = [...new Set(state.modules.map((item) => item.group || item.section).filter(Boolean))].sort();
  const select = document.getElementById("module-group");
  for (const group of groups) {
    const option = document.createElement("option");
    option.value = group;
    option.textContent = group;
    select.appendChild(option);
  }
  renderCatalog();
}

function renderCatalog() {
  const body = document.getElementById("module-rows");
  const count = document.getElementById("module-count");
  if (!body || !state.modules) {
    return;
  }
  const query = document.getElementById("module-search").value.trim().toLowerCase();
  const housing = document.getElementById("module-housing").value;
  const group = document.getElementById("module-group").value;
  const shown = state.modules.filter((item) => {
    const functionName = item.group || item.section || "";
    if (housing && item.housing !== housing) {
      return false;
    }
    if (group && functionName !== group) {
      return false;
    }
    if (!query) {
      return true;
    }
    const haystack = [item.order, functionName, item.signal, item.detail, item.section, item.note, item.housing]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });
  body.replaceChildren();
  for (const item of shown) {
    const row = document.createElement("tr");
    row.dataset.order = item.order;
    if (item.order === state.moduleOrder) {
      row.classList.add("selected");
    }
    const photo = document.createElement("td");
    photo.className = "photo";
    photo.appendChild(modulePhoto(item.order, "catalog-photo"));
    row.appendChild(photo);
    appendCell(row, item.order);
    appendCell(row, item.group || item.section || "");
    const signal = document.createElement("td");
    signal.className = "signal";
    signal.textContent = item.signal || "";
    row.appendChild(signal);
    const detail = document.createElement("td");
    detail.className = "detail";
    detail.textContent = item.detail || item.note || "";
    row.appendChild(detail);
    row.addEventListener("click", () => {
      showModule(item).catch(showError);
    });
    body.appendChild(row);
  }
  count.textContent = `${shown.length} of ${state.modules.length} modules`;
}

function modulePhotoUrls(order) {
  // Same sequence as photo_urls() in module_media.py.
  const match = /^([A-Za-z]{1,4})(\d{4})(?:-([0-9A-Za-z]+))?$/.exec(order);
  const names = [];
  const add = (name) => {
    if (name && !names.includes(name)) {
      names.push(name);
    }
  };
  if (match) {
    const family = match[1].toUpperCase();
    const number = match[2];
    const suffix = match[3];
    const base = `${family.toLowerCase()}${number}`;
    const exact = suffix ? `${base}-${suffix.toLowerCase()}` : base;
    if (family === "EL" || family === "ES") {
      add(`el${number}_es${number}`);
    }
    add(exact);
    add(`${exact}_pv`);
    if (suffix) {
      add(base);
      add(`${base}_pv`);
    } else {
      add(`${base}-0000`);
    }
    if ((family === "EP" || family === "EPP") && suffix) {
      add(`ep${number}-${suffix.toLowerCase()}`);
      add(`epp${number}-${suffix.toLowerCase()}`);
      add(`ep${number}-${suffix.toLowerCase()}_pv`);
      add(`epp${number}-${suffix.toLowerCase()}_pv`);
    }
    if (family === "EL" || family === "ES") {
      const other = Number(number) + 100;
      if (other <= 9999) {
        const low = Math.min(Number(number), other);
        const high = Math.max(Number(number), other);
        add(`el${low}_el${high}`);
      }
    }
    if (String(order).toUpperCase() === "EL9012") {
      add("el9011");
    }
  } else if (order) {
    add(String(order).toLowerCase());
  }
  return names.map((name) => `https://multimedia.beckhoff.com/media/${name}__web_preview.png`);
}

function modulePhoto(order, className, onMiss) {
  const img = document.createElement("img");
  img.className = className ? `${className} pending` : "pending";
  img.alt = "";
  img.referrerPolicy = "no-referrer";
  img.loading = "lazy";
  const urls = modulePhotoUrls(order);
  let index = 0;
  let finished = false;
  img.addEventListener("load", () => {
    if (finished) {
      return;
    }
    img.alt = `${order} photo`;
    img.classList.remove("pending");
  });
  img.addEventListener("error", () => {
    if (finished) {
      return;
    }
    index += 1;
    if (index < urls.length) {
      img.src = urls[index];
      return;
    }
    finished = true;
    img.classList.remove("pending");
    img.classList.add("missing");
    if (onMiss) {
      onMiss();
    }
  });
  if (urls.length) {
    img.src = urls[0];
  }
  return img;
}

async function showModule(item) {
  state.moduleOrder = item.order;
  for (const row of document.querySelectorAll("#module-rows tr")) {
    row.classList.toggle("selected", row.dataset.order === item.order);
  }
  const panel = document.getElementById("module-detail");
  const photo = document.getElementById("module-photo");
  const missing = document.getElementById("module-photo-missing");
  const figures = document.getElementById("module-figures");
  const points = document.getElementById("module-points");
  const source = document.getElementById("module-source");
  panel.hidden = false;
  document.getElementById("module-detail-title").textContent = item.order;
  document.getElementById("module-detail-text").textContent = [item.group || item.section, item.signal, item.detail]
    .filter(Boolean)
    .join(" · ");
  missing.hidden = true;
  const nextPhoto = modulePhoto(item.order, "", () => {
    missing.hidden = false;
  });
  nextPhoto.id = "module-photo";
  photo.replaceWith(nextPhoto);
  figures.replaceChildren();
  points.replaceChildren();
  source.replaceChildren();
  document.getElementById("module-schematic-title").hidden = true;
  document.getElementById("module-connection-title").hidden = true;
  const note = document.getElementById("module-detail-note");
  note.textContent = "Loading the electrical schematic from Beckhoff…";
  const token = ++state.moduleToken;
  let sheet;
  try {
    sheet = await api(`/api/modules/${encodeURIComponent(item.order)}/pinout`);
  } catch (error) {
    if (token !== state.moduleToken) {
      return;
    }
    note.textContent = "The electrical schematic could not be loaded.";
    return;
  }
  if (token !== state.moduleToken) {
    return;
  }
  note.textContent = sheet.note || "";
  const diagrams = sheet.figures || [];
  document.getElementById("module-schematic-title").hidden = diagrams.length === 0;
  const overlay = sheet.overlay;
  diagrams.forEach((url, index) => {
    if (index === 0 && overlay && overlay.html && overlay.width && overlay.height) {
      figures.appendChild(schematicStage(item.order, url, overlay));
      return;
    }
    figures.appendChild(schematicImage(item.order, url));
  });
  if (sheet.points && sheet.points.length) {
    document.getElementById("module-connection-title").hidden = false;
    const head = document.createElement("tr");
    for (const label of ["Name", "No.", "Description"]) {
      const cell = document.createElement("th");
      cell.textContent = label;
      head.appendChild(cell);
    }
    const thead = document.createElement("thead");
    thead.appendChild(head);
    const tbody = document.createElement("tbody");
    for (const point of sheet.points) {
      const row = document.createElement("tr");
      appendCell(row, point.name || "");
      appendCell(row, point.number || "");
      appendCell(row, point.description || "");
      tbody.appendChild(row);
    }
    points.append(thead, tbody);
  }
  if (sheet.source) {
    const link = document.createElement("a");
    link.href = sheet.source;
    link.target = "_blank";
    link.rel = "noreferrer";
    link.textContent = sheet.title || "Beckhoff connection page";
    source.append("Beckhoff: ", link);
  }
}

function renderMap() {
  const map = document.getElementById("map");
  const empty = document.getElementById("map-empty");
  if (!map || !empty) {
    return;
  }
  map.replaceChildren();
  empty.hidden = state.slaves.length > 0;
  if (!state.slaves.length) {
    return;
  }
  const nodes = [
    {
      kind: "master",
      title: state.mode === "ads" && !state.preview ? "CX" : "This PC",
      subtitle: "master",
      position: null,
    },
  ];
  for (const slave of state.slaves) {
    const kind = mapKind(slave);
    const sameName = !slave.name || slave.name === slave.type;
    nodes.push({
      kind,
      title: slave.type || slave.name || "Slave",
      subtitle: slave.group
        || (kind === "coupler" && sameName
          ? "coupler"
          : kind === "safety" && sameName
            ? "safety"
            : (slave.name || "")),
      detail: [slave.state, slave.link].filter(Boolean).join(" · "),
      position: slave.position,
      done: moduleChecked(slave.position),
    });
  }
  const perRow = cardsPerRow(map.clientWidth, nodes.length);
  const slot = `calc((100% - ${(perRow - 1) * 28}px) / ${perRow})`;
  for (let start = 0; start < nodes.length; start += perRow) {
    const rowIndex = start / perRow;
    const chunk = nodes.slice(start, start + perRow);
    const display = rowIndex % 2 === 1 ? chunk.slice().reverse() : chunk;
    const continues = start + perRow < nodes.length;
    const line = document.createElement("div");
    // A short last row has no drop of its own. An even row is read left to
    // right, so that last module stays on the left, where the row above
    // handed the cable down. drop-right would pin it to the far end.
    line.className = "map-line";
    if (continues) {
      line.classList.add(rowIndex % 2 === 1 ? "drop-left" : "drop-right");
    }
    const row = document.createElement("div");
    row.className = "map-row";
    if (rowIndex % 2 === 1) {
      row.style.justifyContent = "flex-end";
    }
    display.forEach((node, index) => {
      if (index > 0) {
        const link = document.createElement("div");
        link.className = "map-link";
        row.appendChild(link);
      }
      const card = mapNode(node);
      card.style.flex = `0 0 ${slot}`;
      card.style.width = slot;
      row.appendChild(card);
    });
    line.appendChild(row);
    if (continues) {
      const down = document.createElement("div");
      down.className = "map-down";
      line.appendChild(down);
    }
    map.appendChild(line);
  }
}

function schematicImage(order, url) {
  const diagram = document.createElement("img");
  diagram.src = url;
  diagram.alt = `${order} electrical schematic`;
  diagram.referrerPolicy = "no-referrer";
  return diagram;
}

function schematicStage(order, url, overlay) {
  const stage = document.createElement("div");
  stage.className = "schematic";
  stage.dataset.width = String(overlay.width);
  const diagram = schematicImage(order, url);
  const marks = document.createElement("div");
  marks.className = "schematic-marks";
  marks.style.width = `${overlay.width}px`;
  marks.style.height = `${overlay.height}px`;
  marks.innerHTML = overlay.html;
  stage.append(diagram, marks);
  diagram.addEventListener("load", () => fitSchematic(stage));
  return stage;
}

function fitSchematic(stage) {
  const diagram = stage.querySelector("img");
  const marks = stage.querySelector(".schematic-marks");
  const width = Number(stage.dataset.width);
  if (!diagram || !marks || !width || !diagram.clientWidth) {
    return;
  }
  marks.style.transform = `scale(${diagram.clientWidth / width})`;
}

function fitSchematics() {
  for (const stage of document.querySelectorAll(".schematic")) {
    fitSchematic(stage);
  }
}

function cardsPerRow(width, count) {
  const minCard = 128;
  const link = 28;
  if (!width || count <= 1) {
    return Math.max(1, count);
  }
  const fit = Math.floor((width + link) / (minCard + link));
  return Math.max(1, Math.min(count, fit));
}

window.addEventListener("resize", () => {
  fitSchematics();
  const panel = document.getElementById("panel-map");
  if (panel && !panel.hidden) {
    renderMap();
  }
});

function isSafety(slave) {
  const match = String(slave.type || "").match(/(\d{4})/);
  if (!match) {
    return false;
  }
  const number = Number(match[1]);
  return (number >= 1900 && number <= 1999)
    || (number >= 2900 && number <= 2999)
    || (number >= 6900 && number <= 6999);
}

function mapKind(slave) {
  const type = String(slave.type || "");
  if (isSafety(slave)) {
    return "safety";
  }
  if (type.startsWith("EK")) {
    return "coupler";
  }
  if (type.startsWith("CU") || /1122|1110|junction/i.test(`${type} ${slave.name || ""}`)) {
    return "junction";
  }
  return "terminal";
}

function mapNode(node) {
  const card = document.createElement("button");
  card.type = "button";
  card.className = `map-node ${node.kind}`;
  if (node.done) {
    card.classList.add("done");
  }
  if (node.position !== null && node.position === state.selected) {
    card.classList.add("selected");
  }
  const title = document.createElement("strong");
  title.textContent = node.title;
  const subtitle = document.createElement("span");
  subtitle.textContent = node.subtitle;
  card.append(title, subtitle);
  if (node.detail) {
    const detail = document.createElement("span");
    detail.textContent = node.detail;
    card.appendChild(detail);
  }
  if (node.position !== null) {
    card.addEventListener("click", () => {
      state.selected = node.position;
      state.signature = "";
      state.traces = {};
      renderSlaves();
      refreshChannels().catch(showError);
    });
  }
  return card;
}

function setMode(mode) {
  if (state.preview && mode !== "ads") {
    state.preview = false;
    api("/api/preview/stop", { method: "POST" }).catch(() => {});
    document.getElementById("preview").textContent = "Preview sample";
  }
  state.mode = mode;
  state.selected = null;
  state.signature = "";
  document.getElementById("panel-ads").hidden = mode !== "ads";
  document.getElementById("panel-direct").hidden = mode !== "direct";
  document.getElementById("panel-map").hidden = true;
  document.getElementById("panel-modules").hidden = true;
  document.getElementById("workspace").hidden = false;
  selectTab(mode === "ads" ? "tab-ads" : "tab-direct");
  document.getElementById("export-xlsx").href = `/api/export.xlsx?mode=${mode}`;
  document.getElementById("export-csv").href = `/api/export.csv?mode=${mode}`;
  clearChannels();
  if (mode === "direct") {
    loadAdapters().catch(showError);
  }
  refreshSlaves().catch(showError);
}

async function loadSettings() {
  const settings = await api("/api/settings");
  document.getElementById("ip").value = settings.ip || "";
  document.getElementById("route-net-id").value = settings.route_net_id || "";
  document.getElementById("master-net-id").value = settings.master_net_id || "";
  document.getElementById("io-port").value = settings.io_port || "";
  state.savedAdapter = settings.adapter || "";
}

async function connectAds() {
  if (state.preview) {
    await stopPreview();
  }
  clearError();
  const ioText = document.getElementById("io-port").value.trim();
  const body = {
    ip: document.getElementById("ip").value.trim(),
    route_net_id: document.getElementById("route-net-id").value.trim(),
    master_net_id: document.getElementById("master-net-id").value.trim(),
    io_port: ioText === "" ? null : Number(ioText),
  };
  if (body.io_port !== null && !Number.isInteger(body.io_port)) {
    showError(new Error("The I/O ADS port must be a whole number."));
    return;
  }
  const status = await api("/api/ads/connect", { method: "POST", body: JSON.stringify(body) });
  applyStatus({ ads: status, direct: state.directStatus || {} });
  await refreshSlaves();
}

async function loadAdapters() {
  const settings = await api("/api/settings");
  const saved = settings.adapter || "";
  const payload = await api("/api/nics");
  state.nics = payload.adapters || [];
  state.packetDriver = Boolean(payload.packet_driver);
  showPacketDriverButton();
  const note = document.getElementById("nic-note");
  if (payload.warning && !note.textContent) {
    note.textContent = payload.warning;
  }
  const select = document.getElementById("adapter");
  const previous = select.value;
  select.replaceChildren();
  state.nics.forEach((adapter, index) => {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = adapter.label;
    select.appendChild(option);
  });
  let pick = "";
  state.nics.forEach((adapter, index) => {
    if (saved && adapter.npf_name === saved) {
      pick = String(index);
    }
  });
  if (!pick && previous && state.nics[Number(previous)]) {
    pick = previous;
  }
  state.savedAdapter = saved;
  if (pick) {
    select.value = pick;
  }
  if (select.options.length === 0) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No adapters found";
    select.appendChild(option);
  }
  fillNicAddress();
}

function showPacketDriverButton() {
  const button = document.getElementById("nic-driver");
  const missing = !state.packetDriver;
  button.hidden = !missing;
  button.classList.toggle("needed", missing);
}

function selectedNic() {
  const raw = document.getElementById("adapter").value;
  if (raw === "") {
    return null;
  }
  return state.nics[Number(raw)] || null;
}

function fillNicAddress() {
  const nic = selectedNic();
  document.getElementById("nic-ip").value = nic && nic.ipv4 ? nic.ipv4 : "";
}

async function onAdapterChanged() {
  fillNicAddress();
  const nic = selectedNic();
  if (!nic || !nic.npf_name) {
    return;
  }
  state.savedAdapter = nic.npf_name;
  await api("/api/settings/adapter", {
    method: "POST",
    body: JSON.stringify({ adapter: nic.npf_name }),
  });
}

async function scanDirect() {
  clearError();
  const nic = selectedNic();
  if (!nic || !nic.npf_name) {
    throw new Error("Choose the wired adapter that is plugged into the coupler.");
  }
  const status = await api("/api/direct/scan", {
    method: "POST",
    body: JSON.stringify({ adapter: nic.npf_name }),
  });
  applyStatus({ ads: state.adsStatus || {}, direct: status });
  await refreshSlaves();
}

async function startDirect() {
  clearError();
  const status = await api("/api/direct/start", { method: "POST" });
  applyStatus({ ads: state.adsStatus || {}, direct: status });
  await refreshSlaves();
}

async function setNicAddress(dhcp) {
  clearError();
  const nic = selectedNic();
  if (!nic || !nic.windows_name) {
    throw new Error("Select an adapter whose Windows name is known.");
  }
  const ip = document.getElementById("nic-ip").value.trim();
  const mask = document.getElementById("nic-mask").value.trim();
  const gateway = document.getElementById("nic-gateway").value.trim();
  const office = /wi-?fi|wireless|vpn/i.test(`${nic.windows_name} ${nic.description}`);
  if (dhcp) {
    if (!window.confirm(`Set ${nic.windows_name} back to automatic (DHCP)?`)) {
      return;
    }
  } else if (!window.confirm(
    `Set ${nic.windows_name} to ${ip}?`
    + (office ? " If this is the office network or Wi-Fi, that connection drops until you choose Use automatic (DHCP)." : "")
  )) {
    return;
  }
  const note = document.getElementById("nic-note");
  note.textContent = "Trying this change with the current account. Windows asks for an administrator only if that account cannot change the adapter.";
  const result = await api("/api/nics/address", {
    method: "POST",
    body: JSON.stringify({ name: nic.windows_name, dhcp, ip, mask, gateway }),
  });
  note.textContent = result.message || "The adapter address was updated.";
  await loadAdapters();
}

async function installPacketDriver() {
  clearError();
  const note = document.getElementById("nic-note");
  note.textContent = "Downloading the Npcap installer from npcap.com. Leave WinPcap-compatible mode selected. Windows asks for an administrator if this account cannot install a driver.";
  const result = await api("/api/nics/driver", { method: "POST" });
  note.textContent = result.message || "The packet driver is installed.";
  state.packetDriver = true;
  await loadAdapters();
}

async function armDirect() {
  const arm = document.getElementById("direct-arm");
  const status = await api("/api/direct/arm", {
    method: "POST",
    body: JSON.stringify({ armed: arm.getAttribute("aria-pressed") !== "true" }),
  });
  applyStatus({ ads: state.adsStatus || {}, direct: status });
}

async function togglePreview() {
  if (state.preview) {
    await stopPreview();
  } else {
    await api("/api/preview/start", { method: "POST" });
    state.preview = true;
    state.mode = "ads";
    state.selected = null;
    state.signature = "";
    document.getElementById("panel-ads").hidden = false;
    document.getElementById("panel-direct").hidden = true;
    document.getElementById("panel-map").hidden = true;
    selectTab("tab-ads");
    document.getElementById("preview").textContent = "Hide sample";
  }
  await refreshStatus();
  await refreshSlaves();
}

async function stopPreview() {
  state.preview = false;
  state.selected = null;
  state.signature = "";
  document.getElementById("preview").textContent = "Preview sample";
  await api("/api/preview/stop", { method: "POST" });
}

async function refreshStatus() {
  const status = await api("/api/status");
  if (state.preview) {
    status.ads = await api("/api/preview/status");
  }
  applyStatus(status);
}

function applyStatus(status) {
  state.adsStatus = status.ads || state.adsStatus;
  state.directStatus = status.direct || state.directStatus;
  const ads = state.adsStatus || {};
  const direct = state.directStatus || {};
  const freeRun = ads.free_run === true ? "yes" : ads.free_run === false ? "no" : "unknown";
  const adsParts = [];
  if (ads.preview) {
    adsParts.push("Sample preview. No hardware is connected.");
    adsParts.push(`${ads.slave_count || 0} example terminals`);
  } else if (ads.connected) {
    adsParts.push(`Connected, TwinCAT ${ads.twincat_state || "unknown"}`);
    adsParts.push(`Free Run ${freeRun}`);
    adsParts.push(`${ads.slave_count || 0} slaves`);
  } else {
    adsParts.push("Not connected");
  }
  if (ads.values_note) {
    adsParts.push(ads.values_note);
  }
  if (ads.write_block_reason && ads.connected) {
    adsParts.push(ads.write_block_reason);
  }
  if (ads.error) {
    adsParts.push(ads.error);
  }
  document.getElementById("ads-status").textContent = adsParts.join(" · ");

  const directParts = [];
  if (direct.library_error) {
    directParts.push(direct.library_error);
  }
  directParts.push(direct.phase === "running" ? "I/O check running" : direct.phase === "scanned" ? "Scanned, not in OP yet" : "Idle");
  if (direct.slave_count) {
    directParts.push(`${direct.slave_count} slaves`);
  }
  if (direct.wkc_note) {
    directParts.push(direct.wkc_note);
  }
  if (direct.error) {
    directParts.push(direct.error);
  }
  document.getElementById("direct-status").textContent = directParts.join(" · ");
  updateDirectButtons();
  updateNicLayout();
  updateBanner();
}

function updateNicLayout() {
  const direct = state.directStatus || {};
  const connected = direct.phase === "scanned" || direct.phase === "running";
  const details = document.getElementById("nic-details");
  if (!details) {
    return;
  }
  if (connected && !state.nicWasConnected) {
    details.open = false;
  } else if (!connected && state.nicWasConnected) {
    details.open = true;
  }
  state.nicWasConnected = connected;
  const summary = document.getElementById("nic-summary");
  const ip = document.getElementById("nic-ip").value.trim();
  const mask = document.getElementById("nic-mask").value.trim();
  if (!details.open && ip) {
    summary.textContent = mask ? `${ip} · ${mask}` : ip;
  } else {
    summary.textContent = "IP address";
  }
}

function updateDirectButtons() {
  const direct = state.directStatus || {};
  document.getElementById("direct-start").disabled = direct.phase !== "scanned";
  const arm = document.getElementById("direct-arm");
  const armed = direct.phase === "running" && Boolean(direct.armed);
  arm.disabled = direct.phase !== "running";
  arm.classList.toggle("armed", armed);
  arm.setAttribute("aria-pressed", armed ? "true" : "false");
  arm.textContent = armed ? "Outputs armed" : "Arm outputs";
}

function updateBanner() {
  const ads = state.adsStatus || {};
  const direct = state.directStatus || {};
  let text = "";
  banner.classList.toggle("sample", state.preview);
  if (state.preview) {
    text = "Sample data only. A 0/1 button or the slider changes this preview, not a machine.";
  } else if (state.mode === "direct" && direct.armed) {
    text = "Outputs are armed. Changes on this page energize the terminals.";
  } else if (state.mode === "direct" && direct.phase === "running") {
    text = "I/O check is running. Outputs are held at 0 until Arm outputs is on.";
  } else if (state.mode === "ads" && ads.writes_open) {
    text = "Free Run is active. Output writes are enabled.";
  }
  banner.hidden = text === "";
  banner.textContent = text;
}

async function refreshSlaves() {
  if (state.preview) {
    const payload = await api("/api/preview/slaves");
    state.slaves = payload.slaves || [];
    if (!state.slaves.some((slave) => slave.position === state.selected)) {
      state.selected = null;
      clearChannels();
    }
    renderSlaves();
    rememberChannelKeys().catch(() => {});
    return;
  }
  const active = state.mode === "ads"
    ? state.adsStatus && state.adsStatus.connected
    : state.directStatus && state.directStatus.phase !== "idle";
  if (!active) {
    state.slaves = [];
    state.selected = null;
    renderSlaves();
    clearChannels();
    return;
  }
  const payload = await api(state.mode === "ads" ? "/api/ads/slaves" : "/api/direct/slaves");
  state.slaves = payload.slaves || [];
  if (!state.slaves.some((slave) => slave.position === state.selected)) {
    state.selected = null;
    clearChannels();
  }
  renderSlaves();
  rememberChannelKeys().catch(() => {});
}

function renderSlaves() {
  slaveBody.replaceChildren();
  emptyNote.hidden = state.slaves.length > 0;
  for (const slave of state.slaves) {
    const row = document.createElement("tr");
    const tone = displayClass(slave);
    if (tone === "bad") {
      row.classList.add("bad");
    } else if (moduleChecked(slave.position)) {
      row.classList.add("done");
    } else if (isSafety(slave)) {
      row.classList.add("safety");
    } else if (tone) {
      row.classList.add(tone);
    }
    if (slave.position === state.selected) {
      row.classList.add("selected");
    }
    row.addEventListener("click", () => {
      state.selected = slave.position;
      state.signature = "";
      state.traces = {};
      renderSlaves();
      refreshChannels().catch(showError);
    });
    appendCell(row, slave.position);
    appendCell(row, slave.address);
    appendCell(row, slave.name);
    appendCell(row, slave.type);
    appendCell(row, slave.group || "");
    appendCell(row, slave.serial);
    const stateCell = document.createElement("td");
    stateCell.textContent = slave.state;
    if (slave.state === "OP") {
      stateCell.classList.add("state-op");
    }
    row.appendChild(stateCell);
    appendCell(row, slave.link);
    slaveBody.appendChild(row);
  }
  renderMap();
}

function appendCell(row, value) {
  const cell = document.createElement("td");
  cell.textContent = value === undefined || value === null ? "" : String(value);
  row.appendChild(cell);
}

async function refreshChannels() {
  if (state.selected === null || state.editing) {
    return;
  }
  renderChannels(await api(channelPath(state.selected)));
}

function renderChannels(payload) {
  channelTitle.textContent = payload.name ? `${payload.name}` : "Channels";
  channelNote.hidden = false;
  const bits = [];
  if (payload.type_name) {
    bits.push(payload.type_name);
  }
  if (payload.note) {
    bits.push(payload.note);
  }
  if (payload.write_block_reason && !(payload.channels || []).some((channel) => channel.enabled)) {
    bits.push(payload.write_block_reason);
  }
  channelNote.textContent = bits.join(" · ") || "No process data.";
  state.watched = {
    position: payload.position,
    name: payload.name || "",
    type: payload.type_name || "",
  };
  state.channelKeys[payload.position] = (payload.channels || []).map((channel) => channel.key);
  const signature = (payload.channels || []).map((channel) => `${channel.key}:${channel.kind}`).join("|")
    + (payload.raw || []).map((chunk) => chunk.direction + chunk.hex).join("|");
  if (signature === state.signature) {
    updateChannelValues(payload.channels || []);
    for (const channel of payload.channels || []) {
      noteSample(channel);
    }
    refreshLogButton();
    return;
  }
  const scrollX = window.scrollX;
  const scrollY = window.scrollY;
  state.signature = signature;
  channelList.replaceChildren();
  for (const channel of payload.channels || []) {
    channelList.appendChild(renderChannel(channel));
    noteSample(channel);
  }
  refreshLogButton();
  for (const chunk of payload.raw || []) {
    const block = document.createElement("div");
    block.className = "channel";
    const label = document.createElement("div");
    label.textContent = `${chunk.direction} raw`;
    const value = document.createElement("div");
    value.className = "raw";
    value.textContent = chunk.hex;
    block.append(label, value);
    channelList.appendChild(block);
  }
  window.scrollTo(scrollX, scrollY);
  requestAnimationFrame(() => window.scrollTo(scrollX, scrollY));
}

function renderChannel(channel) {
  const block = document.createElement("div");
  block.className = "channel";
  block.dataset.key = channel.key;
  const label = document.createElement("div");
  const name = document.createElement("div");
  name.textContent = channel.name;
  const meta = document.createElement("div");
  meta.className = "meta";
  meta.textContent = `${channel.direction} · ${channel.symtype || channel.kind}`;
  label.append(name, meta);

  let control;
  if (channel.kind === "bool" && channel.direction === "input") {
    control = document.createElement("span");
    control.className = "lamp";
    control.classList.toggle("on", Boolean(channel.value));
  } else if (channel.kind === "bool" && channel.direction === "output") {
    control = document.createElement("button");
    control.type = "button";
    control.className = "out-button";
    control.textContent = channel.value ? "1" : "0";
    control.classList.toggle("on", Boolean(channel.value));
    control.disabled = !channel.enabled;
    control.addEventListener("mousedown", (event) => event.preventDefault());
    control.addEventListener("click", () => writeChannel(channel.key, control.textContent !== "1"));
  } else if (channel.kind === "int16" && channel.direction === "output") {
    control = document.createElement("div");
    control.className = "analog";
    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = "-32768";
    slider.max = "32767";
    slider.step = "1";
    slider.value = analogCount(channel.value);
    slider.disabled = !channel.enabled;
    slider.title = "Release the slider to send this count";
    const count = document.createElement("span");
    count.className = "count";
    count.textContent = analogCount(channel.value);
    slider.addEventListener("input", () => {
      count.textContent = slider.value;
    });
    slider.addEventListener("change", () => {
      writeChannel(channel.key, Number(slider.value));
    });
    control.append(slider, count);
  } else {
    control = document.createElement("div");
    control.textContent = channel.value === null || channel.value === undefined ? "—" : String(channel.value);
  }
  control.dataset.role = "value";
  block.append(label, control);
  if (state.plot && traceKind(channel)) {
    const canvas = document.createElement("canvas");
    canvas.className = "trace";
    block.appendChild(canvas);
  }
  block.appendChild(renderCheck(channel));
  return block;
}

function updateChannelValues(channels) {
  for (const channel of channels) {
    const block = channelList.querySelector(`[data-key="${cssEscape(channel.key)}"]`);
    if (!block) {
      state.signature = "";
      return;
    }
    const control = block.querySelector("[data-role=value]");
    if (!control) {
      continue;
    }
    if (channel.kind === "bool" && channel.direction === "input") {
      control.classList.toggle("on", Boolean(channel.value));
    } else if (channel.kind === "bool" && channel.direction === "output") {
      control.textContent = channel.value ? "1" : "0";
      control.classList.toggle("on", Boolean(channel.value));
      control.disabled = !channel.enabled;
    } else if (channel.kind === "int16" && channel.direction === "output") {
      const slider = control.querySelector("input");
      const count = control.querySelector(".count");
      if (!slider) {
        continue;
      }
      slider.disabled = !channel.enabled;
      if (document.activeElement !== slider) {
        const shown = analogCount(channel.value);
        slider.value = shown;
        if (count) {
          count.textContent = shown;
        }
      }
    } else {
      control.textContent = channel.value === null || channel.value === undefined ? "—" : String(channel.value);
    }
  }
}

function channelPath(position) {
  if (state.preview) {
    return `/api/preview/slaves/${position}`;
  }
  return state.mode === "ads" ? `/api/ads/slaves/${position}` : `/api/direct/slaves/${position}`;
}

function loadChecks() {
  try {
    const saved = JSON.parse(localStorage.getItem("ethercat-check-io") || "{}");
    return saved && typeof saved === "object" ? saved : {};
  } catch {
    return {};
  }
}

function ioKey(position, key) {
  return `${position}|${key}`;
}

function renderCheck(channel) {
  const position = state.watched ? state.watched.position : state.selected;
  const saved = state.checks[ioKey(position, channel.key)] || {};
  const row = document.createElement("label");
  row.className = "check-io";
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = Boolean(saved.checked);
  box.addEventListener("change", () => saveCheck(position, channel.key, { checked: box.checked }));
  const word = document.createElement("span");
  word.textContent = "Checked";
  const comment = document.createElement("input");
  comment.type = "text";
  comment.placeholder = "Comment";
  comment.value = saved.comment || "";
  comment.addEventListener("input", () => saveCheck(position, channel.key, { comment: comment.value }));
  row.append(box, word, comment);
  return row;
}

function saveCheck(position, key, patch) {
  const id = ioKey(position, key);
  const current = state.checks[id] || { checked: false, comment: "" };
  state.checks[id] = { ...current, ...patch };
  localStorage.setItem("ethercat-check-io", JSON.stringify(state.checks));
  renderSlaves();
}

function displayClass(slave) {
  // Direct scan stores the requested state. Its acknowledge bit uses the same
  // flag as an error, so a healthy PREOP card was painted red.
  if (
    slave.row_class === "bad"
    && slave.state === "PREOP"
    && slave.error === "error"
    && slave.link === "n/a"
  ) {
    return "";
  }
  return slave.row_class || "";
}

function moduleChecked(position) {
  const keys = state.channelKeys[position];
  if (!keys || !keys.length) {
    return false;
  }
  return keys.every((key) => {
    const saved = state.checks[ioKey(position, key)];
    return Boolean(saved && saved.checked);
  });
}

async function rememberChannelKeys() {
  const signature = channelKeySignature();
  if (!state.slaves.length || signature === state.keySignature) {
    return;
  }
  state.keySignature = signature;
  const found = {};
  await Promise.all(state.slaves.map(async (slave) => {
    try {
      const payload = await api(channelPath(slave.position));
      found[slave.position] = (payload.channels || []).map((channel) => channel.key);
    } catch {
      found[slave.position] = [];
    }
  }));
  if (channelKeySignature() !== signature) {
    return;
  }
  state.channelKeys = found;
  renderSlaves();
}

function channelKeySignature() {
  const phase = state.directStatus ? state.directStatus.phase : "";
  const mode = state.preview ? "preview" : state.mode;
  const slaves = state.slaves.map((slave) => `${slave.position}:${slave.type}`).join(",");
  return `${mode}:${phase}:${slaves}`;
}

function noteSample(channel) {
  recordTrace(channel);
  appendLog(channel);
}

function toggleRecord() {
  state.recording = !state.recording;
  const button = document.getElementById("record-log");
  button.classList.toggle("armed", state.recording);
  button.textContent = state.recording ? "Recording" : "Record";
}

function appendLog(channel) {
  if (!state.recording || !state.watched || !traceKind(channel)) {
    return;
  }
  if (channel.value === null || channel.value === undefined) {
    return;
  }
  const value = channel.kind === "bool" ? (channel.value ? 1 : 0) : channel.value;
  state.log.push({
    time: new Date().toISOString(),
    position: state.watched.position,
    slave: state.watched.name,
    type: state.watched.type,
    channel: channel.name,
    direction: channel.direction,
    kind: channel.kind,
    value,
  });
  if (state.log.length > 200000) {
    state.log.splice(0, state.log.length - 200000);
  }
}

function refreshLogButton() {
  const button = document.getElementById("download-log");
  button.disabled = state.log.length === 0;
  button.textContent = state.log.length ? `Download log (${state.log.length})` : "Download log";
}

function downloadLog() {
  const columns = ["time", "position", "slave", "type", "channel", "direction", "kind", "value"];
  const lines = [columns.join(",")];
  for (const row of state.log) {
    lines.push(columns.map((column) => csvCell(row[column])).join(","));
  }
  const blob = new Blob([`\uFEFF${lines.join("\r\n")}`], { type: "text/csv;charset=utf-8" });
  const link = document.createElement("a");
  const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
  link.href = URL.createObjectURL(blob);
  link.download = `ethercat-log-${stamp}.csv`;
  link.click();
  URL.revokeObjectURL(link.href);
}

function csvCell(value) {
  const text = value === null || value === undefined ? "" : String(value);
  if (/[",\r\n]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

async function printChecklist() {
  if (!state.slaves.length) {
    throw new Error("Open a slave list before printing the checklist.");
  }
  const page = window.open("", "_blank");
  if (!page) {
    throw new Error("Allow pop-up windows to open the checklist.");
  }
  const doc = page.document;
  doc.open();
  doc.write(`<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>EtherCAT I/O checklist</title>
<style>
  body { font: 14px/1.4 "Segoe UI", system-ui, sans-serif; color: #1c2430; margin: 24px; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  p { margin: 0 0 16px; }
  table { width: 100%; border-collapse: collapse; }
  th, td { text-align: left; padding: 4px 6px; border-bottom: 1px solid #d5dde6; font-size: 12px; vertical-align: top; }
  @media print { body { margin: 12px; } }
</style>
</head>
<body><p>Preparing the checklist…</p></body>
</html>`);
  doc.close();
  const rows = [];
  for (const slave of state.slaves) {
    const payload = await api(channelPath(slave.position));
    for (const channel of payload.channels || []) {
      const saved = state.checks[ioKey(payload.position, channel.key)] || {};
      rows.push({
        slave: payload.name || slave.name,
        type: payload.type_name || slave.type,
        channel: channel.name,
        direction: channel.direction,
        value: channel.value === null || channel.value === undefined
          ? ""
          : channel.kind === "bool"
            ? (channel.value ? "1" : "0")
            : String(channel.value),
        checked: saved.checked ? "Yes" : "No",
        comment: saved.comment || "",
      });
    }
  }
  if (page.closed) {
    return;
  }
  const done = rows.filter((row) => row.checked === "Yes").length;
  const title = doc.createElement("h1");
  title.textContent = "EtherCAT I/O checklist";
  const intro = doc.createElement("p");
  intro.textContent = `${new Date().toLocaleString()} · ${done} of ${rows.length} checked`;
  const table = doc.createElement("table");
  const head = doc.createElement("tr");
  for (const name of ["Terminal", "Type", "Channel", "Direction", "Value", "Checked", "Comment"]) {
    const cell = doc.createElement("th");
    cell.textContent = name;
    head.appendChild(cell);
  }
  table.appendChild(head);
  for (const row of rows) {
    const line = doc.createElement("tr");
    for (const value of [row.slave, row.type, row.channel, row.direction, row.value, row.checked, row.comment]) {
      const cell = doc.createElement("td");
      cell.textContent = value;
      line.appendChild(cell);
    }
    table.appendChild(line);
  }
  doc.body.replaceChildren(title, intro, table);
  page.focus();
  page.print();
}

function toggleLivePlot() {
  state.plot = !state.plot;
  state.traces = {};
  const button = document.getElementById("live-plot");
  button.classList.toggle("armed", state.plot);
  button.textContent = state.plot ? "Live plot on" : "Live plot";
  state.signature = "";
  if (state.selected !== null) {
    refreshChannels().catch(showError);
  }
}

function traceKind(channel) {
  if (channel.kind === "bool" || channel.kind === "int16") {
    return channel.kind;
  }
  return "";
}

function recordTrace(channel) {
  const kind = traceKind(channel);
  if (!state.plot || !kind || channel.value === null || channel.value === undefined) {
    return;
  }
  const value = kind === "bool" ? (channel.value ? 1 : 0) : Number(channel.value);
  if (!Number.isFinite(value)) {
    return;
  }
  const now = Date.now();
  const series = state.traces[channel.key] || [];
  state.traces[channel.key] = series;
  series.push({ t: now, v: value });
  const cutoff = now - TRACE_WINDOW_MS;
  while (series.length > 1 && series[0].t < cutoff) {
    series.shift();
  }
  drawTrace(channel.key, kind, series);
}

function drawTrace(key, kind, series) {
  const canvas = channelList.querySelector(`[data-key="${cssEscape(key)}"] canvas.trace`);
  if (!canvas || series.length === 0) {
    return;
  }
  const width = Math.max(canvas.clientWidth, 120);
  const height = 52;
  const ratio = window.devicePixelRatio || 1;
  const pixelWidth = Math.round(width * ratio);
  const pixelHeight = Math.round(height * ratio);
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth;
    canvas.height = pixelHeight;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = "#f4f7fa";
  ctx.fillRect(0, 0, width, height);
  const now = Date.now();
  const span = TRACE_WINDOW_MS;
  const start = now - span;
  const dataLow = kind === "bool" ? 0 : Math.min(...series.map((point) => point.v));
  const dataHigh = kind === "bool" ? 1 : Math.max(...series.map((point) => point.v));
  let low = dataLow;
  let high = dataHigh;
  if (low === high) {
    low -= 1;
    high += 1;
  }
  const yFor = (value) => 8 + (1 - (value - low) / (high - low)) * (height - 16);
  ctx.strokeStyle = "#d5dde6";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, yFor(kind === "bool" ? 0 : low));
  ctx.lineTo(width, yFor(kind === "bool" ? 0 : low));
  ctx.stroke();
  ctx.strokeStyle = kind === "bool" ? "#1b7f4a" : "#0b5cab";
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  series.forEach((point, index) => {
    const x = ((point.t - start) / span) * (width - 8) + 4;
    const y = yFor(point.v);
    if (index === 0) {
      ctx.moveTo(x, y);
      return;
    }
    if (kind === "bool") {
      ctx.lineTo(x, yFor(series[index - 1].v));
    }
    ctx.lineTo(x, y);
  });
  const last = series[series.length - 1];
  ctx.lineTo(width - 4, yFor(last.v));
  ctx.stroke();
  if (kind === "int16") {
    ctx.fillStyle = "#5c6b7a";
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.textBaseline = "top";
    ctx.fillText(`${Math.round(dataHigh)} / ${Math.round(dataLow)}`, 4, 2);
  }
}

function analogCount(value) {
  const number = Number(value);
  if (!Number.isInteger(number)) {
    return "0";
  }
  return String(Math.max(-32768, Math.min(32767, number)));
}

async function writeChannel(key, value) {
  clearError();
  const path = state.preview
    ? `/api/preview/write/${state.selected}`
    : state.mode === "ads"
      ? `/api/ads/write/${state.selected}`
      : `/api/direct/write/${state.selected}`;
  try {
    await api(path, { method: "POST", body: JSON.stringify({ key, value }) });
    await refreshChannels();
  } catch (error) {
    showError(error);
  }
}

function clearChannels() {
  state.signature = "";
  state.traces = {};
  channelTitle.textContent = "Channels";
  channelNote.hidden = false;
  channelNote.textContent = "Select a slave.";
  channelList.replaceChildren();
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || data.detail || response.statusText);
  }
  return data;
}

function post(path) {
  clearError();
  return api(path, { method: "POST", body: "{}" });
}

function showError(error) {
  errorBox.hidden = false;
  errorBox.textContent = error instanceof Error ? error.message : String(error);
}

function clearError() {
  errorBox.hidden = true;
  errorBox.textContent = "";
}

function cssEscape(value) {
  if (window.CSS && CSS.escape) {
    return CSS.escape(value);
  }
  return String(value).replace(/"/g, '\\"');
}
