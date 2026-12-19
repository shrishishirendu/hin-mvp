FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Bake the speech model into the image so transcription works offline and starts without a download.
ARG WHISPER_MODEL=base.en
ENV HIN_WHISPER_MODEL=${WHISPER_MODEL} HIN_WHISPER_MODEL_DIR=/opt/models
RUN python -c "import os; from faster_whisper import WhisperModel; WhisperModel(os.environ['HIN_WHISPER_MODEL'], device='cpu', compute_type='int8', download_root='/opt/models')" \
 && chmod -R a+rX /opt/models
COPY app ./app
RUN useradd -m hin && mkdir -p /data/audio && chown -R hin /data
USER hin
EXPOSE 8000
# Railway private networking resolves to IPv4 in environments created after Oct 2025.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
