#include <micro_ros_arduino.h>
#include <WiFi.h>
#include <ArduinoOTA.h>
#include <rcl/rcl.h>
#include <rclc/rclc.h>
#include <rclc/executor.h>
#include <std_msgs/msg/string.h>
#include <geometry_msgs/msg/vector3.h>

#include "secrets.h"

// ---- Datos de red (en secrets.h, que no se sube a git) ----
char ssid[] = WIFI_SSID;
char password[] = WIFI_PASS;
char agent_ip[] = AGENT_IP;
uint32_t agent_port = 8888;

// OTA: permite flashear por WiFi (Arduino IDE -> puerto "carro-esp32").
const char *OTA_HOSTNAME = "carro-esp32";
const char *OTA_PASSWORD = OTA_PASS;

// Watchdog del agente: si se pierde micro-ROS, el carro se reinicia solo.
// El WiFi del hotspot puede tardar ~300 ms por ping: con 200 ms el watchdog
// reiniciaba la placa sin motivo. 1,5 s tolera ese retardo.
#define AGENT_PING_MS 5000
#define AGENT_PING_TIMEOUT_MS 3000

// ---- L298N (igual que antes) ----
#define ENA_PIN 25
#define IN1_PIN 26
#define IN2_PIN 27
#define IN3_PIN 14
#define IN4_PIN 32
#define ENB_PIN 33

// Si una rueda gira al reves, pon su bandera en 1 (o intercambia sus dos cables).
// Visto desde atras: izquierda adelante y derecha atras => el derecho esta invertido.
#define INVERTIR_IZQUIERDA 0
#define INVERTIR_DERECHA  1

// ---- HC-SR04: 0 = izquierda, 1 = centro, 2 = derecha ----
// ECHO entra al ESP32 a 3.3 V: usa divisor de tension (1k + 2k) en cada ECHO.
// Pines disponibles: 15, 2, 4, 5, 18, 19, 21, 22, 23
const int TRIG_PIN[3] = {4, 18, 21};   // Izquierda, Centro, Derecha
const int ECHO_PIN[3] = {5, 19, 22};   // Izquierda, Centro, Derecha

#define STOP_CM 15.0          // freno de seguridad frontal
#define WATCHDOG_MS 1000      // sin comandos durante este tiempo => frena
#define SENSOR_PERIOD_MS 40
#define PUBLISH_PERIOD_MS 200

rcl_node_t node;
rcl_subscription_t sub_command;
rcl_publisher_t pub_distance;
rcl_allocator_t allocator;
rclc_support_t support;
rclc_executor_t executor;
std_msgs__msg__String command_msg;
geometry_msgs__msg__Vector3 distance_msg;
char command_buffer[32];

float dist_cm[3] = {-1, -1, -1};   // -1 = sin lectura valida
int close_hits = 0;
int left_speed = 0, right_speed = 0;
unsigned long last_cmd_ms = 0;

#define RCCHECK(fn) { rcl_ret_t rc = fn; if (rc != RCL_RET_OK) { \
  Serial.printf("ERROR micro-ROS (%s): %d\n", #fn, rc); error_loop(); } }

void stop_motors();

void error_loop() {
  // El enlace WiFi/UDP puede perder paquetes al crear las entidades micro-ROS.
  // En vez de quedarse colgado, se reinicia y reintenta la conexion.
  stop_motors();
  Serial.println("Fallo al iniciar micro-ROS: reiniciando en 5 s...");
  delay(5000);
  ESP.restart();
}

void set_motor(int l, int r) {
  left_speed = l;
  right_speed = r;
  // La inversion es solo fisica: left_speed/right_speed quedan con el sentido logico
  // (los usa el freno de seguridad y el watchdog).
  if (INVERTIR_IZQUIERDA) l = -l;
  if (INVERTIR_DERECHA) r = -r;
  analogWrite(ENA_PIN, abs(l));
  analogWrite(ENB_PIN, abs(r));
  digitalWrite(IN1_PIN, l > 0);
  digitalWrite(IN2_PIN, l < 0);
  digitalWrite(IN3_PIN, r > 0);
  digitalWrite(IN4_PIN, r < 0);
}

void stop_motors() { set_motor(0, 0); }

bool moving_forward() { return left_speed > 0 && right_speed > 0; }
bool front_blocked() { return dist_cm[1] > 0 && dist_cm[1] < STOP_CM; }

float read_cm(int i) {
  digitalWrite(TRIG_PIN[i], LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN[i], HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN[i], LOW);
  unsigned long us = pulseIn(ECHO_PIN[i], HIGH, 20000);  // ~3.4 m
  if (us == 0) return -1;
  return us * 0.0343f / 2.0f;
}

void command_callback(const void *msg_in) {
  const std_msgs__msg__String *incoming = (const std_msgs__msg__String *)msg_in;
  String command(incoming->data.data, incoming->data.size);
  command.trim();
  command.toLowerCase();
  last_cmd_ms = millis();

  if (command == "adelante") {
    if (front_blocked()) stop_motors(); else set_motor(210, 210);
  } else if (command == "atras") {
    set_motor(-210, -210);          // sin sensor trasero: no hay proteccion
  } else if (command == "izquierda") {
    set_motor(-190, 190);
  } else if (command == "derecha") {
    set_motor(190, -190);
  } else {
    stop_motors();                  // "detener" o cualquier valor desconocido
  }
}

void ota_begin() {
  ArduinoOTA.setHostname(OTA_HOSTNAME);
  ArduinoOTA.setPassword(OTA_PASSWORD);
  ArduinoOTA.onStart([]() {
    stop_motors();
    Serial.println("OTA: actualizando, motores detenidos.");
  });
  ArduinoOTA.onEnd([]() { Serial.println("OTA: listo."); });
  ArduinoOTA.onError([](ota_error_t error) {
    Serial.printf("OTA: error %u\n", error);
  });
  ArduinoOTA.begin();
}

void setup() {
  Serial.begin(115200);
  pinMode(ENA_PIN, OUTPUT); pinMode(IN1_PIN, OUTPUT); pinMode(IN2_PIN, OUTPUT);
  pinMode(IN3_PIN, OUTPUT); pinMode(IN4_PIN, OUTPUT); pinMode(ENB_PIN, OUTPUT);
  for (int i = 0; i < 3; i++) {
    pinMode(TRIG_PIN[i], OUTPUT);
    pinMode(ECHO_PIN[i], INPUT);
  }
  stop_motors();

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);   // sin modem-sleep: menos latencia y perdida de paquetes
  set_microros_wifi_transports(ssid, password, agent_ip, agent_port);
  ota_begin();                      // OTA disponible aunque el agente no esté
  Serial.println("Esperando al agente micro-ROS...");
  while (rmw_uros_ping_agent(1000, 1) != RMW_RET_OK) {
    ArduinoOTA.handle();
    delay(50);
  }

  command_msg.data.data = command_buffer;
  command_msg.data.size = 0;
  command_msg.data.capacity = sizeof(command_buffer);

  allocator = rcl_get_default_allocator();
  RCCHECK(rclc_support_init(&support, 0, NULL, &allocator));
  RCCHECK(rclc_node_init_default(&node, "motor_controller_node", "", &support));
  RCCHECK(rclc_subscription_init_default(
    &sub_command, &node, ROSIDL_GET_MSG_TYPE_SUPPORT(std_msgs, msg, String), "motor_command"));
  RCCHECK(rclc_publisher_init_default(
    &pub_distance, &node, ROSIDL_GET_MSG_TYPE_SUPPORT(geometry_msgs, msg, Vector3), "distance"));
  RCCHECK(rclc_executor_init(&executor, &support.context, 1, &allocator));
  RCCHECK(rclc_executor_add_subscription(
    &executor, &sub_command, &command_msg, &command_callback, ON_NEW_DATA));
  last_cmd_ms = millis();
  Serial.println("Listo: /motor_command (entrada) y /distance (salida).");
}

void loop() {
  static const int order[4] = {1, 0, 1, 2};   // el centro se lee el doble de seguido
  static int step = 0;
  static unsigned long t_sensor = 0, t_pub = 0, t_ping = 0;

  rclc_executor_spin_some(&executor, RCL_MS_TO_NS(5));
  unsigned long now = millis();
  ArduinoOTA.handle();

  // Watchdog del agente: si micro-ROS se cae, reiniciar para reconectar solo.
  // El WiFi del hotspot pierde paquetes; hacen falta 6 comprobaciones seguidas
  // fallidas (~30 s) para reiniciar, no dos pings sueltos.
  static int fallos_agente = 0;
  if (now - t_ping >= AGENT_PING_MS) {
    t_ping = now;
    if (rmw_uros_ping_agent(AGENT_PING_TIMEOUT_MS, 1) == RMW_RET_OK ||
        rmw_uros_ping_agent(AGENT_PING_TIMEOUT_MS, 1) == RMW_RET_OK) {
      fallos_agente = 0;
    } else if (++fallos_agente >= 12) {
      stop_motors();
      Serial.println("Agente micro-ROS perdido: reiniciando.");
      delay(200);
      ESP.restart();
    }
  }

  if (now - t_sensor >= SENSOR_PERIOD_MS) {
    t_sensor = now;
    int i = order[step];
    step = (step + 1) % 4;
    dist_cm[i] = read_cm(i);
    if (i == 1) close_hits = front_blocked() ? close_hits + 1 : 0;
  }

  // Seguridad local: no depende del WiFi ni de la PC.
  if (moving_forward() && close_hits >= 2) {
    stop_motors();
    Serial.println("Freno de seguridad: obstaculo al frente.");
  }
  if ((left_speed != 0 || right_speed != 0) && now - last_cmd_ms > WATCHDOG_MS) {
    stop_motors();
    Serial.println("Freno: sin comandos.");
  }

  if (now - t_pub >= PUBLISH_PERIOD_MS) {
    t_pub = now;
    distance_msg.x = dist_cm[0];
    distance_msg.y = dist_cm[1];
    distance_msg.z = dist_cm[2];
    rcl_publish(&pub_distance, &distance_msg, NULL);
  }
}
