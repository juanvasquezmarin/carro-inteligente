import time

import rclpy
from rclpy.node import Node
from std_msgs.msg import Char


class PublisherNode(Node):
    def __init__(self):
        super().__init__('keyboard_input_publisher')
        self.publisher_ = self.create_publisher(Char, 'led_toggle', 10)
        self.msg_ = Char()

    def publish_char(self, char):
        self.msg_.data = ord(char)
        deadline = time.monotonic() + 5.0
        while self.publisher_.get_subscription_count() == 0 and time.monotonic() < deadline:
            time.sleep(0.1)
        self.publisher_.publish(self.msg_)
        self.get_logger().info(f'Publicado: {char}')
        time.sleep(0.5)


def main(args=None):
    rclpy.init(args=args)
    node = PublisherNode()

    try:
        while rclpy.ok():
            user_input = input("Ingrese un caracter para enviar (o 'exit' para salir): ").strip()
            if user_input.lower() == 'exit':
                break
            if len(user_input) == 1:
                node.publish_char(user_input)
            else:
                print("Por favor, ingrese un solo caracter.")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
