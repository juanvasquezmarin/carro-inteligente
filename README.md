# Carro ESP32 con visión, LLM y ROS 2

```
Navegador ─► Nginx :8080 ─┬─► command-server (LLM, :8090) ─► /intent ─┐
                          └─► vision (:8091, video)                    ▼
Celular (cámara) ──MJPEG──► vision ─► /detections ─────────────► nav_node ─► /motor_command ─► micro-ROS agent ─► ESP32
                                                       /distance ◄────────────────────────────────────────────────┘
```

Solo `nav_node` publica en `/motor_command` (a 10 Hz). El firmware frena solo si pasa 1 s sin comandos,
si el ultrasonido central ve algo a menos de 15 cm yendo hacia adelante, o si se cae el WiFi.

## 1. Hardware

**HC-SR04** (3 unidades, al frente: izquierda, centro, derecha):

| Sensor | TRIG | ECHO |
|---|---|---|
| Izquierda | GPIO 4 | GPIO 34 |
| Centro | GPIO 16 | GPIO 35 |
| Derecha | GPIO 17 | GPIO 36 |

VCC a 5 V y GND común. **Cada ECHO debe pasar por un divisor de tensión** (1 kΩ en serie + 2 kΩ a GND) porque
el HC-SR04 saca 5 V y los GPIO del ESP32 aguantan 3,3 V. El L298N sigue conectado como antes.

**Celular**: fíjalo al frente del carro, mirando hacia adelante y lo más estable posible.

## 2. Cámara del celular

Misma red WiFi que la PC (la del hotspot de Windows, `192.168.137.x`).

- **Android**: app *IP Webcam* → «Start server». Verás una URL, tu `CAMERA_URL` es `http://IP_DEL_CELULAR:8080/video`.
- **iPhone**: cualquier app de «IP camera» que entregue MJPEG o RTSP (la URL va en `CAMERA_URL`).

Prueba la URL en el navegador de la PC antes de seguir.

## 3. Firmware

Abre `firmware/esp32_carro/esp32_carro.ino`, pon `ssid`, `password` y `agent_ip`, y cárgalo.
(Sustituye a `esp32_led_toggle.ino`.) Mantén `micro_ros_arduino` Humble.

## 4. Levantar todo

```powershell
copy .env.example .env      # edita la clave y CAMERA_URL
docker rm -f micro-ros-agent  # si usabas start_agent.ps1: ahora el agente va en compose
docker compose up --build
```

La primera vez, `vision` descarga PyTorch, el modelo YOLO-World y CLIP (varios GB). Abre `http://localhost:8080`.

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

En `vision`: `BASE_CLASSES` (objetos que siempre se detectan), `VISION_IMGSZ` (más bajo = más rápido en CPU).

## Límites conocidos

- Sin odometría ni mapa: «quedarse ahí» = quedarse frenado junto al objeto.
- No hay sensor trasero: «atrás» no tiene protección.
- Los ultrasonidos fallan con superficies blandas o en ángulo; por eso también se llega si el objeto ocupa >75 % del alto de imagen.
- Los nombres de objetos los pide el LLM en inglés (YOLO-World usa texto en inglés).
