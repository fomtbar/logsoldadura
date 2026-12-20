# ==========================================================
#  LogSoldadura web - Python (stdlib http.server) + pymssql
#
#  Debian slim (no Alpine). Sin ODBC: pymssql trae FreeTDS
#  adentro del wheel. Sin dependencias web: http.server de la
#  stdlib, como la app de pruebas de la laptop.
# ==========================================================
FROM python:3.12-slim

# tzdata: hora local para filtros y "ahora". curl: healthcheck del compose.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
# En la red de la compania pip puede cortarse: reintentos y timeout largo.
RUN pip install --no-cache-dir --retries 10 --timeout 120 -r requirements.txt

COPY app/ ./

RUN useradd --system --uid 1001 logsold
USER logsold

ENV PYTHONUNBUFFERED=1 \
    PUERTO_INTERNO=3109 \
    TZ=America/Argentina/Buenos_Aires

EXPOSE 3109
CMD ["python", "servidor.py"]
