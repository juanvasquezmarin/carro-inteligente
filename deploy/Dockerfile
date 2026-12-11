# Contenedor solo del frontend (Nginx). Reenvia /api, /graphql, /llm, /vlm, /vla,
# /video y /raw a BACKEND_URL, que se pasa como variable de entorno al desplegar.
FROM nginx:alpine
COPY frontend/ /usr/share/nginx/html/
COPY deploy/nginx.conf.template /etc/nginx/templates/default.conf.template
ENV NGINX_ENVSUBST_FILTER=BACKEND_URL
EXPOSE 80
