FROM python:3.12-slim AS base

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg libopus0 libopus-dev build-essential && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /workspace

COPY app/requirements.txt app/requirements.txt
RUN python -m pip install --no-cache-dir -r app/requirements.txt \
    && python -m pip install --no-cache-dir --no-deps pyromod \
    && python -m pip install --no-cache-dir "py-tgcalls[pyrogram]" \
    && python -m pip install --no-cache-dir --no-deps --force-reinstall \
        https://github.com/KurimuzonAkuma/pyrogram/archive/dev.zip

COPY app/ app/
COPY docs/ docs/

RUN mkdir -p app/downloads app/sessions app/logs

ENV PYTHONPATH=/workspace

CMD ["python", "-m", "app.main"]
