FROM python:3.12-slim-trixie
RUN echo 'create_main_cluster = false' > /tmp/createcluster.conf \
    && mkdir -p /etc/postgresql-common \
    && mv /tmp/createcluster.conf /etc/postgresql-common/createcluster.conf \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-17 openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/usr/lib/postgresql/17/bin:${PATH}"
WORKDIR /check
COPY monitor.py heartbeat.py restore.py ./
USER postgres
CMD ["python", "-u", "restore.py"]
