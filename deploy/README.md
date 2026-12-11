# Despliegue: frontend en local + backend de IA en Render

AWS se retiró (Lightsail y ECR borrados). La web se sirve desde tu PC y solo la IA
vive en Internet:

```
 Navegador ──► http://127.0.0.1:8080  (tu PC)
                 │
                 ├─ /            frontend estático
                 ├─ /api /vla    command-server + nav (robot)
                 ├─ /snapshot    cámara del celular
                 └─ /graphql     agrega robot + VLM + VLA
                        │
                        └─ HTTPS ─► Render: LLM + VLM
```

| Pieza | Dónde |
|---|---|
| Frontend + gateway | tu PC (`gateway/nginx.conf`, `frontend/`) |
| Robot, visión, GraphQL, VLA | tu PC (contenedores de `docker-compose.yml`) |
| LLM + VLM | **Render** (`carro-ia`) |
| Imagen del backend | Docker Hub (`juanpablovasquez/carro-ia:latest`) |

## Estado actual (ya desplegado)

| Dato | Valor |
|---|---|
| Servicio Render | `carro-ia` · plan free · Virginia (US East) |
| URL | **https://carro-ia-jzd2.onrender.com** |
| Imagen | `docker.io/juanpablovasquez/carro-ia:latest` |
| `IA_URL` en `.env` | `https://carro-ia-jzd2.onrender.com` |
| Variables en Render | `OPENCODE_API_KEY`, `OPENCODE_MODEL`, `OPENCODE_MODEL_FALLBACK`, `VLM_MODEL` |

El servicio está creado con **Existing Image** (no con Git): Render baja la imagen
pública de Docker Hub. Así no hace falta repositorio ni túnel.

## Conectar (o reconectar) el carro

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy\render\conectar.ps1 -Url "https://carro-ia-jzd2.onrender.com"
```

Comprueba `/health`, escribe `IA_URL` en `.env` y recrea
`command-server`, `vla`, `graphql` e `ia-keepalive`. Después:

```powershell
.\start.ps1
# abre http://127.0.0.1:8080
```

Para volver a la IA local: deja `IA_URL=` vacía en `.env` y
`docker compose up -d --force-recreate command-server vla graphql`.

## Actualizar el backend

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy\render\actualizar.ps1
```

Construye la imagen, la sube a Docker Hub y te recuerda pulsar **Manual Deploy**
en Render (`carro-ia` → Manual Deploy → Deploy latest image). Cuando termine, el
carro usa la versión nueva sin tocar nada más.

## Variables

| Variable | Dónde | Qué hace |
|---|---|---|
| `IA_URL` | `.env` local | URL del backend de Render. Vacía = LLM/VLM locales. |
| `OPENCODE_API_KEY` | Render (Environment) | Clave de OpenCode Go. Nunca en git. |
| `OPENCODE_MODEL` / `_FALLBACK` | Render | Modelos de texto. |
| `VLM_MODEL` | Render | Modelo de visión (`qwen4-max`). |

## Cómo evita Render el problema de la cámara

El VLM corre en la nube, pero la cámara está en tu red. Por eso `graphql_service`
y `vla_service` toman la foto (`VISION_URL/snapshot?w=640`) y la envían en base64
dentro de la petición. Render nunca necesita alcanzar tu PC, así que no hace falta
túnel ni abrir puertos. Si la cámara está apagada, GraphQL responde:
«La cámara no está disponible: abre IP Webcam en el celular».

## DNS

`docker-compose.yml` fija `dns: 8.8.8.8 / 1.1.1.1` en los servicios. El DNS del
campus (10.11.13.x) a veces deja de responder y sin eso los contenedores no
resolverían `carro-ia-jzd2.onrender.com`. Los nombres internos de Docker siguen
funcionando igual.

## Plan free de Render

- Duerme a los 15 min sin tráfico; el primer uso tarda ~50 s en despertar.
- `ia-keepalive` hace `GET /health` cada 4 min **mientras el carro está encendido**,
  así no hay esperas durante la demo.
- 512 MB de RAM: sobra para estos dos servicios (Python puro, sin ROS).
- El endpoint es público y no pide credenciales: cualquiera con la URL puede gastar
  tu cuota de OpenCode. Úsalo para la demo y elimínalo al terminar.

## Probar el contenedor en local

```powershell
docker build -f deploy/render/Dockerfile -t carro-ia .
docker run --rm -p 8099:8080 -e OPENCODE_API_KEY=tu-clave carro-ia
# http://127.0.0.1:8099/health
```

## Alternativa: Blueprint desde Git

`render.yaml` describe el mismo servicio para desplegarlo desde un repositorio
Git (Render → New → Blueprint). Sirve si algún día el proyecto se sube a GitHub y
quieres auto-deploy en cada push. No es lo que está en uso ahora.

## Histórico: AWS (retirado)

`deploy/lightsail.ps1`, `deploy/deploy-aws.ps1`, `deploy/Dockerfile`,
`deploy/nginx.conf.template` y `deploy/tunnel.ps1` son de la etapa anterior
(frontend en AWS + túnel al carro). Ya no se usan: los recursos de Lightsail y el
repositorio ECR `carro-frontend` se eliminaron. Se conservan solo como referencia.
