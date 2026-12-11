# Carro ESP32 con VLM, LLM, VLA y ROS 2

## Arquitectura: API Gateway

```
                         ┌──────────────┐
   Front-End (web) ◄─────┤              ├─────► LLM   /llm/   (:8101)
                         │  API Gateway │
   Robot (ESP32+nav) ◄───┤  nginx :8080 ├─────► VLM   /vlm/   (:8102)
                         │              │
   GraphQL /graphql ◄────┤              ├─────► VLA   /vla/   (:8103)
                         └──────────────┘
```

| Rama | Implementada por | Rutas |
|---|---|---|
| **API Gateway** | `gateway/nginx.conf` | `:8080` (única entrada) |
| **Front-End** | `frontend/` (lee por GraphQL) | `/` |
| **Robot** | `command-server` + `nav_node` + firmware ESP32 | `/api/estado`, `/api/comando` |
| **LLM** | `llm_service.py` (OpenCode Go) | `/llm/intent`, `/llm/decide` |
| **VLM** | `vlm_service.py` (modelo visión-lenguaje) | `/vlm/describe`, `/vlm/last` |
| **VLA** | `vla_service.py` (percibir → razonar → actuar) | `/vla/start`, `/vla/stop`, `/vla/status` |
| **GraphQL** | `graphql_service.py` | `/graphql` |
| **Visión** | `vision_node.py` (YOLOE + video) | `/video`, `/raw`, `/snapshot` |

### Dónde corre cada cosa

| Pieza | Dónde | Motivo |
|---|---|---|
| Frontend + API Gateway | **tu PC** (`http://127.0.0.1:8080`) | sirve la web y habla con el robot |
| Robot, visión, VLA y GraphQL | **tu PC** | el ESP32, los sensores y la cámara están aquí |
| LLM + VLM | **Render** (`IA_URL`) | no necesitan hardware; URL pública |

En `.env`, `IA_URL` elige el backend de IA: vacía usa los contenedores `llm`/`vlm`
locales; con la URL de Render todo el razonamiento va a la nube. Instrucciones en
`deploy/README.md`.

Flujo del robot:

```
Navegador ─► Nginx :8080 ─┬─► command-server ─► /intent ─┐
                          └─► vision (:8091, video)       ▼
Celular (cámara) ──MJPEG──► vision ─► /detections ─► nav_node ─► /motor_command ─► micro-ROS agent ─► ESP32
                                          /distance ◄──────────────────────────────────────────────┘
```

El **VLA** cierra el bucle: mira (`/detections` + `/distance`), pregunta al **VLM** cuando no ve el objetivo,
consulta al **LLM** si el VLM falla y publica la acción en `/intent` (nav sigue siendo el único que mueve motores).

Solo `nav_node` publica en `/motor_command` (a 10 Hz). El firmware frena solo si pasa 1 s sin comandos,
si el ultrasonido central ve algo a menos de 15 cm yendo hacia adelante, o si se cae el WiFi.

## 1. Hardware

**HC-SR04** (3 unidades, al frente: izquierda, centro, derecha):

| Sensor | TRIG | ECHO |
|---|---|---|
| Izquierda | GPIO 4 | GPIO 5 |
| Centro | GPIO 18 | GPIO 19 |
| Derecha | GPIO 21 | GPIO 22 |

VCC a 5 V y GND común. **Cada ECHO debe pasar por un divisor de tensión** (1 kΩ en serie + 2 kΩ a GND) porque
el HC-SR04 saca 5 V y los GPIO del ESP32 aguantan 3,3 V. El L298N sigue conectado como antes.

**Celular**: fíjalo al frente del carro, mirando hacia adelante y lo más estable posible.

## 2. Cámara del celular

Misma red WiFi que la PC (la del hotspot de Windows, `192.168.137.x`).

- **Android**: app *IP Webcam* → «Start server». Verás una URL, tu `CAMERA_URL` es `http://IP_DEL_CELULAR:8080/video`.
- **iPhone**: cualquier app de «IP camera» que entregue MJPEG o RTSP (la URL va en `CAMERA_URL`).

Prueba la URL en el navegador de la PC antes de seguir.

Si el celular cambia de IP (Android rota la MAC al reconectar), actualízala en un paso:

```powershell
powershell -ExecutionPolicy Bypass -File .\camara.ps1 -Ip 192.168.137.42
```

Para que no vuelva a cambiar: en el WiFi `esp32juan` del celular, pon **Privacidad → Usar MAC del dispositivo**
(o una IP estática, p. ej. `192.168.137.50`).

## 3. Firmware

Copia `firmware/esp32_carro/secrets.example.h` a `secrets.h`, rellena tu WiFi, la IP del PC en el hotspot
y la clave de OTA, y carga el sketch. (`secrets.h` está en `.gitignore`, no se sube.)
(Sustituye a `esp32_led_toggle.ino`.) Mantén `micro_ros_arduino` Humble.

**Partición obligatoria: `min_spiffs`** (1,9 MB APP con OTA). Con `huge_app` no existe ranura OTA.

```powershell
arduino-cli compile --fqbn "esp32:esp32:esp32:PartitionScheme=min_spiffs" firmware/esp32_carro
arduino-cli upload  -p COM3 --fqbn "esp32:esp32:esp32:PartitionScheme=min_spiffs" firmware/esp32_carro
```

### OTA (actualizar por WiFi, sin cable)

El firmware levanta ArduinoOTA: nombre `carro-esp32.local` y la contraseña que pongas en `OTA_PASS` dentro de
`secrets.h`.
En el IDE aparece como puerto de red «carro-esp32».

La placa se conecta **de vuelta al PC**, así que una vez hay que permitir la entrada (PowerShell como Administrador):

```powershell
New-NetFirewallRule -DisplayName "OTA ESP32" -Direction Inbound -Profile Any -Action Allow `
  -Program "C:\Users\Lenovo\AppData\Local\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe"
```

Si no se permite, el OTA autentica pero se queda en «No response from device».

### Watchdog del agente

Cada 3 s el firmware hace ping al agente micro-ROS; si falla dos veces, **reinicia el ESP32 solo**.
Ya no hay que pulsar EN después de reiniciar Docker.

Si micro-ROS falla al **crear** sus entidades (el enlace WiFi pierde paquetes justo al arrancar),
el firmware también se reinicia a los 2 s y reintenta, en vez de quedarse en un bucle de error.

## 4. Levantar todo

La forma corta (arranca Docker, enciende el hotspot, levanta los contenedores y resetea el ESP32):

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

A mano:

```powershell
copy .env.example .env      # edita OPENCODE_API_KEY y CAMERA_URL
docker compose up -d
```

> Requiere **Docker Desktop 4.101.0 o superior**: versiones anteriores se cerraban solas en este equipo
> (`docker desktop update` lo actualiza).

Las ordenes las traduce **OpenCode Go** (API compatible con OpenAI en `opencode.ai/inference/go`). La clave se saca en
<https://opencode.ai/console>; `OPENCODE_MODEL` por defecto es `deepseek-v4.1-flash` y el respaldo `hungerg-free`.
Si no hay red o ambos fallan, `command-server` interpreta las ordenes basicas con reglas locales.

La primera vez, `vision` descarga el modelo YOLOE-26n y el codificador de texto de CLIP (~300 MB) en el volumen `models`. Abre `http://localhost:8080`.

La IA (LLM + VLM) corre en Render (`https://carro-ia-jzd2.onrender.com`, imagen
`juanpablovasquez/carro-ia`): `.\deploy\render\conectar.ps1` deja el carro apuntando allí.
Si `IA_URL` está vacía, se usan los contenedores locales `llm` y `vlm`. Detalles en `deploy/README.md`.

Si no tienes regla de firewall para el agente: `New-NetFirewallRule -DisplayName "micro-ROS UDP" -Direction Inbound -Protocol UDP -LocalPort 8888 -Action Allow` (como Administrador).

## 5. Uso

- «ve y busca una silla», «llévame al cuaderno» → el carro busca, se alinea, se aproxima y se queda frenado a ~25 cm.
- «adelante», «atrás», «izquierda», «derecha» → movimiento manual de 2 s.
- «detente» (o el botón PARAR) → frena sin pasar por el LLM.

Estados: `BUSCANDO → ALINEANDO → APROXIMANDO → LLEGADO` (o `NO_ENCONTRADO` tras 150 s).
Verifica con `docker compose exec nav bash -c "ros2 topic echo /nav_state"`.

## 6. Calibración (cámbialas con variables de entorno en `nav` dentro del compose)

| Variable | Por defecto | Qué hace |
|---|---|---|
| `NAV_TURN_S` | 0.35 | Duración del pulso de giro al buscar. Ajústala para que cada giro sea ~25° (menos que el campo de visión de la cámara, o el carro se pasará de largo el objeto). |
| `NAV_TURNS_PER_REV` | 14 | Pulsos de giro hasta considerar una vuelta completa. |
| `NAV_FWD_S` | 0.6 | Pulso de avance al aproximar. Si se pasa de la distancia, redúcelo. |
| `NAV_ARRIVE_CM` | 25 | Distancia de llegada. |
| `NAV_CONF_MIN` | 0.35 | Confianza mínima para aceptar el objeto. |

En `vision` (YOLOE, vocabulario abierto: acepta cualquier objeto que se pueda nombrar en inglés):

| Variable | Por defecto | Qué hace |
|---|---|---|
| `YOLO_MODEL` | `yoloe-26n-seg.pt` | Modelo. `yoloe-26s-seg.pt` detecta mejor pero tarda ~3× más en CPU. |
| `BASE_CLASSES` | chair, book, notebook, bottle, cup, laptop, backpack, person, dining table, cell phone | Objetos que siempre se detectan, además del objetivo pedido. |
| `VISION_IMGSZ` | 320 | Resolución de inferencia (más bajo = más rápido). |
| `VISION_FPS` | 3 | Inferencias por segundo (independiente de la fluidez del video). |
| `CAMERA_FPS` | 10 | Cuadros por segundo que se procesan (la cámara se drena siempre para no acumular retraso). |
| `STREAM_FPS` | 15 | Frames por segundo del video anotado. |
| `VISION_WIDTH` | 640 | Ancho de trabajo y del video anotado. |
| `VISION_THREADS` | 4 | Hilos de PyTorch. |
| `VISION_DEBUG` | (vacío) | `1` muestra fps de lectura e inferencia en los logs. |

En la web hay tres modos de video (abajo a la derecha del recuadro):

- **Fluido**: MJPEG original del celular, sin recodificar. Va a los fps de la cámara (~28) y no gasta CPU.
  Lo sirve un contenedor `video` (nginx) que reenvía el stream tal cual, sin pasar por Python ni competir con YOLOE.
  Solo funciona bien en local.
- **Con cajas**: video del nodo de visión con las detecciones dibujadas; va a `STREAM_FPS`.
- **Fotos**: pide un JPEG suelto (`/snapshot`) cada ~0,1 s. Es el modo que hay que usar cuando la web está detrás de un
  túnel o CDN (por ejemplo, un túnel de Cloudflare), porque **Cloudflare no deja fluir el MJPEG** y el retraso crecería
  hasta minutos. Por defecto se elige solo: local → Fluido; fuera de localhost → Fotos.

Para bajar CPU y latencia, pon la cámara del celular a **640×480** en la app (no se puede cambiar por URL).

## 7. Alimentación con powerbank

El ESP32 no usa el USB para comunicarse: habla por WiFi con el hotspot. Con powerbank cambia solo la alimentación.

```
Powerbank 5 V ──┬── ESP32 (USB o pin 5V/VIN)
                └── L298N VM(+) …… y GND común con el ESP32
L298N OUT1/OUT2 → motor izquierdo      OUT3/OUT4 → motor derecho
HC-SR04: VCC 5 V, GND, ECHO → divisor 1k/2k → GPIO
```

- **GND común** entre powerbank, ESP32 y L298N.
- **Nunca** conectar el USB del PC y la powerbank a la vez.
- No alimentar el pin `5V` del L298N desde el ESP32 (es salida; con el jumper puesto se alimenta de VM).
- Powerbank de **5 V / 3 A**; los dos motores piden 1–2 A. Añade un condensador de **470–1000 µF** entre +5 V y GND junto al L298N para evitar reinicios del ESP32 al arrancar los motores.
- Los divisores de tensión en ECHO siguen siendo obligatorios.

Al quitar el cable se pierde: reset por COM3 (queda el botón EN), monitor serie y flasheo por USB.
Para eso están el **OTA** y el **watchdog** de arriba. Además, desactiva la suspensión del PC: si se duerme, se cae el hotspot y el carro pierde el agente.

## Límites conocidos

- Sin odometría ni mapa: «quedarse ahí» = quedarse frenado junto al objeto.
- No hay sensor trasero: «atrás» no tiene protección.
- Los ultrasonidos fallan con superficies blandas o en ángulo; por eso también se llega si el objeto ocupa >75 % del alto de imagen.
- Los nombres de objetos los pide el LLM en inglés (YOLOE solo entiende texto en inglés).
