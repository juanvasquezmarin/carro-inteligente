"""Vision: lee la camara del celular (MJPEG/RTSP), detecta objetos con YOLOE
(vocabulario abierto: las clases se piden por texto) y publica /detections.
Sirve el video anotado en :8091/stream y el video original sin tocar en :8091/raw."""
import http.client
import json
import os
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import cv2
import rclpy
import torch
from rclpy.node import Node
from std_msgs.msg import String
from ultralytics import YOLOE

CAMERA_URL = os.getenv("CAMERA_URL", "")
CAMARA = urlparse(CAMERA_URL) if CAMERA_URL else None
# Que FFmpeg no acumule cola: queremos siempre el ultimo cuadro.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "fflags;nobuffer|flags;low_delay")
MODEL = os.getenv("YOLO_MODEL", "yoloe-26n-seg.pt")
BASE = [c.strip() for c in os.getenv(
    "BASE_CLASSES",
    "person,chair,dining table,couch,bed,tv,laptop,mouse,keyboard,cell phone,"
    "book,clock,vase,bottle,cup,wine glass,bowl,fork,knife,spoon,potted plant,"
    "backpack,handbag,suitcase,umbrella,sports ball,teddy bear").split(",") if c.strip()]
CONF = float(os.getenv("VISION_CONF", "0.25"))
IMGSZ = int(os.getenv("VISION_IMGSZ", "320"))
FPS = float(os.getenv("VISION_FPS", "3"))       # inferencias por segundo (CPU)
CAM_FPS = float(os.getenv("CAMERA_FPS", "10"))  # frames/s que decodificamos de la camara
STREAM_FPS = float(os.getenv("STREAM_FPS", "15"))  # frames/s que sirve el video anotado
DEBUG = os.getenv("VISION_DEBUG", "") not in ("", "0")
WORK_W = int(os.getenv("VISION_WIDTH", "640"))  # ancho de trabajo (y del video servido)
QUALITY = int(os.getenv("VISION_JPEG_Q", "70"))
THREADS = int(os.getenv("VISION_THREADS", "4"))  # hilos de PyTorch (no saturar el PC)
PORT = 8091


class VisionNode(Node):
    def __init__(self):
        super().__init__("vision_node")
        self.pub = self.create_publisher(String, "detections", 10)
        self.create_subscription(String, "goal_object", self.on_goal, 10)
        self.pending = None
        self.frame, self.fid, self.cam_ok = None, 0, False
        self.boxes = []          # ultimas detecciones (coordenadas del frame de trabajo)
        self.jpeg = None
        self.jpeg_seq = 0
        self.stream_clients = 0   # solo codificamos el video anotado si alguien lo mira
        self.lock = threading.Lock()
        threading.Thread(target=self.reader, daemon=True).start()

    def on_goal(self, msg):
        self.pending = msg.data.strip().lower()

    def reader(self):
        cap = None
        min_dt = 1.0 / CAM_FPS if CAM_FPS > 0 else 0.0
        stream_dt = 1.0 / STREAM_FPS if STREAM_FPS > 0 else 0.0
        last_keep, last_stream = 0.0, 0.0
        lecturas, guardados, last_log = 0, 0, 0.0
        while True:
            if cap is None or not cap.isOpened():
                cap = cv2.VideoCapture(CAMERA_URL) if CAMERA_URL else None
                if cap is None or not cap.isOpened():
                    self.cam_ok = False
                    time.sleep(2)
                    continue
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)   # menos cola dentro de OpenCV
            ok, frame = cap.read()
            if not ok:
                cap.release()
                cap, self.cam_ok = None, False
                continue
            # Drenamos SIEMPRE la camara (si no, se acumulan segundos de cola) y
            # solo procesamos un cuadro cada min_dt.
            now = time.monotonic()
            lecturas += 1
            if DEBUG and now - last_log >= 5.0:
                self.get_logger().info(
                    f"camara: {lecturas / max(now - last_log, 1e-6):.1f} fps de lectura, "
                    f"{guardados / max(now - last_log, 1e-6):.1f} fps guardados")
                lecturas, guardados, last_log = 0, 0, now
            if min_dt and now - last_keep < min_dt:
                continue
            last_keep = now
            h, w = frame.shape[:2]
            if WORK_W and w > WORK_W:   # reducir antes de detectar ahorra CPU
                frame = cv2.resize(frame, (WORK_W, int(h * WORK_W / w)),
                                   interpolation=cv2.INTER_AREA)
            with self.lock:
                self.frame, self.fid, self.cam_ok = frame, self.fid + 1, True
                boxes = list(self.boxes)
            guardados += 1

            # El video se genera aqui, independiente de la inferencia: va fluido
            # aunque el detector solo procese unos pocos fps.
            if stream_dt and self.stream_clients > 0 and now - last_stream >= stream_dt:
                last_stream = now
                img = frame.copy()
                for x1, y1, x2, y2, label, conf in boxes:
                    cv2.rectangle(img, (int(x1), int(y1)), (int(x2), int(y2)), (0, 200, 120), 2)
                    cv2.putText(img, f"{label} {conf:.2f}", (int(x1), max(15, int(y1) - 6)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 200, 120), 2)
                ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
                if ok:
                    self.jpeg, self.jpeg_seq = buf.tobytes(), self.jpeg_seq + 1

    def latest(self):
        with self.lock:
            return self.frame, self.fid


class Stream(BaseHTTPRequestHandler):
    vision = None

    def do_GET(self):
        ruta = self.path.split("?", 1)[0]
        if ruta == "/raw":
            self.raw()
            return
        if ruta == "/snapshot":
            self.snapshot()
            return
        if ruta != "/stream":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        self.vision.stream_clients += 1
        try:
            last = -1
            while True:
                jpg, seq = self.vision.jpeg, self.vision.jpeg_seq
                if jpg and seq != last:
                    last = seq
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                time.sleep(0.01)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.vision.stream_clients -= 1

    def snapshot(self):
        """Un solo fotograma JPEG (para el VLM). Acepta ?w=<ancho> para reducirlo."""
        frame = self.vision.frame if self.vision else None
        if frame is None:
            self.send_error(503, "Sin imagen de la camara")
            return
        ancho = 0
        if "?" in self.path:
            for parte in self.path.split("?", 1)[1].split("&"):
                if parte.startswith("w="):
                    try:
                        ancho = int(parte[2:])
                    except ValueError:
                        pass
        img = frame
        if ancho and frame.shape[1] > ancho:
            alto = int(frame.shape[0] * ancho / frame.shape[1])
            img = cv2.resize(frame, (ancho, alto), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if not ok:
            self.send_error(500, "No se pudo codificar el fotograma")
            return
        jpg = buf.tobytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(jpg)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(jpg)

    def raw(self):
        """Video fluido desde el ultimo cuadro que ya drena el nodo de vision.

        Antes se reenviaba el MJPEG del celular tal cual, lo que abria una
        SEGUNDA conexion al telefono (la otra es la del detector). IP Webcam no
        lleva bien dos streams y acumulaba retraso. Ahora se sirve el cuadro
        fresco del buffer, sin conexiones extra.
        """
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        last = -1
        try:
            while True:
                frame, fid = self.vision.latest()
                if frame is not None and fid != last:
                    last = fid
                    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
                    if ok:
                        jpg = buf.tobytes()
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                        continue
                time.sleep(0.01)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def log_message(self, *args):
        return


def main(args=None):
    torch.set_num_threads(max(1, THREADS))
    cv2.setNumThreads(1)   # decodificar/codificar con 1 hilo: deja CPU al detector
    rclpy.init(args=args)
    node = VisionNode()
    Stream.vision = node
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Stream)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    model = YOLOE(MODEL)
    model.set_classes(BASE)
    node.get_logger().info(
        f"Vision lista (YOLOE). Modelo: {MODEL}. Clases: {BASE}. "
        f"Camara: {CAMERA_URL or '(sin CAMERA_URL)'}")
    classes = list(BASE)
    wanted = set(classes)
    last_fid, last_infer = -1, 0.0
    min_dt = 1.0 / FPS if FPS > 0 else 0.0
    try:
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.0)
            if node.pending is not None:
                goal, node.pending = node.pending, None
                new_classes = BASE + ([goal] if goal and goal not in BASE else [])
                if new_classes != classes:
                    classes = new_classes
                    wanted = set(classes)
                    model.set_classes(classes)
                    node.get_logger().info(f"Vocabulario: {classes}")
            frame, fid = node.latest()
            if frame is None:
                node.pub.publish(String(data=json.dumps({"w": 1, "h": 1, "objects": [], "cam": False})))
                time.sleep(0.5)
                continue
            if fid == last_fid:
                time.sleep(0.02)
                continue
            now = time.monotonic()
            if now - last_infer < min_dt:
                time.sleep(0.02)
                continue
            last_fid, last_infer = fid, now
            t_inf = time.monotonic()
            res = model.predict(frame, conf=CONF, imgsz=IMGSZ, verbose=False)[0]
            if DEBUG:
                node.get_logger().info(f"inferencia {1000 * (time.monotonic() - t_inf):.0f} ms")
            h, w = frame.shape[:2]
            objs, dibujos = [], []
            for b in res.boxes:
                x1, y1, x2, y2 = [float(v) for v in b.xyxy[0].tolist()]
                label, conf = res.names[int(b.cls[0])], float(b.conf[0])
                # Solo publicar objetos que estén en nuestra lista de interés
                if label.lower() in wanted:
                    objs.append({"label": label, "conf": conf, "box": [x1, y1, x2, y2]})
                    dibujos.append((x1, y1, x2, y2, label, conf))
            node.boxes = dibujos
            node.pub.publish(String(data=json.dumps({"w": w, "h": h, "objects": objs, "cam": True})))
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
