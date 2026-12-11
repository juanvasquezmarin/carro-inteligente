"""Navegacion por servo visual: BUSCANDO -> ALINEANDO -> APROXIMANDO -> LLEGADO.

Es el UNICO nodo que publica en /motor_command (a 10 Hz, porque el firmware
frena si pasa 1 s sin comandos). El movimiento es "pulso y pausa": el carro
se mueve un instante, se detiene y espera una deteccion fresca de la camara.
"""
import json
import os
import time

import rclpy
from geometry_msgs.msg import Vector3
from rclpy.node import Node
from std_msgs.msg import String


def env(name, default):
    return float(os.getenv(name, default))


STOP_CM = env("NAV_STOP_CM", 20)            # freno por software (el ESP32 frena a 15)
ARRIVE_CM = env("NAV_ARRIVE_CM", 25)        # distancia de llegada al objeto
CLOSE_CM = env("NAV_CLOSE_CM", 50)          # "estoy cerca": el objeto puede salir de cuadro
CONF_MIN = env("NAV_CONF_MIN", 0.35)
TURN_S = env("NAV_TURN_S", 0.35)            # duracion del pulso de giro al buscar
FWD_S = env("NAV_FWD_S", 0.6)               # duracion del pulso de avance al aproximar
SETTLE_S = env("NAV_SETTLE_S", 0.9)         # pausa para que la camara vea sin movimiento
MANUAL_S = env("NAV_MANUAL_S", 2.0)         # duracion de un comando manual
TURNS_PER_REV = int(env("NAV_TURNS_PER_REV", 14))   # pulsos de giro ~ una vuelta
SEARCH_TIMEOUT = env("NAV_SEARCH_TIMEOUT", 150)
ALIGN_TOL = env("NAV_ALIGN_TOL", 0.15)
APPROACH_TOL = env("NAV_APPROACH_TOL", 0.30)
LOST_S = env("NAV_LOST_S", 3.0)


class NavNode(Node):
    def __init__(self):
        super().__init__("nav_node")
        self.pub_cmd = self.create_publisher(String, "motor_command", 10)
        self.pub_goal = self.create_publisher(String, "goal_object", 10)
        self.pub_state = self.create_publisher(String, "nav_state", 10)
        self.create_subscription(String, "intent", self.on_intent, 10)
        self.create_subscription(String, "detections", self.on_det, 10)
        self.create_subscription(Vector3, "distance", self.on_dist, 10)

        now = time.monotonic()
        self.state, self.goal, self.msg = "IDLE", "", "Listo."
        self.dist = [None, None, None]
        self.dist_rx = 0.0
        self.det, self.det_rx = None, 0.0
        self.seq, self.seq_end = [], 0.0
        self.cur, self.still_since = "detener", now
        self.t_state = self.last_seen = now
        self.search_turns = 0
        self.create_timer(0.1, self.tick)
        self.create_timer(0.1, self.publish_state)   # 10 Hz: la web se siente al dia
        self.get_logger().info("Navegacion lista.")

    # ---------- entradas ----------
    def on_dist(self, m):
        self.dist = [v if v > 0 else None for v in (m.x, m.y, m.z)]
        self.dist_rx = time.monotonic()

    def on_det(self, m):
        try:
            self.det = json.loads(m.data)
            self.det_rx = time.monotonic()
        except json.JSONDecodeError:
            pass

    def on_intent(self, m):
        try:
            it = json.loads(m.data)
        except json.JSONDecodeError:
            return
        action = it.get("accion")
        self.clear()
        if action == "ir_a":
            self.set_goal(it["objeto"])
            self.search_turns = 0
            self.set_state("BUSCANDO", f"Buscando: {self.goal}")
        elif action == "mover":
            self.set_goal("")
            self.set_state("MANUAL", f"Manual: {it['comando']}")
            self.run([(it["comando"], MANUAL_S), ("detener", 0.1)])
        else:
            self.set_goal("")
            self.set_state("IDLE", "Detenido.")

    # ---------- utilidades ----------
    def set_goal(self, goal):
        self.goal = goal
        self.pub_goal.publish(String(data=goal))

    def set_state(self, state, msg=None):
        self.state, self.t_state = state, time.monotonic()
        if msg:
            self.msg = msg
            self.get_logger().info(f"{state}: {msg}")

    def set_cur(self, cmd):
        if cmd == "detener" and self.cur != "detener":
            self.still_since = time.monotonic()
        self.cur = cmd

    def clear(self):
        self.seq, self.seq_end = [], 0.0
        self.set_cur("detener")

    def run(self, steps):
        self.seq = list(steps)

    def busy(self, now):
        return bool(self.seq) or now < self.seq_end

    def advance(self, now):
        if now >= self.seq_end:
            if self.seq:
                cmd, dur = self.seq.pop(0)
                self.set_cur(cmd)
                self.seq_end = now + dur
            else:
                self.set_cur("detener")

    def target(self, now):
        """Mejor deteccion del objetivo, medida con el carro quieto."""
        if not self.goal or not self.det:
            return None
        if now - self.det_rx > 1.0 or self.det_rx < self.still_since + 0.25:
            return None
        best = None
        for o in self.det.get("objects", []):
            if o["label"] == self.goal and o["conf"] >= CONF_MIN:
                if best is None or o["conf"] > best["conf"]:
                    best = o
        return best

    def err(self, det):
        x1, _, x2, _ = det["box"]
        half = self.det["w"] / 2
        return ((x1 + x2) / 2 - half) / half     # -1 izquierda ... +1 derecha

    def avoid(self):
        left = self.dist[0] or 200
        right = self.dist[2] or 200
        turn = "izquierda" if left >= right else "derecha"
        self.run([(turn, 0.6), ("detener", SETTLE_S)])

    # ---------- bucle principal ----------
    def tick(self):
        now = time.monotonic()
        self.advance(now)
        # Normalmente se decide al terminar cada pulso, pero si durante la pausa
        # llega una deteccion del objetivo con el carro ya quieto, se aprovecha
        # de inmediato (si no, un objeto que pasa por el campo de vision entre
        # dos comprobaciones se pierde).
        if not self.busy(now) or (self.cur == "detener" and self.target(now)):
            self.logic(now)
            self.advance(now)
        c = self.dist[1] if now - self.dist_rx < 2.0 else None
        if self.cur == "adelante" and c is not None and c < STOP_CM:
            self.clear()
            self.msg = f"Obstaculo a {c:.0f} cm: freno."
        self.pub_cmd.publish(String(data=self.cur))

    def logic(self, now):
        if self.state == "MANUAL":
            self.set_state("IDLE", "Listo.")
            return
        if self.state not in ("BUSCANDO", "ALINEANDO", "APROXIMANDO"):
            return
        det = self.target(now)
        if det:
            self.last_seen = now
        c = self.dist[1]
        if self.state == "BUSCANDO":
            self.buscar(now, det, c)
        elif self.state == "ALINEANDO":
            self.alinear(now, det)
        else:
            self.aproximar(now, det, c)

    def buscar(self, now, det, c):
        if det:
            self.set_state("ALINEANDO", f"Vi {self.goal}: alineando.")
            return
        if now - self.t_state > SEARCH_TIMEOUT:
            self.set_state("NO_ENCONTRADO", f"No encontre: {self.goal}")
            self.set_goal("")
            return
        if self.search_turns >= TURNS_PER_REV:      # vuelta completa sin verlo
            self.search_turns = 0
            if c is None or c > 40:
                self.run([("adelante", 1.2), ("detener", SETTLE_S)])
            else:
                self.avoid()
            return
        self.search_turns += 1
        self.run([("izquierda", TURN_S), ("detener", SETTLE_S)])

    def alinear(self, now, det):
        if det is None:
            if now - self.last_seen > LOST_S:
                self.set_state("BUSCANDO", f"Perdi {self.goal}: buscando.")
            else:
                self.run([("detener", 0.4)])
            return
        e = self.err(det)
        if abs(e) <= ALIGN_TOL:
            self.set_state("APROXIMANDO", f"Aproximando a {self.goal}.")
            return
        turn = "izquierda" if e < 0 else "derecha"
        self.run([(turn, 0.1 + 0.25 * min(1.0, abs(e))), ("detener", SETTLE_S)])

    def aproximar(self, now, det, c):
        if det is None:
            if c is not None and c < CLOSE_CM and now - self.last_seen < 6:
                self.llegar("objeto fuera de cuadro por cercania")
            elif now - self.last_seen > LOST_S:
                self.set_state("BUSCANDO", f"Perdi {self.goal}: buscando.")
            else:
                self.run([("detener", 0.4)])
            return
        _, y1, _, y2 = det["box"]
        if (c is not None and c <= ARRIVE_CM) or (y2 - y1) / self.det["h"] > 0.75:
            self.llegar("distancia alcanzada")
            return
        if abs(self.err(det)) > APPROACH_TOL:
            self.set_state("ALINEANDO", "Corrigiendo rumbo.")
            return
        self.run([("adelante", FWD_S), ("detener", SETTLE_S)])

    def llegar(self, motivo):
        self.clear()
        self.set_state("LLEGADO", f"Llegue a: {self.goal} ({motivo}).")

    # ---------- telemetria ----------
    def publish_state(self):
        now = time.monotonic()
        dets = []
        if self.det and now - self.det_rx < 1.5:
            dets = [{"label": o["label"], "conf": round(o["conf"], 2)}
                    for o in self.det.get("objects", [])]
        # Si la placa lleva >2 s sin publicar, no mostrar distancias viejas
        # (parecia que el centro estaba "siempre a 6 cm" tras desconectarse).
        dist = self.dist if now - self.dist_rx < 2.0 else [None, None, None]
        payload = {
            "estado": self.state,
            "objetivo": self.goal,
            "mensaje": self.msg,
            "comando": self.cur,
            "distancias": {"izq": dist[0], "centro": dist[1], "der": dist[2]},
            "detecciones": dets,
            "camara": bool(self.det and self.det.get("cam") and now - self.det_rx < 2.0),
        }
        self.pub_state.publish(String(data=json.dumps(payload)))


def main(args=None):
    rclpy.init(args=args)
    node = NavNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.pub_cmd.publish(String(data="detener"))
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
