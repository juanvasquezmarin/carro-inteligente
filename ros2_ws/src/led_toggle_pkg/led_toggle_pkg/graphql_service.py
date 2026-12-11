"""Servicio GraphQL: unifica robot, VLM y VLA en un solo esquema.
Expone POST/GET /graphql en el puerto 8104."""
import json
import os
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from graphql import build_schema, graphql_sync

from webcommon import JsonHandler, http_json, snapshot_b64

PORT = 8104
COMMAND_URL = os.getenv("COMMAND_URL", "http://command-server:8090")
VLM_URL = os.getenv("VLM_URL", "http://vlm:8102")
VLA_URL = os.getenv("VLA_URL", "http://vla:8103")
VISION_URL = os.getenv("VISION_URL", "http://vision:8091")

SDL = """
type Distancias { izq: Float, centro: Float, der: Float }
type Deteccion { label: String!, conf: Float! }
type Robot {
  estado: String!
  objetivo: String!
  mensaje: String!
  comando: String!
  camara: Boolean!
  distancias: Distancias!
  detecciones: [Deteccion!]!
}
type VLM { descripcion: String!, modelo: String!, pregunta: String! }
type PasoVLA { paso: Int!, accion: String!, motivo: String! }
type VLA {
  activo: Boolean!
  objetivo: String!
  paso: Int!
  accion: String!
  motivo: String!
  descripcion: String!
  historial: [PasoVLA!]!
}
type Query {
  robot: Robot!
  vlm: VLM!
  vla: VLA!
}
type Mutation {
  comando(texto: String!): String!
  describir(pregunta: String): VLM!
  iniciarVLA(objetivo: String!): VLA!
  detenerVLA: VLA!
}
"""

schema = build_schema(SDL)


def robot(root, info):
    return http_json(f"{COMMAND_URL}/api/estado", timeout=10)


def vlm(root, info):
    return http_json(f"{VLM_URL}/vlm/last", timeout=10)


def vla(root, info):
    return http_json(f"{VLA_URL}/vla/status", timeout=10)


def comando(root, info, texto):
    return json.dumps(http_json(f"{COMMAND_URL}/api/comando", {"texto": texto}, timeout=120))


def describir(root, info, pregunta=None):
    # La foto se toma aqui (red local) y viaja en la peticion: asi el VLM puede
    # estar en Render sin acceso a la camara del carro.
    payload = {"pregunta": pregunta}
    try:
        payload["imagen"] = snapshot_b64(VISION_URL)
    except Exception as error:
        raise RuntimeError(
            "La camara no esta disponible: abre IP Webcam en el celular "
            f"({error})") from error
    return http_json(f"{VLM_URL}/vlm/describe", payload, timeout=120)


def iniciar_vla(root, info, objetivo):
    return http_json(f"{VLA_URL}/vla/start", {"objetivo": objetivo}, timeout=30)


def detener_vla(root, info):
    return http_json(f"{VLA_URL}/vla/stop", {}, timeout=30)


schema.query_type.fields["robot"].resolve = robot
schema.query_type.fields["vlm"].resolve = vlm
schema.query_type.fields["vla"].resolve = vla
schema.mutation_type.fields["comando"].resolve = comando
schema.mutation_type.fields["describir"].resolve = describir
schema.mutation_type.fields["iniciarVLA"].resolve = iniciar_vla
schema.mutation_type.fields["detenerVLA"].resolve = detener_vla


def ejecutar(query, variables=None):
    result = graphql_sync(schema, query, variable_values=variables)
    out = {}
    if result.data is not None:
        out["data"] = result.data
    if result.errors:
        out["errors"] = [{"message": e.message} for e in result.errors]
    return out


class Handler(JsonHandler):
    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/graphql", "/graphql/health"):
            params = parse_qs(url.query)
            query = params.get("query", [""])[0]
            if not query:
                self.send_json(200, {"servicio": "graphql", "endpoint": "POST /graphql"})
                return
            self.send_json(200, ejecutar(query))
        else:
            self.send_json(404, {"error": "Ruta no encontrada."})

    def do_POST(self):
        if self.path != "/graphql":
            self.send_json(404, {"error": "Ruta no encontrada."})
            return
        try:
            body = self.body()
        except json.JSONDecodeError:
            self.send_json(400, {"error": "JSON invalido."})
            return
        query = body.get("query", "")
        if not query:
            self.send_json(422, {"error": "Falta 'query'."})
            return
        self.send_json(200, ejecutar(query, body.get("variables")))


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"GraphQL listo en :{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
