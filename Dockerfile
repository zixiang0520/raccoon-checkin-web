FROM python:3.12-slim

LABEL org.opencontainers.image.title="Raccoon Checkin Web" \
      org.opencontainers.image.description="商汤小浣熊多账号签到 · Web 面板 · 零依赖" \
      org.opencontainers.image.source="https://github.com/zixiang0520/raccoon-checkin-web" \
      org.opencontainers.image.licenses="MIT"

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    RACCOON_DATA_DIR=/app/data \
    RACCOON_HOST=0.0.0.0 \
    RACCOON_PORT=8788

COPY core.py app.py aes_cfb.py ./
COPY static/ ./static/

RUN mkdir -p /app/data

# 以 root 运行：容器需要往挂载进来的 data/ 写凭据，用非 root 用户时
# 宿主目录属主对不上会直接 PermissionError（这是 self-host 最常见的坑）。
# 如需降权，自行加 USER 并确保挂载目录对该 uid 可写。
EXPOSE 8788
VOLUME ["/app/data"]

HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8788/health',timeout=4)" || exit 1

CMD ["python", "app.py"]
