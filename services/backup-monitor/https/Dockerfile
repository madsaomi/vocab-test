FROM python:3.12-slim
WORKDIR /check
COPY monitor.py https_monitor.py ./
USER nobody
CMD ["python", "-u", "https_monitor.py"]
