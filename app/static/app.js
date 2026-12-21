"use strict";

const $ = selector => document.querySelector(selector);
const $$ = selector => document.querySelectorAll(selector);
const euros = new Intl.NumberFormat("fr-FR", { style: "currency", currency: "EUR" });
const amount = cents => euros.format(cents / 100);
const first = "Il me faut sept mètres carrés de plaques standard.";
const second = "Non, finalement cinq plaques hydrofuges grand format.";
const statusNames = {
  pending: "À valider",
  confirmed: "Confirmé",
  cancelled: "Annulé",
  unavailable: "Indisponible",
  superseded: "Remplacé",
};
const accessNames = {
  prescription_sent: "Ordonnance envoyée",
  prescription_duplicate: "Doublon bloqué",
  document_rejected: "Bilan incompatible",
  authorization_unavailable: "Autorisation indisponible",
};
const sessions = {};
let channel = "sales";
let patient = "P01";
let busy = false;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function icon(name, className = "") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("class", className);
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#" + name);
  svg.append(use);
  return svg;
}

function newSession() {
  sessions[channel] = { id: crypto.randomUUID(), P01: [], P02: [], state: null };
}

function thread() {
  return sessions[channel][channel === "care" ? patient : "P01"];
}

function displayMessage({ mine, text, sample, document, time }) {
  const bubble = node("div", text, mine ? "bubble mine" : "bubble");
  if (sample || document) {
    const file = node(document ? "a" : "span", "", "attachment");
    file.append(icon("pdf"), sample ? `bilan-${sample}.pdf` : "Ouvrir l’ordonnance");
    if (document) {
      file.href = document;
      file.target = "_blank";
      file.rel = "noopener";
      file.append(icon("external"));
    }
    bubble.append(file);
  }
  if (time) bubble.append(node("time", time));
  $("#log").append(bubble);
  $("#log").scrollTop = $("#log").scrollHeight;
}

function addMessage(message) {
  message.time = new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  thread().push(message);
  displayMessage(message);
}

function ticket(title, status, tone, name, note, label, value) {
  $("#ticketTitle").textContent = title;
  $("#badge").hidden = !status;
  $("#badge").className = tone;
  $("#badge").textContent = status;
  const details = $("#details");
  details.replaceChildren(node("p", name), node("p", note, "note"));
  if (label) {
    const row = node("div", "", "row");
    row.append(node("span", label), node("strong", value, "total"));
    details.append(row);
  }
}

function item(image, title, note, count) {
  const row = node("li");
  const details = node("div");
  details.append(node("strong", title), node("small", note));
  row.append(image, details);
  if (count != null) row.append(node("span", String(count), "count"));
  $("#items").append(row);
}

function suggest(label, text) {
  const button = node("button", label);
  button.title = text;
  button.addEventListener("click", () => submit({ text }));
  $("#suggestions").append(button);
}

function boardPlan(product, quote, requested) {
  const area = value => value.toLocaleString("fr-FR", { maximumFractionDigits: 4 }) + " m²";
  const supplied = quote.quantity * product.area_m2;
  const figure = node("figure");
  const plan = node("div", "", "plan " + product.sku);
  plan.setAttribute("aria-hidden", "true");
  for (let i = 0; i < quote.quantity; i++) {
    const board = node("span");
    const fraction = requested ? Math.min(1, requested / product.area_m2 - i) : 1;
    board.style.setProperty("--cut", fraction * 100 + "%");
    plan.append(board);
  }
  const caption = node("figcaption");
  caption.append(node("span", area(requested ?? supplied) + (requested ? " demandés" : " au total")));
  if (requested && requested < supplied) {
    caption.append(node("span", area(supplied - requested) + " en surplus"));
  }
  figure.append(plan, caption);
  $("#details .row").before(figure);
}

function showSales() {
  const { state } = sessions.sales;
  const quote = state?.quote;
  const product = state?.stock.find(p => p.sku === quote?.sku);
  $("#items").replaceChildren();
  $("#suggestions").replaceChildren();
  $("#printQuote").hidden = !product || !["pending", "confirmed"].includes(quote.status);
  if (product) {
    const tone = quote.status === "confirmed" ? "done" : quote.status === "pending" ? "" : "inactive";
    const label = p => `${p.name} · ${p.sku}`;
    const price = (p, n) => `${n} plaque${n > 1 ? "s" : ""} × ${amount(p.price_cents)}`;
    ticket(`Devis n° ${quote.version}`, statusNames[quote.status], tone,
      label(product), price(product, quote.quantity), "Total", amount(quote.total_cents));
    for (const [index, line] of state.lines.entries()) {
      const board = state.stock.find(p => p.sku === line.sku);
      if (index) $("#details .row").before(node("p", label(board), "extra"), node("p", price(board, line.quantity), "note"));
      boardPlan(board, line, line.requested_m2);
    }
  } else {
    ticket("Devis", "", "", "En attente d’une demande", "Précisez le type de plaque et la surface à couvrir.");
  }
  const last = thread().at(-1);
  if (last?.event === "clarification_needed" && last.text.includes("format hydrofuge")) {
    suggest("Grand format", "Grand format");
    suggest("Compact", "Compact");
    suggest("Annuler", "Annuler");
  } else if (quote?.status === "pending") {
    if (quote.sku !== "HYD") suggest("5 plaques HYD", second);
    suggest(`Valider le devis ${quote.version}`, `Je valide le devis ${quote.version}`);
    suggest("Annuler", "Annuler");
  } else {
    suggest("7 m² standard", first);
    suggest("5 plaques hydrofuges", "Je voudrais cinq plaques hydrofuges.");
    suggest("Catalogue", "Catalogue");
  }
  for (const p of state?.stock ?? []) {
    const surface = Number(p.area_m2).toLocaleString("fr-FR");
    item(icon("board", "board " + p.sku), p.name, `${p.sku} · ${surface} m² · ${amount(p.price_cents)}`, p.available);
  }
  const n = state?.orders ?? 0;
  $("#footnote").textContent = n
    ? `${n} commande${n > 1 ? "s confirmées" : " confirmée"}. Le stock tient compte des réservations.`
    : "Le stock est réservé uniquement après validation du devis.";
}

function showCare() {
  const attempts = thread().filter(message => message.event);
  const sent = attempts.filter(message => message.document).length;
  ticket("Patient " + patient, sent ? "Envoyée" : "En attente", sent ? "done" : "",
    "Ordonnance préautorisée", "Une seule transmission par autorisation.");
  const file = node("div", "", "fileRow");
  file.append(icon("pdf"), node("span", "ordonnance-" + patient + ".pdf"), icon(sent ? "tick" : "lock"));
  $("#details").append(file);
  $("#items").replaceChildren();
  if (!attempts.length) {
    item(icon("shield"), "Aucun bilan reçu", "Choisissez un fichier dans la conversation.");
  }
  for (const { event, source, time } of attempts.reverse().slice(0, 3)) {
    const sent = event === "prescription_sent";
    item(icon(sent ? "tick" : "lock"), accessNames[event], `bilan-${source}.pdf · ${time}`);
    if (!sent) $("#items").lastChild.className = "blocked";
  }
  $("#footnote").textContent = "Le scénario teste un bilan d’un autre patient, un envoi autorisé et un doublon.";
}

function refresh() {
  const care = channel === "care";
  if (!sessions[channel]) newSession();
  document.body.classList.toggle("care", care);
  $$("[data-channel]").forEach(b => b.setAttribute("aria-pressed", b.dataset.channel === channel));
  $$("[data-patient]").forEach(b => b.setAttribute("aria-pressed", b.dataset.patient === patient));
  $("#title").textContent = care ? "Envoi d’ordonnances" : "Commandes de chantier";
  $("#name").textContent = care ? "Cabinet médical" : "PIOLET";
  $("#subtitle").textContent = care ? "Réception des bilans sur WhatsApp" : "Vente de matériaux sur WhatsApp";
  $(".avatar use").setAttribute("href", care ? "#cross" : "#helmet");
  $("#panelTitle").textContent = care ? "Derniers contrôles" : "Stock disponible";
  $("#sender").textContent = patient;
  $("#patients").hidden = $("#samples").hidden = !care;
  $("#composer").hidden = care;
  $("#error").hidden = true;
  $("#log").replaceChildren();
  displayMessage({ text: care
    ? "Bonjour, envoyez votre bilan au format PDF pour recevoir l’ordonnance préparée par le médecin."
    : "Bonjour, quelles plaques vous faut-il ?" });
  thread().forEach(displayMessage);
  if (care) showCare();
  else showSales();
}

function controls(locked, progress = "") {
  busy = locked;
  $$("button").forEach(button => button.disabled = locked);
  $("#text").readOnly = locked;
  $("#message button[type=submit]").disabled = locked || !$("#text").value.trim();
  $("#play span").textContent = progress || "Jouer le scénario";
  $("#log").setAttribute("aria-busy", locked);
}

async function submit(...turns) {
  if (busy) return;
  const session = sessions[channel];
  $("#error").hidden = true;
  try {
    for (const [index, turn] of turns.entries()) {
      controls(true, turns.length > 1 ? `Étape ${index + 1} sur ${turns.length}` : "");
      const response = await fetch("/demo/message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session: session.id, channel, sender: channel === "care" ? patient : "P01", ...turn }),
        signal: AbortSignal.timeout(15000),
      });
      if (!response.ok) throw new Error();
      const { state, event, text, document, microphone } = await response.json();
      if (channel === "sales") {
        $("#dictate").hidden = !(microphone && window.MediaRecorder && navigator.mediaDevices?.getUserMedia);
      }
      session.state = state;
      if (turn.text || turn.sample) {
        addMessage({ mine: true, ...turn });
        addMessage({ event, text, document, source: turn.sample });
      }
      if (channel === "care") showCare();
      else showSales();
      if (index + 1 < turns.length) {
        controls(true, `Étape ${index + 1} sur ${turns.length}`);
        await new Promise(resolve => setTimeout(resolve, 1500));
      }
    }
    return true;
  } catch {
    $("#error").textContent = "Le serveur ne répond pas. Patientez quelques instants, puis réinitialisez la simulation.";
    $("#error").hidden = false;
    return false;
  } finally {
    controls(false);
  }
}

function restart(replay) {
  newSession();
  if (channel === "sales") $("#text").value = "";
  refresh();
  if (channel === "sales") {
    if (replay) submit({ text: first }, { text: second }, { text: "Je valide le devis 2" });
    else submit({ text: "" });
  } else if (replay) {
    submit({ sample: patient === "P01" ? "P02" : "P01" }, { sample: patient }, { sample: patient });
  }
}

$$("[data-channel]").forEach(button => button.addEventListener("click", () => {
  channel = button.dataset.channel;
  refresh();
}));
$$("[data-patient]").forEach(button => button.addEventListener("click", () => {
  patient = button.dataset.patient;
  refresh();
}));
$$("[data-sample]").forEach(button => button.addEventListener("click", () => submit({ sample: button.dataset.sample })));
$("#printQuote").addEventListener("click", () => window.print());
$("#reset").addEventListener("click", () => restart(false));
$("#play").addEventListener("click", () => restart(true));
$("#text").addEventListener("input", () => $("#message button[type=submit]").disabled = !$("#text").value.trim());
$("#message").addEventListener("submit", async event => {
  event.preventDefault();
  const input = $("#text");
  if (input.value.trim() && await submit({ text: input.value.trim() })) {
    input.value = "";
    $("#message button[type=submit]").disabled = true;
    input.focus();
  }
});

new ResizeObserver(() => {
  const log = $("#log");
  log.scrollTop = log.scrollHeight;
}).observe($("#log"));

refresh();
submit({ text: first });

const mic = $("#dictate");
let recording;

function capture(stream) {
  return new Promise((resolve, reject) => {
    const recorder = new MediaRecorder(stream);
    const chunks = [];
    const halt = () => {
      if (recorder.state === "recording") recorder.stop();
    };
    recorder.ondataavailable = event => chunks.push(event.data);
    recorder.onerror = reject;
    recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType }));
    recorder.start();
    recording = halt;
    setTimeout(halt, 28000);
    mic.disabled = false;
    mic.setAttribute("aria-label", "Arrêter la dictée");
    mic.title = "Arrêter la dictée";
    mic.querySelector("use").setAttribute("href", "#stop");
    $("#text").placeholder = "Dictée en cours…";
  });
}

mic.addEventListener("click", async () => {
  if (recording) return recording();
  const field = $("#text");
  const placeholder = field.placeholder;
  let stream;
  controls(true);
  $("#error").hidden = true;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const blob = await capture(stream);
    stream.getTracks().forEach(track => track.stop());
    mic.disabled = true;
    field.placeholder = "Transcription locale…";
    const response = await fetch("/demo/transcribe", { method: "POST", body: blob, signal: AbortSignal.timeout(60000) });
    if (!response.ok) throw new Error();
    const result = await response.json();
    field.value = [field.value, result.text].filter(Boolean).join(" ");
    field.focus();
  } catch {
    $("#error").textContent = "Dictée indisponible. Vérifiez le microphone ou saisissez votre message.";
    $("#error").hidden = false;
  } finally {
    stream?.getTracks().forEach(track => track.stop());
    recording = null;
    mic.title = "Dicter un message en local";
    mic.setAttribute("aria-label", "Dicter un message");
    mic.querySelector("use").setAttribute("href", "#mic");
    field.placeholder = placeholder;
    controls(false);
  }
});
