"""Servicio LLM: traduce lenguaje natural a intenciones y decide acciones.
Expone /llm/intent y /llm/decide en el puerto 8101."""
import json
import os
import re
from http.server import ThreadingHTTPServer

from webcommon import JsonHandler, chat

PORT = 8101
MOVES = {"adelante", "atras", "izquierda", "derecha"}
MODEL = os.getenv("OPENCODE_MODEL", "deepseek-v4.1-flash")
MODEL_FALLBACK = os.getenv("OPENCODE_MODEL_FALLBACK", "hungerg-free")
STOP_WORDS = re.compile(r"\b(detente|detener|detenerse|deten|alto|stop|frena|frenar|parar)\b")

SYSTEM_PROMPT = (
    "Eres el traductor de ordenes de un carro robot. Responde SOLO con JSON valido, sin texto extra.\n"
    "Formas posibles:\n"
    '{"accion":"ir_a","objeto":"<sustantivo en INGLES, minusculas>"}  -> ir a buscar un objeto\n'
    '{"accion":"mover","comando":"adelante|atras|izquierda|derecha"}  -> movimiento simple\n'
    '{"accion":"detener"}  -> parar\n'
    "Ejemplos:\n"
    '"ve y busca una silla" -> {"accion":"ir_a","objeto":"chair"}\n'
    '"llevame al cuaderno" -> {"accion":"ir_a","objeto":"notebook"}\n'
    '"busca la botella" -> {"accion":"ir_a","objeto":"bottle"}\n'
    '"gira a la izquierda" -> {"accion":"mover","comando":"izquierda"}\n'
    '"retrocede" -> {"accion":"mover","comando":"atras"}\n'
    '"detente" -> {"accion":"detener"}'
)

SYSTEM_VLA = (
    "Eres el planificador de un carro robot que busca un objeto. Recibes el objetivo, "
    "lo que ve la camara y las distancias de los ultrasonidos. Elige UNA accion.\n"
    "Responde SOLO con JSON: {\"accion\":\"izquierda|derecha|adelante|detener\",\"motivo\":\"<breve>\"}\n"
    "Reglas: si el objeto no se ve, gira hacia donde sea mas probable encontrarlo; "
    "si algo esta a menos de 25 cm al frente, no avances; si ya llegaste, detente."
)

# Respaldo sin red para las ordenes de siempre.
WORDS = {
    "adelante": "adelante", "avanza": "adelante", "avanzar": "adelante", "sigue": "adelante",
    "atras": "atras", "retrocede": "atras", "retroceder": "atras", "reversa": "atras",
    "izquierda": "izquierda", "derecha": "derecha",
}
OBJETOS = {
    "silla": "chair", "cuaderno": "notebook", "libro": "book", "botella": "bottle",
    "taza": "cup", "vaso": "cup", "mochila": "backpack", "mesa": "dining table",
    "celular": "cell phone", "telefono": "cell phone", "portatil": "laptop",
    "computador": "laptop", "persona": "person", "perro": "dog", "gato": "cat",
    "planta": "potted plant", "teclado": "keyboard", "cama": "bed",
}


def local_intent(text):
    """Interpretacion por reglas, sin LLM. Devuelve None si no reconoce la orden."""
    t = text.lower()
    for palabra, comando in WORDS.items():
        if re.search(rf"\b{palabra}\b", t):
            return {"accion": "mover", "comando": comando}
    for palabra, objeto in OBJETOS.items():
        if re.search(rf"\b{palabra}\b", t):
            return {"accion": "ir_a", "objeto": objeto}
    return None


def parse_intent(content):
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise RuntimeError("La respuesta del LLM no contiene JSON.")
    data = json.loads(match.group(0))
    action = str(data.get("accion", "")).strip().lower()
    if action == "detener":
        return {"accion": "detener"}
    if action == "mover":
        cmd = str(data.get("comando", "")).strip().lower()
        if cmd == "detener":
            return {"accion": "detener"}
        if cmd not in MOVES:
            raise RuntimeError(f"Comando no permitido: {cmd!r}")
        return {"accion": "mover", "comando": cmd}
    if action == "ir_a":
        obj = re.sub(r"[^a-z ]", "", str(data.get("objeto", "")).lower()).strip()
        if not 2 <= len(obj) <= 30:
            raise RuntimeError(f"Objeto no valido: {obj!r}")
        return {"accion": "ir_a", "objeto": obj}
    raise RuntimeError(f"Accion no permitida: {action!r}")


def interpret(text):
    if STOP_WORDS.search(text.lower()) or text.strip().lower() == "para":
        return {"accion": "detener"}
    error = None
    for model in (MODEL, MODEL_FALLBACK):
        try:
            content = chat([
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ], model)
            return parse_intent(content)
        except RuntimeError as exc:
            error = exc
    local = local_intent(text)
    if local:
        return local
    raise error or RuntimeError("No se pudo interpretar la orden.")


def decide(state):
    """Decision del VLA: recibe objetivo + escena y devuelve una accion."""
    content = chat([
        {"role": "system", "content": SYSTEM_VLA},
        {"role": "user", "content": json.dumps(state, ensure_ascii=False)},
    ], MODEL)
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise RuntimeError("La decision del LLM no contiene JSON.")
    data = json.loads(match.group(0))
    action = str(data.get("accion", "")).strip().lower()
    if action not in ("izquierda", "derecha", "adelante", "detener"):
        raise RuntimeError(f"Accion no permitida: {action!r}")
    return {"accion": action, "motivo": str(data.get("motivo", ""))[:200]}


class Handler(JsonHandler):
    def do_GET(self):
        if self.path in ("/llm/health", "/health"):
            self.send_json(200, {"servicio": "llm", "modelo": MODEL})
        else:
            self.send_json(404, {"error": "Ruta no encontrada."})

    def do_POST(self):
        try:
            body = self.body()
        except ValueError:
            self.send_json(400, {"error": "El cuerpo debe ser JSON valido."})
            return
        try:
            if self.path == "/llm/intent":
                text = str(body.get("texto", "")).strip()
                if not text:
                    raise ValueError("El campo 'texto' es obligatorio.")
                self.send_json(200, interpret(text))
            elif self.path == "/llm/decide":
                self.send_json(200, decide(body))
            else:
                self.send_json(404, {"error": "Ruta no encontrada."})
        except (ValueError, RuntimeError) as error:
            self.send_json(422, {"error": str(error)})


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"LLM listo en :{PORT} ({MODEL})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
