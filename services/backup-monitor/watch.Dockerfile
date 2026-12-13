FROM python:3.12-slim
WORKDIR /watch
COPY monitor.py heartbeat.py ./
USER nobody
CMD ["python", "-u", "heartbeat.py"]
