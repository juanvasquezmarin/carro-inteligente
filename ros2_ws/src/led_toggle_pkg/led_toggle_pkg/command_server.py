"""API HTTP del robot + enlace con el servicio LLM. Traduce la orden a una
intencion JSON y la publica en /intent. El movimiento lo hace nav_node."""
import json
import os
import re
from http.server import ThreadingHTTPServer
from threading import Thread

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

from llm_service import local_intent
from webcommon import JsonHandler, http_json

LLM_URL = os.getenv("LLM_URL", "http://llm:8101")
STOP_WORDS = re.compile(r"\b(detente|detener|detenerse|deten|alto|stop|frena|frenar|parar)\b")


def interpret(text):
    # Parar nunca depende del LLM ni de internet.
    if STOP_WORDS.search(text.lower()) or text.strip().lower() == "para":
        return {"accion": "detener"}
    # Ordenes conocidas: se responden al instante (sin esperar al LLM, que puede
    # tardar varios segundos o estar despertando en Render).
    local = local_intent(text)
    if local:
        return local
    try:
        return http_json(f"{LLM_URL}/llm/intent", {"texto": text}, timeout=120)
    except Exception as error:
        raise RuntimeError(f"Servicio LLM no disponible: {error}") from error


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


class Handler(JsonHandler):
    node = None

    def do_GET(self):
        if self.path in ("/", "/health", "/api/health"):
            self.send_json(200, {"servicio": "carro-command-server", "estado": "activo"})
        elif self.path == "/api/estado":
            self.send_json(200, self.node.state)
        else:
            self.send_json(404, {"error": "Ruta no encontrada."})

    def do_POST(self):
        if self.path != "/api/comando":
            self.send_json(404, {"error": "Ruta no encontrada."})
            return
        try:
            body = self.body()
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

    def log_message(self, format, *args):
        return


def main(args=None):
    rclpy.init(args=args)
    node = IntentNode()
    Handler.node = node
    server = ThreadingHTTPServer(("0.0.0.0", 8090), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    node.get_logger().info(f"Servidor del robot listo en :8090 (LLM: {LLM_URL})")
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
