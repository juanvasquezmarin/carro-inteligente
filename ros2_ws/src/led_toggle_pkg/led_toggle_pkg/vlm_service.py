"""Servicio VLM: describe lo que ve la camara usando un modelo vision-lenguaje.
Expone /vlm/describe (POST) y /vlm/last (GET) en el puerto 8102."""
import base64
import json
import os
from http.server import ThreadingHTTPServer

from webcommon import JsonHandler, chat, http_bytes, vision_message

PORT = 8102
MODEL = os.getenv("VLM_MODEL", "gemini-4-argon")
VISION_URL = os.getenv("VISION_URL", "http://vision:8091")
PREGUNTA = "Describe en una frase, en espanol, que se ve en la imagen. Menciona los objetos importantes."

LAST = {"descripcion": "", "modelo": MODEL, "pregunta": ""}


def snapshot():
    return http_bytes(f"{VISION_URL}/snapshot", timeout=10)


def describe(pregunta=None, imagen_b64=None):
    pregunta = (pregunta or PREGUNTA).strip()
    if imagen_b64:
        jpeg = base64.b64decode(imagen_b64)
    else:
        jpeg = snapshot()
    texto = chat(vision_message(pregunta, jpeg), MODEL, timeout=90)
    LAST.update({"descripcion": texto.strip(), "modelo": MODEL, "pregunta": pregunta})
    return dict(LAST)


class Handler(JsonHandler):
    def do_GET(self):
        if self.path in ("/vlm/last", "/vlm/health", "/health"):
            self.send_json(200, dict(LAST))
        elif self.path == "/vlm/snapshot":
            jpeg = snapshot()
            self.send_response(200)
            self.write_cors()
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(jpeg)))
            self.end_headers()
            self.wfile.write(jpeg)
        else:
            self.send_json(404, {"error": "Ruta no encontrada."})

    def do_POST(self):
        if self.path != "/vlm/describe":
            self.send_json(404, {"error": "Ruta no encontrada."})
            return
        try:
            body = self.body()
        except json.JSONDecodeError:
            self.send_json(400, {"error": "El cuerpo debe ser JSON valido."})
            return
        try:
            self.send_json(200, describe(body.get("pregunta"), body.get("imagen")))
        except Exception as error:  # red, camara o modelo
            self.send_json(502, {"error": str(error)})


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"VLM listo en :{PORT} ({MODEL} -> {VISION_URL})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
