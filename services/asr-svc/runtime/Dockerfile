ARG PYTHON_IMAGE=python:3.11-slim-bookworm
FROM ${PYTHON_IMAGE}

ARG FUNASR_VERSION=1.4.3
ARG MODELSCOPE_VERSION=1.39.1
ARG FUNASR_SERVER_COMMIT=8c60d278379de0044a9211a04660c9eeba08c66c
ARG FUNASR_SERVER_SHA256=45aefaaef88ce2c4821ba577336e5fd8bd7b023bc4a634677374cecdccf0e51c

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MODELSCOPE_CACHE=/workspace/models/modelscope

WORKDIR /app
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout 120 --retries 10 \
        --index-url https://download.pytorch.org/whl/cpu \
        torch==2.8.0 \
        torchaudio==2.8.0
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout 120 --retries 10 \
        "funasr==${FUNASR_VERSION}" \
        "modelscope==${MODELSCOPE_VERSION}" \
        "websockets>=13,<16"
RUN python -c "import hashlib, pathlib, urllib.request; url='https://raw.githubusercontent.com/modelscope/FunASR/${FUNASR_SERVER_COMMIT}/runtime/python/websocket/funasr_wss_server.py'; data=urllib.request.urlopen(url, timeout=120).read(); actual=hashlib.sha256(data).hexdigest(); assert actual == '${FUNASR_SERVER_SHA256}', actual; pathlib.Path('/app/funasr_wss_server.py').write_bytes(data)"
COPY healthcheck.py /app/healthcheck.py

EXPOSE 10095
CMD ["python", "/app/funasr_wss_server.py", "--host", "0.0.0.0", "--port", "10095", "--device", "cpu", "--ngpu", "0", "--ncpu", "8", "--certfile", "", "--keyfile", "", "--worker_threads", "8", "--concurrent_vad", "2", "--concurrent_asr_online", "2", "--concurrent_asr_offline", "1", "--concurrent_punc", "1"]
