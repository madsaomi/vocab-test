FROM python:3.12-slim

# Vosk English model. lgraph (~130 MB) balances accuracy and memory; see README for alternatives.
ARG VOSK_MODEL=vosk-model-en-us-0.22-lgraph

RUN apt-get update \
  && apt-get install -y --no-install-recommends curl unzip \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN curl -fsSL "https://alphacephei.com/vosk/models/${VOSK_MODEL}.zip" -o /tmp/model.zip \
  && unzip -q /tmp/model.zip -d /models \
  && mv "/models/${VOSK_MODEL}" /models/vosk \
  && rm /tmp/model.zip

COPY app.py .

ENV VOSK_MODEL_PATH=/models/vosk \
    VOSK_MODEL_VERSION=${VOSK_MODEL}

RUN useradd --system --no-create-home vosk
USER vosk

EXPOSE 8000
# One worker: the model (~1 GB) is loaded per process; decoding runs in a thread pool.
# --no-access-log: request lines carry nothing sensitive, but keep logs minimal by default (SPEC §14).
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
