FROM python:3.12-slim

LABEL org.opencontainers.image.title="Raccoon Checkin Web" \
      org.opencontainers.image.description="商汤小浣熊多账号签到 · Web 面板 · 零依赖"

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    RACCOON_DATA_DIR=/app/data \
    RACCOON_HOST=0.0.0.0 \
    RACCOON_PORT=8788

COPY core.py app.py aes_cfb.py ./
COPY static/ ./static/

RUN mkdir -p /app/data && \
    groupadd -r appuser 2>/dev/null; useradd -r -g appuser appuser 2>/dev/null; \
    chown -R appuser:appuser /app
USER appuser

EXPOSE 8788
VOLUME ["/app/data"]
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8788/health',timeout=4)" || exit 1

CMD ["python", "app.py"]
