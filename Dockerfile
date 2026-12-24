FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi==0.129.2" "uvicorn==0.39.0" \
 && useradd --create-home --uid 10001 proofroom \
 && mkdir -p /app/var && chown proofroom /app/var
COPY wpmcp ./wpmcp
COPY web ./web
ENV WPMCP_SERVICE=1 WPMCP_DB=/app/var/service.db WPMCP_STORE=/app/var/changes.json PYTHONUNBUFFERED=1
USER proofroom
VOLUME /app/var
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/ready', timeout=4)"]
CMD ["uvicorn", "wpmcp.api:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "25"]
