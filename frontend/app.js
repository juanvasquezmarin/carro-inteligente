const $ = (id) => document.getElementById(id);
const texto = $("texto");
const estado = $("estado");

// ---------- GraphQL ----------
async function gql(query, variables) {
  const response = await fetch("/graphql", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({query, variables}),
  });
  const data = await response.json();
  if (data.errors) throw new Error(data.errors[0].message);
  return data.data;
}

const QUERY_ESTADO = `query {
  robot { estado objetivo mensaje comando camara
          distancias { izq centro der }
          detecciones { label conf } }
  vla { activo objetivo paso accion motivo }
}`;

// ---------- Video ----------
const video = $("video");
const MODO_KEY = "carro_modo_video";
const esLocal = ["localhost", "127.0.0.1"].includes(location.hostname);
let ultimoReintento = 0;
let timerFotos = null;
let urlFoto = null;

function modoVideo() {
  const r = document.querySelector('input[name="modo"]:checked');
  return r ? r.value : "fluido";
}

function reconectarVideo() {
  ultimoReintento = Date.now();
  // "fluido": MJPEG original del celular (rapido en local).
  // "anotado": video del nodo de vision con las cajas dibujadas.
  video.src = `${modoVideo() === "anotado" ? "/video" : "/raw"}?t=${ultimoReintento}`;
}

// "fotos": pide un JPEG suelto por vez. Es lo unico que no acumula retraso
// cuando el stream pasa por un tunel/CDN (Cloudflare no deja fluir el MJPEG).
async function bucleFotos() {
  if (modoVideo() !== "fotos") return;
  try {
    const r = await fetch(`/snapshot?w=${esLocal ? 640 : 320}&t=${Date.now()}`, {cache: "no-store"});
    if (r.ok) {
      const blob = await r.blob();
      if (urlFoto) URL.revokeObjectURL(urlFoto);
      urlFoto = URL.createObjectURL(blob);
      video.src = urlFoto;
    }
  } catch (e) {
    // siguiente intento
  }
  timerFotos = setTimeout(bucleFotos, 120);
}

function aplicarModo() {
  clearTimeout(timerFotos);
  timerFotos = null;
  if (modoVideo() === "fotos") {
    bucleFotos();
  } else {
    reconectarVideo();
  }
}

video.addEventListener("error", () => {
  if (modoVideo() !== "fotos") setTimeout(reconectarVideo, 1500);
});

document.querySelectorAll('input[name="modo"]').forEach((radio) => {
  radio.addEventListener("change", () => {
    localStorage.setItem(MODO_KEY, radio.value);
    aplicarModo();
  });
});

// Fuera de localhost (AWS/tunel) el MJPEG no fluye: por defecto, fotos.
const modoGuardado = localStorage.getItem(MODO_KEY) || (esLocal ? "fluido" : "fotos");
const guardado = document.querySelector(`input[name="modo"][value="${modoGuardado}"]`);
if (guardado) guardado.checked = true;
aplicarModo();

// ---------- Comandos ----------
async function enviar(instruccion) {
  const value = instruccion.trim();
  if (!value) { estado.textContent = "Escribe una instrucción."; return; }
  estado.textContent = "Interpretando...";
  try {
    const data = JSON.parse(await gql(
      "mutation($t: String!) { comando(texto: $t) }", {t: value}).then((d) => d.comando));
    estado.textContent = data.accion === "ir_a" ? `Voy a buscar: ${data.objeto}`
      : data.accion === "mover" ? `Moviendo: ${data.comando}` : "Detenido.";
  } catch (error) {
    estado.textContent = `Error: ${error.message}`;
  }
}

// ---------- VLM y VLA ----------
$("vlm-btn").addEventListener("click", async () => {
  $("vlm").textContent = "Mirando...";
  try {
    const d = await gql(
      'mutation { describir(pregunta: "Describe en una frase, en español, qué se ve y qué objetos hay.") { descripcion } }');
    $("vlm").textContent = d.describir.descripcion || "—";
  } catch (error) {
    $("vlm").textContent = `VLM: ${error.message}`;
  }
});

$("vla-start").addEventListener("click", async () => {
  const objetivo = $("vla-objetivo").value.trim();
  if (!objetivo) { $("vla-estado").textContent = "Escribe un objetivo."; return; }
  try {
    const d = await gql("mutation($o: String!) { iniciarVLA(objetivo: $o) { activo objetivo } }",
                        {o: objetivo});
    $("vla-estado").textContent = `buscando ${d.iniciarVLA.objetivo}`;
  } catch (error) {
    $("vla-estado").textContent = `VLA: ${error.message}`;
  }
});

$("vla-stop").addEventListener("click", async () => {
  try {
    await gql("mutation { detenerVLA { activo } }");
    $("vla-estado").textContent = "inactivo";
  } catch (error) {
    $("vla-estado").textContent = `VLA: ${error.message}`;
  }
});

// ---------- Refresco ----------
function dist(id, valor) {
  $("d-" + id).value = valor ?? 200;
  $("t-" + id).textContent = valor == null ? "—" : `${Math.round(valor)} cm`;
}

function pintarRobot(s) {
  $("estado-nav").textContent = s.estado ?? "—";
  $("objetivo").textContent = s.objetivo || "—";
  $("mensaje").textContent = s.mensaje ?? "";
  const d = s.distancias || {};
  dist("izq", d.izq); dist("centro", d.centro); dist("der", d.der);
  const det = (s.detecciones || []).map((o) => `${o.label} ${Math.round(o.conf * 100)}%`);
  $("detecciones").textContent = det.length ? det.join(", ") : "—";
  const camara = s.camara !== false;
  $("camara-off").hidden = camara;
  if (!camara && modoVideo() !== "fotos" && Date.now() - ultimoReintento > 5000) reconectarVideo();
}

function pintarVla(v) {
  if (v.activo) {
    $("vla-estado").textContent = `paso ${v.paso} · ${v.accion} · ${v.motivo}`;
  } else {
    $("vla-estado").textContent = v.motivo && v.motivo !== "inactivo"
      ? `inactivo · ${v.motivo}` : "inactivo";
  }
}

async function actualizar() {
  try {
    const d = await gql(QUERY_ESTADO);
    pintarRobot(d.robot);
    pintarVla(d.vla);
  } catch (e) {
    // Respaldo REST si GraphQL no responde.
    try {
      const s = await (await fetch("/api/estado")).json();
      pintarRobot(s);
    } catch (err) {
      $("estado-nav").textContent = "sin conexión";
    }
    if (Date.now() - ultimoReintento > 5000) reconectarVideo();
  }
}

$("enviar").addEventListener("click", () => enviar(texto.value));
document.querySelectorAll("[data-texto]").forEach((button) => {
  button.addEventListener("click", () => { texto.value = button.dataset.texto; enviar(texto.value); });
});
setInterval(actualizar, 400);
actualizar();
