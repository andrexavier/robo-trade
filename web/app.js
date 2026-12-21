"use strict";

// Painel do robô: lê o estado pela API e recebe atualizações pelo WebSocket.
// Todas as regras (travas, horários, validações) ficam no back-end; a tela só mostra e pede.

const STATE_LABELS = {
  IDLE: "Aguardando",
  RUNNING: "Rodando",
  PAUSED: "Pausado",
  STOPPED: "Parado",
  LOCKED: "Travado",
};
const LOCK_LABELS = {
  TARGET_HIT: "Meta do dia atingida. Robô travado até o próximo pregão.",
  LOSS_LIMIT: "Limite de perda atingido. Robô travado até o próximo pregão.",
};
const EDITABLE_STATES = new Set(["IDLE", "STOPPED"]);
const CANDLE_SECONDS = 300;
const MAX_EVENTS = 300;

const $ = (id) => document.getElementById(id);
const money = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const number = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2 });
const b3Parts = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/Sao_Paulo",
  year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});
const b3Clock = new Intl.DateTimeFormat("pt-BR", {
  timeZone: "America/Sao_Paulo", hour: "2-digit", minute: "2-digit", second: "2-digit",
});

let lastStatus = null;
let formDirty = false;
let lastCandleTime = null;
let tradesReloadTimer = null;

// ---------- formatação ----------

function signedMoney(value) {
  const n = Number(value);
  return { text: money.format(n), cls: n > 0 ? "pos" : n < 0 ? "neg" : "" };
}

function setValue(el, value, cls = "") {
  el.textContent = value;
  el.classList.remove("pos", "neg");
  if (cls) el.classList.add(cls);
}

function clock(iso) {
  return iso ? b3Clock.format(new Date(iso)) : "—";
}

// O gráfico mostra o horário "de parede" da B3, então convertemos o instante para esse relógio.
function chartTime(iso) {
  const p = Object.fromEntries(b3Parts.formatToParts(new Date(iso)).map((x) => [x.type, x.value]));
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) / 1000;
}

function toBar(candle) {
  return {
    time: chartTime(candle.time),
    open: Number(candle.open),
    high: Number(candle.high),
    low: Number(candle.low),
    close: Number(candle.close),
  };
}

// ---------- API ----------

function errorMessage(body, statusCode) {
  if (body && typeof body.detail === "string") return body.detail;
  if (body && Array.isArray(body.detail)) {
    return body.detail.map((d) => d.msg.replace(/^Value error, /, "")).join("; ");
  }
  return `Erro ${statusCode}`;
}

async function api(method, path, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(errorMessage(data, response.status));
  return data;
}

let toastTimer = null;
function toast(message, ok = false) {
  const el = $("toast");
  el.textContent = message;
  el.classList.toggle("ok", ok);
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), ok ? 2500 : 6000);
}

async function action(method, path, body, okMessage) {
  try {
    const status = await api(method, path, body);
    renderStatus(status);
    if (okMessage) toast(okMessage, true);
    return true;
  } catch (err) {
    toast(err.message);
    return false;
  }
}

// ---------- gráfico ----------

const chart = LightweightCharts.createChart($("chart"), {
  autoSize: true,
  layout: { background: { color: "#182029" }, textColor: "#8a96a3" },
  grid: { vertLines: { color: "#1f2933" }, horzLines: { color: "#1f2933" } },
  timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#26313d" },
  rightPriceScale: { borderColor: "#26313d" },
  crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
});
const candleSeries = chart.addCandlestickSeries({
  upColor: "#26a69a", downColor: "#ef5350", borderVisible: false,
  wickUpColor: "#26a69a", wickDownColor: "#ef5350",
});
let averageLine = null;

// WIN anda de 5 em 5 pontos sem casas decimais; WDO de 0,5 em 0,5.
const PRICE_FORMATS = {
  WIN: { type: "price", precision: 0, minMove: 5 },
  WDO: { type: "price", precision: 1, minMove: 0.5 },
};
let priceFormatAsset = null;

function applyPriceFormat(asset) {
  if (asset === priceFormatAsset || !PRICE_FORMATS[asset]) return;
  candleSeries.applyOptions({ priceFormat: PRICE_FORMATS[asset] });
  priceFormatAsset = asset;
}

async function loadCandles() {
  const candles = await api("GET", "/robot/candles");
  const bars = candles.map(toBar);
  candleSeries.setData(bars);
  lastCandleTime = bars.length ? bars[bars.length - 1].time : null;
  chart.timeScale().fitContent();
}

function updateCandle(candle) {
  if (!candle) return;
  const bar = toBar(candle);
  if (lastCandleTime !== null && bar.time < lastCandleTime) return;
  candleSeries.update(bar);
  lastCandleTime = bar.time;
}

function updateAverageLine(status) {
  const avg = status.position_quantity !== 0 ? Number(status.average_price) : null;
  if (averageLine && (avg === null || averageLine.options().price !== avg)) {
    candleSeries.removePriceLine(averageLine);
    averageLine = null;
  }
  if (avg !== null && !averageLine) {
    averageLine = candleSeries.createPriceLine({
      price: avg, color: "#3d8bfd", lineWidth: 1, lineStyle: 2, title: "preço médio",
    });
  }
}

function bucket(iso) {
  const t = chartTime(iso);
  return t - (t % CANDLE_SECONDS);
}

function renderMarkers(trades) {
  const markers = [];
  for (const t of trades) {
    const buy = t.side === "BUY";
    markers.push({
      time: bucket(t.entry_time),
      position: buy ? "belowBar" : "aboveBar",
      color: buy ? "#26a69a" : "#ef5350",
      shape: buy ? "arrowUp" : "arrowDown",
      text: `${buy ? "C" : "V"}${t.number}`,
    });
    if (t.exit_time) {
      const result = Number(t.result_net);
      markers.push({
        time: bucket(t.exit_time),
        position: buy ? "aboveBar" : "belowBar",
        color: result >= 0 ? "#26a69a" : "#ef5350",
        shape: "circle",
        text: `${t.number}: ${money.format(result)}`,
      });
    }
  }
  markers.sort((a, b) => a.time - b.time);
  candleSeries.setMarkers(markers);
}

// ---------- operações e log ----------

function renderTrades(trades) {
  const body = $("trades-body");
  body.replaceChildren();
  if (!trades.length) {
    const tr = document.createElement("tr");
    tr.innerHTML = '<td colspan="7" class="muted">Nenhuma operação ainda.</td>';
    body.append(tr);
    return;
  }
  for (const t of [...trades].reverse()) {
    const tr = document.createElement("tr");
    if (t.is_open) tr.classList.add("open");
    const result = signedMoney(t.result_net);
    const exitPrice = t.exit_price === null ? "sem preço" : number.format(t.exit_price);
    const exit = t.exit_time ? `${exitPrice} · ${clock(t.exit_time)}` : "aberta";
    const cells = [
      [String(t.number)],
      [t.side === "BUY" ? "Compra" : "Venda", t.side === "BUY" ? "pos" : "neg"],
      [`${t.quantity}${t.partial_done ? " (parcial feita)" : ""}`],
      [`${number.format(t.entry_price)} · ${clock(t.entry_time)}`],
      [exit],
      [t.is_open ? "—" : result.text, t.is_open ? "" : result.cls],
      [t.reason, "reason"],
    ];
    for (const [text, cls] of cells) {
      const td = document.createElement("td");
      td.textContent = text;
      if (cls) td.className = cls;
      tr.append(td);
    }
    body.append(tr);
  }
}

async function loadTrades() {
  try {
    const trades = await api("GET", "/robot/trades");
    renderTrades(trades);
    renderMarkers(trades);
  } catch (err) {
    toast(err.message);
  }
}

// Vários eventos chegam juntos numa operação (ordem, execução, stop); recarrega uma vez só.
function scheduleTradesReload() {
  clearTimeout(tradesReloadTimer);
  tradesReloadTimer = setTimeout(loadTrades, 300);
}

function addEvent(event) {
  const list = $("events");
  const li = document.createElement("li");
  const time = document.createElement("span");
  time.className = "ev-time";
  time.textContent = clock(event.time);
  const type = document.createElement("span");
  type.className = `ev-type ${event.type}`;
  type.textContent = event.type;
  const message = document.createElement("span");
  message.textContent = event.message;
  li.append(time, type, message);
  list.prepend(li);
  while (list.children.length > MAX_EVENTS) list.lastChild.remove();
}

async function loadEvents() {
  const events = await api("GET", "/robot/events?limit=100");
  $("events").replaceChildren();
  events.forEach(addEvent);
}

// ---------- status ----------

function renderStatus(s) {
  const previous = lastStatus;
  lastStatus = s;

  const badge = $("state-badge");
  badge.textContent = STATE_LABELS[s.state] ?? s.state;
  badge.className = `badge ${s.state}`;
  $("session-info").textContent =
    `${s.config.engine.asset} · ${s.session_date.split("-").reverse().join("/")}` +
    (s.simulated ? " · simulado" : "");
  $("market-time").textContent = s.market_time
    ? `${clock(s.market_time)}${s.market_open ? "" : " (fechado)"}`
    : "mercado fechado";

  // Botões: só o que faz sentido no estado atual (o back-end valida de novo).
  $("btn-start").textContent = s.state === "PAUSED" ? "Continuar" : "Iniciar";
  $("btn-start").disabled = s.state === "RUNNING" || s.state === "LOCKED";
  $("btn-pause").disabled = s.state !== "RUNNING";
  $("btn-flatten").disabled =
    s.position_quantity === 0 && !(s.state === "RUNNING" || s.state === "PAUSED");
  const lock = $("lock-info");
  lock.textContent = LOCK_LABELS[s.lock_reason] ?? "";
  lock.classList.toggle("hidden", !s.lock_reason);

  $("sim-card").classList.toggle("hidden", !s.simulated);
  const speedSelect = $("speed");
  if (document.activeElement !== speedSelect && s.speed !== null) {
    if (![...speedSelect.options].some((o) => Number(o.value) === s.speed)) {
      speedSelect.add(new Option(`${s.speed}×`, String(s.speed)));
    }
    speedSelect.value = String(s.speed);
  }

  // Indicadores.
  const qty = s.position_quantity;
  setValue($("kpi-position"), qty === 0 ? "Zerado" : `${qty > 0 ? "Comprado" : "Vendido"} ${Math.abs(qty)}`,
    qty > 0 ? "pos" : qty < 0 ? "neg" : "");
  $("kpi-avg").textContent = qty !== 0 ? `preço médio ${number.format(s.average_price)}` : "";
  const open = signedMoney(s.open_net);
  setValue($("kpi-open"), qty === 0 ? "—" : open.text, qty === 0 ? "" : open.cls);
  $("kpi-last").textContent = s.last_price ? `último ${number.format(s.last_price)}` : "";
  const total = signedMoney(s.total);
  setValue($("kpi-total"), total.text, total.cls);
  $("kpi-realized").textContent = `realizado ${money.format(Number(s.realized_net))}`;
  $("kpi-trades").textContent = `${s.trades_count} / ${s.config.risk.max_trades_per_day}`;

  // Barras até a meta e até o limite.
  const target = Number(s.config.risk.daily_target);
  const limit = Number(s.config.risk.daily_loss_limit);
  const gain = Math.max(Number(s.total), 0);
  const loss = Math.max(-Number(s.total), 0);
  $("bar-target").style.width = `${Math.min(s.target_progress, 1) * 100}%`;
  $("bar-loss").style.width = `${Math.min(s.loss_progress, 1) * 100}%`;
  $("bar-target-text").textContent = `${money.format(gain)} de ${money.format(target)}`;
  $("bar-loss-text").textContent = `${money.format(loss)} de ${money.format(limit)}`;

  // Configuração: editável só com o robô parado.
  const editable = EDITABLE_STATES.has(s.state);
  $("config-fields").disabled = !editable;
  $("config-hint").textContent = editable
    ? "Campos de stop e alvo em branco usam o padrão do ativo."
    : "Para mudar a configuração, zere e pare o robô.";
  if (!editable) formDirty = false;
  if (!formDirty) fillForm(s.config);

  // Gráfico e listas.
  const newDay = previous && previous.session_date !== s.session_date;
  const assetChanged = previous && previous.config.engine.asset !== s.config.engine.asset;
  if (newDay || assetChanged) {
    reloadAll();
    return;
  }
  applyPriceFormat(s.config.engine.asset);
  updateCandle(s.current_candle);
  updateAverageLine(s);
  if (previous && previous.trades_count !== s.trades_count) scheduleTradesReload();
}

// ---------- formulário ----------

const form = $("config-form");

function fillForm(config) {
  const values = { ...config.engine, ...config.risk };
  for (const el of form.elements) {
    if (!el.name || !(el.name in values)) continue;
    const value = values[el.name];
    el.value = value === null ? "" : el.type === "time" ? String(value).slice(0, 5) : String(value);
  }
}

function readForm() {
  const v = (name) => form.elements[name].value;
  const optional = (name) => (v(name) === "" ? null : v(name));
  return {
    engine: {
      asset: v("asset"),
      quantity: Number(v("quantity")),
      partial_quantity: Number(v("partial_quantity")),
      stop_points: optional("stop_points"),
      target_points: optional("target_points"),
    },
    risk: {
      daily_target: v("daily_target"),
      daily_loss_limit: v("daily_loss_limit"),
      max_trades_per_day: Number(v("max_trades_per_day")),
      min_stops_per_day: Number(v("min_stops_per_day")),
      first_entry_time: v("first_entry_time"),
      last_entry_time: v("last_entry_time"),
      flatten_time: v("flatten_time"),
    },
  };
}

form.addEventListener("input", (e) => {
  formDirty = true;
  // Stop e alvo do outro ativo não fazem sentido (pontos diferentes): volta para o padrão.
  if (e.target.name === "asset") {
    form.elements.stop_points.value = "";
    form.elements.target_points.value = "";
  }
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (await action("PUT", "/robot/config", readForm(), "Configuração salva")) {
    formDirty = false;
    fillForm(lastStatus.config);
  }
});

// ---------- botões ----------

$("btn-start").addEventListener("click", () => {
  if (formDirty && !confirm("A configuração alterada ainda não foi salva. Iniciar mesmo assim?")) return;
  action("POST", "/robot/start");
});
$("btn-pause").addEventListener("click", () => action("POST", "/robot/pause"));
$("btn-flatten").addEventListener("click", () => {
  if (confirm("Zerar a posição agora e parar o robô?")) action("POST", "/robot/flatten");
});
$("btn-new-day").addEventListener("click", () => {
  if (confirm("Começar um novo pregão simulado? O dia atual fica salvo no histórico.")) {
    action("POST", "/robot/simulation/new-day", undefined, "Novo pregão simulado");
  }
});
$("speed").addEventListener("change", (e) => {
  action("PUT", "/robot/simulation/speed", { speed: Number(e.target.value) });
});

// ---------- tempo real ----------

let socket = null;
let retryDelay = 1000;
let wasConnected = false;

function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/robot/ws`);
  socket.onopen = () => {
    retryDelay = 1000;
    $("conn").className = "conn on";
    // Ao reconectar, pode ter perdido eventos enquanto estava fora.
    if (wasConnected) reloadAll();
    wasConnected = true;
  };
  socket.onmessage = (msg) => {
    const { type, data } = JSON.parse(msg.data);
    if (type === "status") {
      renderStatus(data);
    } else if (type === "event") {
      addEvent(data);
      if (data.type === "FILL" || data.type === "RISK") scheduleTradesReload();
    }
  };
  socket.onclose = () => {
    $("conn").className = "conn off";
    setTimeout(connect, retryDelay);
    retryDelay = Math.min(retryDelay * 2, 15000);
  };
}

let reloading = false;
let reloadPending = false;

// Se pedirem outra recarga no meio de uma (troca de dia ou de ativo), faz mais uma ao terminar,
// para não ficar com dados de antes da troca.
async function reloadAll() {
  if (reloading) {
    reloadPending = true;
    return;
  }
  reloading = true;
  try {
    do {
      reloadPending = false;
      try {
        if (averageLine) candleSeries.removePriceLine(averageLine);
        averageLine = null;
        await Promise.all([loadCandles(), loadTrades(), loadEvents()]);
        const status = await api("GET", "/robot/status");
        lastStatus = null; // evita disparar outro reload pela troca de dia
        renderStatus(status);
      } catch (err) {
        toast(err.message);
      }
    } while (reloadPending);
  } finally {
    reloading = false;
  }
}

reloadAll();
connect();
