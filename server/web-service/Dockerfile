FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY protocol_codec.py web_service.py web-service/healthcheck.py ./
COPY wakfu_server ./wakfu_server
COPY migrations ./migrations
COPY tools/migrate_postgres.py tools/publish_compiled_combat_catalog.py tools/reuse_compiled_variants.py ./tools/
COPY shop-service/readiness.py ./shop-service/
COPY objectives-service/service.py ./objectives-service/
COPY objectives-service/static ./objectives-service/static
COPY admin-service/static ./admin-service/static
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app
CMD ["python", "web_service.py"]
