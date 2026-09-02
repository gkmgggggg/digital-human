ARG PYTORCH_IMAGE=pytorch/pytorch:2.3.1-cuda12.1-cudnn8-runtime
FROM ${PYTORCH_IMAGE}

ARG COSYVOICE_COMMIT=074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/opt/CosyVoice:/opt/CosyVoice/third_party/Matcha-TTS \
    HTTP_PROXY=${HTTP_PROXY} \
    HTTPS_PROXY=${HTTPS_PROXY} \
    NO_PROXY=${NO_PROXY}

RUN apt-get update \
    && apt-get install -y --no-install-recommends git git-lfs g++ libsox-dev sox \
    && rm -rf /var/lib/apt/lists/* \
    && git lfs install

RUN git clone --filter=blob:none https://github.com/FunAudioLLM/CosyVoice.git /opt/CosyVoice \
    && cd /opt/CosyVoice \
    && git checkout ${COSYVOICE_COMMIT} \
    && git submodule update --init --recursive \
    && git lfs pull

RUN --mount=type=cache,target=/root/.cache/pip \
    sed '/^tensorrt-cu12/d' /opt/CosyVoice/requirements.txt > /tmp/requirements.txt \
    && pip install setuptools==75.8.0 wheel numpy==1.26.4 \
    && pip install --no-build-isolation -r /tmp/requirements.txt

RUN pip uninstall --yes deepspeed

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir "python-multipart>=0.0.18" \
    && pip install --no-cache-dir --no-deps .

EXPOSE 9003
HEALTHCHECK --interval=10s --timeout=3s --start-period=300s --retries=12 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9003/health', timeout=2)"

CMD ["uvicorn", "dh_tts.main:app", "--host", "0.0.0.0", "--port", "9003", "--no-access-log"]
