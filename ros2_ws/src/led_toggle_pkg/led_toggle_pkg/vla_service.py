"""Servicio VLA (modular): percibir -> razonar -> actuar.

- Percibe: /detections (detector) y /distance (ultrasonidos).
- Razona: geometria para centrar/aproximar; VLM para decidir hacia donde buscar;
  LLM como planificador de respaldo.
- Actua: publica en /intent (nav_node es el unico que mueve motores).
Expone /vla/start, /vla/stop y /vla/status en el puerto 8103."""
import json
import os
import re
import threading
import time
from http.server import ThreadingHTTPServer
from threading import Thread

import rclpy
from geometry_msgs.msg import Vector3
from rclpy.node import Node
from std_msgs.msg import String

from webcommon import JsonHandler, http_json, snapshot_b64

PORT = 8103
LLM_URL = os.getenv("LLM_URL", "http://llm:8101")
VLM_URL = os.getenv("VLM_URL", "http://vlm:8102")
VISION_URL = os.getenv("VISION_URL", "http://vision:8091")
PERIOD = float(os.getenv("VLA_PERIOD", "2.0"))
CONF_MIN = float(os.getenv("VLA_CONF_MIN", "0.35"))
STOP_CM = float(os.getenv("VLA_STOP_CM", "25"))
HINT_EVERY = float(os.getenv("VLA_HINT_S", "8.0"))


class VlaNode(Node):
    def __init__(self):
        super().__init__("vla_node")
        self.pub = self.create_publisher(String, "intent", 10)
        self.create_subscription(String, "detections", self.on_det, 10)
        self.create_subscription(Vector3, "distance", self.on_dist, 10)
        self.det = {"w": 1, "h": 1, "objects": []}
        self.det_rx = 0.0
        self.dist = [None, None, None]
        self.lock = threading.Lock()
        self.activo = False
        self.objetivo = ""
        self.paso = 0
        self.accion = "detener"
        self.motivo = "inactivo"
        self.descripcion = ""
        self.historial = []
        self.last_action = 0.0
        self.last_hint = 0.0
        self.create_timer(0.5, self.tick)

    # ---------- percepcion ----------
    def on_det(self, msg):
        try:
            self.det = json.loads(msg.data)
            self.det_rx = time.monotonic()
        except json.JSONDecodeError:
            pass

    def on_dist(self, msg):
        self.dist = [v if v > 0 else None for v in (msg.x, msg.y, msg.z)]

    def buscar_objetivo(self):
        with self.lock:
            det = self.det if time.monotonic() - self.det_rx < 1.0 else None
        if not det:
            return None
        mejor = None
        for obj in det.get("objects", []):
            if obj["label"] == self.objetivo and obj["conf"] >= CONF_MIN:
                if mejor is None or obj["conf"] > mejor["conf"]:
                    mejor = obj
        return (mejor, det) if mejor else None

    # ---------- razonamiento ----------
    def geometria(self, obj, det):
        x1, _, x2, _ = obj["box"]
        err = ((x1 + x2) / 2 - det["w"] / 2) / (det["w"] / 2)
        centro = self.dist[1]
        if abs(err) > 0.3:
            return ("izquierda" if err < 0 else "derecha"), f"centrando (error {err:+.2f})"
        if centro is not None and centro <= STOP_CM:
            return "detener", f"obstaculo a {centro:.0f} cm"
        if obj["conf"] >= 0.6 and centro is not None and centro <= 40:
            return "detener", f"llegue al {self.objetivo} ({centro:.0f} cm)"
        return "adelante", "objetivo centrado, aproximando"

    def pista_vlm(self):
        """Pregunta al VLM hacia donde girar. Solo de vez en cuando (es lento)."""
        ahora = time.monotonic()
        if ahora - self.last_hint < HINT_EVERY:
            return None
        self.last_hint = ahora
        pregunta = (f"El robot busca un {self.objetivo}. No lo ve en el centro. "
                    "Responde solo con una palabra: IZQUIERDA, DERECHA o ADELANTE.")
        payload = {"pregunta": pregunta}
        try:
            # La foto viaja al VLM: puede estar en Render, lejos de la camara.
            payload["imagen"] = snapshot_b64(VISION_URL)
        except Exception:
            pass
        try:
            out = http_json(f"{VLM_URL}/vlm/describe", payload, timeout=90)
            self.descripcion = out.get("descripcion", "")
            texto = self.descripcion.upper()
            for accion in ("IZQUIERDA", "DERECHA", "ADELANTE", "DETENER"):
                if accion in texto:
                    return accion.lower(), f"VLM: {self.descripcion[:120]}"
        except Exception as error:
            self.descripcion = f"VLM no disponible: {error}"
        try:
            out = http_json(f"{LLM_URL}/llm/decide", {
                "objetivo": self.objetivo,
                "escena": {"descripcion_vlm": self.descripcion,
                           "distancias_cm": {"izq": self.dist[0], "centro": self.dist[1],
                                             "der": self.dist[2]}},
            }, timeout=90)
            if out.get("accion") in ("izquierda", "derecha", "adelante"):
                return out["accion"], f"LLM: {out.get('motivo', '')}"
        except Exception:
            pass
        return None

    # ---------- actuacion ----------
    def tick(self):
        if not self.activo:
            return
        ahora = time.monotonic()
        if ahora - self.last_action < PERIOD:
            return
        self.last_action = ahora
        self.paso += 1

        visto = self.buscar_objetivo()
        if visto:
            accion, motivo = self.geometria(*visto)
        else:
            accion, motivo = "izquierda", "no lo veo: giro buscando"
            pista = self.pista_vlm()
            if pista:
                accion, motivo = pista

        if accion == "detener":
            self.activo = False
            self.motivo = motivo
            self.accion = "detener"
        else:
            self.accion, self.motivo = accion, motivo
            self.pub.publish(String(data=json.dumps({"accion": "mover", "comando": accion})))
        self.historial.append({"paso": self.paso, "accion": accion, "motivo": motivo})
        self.historial = self.historial[-20:]

    def estado(self):
        return {
            "activo": self.activo,
            "objetivo": self.objetivo,
            "paso": self.paso,
            "accion": self.accion,
            "motivo": self.motivo,
            "descripcion": self.descripcion,
            "historial": self.historial,
        }

    def traducir(self, texto):
        """Objetivo en lenguaje natural -> etiqueta en ingles del detector."""
        try:
            out = http_json(f"{LLM_URL}/llm/intent", {"texto": f"busca {texto}"}, timeout=60)
            if out.get("accion") == "ir_a" and out.get("objeto"):
                return out["objeto"]
        except Exception:
            pass
        return texto.strip().lower()

    def iniciar(self, objetivo):
        self.objetivo = self.traducir(objetivo)
        self.activo = True
        self.paso = 0
        self.historial = []
        self.last_action = 0.0
        self.last_hint = 0.0
        self.motivo = f"buscando {objetivo}"
        self.accion = "detener"
        self.pub.publish(String(data=json.dumps({"accion": "ir_a", "objeto": objetivo})))

    def detener(self):
        self.activo = False
        self.accion, self.motivo = "detener", "detenido por el usuario"
        self.pub.publish(String(data=json.dumps({"accion": "detener"})))


class Handler(JsonHandler):
    node = None

    def do_GET(self):
        if self.path in ("/vla/status", "/vla/health"):
            self.send_json(200, self.node.estado())
        else:
            self.send_json(404, {"error": "Ruta no encontrada."})

    def do_POST(self):
        try:
            body = self.body()
        except json.JSONDecodeError:
            self.send_json(400, {"error": "JSON invalido."})
            return
        if self.path == "/vla/start":
            objetivo = str(body.get("objetivo", "")).strip().lower()
            if not objetivo:
                self.send_json(422, {"error": "Falta 'objetivo'."})
                return
            self.node.iniciar(objetivo)
            self.send_json(200, self.node.estado())
        elif self.path == "/vla/stop":
            self.node.detener()
            self.send_json(200, self.node.estado())
        else:
            self.send_json(404, {"error": "Ruta no encontrada."})


def main():
    rclpy.init()
    node = VlaNode()
    Handler.node = node
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    node.get_logger().info(f"VLA listo en :{PORT}")
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
