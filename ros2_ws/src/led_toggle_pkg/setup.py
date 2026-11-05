from setuptools import setup

package_name = 'led_toggle_pkg'

setup(
    name=package_name,
    version='0.0.2',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='Diego',
    maintainer_email='diego@todo.todo',
    description='Navegacion por vision, servidor LLM y puente ROS 2 para el carro ESP32.',
    license='Apache-2.0',
    entry_points={
        'console_scripts': [
            'keyboard_publisher = led_toggle_pkg.keyboard_publisher:main',
            'command_server = led_toggle_pkg.command_server:main',
            'nav_node = led_toggle_pkg.nav_node:main',
            'vision_node = led_toggle_pkg.vision_node:main',
        ],
    },
)
