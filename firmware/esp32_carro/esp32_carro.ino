#include <micro_ros_arduino.h>
#include <WiFi.h>
#include <rcl/rcl.h>
#include <rclc/rclc.h>
#include <rclc/executor.h>
#include <std_msgs/msg/string.h>
#include <geometry_msgs/msg/vector3.h>

// ---- Ajusta estos valores ----
char ssid[] = "TU_WIFI";
char password[] = "TU_CLAVE";
char agent_ip[] = "192.168.137.1";
uint32_t agent_port = 8888;

// ---- L298N (igual que antes) ----
#define ENA_PIN 25
#define IN1_PIN 26
#define IN2_PIN 27
#define IN3_PIN 14
#define IN4_PIN 32
#define ENB_PIN 33

// ---- HC-SR04: 0 = izquierda, 1 = centro, 2 = derecha ----
// ECHO entra al ESP32 a 3.3 V: usa divisor de tension (1k + 2k) en cada ECHO.
const int TRIG_PIN[3] = {4, 16, 17};
const int ECHO_PIN[3] = {34, 35, 36};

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
  stop_motors();
  while (true) delay(1000);
}

void set_motor(int l, int r) {
  left_speed = l;
  right_speed = r;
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
  set_microros_wifi_transports(ssid, password, agent_ip, agent_port);
  Serial.println("Esperando al agente micro-ROS...");
  while (rmw_uros_ping_agent(1000, 1) != RMW_RET_OK) delay(500);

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
  static unsigned long t_sensor = 0, t_pub = 0;

  rclc_executor_spin_some(&executor, RCL_MS_TO_NS(5));
  unsigned long now = millis();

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
