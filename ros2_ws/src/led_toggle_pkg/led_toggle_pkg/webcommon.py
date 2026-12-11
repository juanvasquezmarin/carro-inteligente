"""Utilidades comunes de los servicios web del carro: HTTP, JSON y llamadas al
proveedor (OpenCode Go, API compatible con OpenAI)."""
import base64
import json
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

API_URL = os.getenv("OPENCODE_URL", "https://opencode.ai/inference/go/openai/v1/chat/completions")
API_KEY = os.getenv("OPENCODE_API_KEY", "")
SESSION = os.getenv("OPENCODE_SESSION", "carro-esp32")


def http_json(url, payload=None, timeout=60):
    """GET si payload es None, POST JSON si no."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    request = urllib.request.Request(
        url, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


def http_bytes(url, timeout=10):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read()


def chat(messages, model, timeout=90, temperature=0):
    """Una generacion de texto (o vision) en OpenCode Go."""
    if not API_KEY:
        raise RuntimeError("Falta la variable OPENCODE_API_KEY.")
    body = json.dumps({
        "model": model,
        "temperature": temperature,
        "messages": messages,
    }).encode("utf-8")
    request = urllib.request.Request(
        API_URL, data=body,
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
            "x-opencode-session": SESSION,
            "User-Agent": "carro-esp32/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")[:200]
        raise RuntimeError(f"OpenCode Go HTTP {error.code}: {details}") from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"Sin conexion con OpenCode Go: {error.reason}") from error
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise RuntimeError("Respuesta del modelo sin contenido.") from error


def snapshot_b64(url, ancho=640, timeout=10):
    """Foto de la camara local en base64. Permite que un VLM remoto (Render) no
    necesite acceso a la red del carro: la imagen viaja en la peticion."""
    jpeg = http_bytes(f"{url}/snapshot?w={ancho}", timeout=timeout)
    return base64.b64encode(jpeg).decode("ascii")


def vision_message(pregunta, jpeg):
    """Mensaje multimodal (texto + imagen JPEG)."""
    b64 = base64.b64encode(jpeg).decode("ascii")
    return [{
        "role": "user",
        "content": [
            {"type": "text", "text": pregunta},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ],
    }]


class JsonHandler(BaseHTTPRequestHandler):
    """Base para los servicios: respuestas JSON con CORS y sin logs ruidosos."""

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

    def do_OPTIONS(self):
        self.send_response(204)
        self.write_cors()
        self.end_headers()

    def body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not length:
            return {}
        return json.loads(self.rfile.read(length))

    def log_message(self, *args):
        return
