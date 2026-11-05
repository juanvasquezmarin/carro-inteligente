"""API HTTP + LLM. Traduce lenguaje natural a una intencion JSON y la publica en /intent.
La intencion se interpreta UNA vez; el control en tiempo real lo hace nav_node."""
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

MOVES = {"adelante", "atras", "izquierda", "derecha"}
MODEL = os.getenv("OPENROUTER_MODEL", "liquid/lfm-2.5-2.6b:free")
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


class IntentNode(Node):
    def __init__(self):
        super().__init__("command_server")
        self.pub = self.create_publisher(String, "intent", 10)
        self.state = {"estado": "SIN_DATOS", "mensaje": "Esperando al nodo de navegacion."}
        self.create_subscription(String, "nav_state", self.on_state, 10)

    def on_state(self, msg):
        try:
            self.state = json.loads(msg.data)
        except json.JSONDecodeError:
            pass

    def publish_intent(self, intent):
        self.pub.publish(String(data=json.dumps(intent)))
        self.get_logger().info(f"Intencion: {intent}")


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
    # Parar nunca depende del LLM ni de internet.
    if STOP_WORDS.search(text.lower()) or text.strip().lower() == "para":
        return {"accion": "detener"}
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("Falta la variable OPENROUTER_API_KEY.")
    payload = json.dumps({
        "model": MODEL,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
    }).encode("utf-8")
    request = Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=payload,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                 "HTTP-Referer": "http://localhost:8080"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenRouter devolvio HTTP {error.code}: {details[:300]}") from error
    except URLError as error:
        raise RuntimeError(f"No se pudo conectar con OpenRouter: {error.reason}") from error
    try:
        return parse_intent(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise RuntimeError("La respuesta de OpenRouter no tiene el formato esperado.") from error


class Handler(BaseHTTPRequestHandler):
    node = None

    def do_GET(self):
        if self.path in ("/", "/health", "/api/health"):
            self.send_json(200, {"servicio": "carro-command-server", "estado": "activo"})
        elif self.path == "/api/estado":
            self.send_json(200, self.node.state)
        else:
            self.send_json(404, {"error": "Ruta no encontrada."})

    def do_OPTIONS(self):
        self.send_response(204)
        self.write_cors()
        self.end_headers()

    def do_POST(self):
        if self.path != "/api/comando":
            self.send_json(404, {"error": "Ruta no encontrada."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            text = str(body.get("texto", "")).strip()
            if not text:
                raise ValueError("El campo 'texto' es obligatorio.")
            intent = interpret(text)
            self.node.publish_intent(intent)
            self.send_json(202, {**intent, "estado": "publicado"})
        except json.JSONDecodeError:
            self.send_json(400, {"error": "El cuerpo debe ser JSON valido."})
        except (ValueError, RuntimeError) as error:
            self.send_json(422, {"error": str(error)})

    def send_json(self, status, payload):
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.write_cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def write_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def log_message(self, format, *args):
        return


def main(args=None):
    rclpy.init(args=args)
    node = IntentNode()
    Handler.node = node
    server = ThreadingHTTPServer(("0.0.0.0", 8090), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    node.get_logger().info("Servidor LLM listo en :8090")
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
