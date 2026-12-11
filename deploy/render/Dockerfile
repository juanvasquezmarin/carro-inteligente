# Backend de IA (LLM + VLM) para Render. Sin ROS ni hardware: solo HTTP + OpenCode Go.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY ros2_ws/src/led_toggle_pkg/led_toggle_pkg/webcommon.py /app/webcommon.py
COPY ros2_ws/src/led_toggle_pkg/led_toggle_pkg/llm_service.py /app/llm_service.py
COPY ros2_ws/src/led_toggle_pkg/led_toggle_pkg/vlm_service.py /app/vlm_service.py
COPY deploy/render/server.py /app/server.py

EXPOSE 8080
CMD ["python3", "server.py"]
