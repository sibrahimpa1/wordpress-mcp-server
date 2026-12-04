FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi<0.130" "uvicorn<0.40"
COPY wpmcp ./wpmcp
ENV WPMCP_SERVICE=1 WPMCP_DB=/app/var/service.db WPMCP_STORE=/app/var/changes.json
RUN mkdir -p /app/var
EXPOSE 8000
CMD ["uvicorn", "wpmcp.api:app", "--host", "0.0.0.0", "--port", "8000"]
