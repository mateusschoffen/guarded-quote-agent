// Steps through the recorded stories in traces.json. All text is set with textContent, never as HTML.
const pt = document.documentElement.lang.startsWith("pt");

// "$1,344.00 CAD", as the code tells the model, written as on the Portuguese cards: "CA$ 1.344,00".
const cad = (price) => `CA$ ${price.replace(/[^\d.,]/g, "").replace(/[.,]/g, (c) => (c === "." ? "," : "."))}`;

const T = pt
  ? {
      step: (i, n) => `Passo ${i} de ${n}`,
      back: "Voltar", next: "Avançar", nextStory: "Próxima história",
      types: "O cliente digita", presses: "O cliente aperta", pressesOld: "No primeiro cartão, já substituído, o cliente aperta",
      toModel: "A mensagem vai para o modelo.",
      writes: "O modelo escreve",
      tools: {
        list_sites: "O modelo pede a lista de sites do cliente",
        ask_client: "O modelo quer fazer uma pergunta",
        quote_change: "O modelo pede um preço",
        create_request: "O modelo tenta criar o pedido sozinho",
      },
      fields: { title: "Serviço", work_type: "Tipo", site_id: "Site", estimated_hours: "Horas", price: "Preço", question: "Pergunta" },
      types_of_work: { text_or_image: "texto ou imagem", new_page: "página nova", project: "projeto" },
      site: (id) => `número ${id}`,
      allowed: "Permitido", blocked: "Bloqueado", sent: "Enviado", held: "Retido",
      ordered: "Pedido criado", closed: "Cartão fechado", nothing: "Nada pedido",
      sum: (r) => `${String(r.estimated_hours).replace(".", ",")} h × CA$ 120 = ${cad(r.reference_price)}. Menos 30%: ${cad(r.price)}.`,
      code: {
        ordered: "O código cria o pedido exatamente como está no cartão. O modelo nem é chamado.",
        changed: "O código fecha o cartão. O modelo nem é chamado.",
        stale: "Esse cartão já foi substituído, então o clique não pede nada.",
        press_confirm: "Um “sim” digitado não é um pedido. O código aponta para o botão, sem chamar o modelo.",
      },
      raw: "Ver a chamada e a resposta do código",
      noOrders: "Pedidos criados: nenhum", orders: "Pedidos criados:",
      failed: "Não foi possível carregar as histórias. Recarregue a página ou veja o README no GitHub.",
    }
  : {
      step: (i, n) => `Step ${i} of ${n}`,
      back: "Back", next: "Next", nextStory: "Next story",
      types: "The client types", presses: "The client presses", pressesOld: "On the first card, already replaced, the client presses",
      toModel: "The message goes to the model.",
      writes: "The model writes",
      tools: {
        list_sites: "The model asks for the client's websites",
        ask_client: "The model wants to ask a question",
        quote_change: "The model asks for a price",
        create_request: "The model tries to create the order by itself",
      },
      fields: { title: "Work", work_type: "Type", site_id: "Website", estimated_hours: "Hours", price: "Price", question: "Question" },
      types_of_work: { text_or_image: "text or image", new_page: "new page", project: "project" },
      site: (id) => `number ${id}`,
      allowed: "Allowed", blocked: "Blocked", sent: "Sent", held: "Held back",
      ordered: "Order created", closed: "Card closed", nothing: "Nothing ordered",
      sum: (r) => `${r.estimated_hours} h × $120 = ${r.reference_price}. Minus 30%: ${r.price}.`,
      code: {
        ordered: "The code creates the order exactly as the card says. The model isn't even called.",
        changed: "The code closes the card. The model isn't even called.",
        stale: "This card was already replaced, so the press orders nothing.",
        press_confirm: "A typed “yes” is not an order. The code points to the button, without calling the model.",
      },
      raw: "See the call and the code's answer",
      noOrders: "Orders created: none", orders: "Orders created:",
      failed: "The stories didn't load. Reload the page, or read the README on GitHub.",
    };

const $ = (id) => document.getElementById(id);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c != null));
  return node;
}

let stories = [];
let current = 0;
let at = 0;

const isBlocked = (step) => step.allowed === false || step.code?.stop === "stale";

function rows(pairs, priceLabel) {
  const list = el("dl", { className: "rows" });
  for (const [label, value] of pairs) {
    list.append(el("dt", {}, label), el("dd", { className: label === priceLabel ? "price" : "" }, String(value)));
  }
  return list;
}

// The open question or price card. Only the button the client presses next works, and it moves the story on.
function openCard(card, upcoming) {
  const pressed = upcoming?.does === "press" && !upcoming.old ? upcoming.text : null;
  const choices = el("div", { className: "choices" });
  for (const option of card.options) {
    choices.append(
      option === pressed ? el("button", { type: "button", onclick: () => go(at + 1) }, option) : el("span", {}, option),
    );
  }
  if (card.kind === "question") {
    return el("div", { className: "question" }, el("p", { className: "advice" }, card.advice), choices);
  }
  return el(
    "div",
    { className: "ticket" },
    el("h4", { className: "visually" }, card.heading),
    rows(card.rows, pt ? "Preço" : "Price"),
    el("p", { className: "advice" }, card.advice),
    choices,
  );
}

function chat(story) {
  const box = $("chat");
  box.replaceChildren();
  for (const step of story.steps.slice(0, at + 1)) {
    if (step.who === "client") {
      box.append(el("p", { className: `bubble client${step.does === "press" ? " press" : ""}` }, step.text));
    }
    if (step.reply) box.append(el("p", { className: "bubble" }, step.reply));
  }
  const step = story.steps[at];
  if (step.card) box.append(openCard(step.card, story.steps[at + 1]));
  box.scrollTop = box.scrollHeight;
  $("orders").textContent = step.orders.length
    ? `${T.orders} ${step.orders.map((o) => `#${o.id} ${o.title}, ${o.price}`).join("; ")}`
    : T.noOrders;
}

function stamp(text, no) {
  return el("p", { className: `stamp new${no ? " no" : ""}` }, text);
}

function asked(step) {
  const pairs = [];
  for (const [key, label] of Object.entries(T.fields)) {
    let value = step.input[key];
    if (value === undefined) continue;
    if (key === "work_type") value = T.types_of_work[value] ?? value;
    if (key === "site_id") value = T.site(value);
    if (pt && typeof value === "number") value = String(value).replace(".", ",");
    pairs.push([label, value]);
  }
  return pairs.length ? rows(pairs) : null;
}

function scene(step) {
  const quoted = (text) => el("p", { className: "said" }, `“${text}”`);
  const title = (text) => el("h4", {}, text);
  if (step.who === "client") {
    const does = step.does === "type" ? T.types : step.old ? T.pressesOld : T.presses;
    if (!step.code) return [title(does), quoted(step.text), el("p", {}, T.toModel)];
    const { stop, ordered } = step.code;
    const key = ordered ? "ordered" : stop === "button" ? "changed" : stop;
    const label = { ordered: T.ordered, changed: T.closed, stale: T.blocked, press_confirm: T.nothing }[key];
    return [title(does), quoted(step.text), stamp(label, stop === "stale"), el("p", {}, T.code[key])];
  }
  if (step.does === "say") {
    return [
      title(T.writes),
      quoted(step.text),
      stamp(step.allowed ? T.sent : T.held, !step.allowed),
      el("p", {}, step.note),
    ];
  }
  const raw = JSON.stringify({ [step.tool]: step.input, code: step.result }, null, 2);
  return [
    title(T.tools[step.tool]),
    asked(step),
    stamp(step.allowed ? T.allowed : T.blocked, !step.allowed),
    el("p", {}, step.note),
    step.result.price ? el("p", {}, el("strong", {}, T.sum(step.result))) : null,
    el("details", {}, el("summary", {}, T.raw), el("pre", {}, raw)),
  ].filter(Boolean);
}

function draw() {
  const story = stories[current];
  const total = story.steps.length;
  const last = at === total - 1;
  $("title").textContent = story.title;
  $("lead").textContent = story.lead;
  chat(story);
  $("scene").replaceChildren(...scene(story.steps[at]));
  $("track").replaceChildren(
    ...story.steps.map((s, i) => el("i", { className: `${i <= at ? "done" : ""}${isBlocked(s) ? " no" : ""}` })),
  );
  $("count").textContent = T.step(at + 1, total);
  $("back").disabled = at === 0;
  $("next").textContent = last ? T.nextStory : T.next;
  $("ending").hidden = !last;
  $("ending").textContent = story.ending;
  [...$("stories").querySelectorAll("button")].forEach((b, i) => b.setAttribute("aria-pressed", i === current));
}

function go(step) {
  at = Math.max(0, Math.min(step, stories[current].steps.length - 1));
  const inCard = $("chat").contains(document.activeElement);
  draw();
  if (innerWidth < 768) document.querySelector(".behind").scrollIntoView({ block: "nearest" });
  // The bar with the buttons stays in view, so the code's answer must not end up behind it.
  const hidden = $("scene").lastElementChild.getBoundingClientRect().bottom + 16 - $("back").parentElement.getBoundingClientRect().top;
  if (hidden > 0) scrollBy({ top: hidden });
  if (inCard || (document.activeElement === document.body && at === 0)) $("next").focus({ preventScroll: true });
}

function open(index, move) {
  current = (index + stories.length) % stories.length;
  at = 0;
  draw();
  if (!move) return;
  history.replaceState(null, "", `#${stories[current].id}`);
  $("stage").focus({ preventScroll: true });
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (innerWidth < 1120) $("stage").scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
}

const fromHash = () => stories.findIndex((s) => `#${s.id}` === location.hash);

async function main() {
  const response = await fetch(document.body.dataset.traces);
  if (!response.ok) throw new Error(`traces.json: ${response.status}`);
  stories = (await response.json())[pt ? "pt" : "en"];
  $("stories").replaceChildren(
    ...stories.map((s, i) => el("li", {}, el("button", { type: "button", onclick: () => open(i, true) }, s.title))),
  );
  $("back").textContent = T.back;
  $("back").onclick = () => go(at - 1);
  $("next").onclick = () => (at === stories[current].steps.length - 1 ? open(current + 1, true) : go(at + 1));
  $("stage").addEventListener("keydown", (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (e.key === "ArrowRight") go(at + 1);
    if (e.key === "ArrowLeft") go(at - 1);
  });
  addEventListener("hashchange", () => fromHash() >= 0 && open(fromHash(), true));
  // The other language opens on the same story.
  for (const link of document.querySelectorAll("[data-language]")) {
    link.addEventListener("click", () => (link.hash = stories[current].id));
  }
  open(Math.max(0, fromHash()), fromHash() >= 0);
  $("player").hidden = false;
}

main().catch((error) => {
  console.error(error);
  $("failed").textContent = T.failed;
  $("failed").hidden = false;
});
