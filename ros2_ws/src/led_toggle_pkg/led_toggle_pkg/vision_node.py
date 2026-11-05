"""Vision: lee la camara del celular (MJPEG/RTSP), detecta objetos con YOLO-World
(vocabulario abierto) y publica /detections. Sirve el video anotado en :8091/stream."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import rclpy
from rclpy.node import Node
from std_msgs.msg import String
from ultralytics import YOLOWorld

CAMERA_URL = os.getenv("CAMERA_URL", "")
MODEL = os.getenv("YOLO_MODEL", "yolov8s-worldv2.pt")
BASE = [c.strip() for c in os.getenv(
    "BASE_CLASSES",
    "chair,book,notebook,bottle,cup,laptop,backpack,person,table,cell phone").split(",") if c.strip()]
CONF = float(os.getenv("VISION_CONF", "0.25"))
IMGSZ = int(os.getenv("VISION_IMGSZ", "480"))
PORT = 8091


class VisionNode(Node):
    def __init__(self):
        super().__init__("vision_node")
        self.pub = self.create_publisher(String, "detections", 10)
        self.create_subscription(String, "goal_object", self.on_goal, 10)
        self.pending = None
        self.frame, self.fid, self.cam_ok = None, 0, False
        self.jpeg = None
        self.lock = threading.Lock()
        threading.Thread(target=self.reader, daemon=True).start()

    def on_goal(self, msg):
        self.pending = msg.data.strip().lower()

    def reader(self):
        cap = None
        while True:
            if cap is None or not cap.isOpened():
                cap = cv2.VideoCapture(CAMERA_URL) if CAMERA_URL else None
                if cap is None or not cap.isOpened():
                    self.cam_ok = False
                    time.sleep(2)
                    continue
            ok, frame = cap.read()      # lee sin parar: nos quedamos con el ultimo cuadro
            if not ok:
                cap.release()
                cap, self.cam_ok = None, False
                continue
            with self.lock:
                self.frame, self.fid, self.cam_ok = frame, self.fid + 1, True

    def latest(self):
        with self.lock:
            return self.frame, self.fid


class Stream(BaseHTTPRequestHandler):
    vision = None

    def do_GET(self):
        if self.path != "/stream":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        try:
            while True:
                jpg = self.vision.jpeg
                if jpg:
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        return


def main(args=None):
    rclpy.init(args=args)
    node = VisionNode()
    Stream.vision = node
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Stream)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    model = YOLOWorld(MODEL)
    classes = list(BASE)
    model.set_classes(classes)
    node.get_logger().info(f"Vision lista. Camara: {CAMERA_URL or '(sin CAMERA_URL)'}")
    last_fid = -1
    try:
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.0)
            if node.pending is not None:
                goal, node.pending = node.pending, None
                wanted = BASE + ([goal] if goal and goal not in BASE else [])
                if wanted != classes:
                    classes = wanted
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
            last_fid = fid
            res = model.predict(frame, conf=CONF, imgsz=IMGSZ, verbose=False)[0]
            h, w = frame.shape[:2]
            objs = []
            for b in res.boxes:
                x1, y1, x2, y2 = [float(v) for v in b.xyxy[0].tolist()]
                label, conf = res.names[int(b.cls[0])], float(b.conf[0])
                objs.append({"label": label, "conf": conf, "box": [x1, y1, x2, y2]})
                cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), (0, 200, 120), 2)
                cv2.putText(frame, f"{label} {conf:.2f}", (int(x1), max(15, int(y1) - 6)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 200, 120), 2)
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if ok:
                node.jpeg = buf.tobytes()
            node.pub.publish(String(data=json.dumps({"w": w, "h": h, "objects": objs, "cam": True})))
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
