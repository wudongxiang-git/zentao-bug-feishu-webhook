FROM python:3.12-slim

WORKDIR /app

COPY zentao-bug-feishu-webhook.py .

ENV LISTEN_HOST=0.0.0.0 \
    LISTEN_PORT=9981 \
    PYTHONUNBUFFERED=1

EXPOSE 9981

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9981/health', timeout=3)" || exit 1

CMD ["python3", "zentao-bug-feishu-webhook.py"]
