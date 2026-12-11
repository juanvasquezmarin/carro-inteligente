# Carro Inteligente — guía de instalación y uso

Carro robot con ESP32 que entiende órdenes en español (LLM), ve con la cámara del celular
(detector de objetos + VLM), ejecuta un bucle VLA y se controla desde una web local.
La IA puede correr en tu PC o en un backend gratuito de Render.

```
 Navegador ──► http://127.0.0.1:8080  (tu PC)
                 │
                 ├─ /            frontend estático
                 ├─ /api /vla    command-server + nav (robot)
                 ├─ /snapshot    cámara del celular
                 ├─ /raw         video fluido (nginx → celular)
                 └─ /graphql     robot + VLM + VLA
                        │
                        └─ HTTPS ─► Render: LLM + VLM (opcional)
```

---

## 1. Requisitos

| Pieza | Detalle |
|---|---|
| PC | Windows 10/11, Docker Desktop **4.101 o superior** |
| ESP32 | Placa ESP32 + L298N + 3 HC-SR04 + chasis con motores |
| Celular | Android con **IP Webcam** (u otra app MJPEG), en la misma red que el PC |
| Cuenta IA | Clave de **OpenCode Go** (<https://opencode.ai/console>) |
| Opcional | Cuenta de Render (plan free) para el backend de IA en la nube |

Software que se instala solo con Docker: ROS 2 Humble, micro-ROS agent, nginx, Python 3.10.

---

## 2. Descargar el proyecto

```powershell
git clone https://github.com/TU-USUARIO/carro-inteligente.git
cd carro-inteligente
```

También puedes descargarlo como ZIP desde el botón **Code → Download ZIP** del repositorio.

---

## 3. Configurar las variables de entorno

```powershell
Copy-Item .env.example .env
notepad .env
```

Rellena:

```ini
OPENCODE_API_KEY=tu-clave-de-opencode-go
OPENCODE_MODEL=deepseek-v4.1-flash
OPENCODE_MODEL_FALLBACK=hungerg-free
CAMERA_URL=http://192.168.137.XXX:8080/video
IA_URL=                      # vacío = LLM/VLM locales; URL de Render = nube
VLM_MODEL=qwen4-max
```

> `.env` está en `.gitignore`: **nunca** se sube al repositorio.

---

## 4. Firmware del ESP32

1. Copia el archivo de ejemplo y rellena tus datos:

   ```powershell
   Copy-Item firmware\esp32_carro\secrets.example.h firmware\esp32_carro\secrets.h
   notepad firmware\esp32_carro\secrets.h
   ```

   ```c
   #define WIFI_SSID "TU_WIFI"
   #define WIFI_PASS "TU_CLAVE_WIFI"
   #define AGENT_IP "192.168.137.1"   // IP del PC dentro del hotspot
   #define OTA_PASS "TU_CLAVE_OTA"
   ```

2. Instala en Arduino IDE: core **esp32** y librería **micro_ros_arduino 2.0.8-humble**.
3. Compila y sube (partición **obligatoria `min_spiffs`** para que quepa el OTA):

   ```powershell
   arduino-cli compile --fqbn "esp32:esp32:esp32:PartitionScheme=min_spiffs" firmware/esp32_carro
   arduino-cli upload  -p COM3 --fqbn "esp32:esp32:esp32:PartitionScheme=min_spiffs" firmware/esp32_carro
   ```

4. Conexiones de los sensores (HC-SR04):

   | Sensor | TRIG | ECHO |
   |---|---|---|
   | Izquierda | GPIO 4 | GPIO 5 |
   | Centro | GPIO 18 | GPIO 19 |
   | Derecha | GPIO 21 | GPIO 22 |

   Cada ECHO pasa por un divisor de tensión (1 kΩ en serie + 2 kΩ a GND). GND común entre
   ESP32, L298N y powerbank. Motores en OUT1/OUT2 y OUT3/OUT4 del L298N.

---

## 5. Red y cámara

1. Enciende el **hotspot de Windows** con nombre `esp32juan` (o cambia el SSID en `secrets.h`).
   El PC queda en `192.168.137.1`.
2. Conecta el celular a ese hotspot.
3. Abre **IP Webcam → Start server** y apunta la URL en `CAMERA_URL`
   (`http://IP_DEL_CELULAR:8080/video`).
4. Recomendado en la app: **640×480**, calidad media, pantalla encendida y sin optimización
   de batería (si no, el stream se corta).

Si el celular cambia de IP:

```powershell
powershell -ExecutionPolicy Bypass -File .\camara.ps1 -Ip 192.168.137.42
```

Actualiza `.env` y reinicia visión + proxy de video.

---

## 6. Levantar el proyecto

La forma corta (arranca Docker, enciende el hotspot, levanta los contenedores y resetea el ESP32):

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

A mano:

```powershell
docker compose up -d
```

Abre **http://127.0.0.1:8080**.

La primera vez, el contenedor `vision` descarga el modelo YOLOE (~300 MB) y CLIP en el
volumen `models`; tarda unos minutos.

### Servicios (docker-compose)

| Servicio | Qué hace | Puerto interno |
|---|---|---|
| `agent` | micro-ROS agent (UDP al ESP32) | 8888/udp |
| `command-server` | API del robot, traduce órdenes | 8090 |
| `nav` | máquina de estados, único que mueve motores | — |
| `vision` | YOLOE + snapshots + video anotado | 8091 |
| `video` | proxy nginx del MJPEG del celular (modo Fluido) | 8081 |
| `llm` | LLM local (OpenCode Go) | 8101 |
| `vlm` | VLM local (imagen + pregunta) | 8102 |
| `vla` | bucle percibir → razonar → actuar | 8103 |
| `graphql` | une robot + VLM + VLA | 8104 |
| `gateway` | nginx: sirve la web y enruta todo | 8080 |
| `ia-keepalive` | mantiene despierto Render | — |

---

## 7. Uso

- «ve y busca una botella», «llévame al cuaderno» → el carro gira, alinea y se aproxima
  hasta ~25 cm.
- «adelante», «atrás», «izquierda», «derecha» → movimiento manual de 2 s.
- «detente» o **PARAR** → frena sin pasar por el LLM.
- **VLM → ¿Qué ves?** → describe la escena con el modelo de visión.
- **VLA** → escribes un objetivo y el carro lo busca solo.

Estados: `BUSCANDO → ALINEANDO → APROXIMANDO → LLEGADO` (o `NO_ENCONTRADO`).

### Modos de video

- **Fluido**: MJPEG directo del celular vía nginx (~28 fps). Ideal en local.
- **Con cajas**: video con las detecciones dibujadas (~4 fps; lo dibuja Python).
- **Fotos**: un JPEG suelto cada ~0,1 s. Úsalo si el stream se atasca.

---

## 8. Backend de IA en Render (opcional)

Sin Render, `IA_URL=` vacío y todo funciona con los contenedores `llm`/`vlm` locales.

Con Render:

1. Sube la imagen del backend (Dockerfile en `deploy/render/`):

   ```powershell
   docker build -f deploy/render/Dockerfile -t TU_USUARIO/carro-ia:latest .
   docker push TU_USUARIO/carro-ia:latest
   ```

2. En Render: **New → Web Service → Existing Image** con `docker.io/TU_USUARIO/carro-ia:latest`,
   plan free, y variables:
   `OPENCODE_API_KEY`, `OPENCODE_MODEL`, `OPENCODE_MODEL_FALLBACK`, `VLM_MODEL`.
3. Copia la URL y conéctala:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\deploy\render\conectar.ps1 -Url "https://tu-servicio.onrender.com"
   ```

También existe `render.yaml` para desplegar como Blueprint desde un repositorio Git.

> El plan free duerme a los 15 min sin tráfico; `ia-keepalive` hace ping cada 4 min mientras
> el carro está encendido.

---

## 9. Problemas frecuentes

| Síntoma | Causa / solución |
|---|---|
| Las distancias muestran «—» | El ESP32 no está publicando. Revisa alimentación y sesión micro-ROS; la web oculta datos de más de 2 s. |
| El carro no avanza aunque des «adelante» | Obstáculo a menos de 20 cm (freno de seguridad). Sepáralo. |
| El ESP32 se reinicia cada 10-30 s | Alimentación: powerbank débil, USB + powerbank a la vez o falta GND común. Usa 5 V/3 A, un solo origen y un condensador de 470–1000 µF. |
| El video va con retraso | Usa modo **Fluido** (nginx) o **Fotos**. Baja la resolución del celular y evita dos streams. |
| Docker Desktop se cierra solo | Fallo de driver del equipo. Vuelve a ejecutar `start.ps1`; el ESP32 se reconecta solo. |
| La cámara no conecta | IP Webcam cerrado o IP distinta. Abre la app y usa `camara.ps1`. |
| `vision` tarda en arrancar | Está descargando el modelo la primera vez. |
| Render responde 502 | Servicio dormido o suspendido; entra al panel y espera/reanuda. |

---

## 10. Estructura del repositorio

```
docker-compose.yml          servicios del carro
start.ps1                   arranque completo (Docker + hotspot + contenedores)
camara.ps1                  cambia la IP de la cámara y reinicia visión/video
frontend/                   web (HTML/CSS/JS)
gateway/                    nginx del gateway y proxy de video
firmware/esp32_carro/       sketch del ESP32 (+ secrets.example.h)
ros2_ws/src/led_toggle_pkg/ servicios Python (nav, visión, LLM, VLM, VLA, GraphQL)
docker/                     Dockerfiles de ROS y visión
deploy/                     despliegue en Render (y scripts AWS históricos)
models/                     (ignorado) modelos descargados
.env                        (ignorado) tus credenciales
```

---

## 11. Seguridad

- **No se suben** `.env` ni `firmware/esp32_carro/secrets.h` (están en `.gitignore`).
- Si compartes el repo, cada persona pone su propia `OPENCODE_API_KEY` y sus datos de WiFi.
- Si una clave se filtró, rótala en el panel de OpenCode.
- El backend de Render es público y sin autenticación: úsalo para demos y elimínalo al terminar.

---

## 12. Créditos

Proyecto de robótica con ROS 2, micro-ROS, YOLOE, OpenCode Go y Render.
