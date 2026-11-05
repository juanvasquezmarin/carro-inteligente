const $ = (id) => document.getElementById(id);
const texto = $("texto");
const estado = $("estado");

async function enviar(instruccion) {
  const value = instruccion.trim();
  if (!value) { estado.textContent = "Escribe una instrucción."; return; }
  estado.textContent = "Interpretando...";
  try {
    const response = await fetch("/api/comando", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({texto: value})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    estado.textContent = data.accion === "ir_a" ? `Voy a buscar: ${data.objeto}`
      : data.accion === "mover" ? `Moviendo: ${data.comando}` : "Detenido.";
  } catch (error) {
    estado.textContent = `Error: ${error.message}`;
  }
}

function dist(id, valor) {
  $("d-" + id).value = valor ?? 200;
  $("t-" + id).textContent = valor == null ? "—" : `${Math.round(valor)} cm`;
}

async function actualizar() {
  try {
    const s = await (await fetch("/api/estado")).json();
    $("estado-nav").textContent = s.estado ?? "—";
    $("objetivo").textContent = s.objetivo || "—";
    $("mensaje").textContent = s.mensaje ?? "";
    const d = s.distancias || {};
    dist("izq", d.izq); dist("centro", d.centro); dist("der", d.der);
    const det = (s.detecciones || []).map((o) => `${o.label} ${Math.round(o.conf * 100)}%`);
    $("detecciones").textContent = det.length ? det.join(", ") : "—";
    $("camara-off").hidden = s.camara !== false ? true : false;
  } catch (e) {
    $("estado-nav").textContent = "sin conexión";
  }
}

$("enviar").addEventListener("click", () => enviar(texto.value));
document.querySelectorAll("[data-texto]").forEach((button) => {
  button.addEventListener("click", () => { texto.value = button.dataset.texto; enviar(texto.value); });
});
setInterval(actualizar, 500);
actualizar();
