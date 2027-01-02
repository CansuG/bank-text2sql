// Single-message client for POST /api/v1/query. Everything from the server is written with
// textContent, never innerHTML, so no value in a result can run as HTML. The API key lives
// only in the input field and in the request it is sent with: it is never stored.

const MODELS = {
  gemini: { suggestions: ["gemini-3.1-flash-lite"], placeholder: "gemini-3.1-flash-lite" },
  ollama: { suggestions: ["gemma4:12b", "gemma4:e4b"], placeholder: "gemma4:12b" },
};
const NOTES = {
  server: "Sunucunun .env ayarlarındaki sağlayıcı ve model kullanılır.",
  gemini: "Anahtar yalnızca bu isteğe eklenir; tarayıcıda da sunucuda da saklanmaz. Soru ve şema Google'a gönderilir, sorgu sonuçları gönderilmez.",
  ollama: "Model bu sunucuda çalışır, hiçbir veri dışarı çıkmaz. Yerel modeller yavaştır: bir soru 10–60 saniye sürebilir.",
};
const NUMBER = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 2 });

const $ = (id) => document.getElementById(id);
const form = $("ask");
const provider = $("provider");
const model = $("model");
const apiKey = $("api-key");
const question = $("question");
const submit = $("submit");
const status = $("status");

function showProvider() {
  const choice = provider.value;
  const options = MODELS[choice];
  $("model-field").hidden = !options;
  $("key-field").hidden = choice !== "gemini";
  $("model-note").textContent = NOTES[choice];
  const list = $("model-options");
  list.replaceChildren();
  if (options) {
    for (const name of options.suggestions) {
      const option = document.createElement("option");
      option.value = name;
      list.append(option);
    }
    model.placeholder = options.placeholder;
    if (!model.value) model.value = options.placeholder;
  }
  if (choice !== "gemini") apiKey.value = "";
}

function buildRequest() {
  const body = { question: question.value.trim() };
  const choice = provider.value;
  if (choice !== "server") {
    body.llm = { provider: choice, model: model.value.trim() };
    if (choice === "gemini") body.llm.api_key = apiKey.value.trim();
  }
  return body;
}

function localProblem(body) {
  if (!body.question) return "Bir soru yaz.";
  if (body.llm && !body.llm.model) return "Model adını yaz.";
  if (body.llm?.provider === "gemini" && !body.llm.api_key) return "Gemini için API anahtarını gir.";
  return null;
}

function showError(message, code, requestId) {
  const box = $("error");
  box.replaceChildren();
  const text = document.createElement("p");
  text.textContent = message;
  box.append(text);
  const details = [code, requestId && `İstek: ${requestId}`].filter(Boolean).join(" · ");
  if (details) {
    const small = document.createElement("p");
    small.className = "note";
    small.textContent = details;
    box.append(small);
  }
  box.hidden = false;
}

function cell(value) {
  const td = document.createElement("td");
  if (value === null) {
    td.textContent = "—";
    td.className = "null";
  } else if (typeof value === "number") {
    td.textContent = NUMBER.format(value);
    td.title = String(value);
    td.className = "num";
  } else {
    td.textContent = value;
  }
  return td;
}

function showResult(data, requestId, seconds) {
  $("explanation").textContent = data.explanation;
  const assumptions = $("assumptions");
  assumptions.replaceChildren(...data.assumptions.map((text) => {
    const li = document.createElement("li");
    li.textContent = text;
    return li;
  }));
  $("assumptions-box").hidden = data.assumptions.length === 0;

  const table = $("table");
  const head = document.createElement("tr");
  for (const name of data.columns) {
    const th = document.createElement("th");
    th.textContent = name;
    head.append(th);
  }
  const thead = document.createElement("thead");
  thead.append(head);
  const tbody = document.createElement("tbody");
  for (const row of data.rows) {
    const tr = document.createElement("tr");
    tr.append(...row.map(cell));
    tbody.append(tr);
  }
  table.replaceChildren(thead, tbody);

  const truncated = $("truncated");
  truncated.hidden = !data.truncated;
  truncated.textContent = data.truncated
    ? `Sonuç kısaltıldı: yalnızca ilk ${data.row_count} satır gösteriliyor.` : "";

  $("meta").textContent = [
    `${data.row_count} satır`,
    `sorgu ${NUMBER.format(data.elapsed_ms)} ms`,
    `toplam ${NUMBER.format(seconds)} s`,
    requestId && `İstek: ${requestId}`,
  ].filter(Boolean).join(" · ");
  $("sql").textContent = data.sql;
  $("result").hidden = false;
}

function describe422(payload) {
  const fields = (payload.detail || []).map((e) => e.loc.filter((p) => p !== "body").join("."));
  return fields.length ? `İstek geçersiz: ${[...new Set(fields)].join(", ")}` : "İstek geçersiz.";
}

async function ask(event) {
  event.preventDefault();
  const body = buildRequest();
  const problem = localProblem(body);
  $("error").hidden = true;
  if (problem) {
    showError(problem);
    return;
  }

  $("result").hidden = true;
  submit.disabled = true;
  const started = performance.now();
  const seconds = () => (performance.now() - started) / 1000;
  status.textContent = "Yanıt bekleniyor…";
  const timer = setInterval(() => {
    status.textContent = `Yanıt bekleniyor… ${Math.floor(seconds())} s`;
  }, 1000);

  try {
    const response = await fetch("/api/v1/query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const requestId = response.headers.get("X-Request-ID");
    const payload = await response.json().catch(() => ({}));
    if (response.ok) {
      showResult(payload, requestId, seconds());
    } else if (response.status === 422) {
      showError(describe422(payload), "VALIDATION_ERROR", requestId);
    } else {
      showError(payload.message || `Beklenmeyen yanıt (HTTP ${response.status}).`,
        payload.error_code, requestId);
    }
  } catch {
    showError("Sunucuya ulaşılamadı. Bağlantıyı kontrol edip tekrar dene.");
  } finally {
    clearInterval(timer);
    status.textContent = "";
    submit.disabled = false;
  }
}

provider.addEventListener("change", () => {
  model.value = "";
  showProvider();
});
question.addEventListener("input", () => {
  $("counter").textContent = `${question.value.length} / 500`;
});
question.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) form.requestSubmit();
});
for (const button of document.querySelectorAll(".example")) {
  button.addEventListener("click", () => {
    question.value = button.textContent;
    question.dispatchEvent(new Event("input"));
    question.focus();
  });
}
$("copy").addEventListener("click", async () => {
  await navigator.clipboard.writeText($("sql").textContent);
  $("copy").textContent = "Kopyalandı";
  setTimeout(() => { $("copy").textContent = "Kopyala"; }, 1500);
});
form.addEventListener("submit", ask);
showProvider();
