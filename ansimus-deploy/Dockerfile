# AnsimusAi, one container: data service (internal) + advisor + built UI on one port.
FROM node:20-slim AS ui
WORKDIR /ui
COPY ansimus-react/package*.json ./
RUN npm install --no-audit --no-fund
COPY ansimus-react/ ./
# same-origin API: the UI calls the server it was loaded from
RUN echo "VITE_API_BASE=" > .env.production && npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements-deploy.txt .
RUN pip install -r requirements-deploy.txt
COPY schema_matching_service/ schema_matching_service/
COPY cxo_advisor/ cxo_advisor/
COPY launcher.py docker-entrypoint.sh ./
COPY --from=ui /ui/dist ui
RUN useradd -m app && mkdir /data && chown app /data && chmod +x docker-entrypoint.sh
# starts as root only to fix the ownership of a mounted disk, then drops to the 'app' user (see docker-entrypoint.sh)
ENV ANSIMUS_HOST=0.0.0.0 ANSIMUS_UI_PORT=8001 ANSIMUS_DATA_DIR=/data ANSIMUS_NO_BROWSER=1
VOLUME /data
EXPOSE 8001
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8001/health',timeout=4)"
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "launcher.py"]
