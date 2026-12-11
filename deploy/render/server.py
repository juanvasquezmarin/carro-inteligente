"""Backend de IA para Render: LLM + VLM en un solo contenedor.

Render solo publica un puerto (`$PORT`), asi que aqui corre un enrutador que
manda `/llm/*` al servicio LLM (8101) y `/vlm/*` al VLM (8102). Son los mismos
modulos que usa el carro en local, sin ROS ni hardware: solo hablan con
OpenCode Go.
"""
import json
import os
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import llm_service
import vlm_service

PORT = int(os.getenv("PORT", "8080"))
TIMEOUT = float(os.getenv("IA_TIMEOUT", "150"))
RUTAS = (("/llm/", 8101), ("/vlm/", 8102))


def arrancar(modulo, puerto, etiqueta):
    servidor = ThreadingHTTPServer(("127.0.0.1", puerto), modulo.Handler)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    print(f"{etiqueta} interno en :{puerto}", flush=True)


class Handler(BaseHTTPRequestHandler):
    def send_json(self, estado, payload):
        cuerpo = json.dumps(payload).encode("utf-8")
        self.send_response(estado)
        self.cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path in ("/", "/health"):
            self.send_json(200, {
                "servicio": "carro-ia",
                "llm": "/llm/*",
                "vlm": "/vlm/*",
                "modelos": {"llm": llm_service.MODEL, "vlm": vlm_service.MODEL},
                "clave": bool(os.getenv("OPENCODE_API_KEY")),
            })
        else:
            self.reenviar()

    def do_POST(self):
        self.reenviar()

    def reenviar(self):
        destino = None
        for prefijo, puerto in RUTAS:
            if self.path.startswith(prefijo):
                destino = f"http://127.0.0.1:{puerto}{self.path}"
                break
        if destino is None:
            self.send_json(404, {"error": "Ruta no encontrada."})
            return

        largo = int(self.headers.get("Content-Length") or 0)
        cuerpo = self.rfile.read(largo) if largo else None
        peticion = urllib.request.Request(
            destino, data=cuerpo, method=self.command,
            headers={"Content-Type": self.headers.get("Content-Type", "application/json")})
        try:
            with urllib.request.urlopen(peticion, timeout=TIMEOUT) as respuesta:
                datos = respuesta.read()
                tipo = respuesta.headers.get("Content-Type", "application/json")
                estado = respuesta.status
        except urllib.error.HTTPError as error:
            datos = error.read()
            tipo = error.headers.get("Content-Type", "application/json")
            estado = error.code
        except Exception as error:  # red, DNS, timeout del servicio interno
            self.send_json(502, {"error": f"Servicio de IA no disponible: {error}"})
            return

        self.send_response(estado)
        self.cors()
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def log_message(self, formato, *args):
        print(f"{self.command} {self.path} -> {args[1] if len(args) > 1 else ''}", flush=True)


def main():
    arrancar(llm_service, 8101, "LLM")
    arrancar(vlm_service, 8102, "VLM")
    servidor = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Backend de IA listo en :{PORT}", flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        servidor.shutdown()


if __name__ == "__main__":
    main()
