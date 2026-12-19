FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN useradd -m hin && mkdir -p /data/audio && chown -R hin /data
USER hin
EXPOSE 8000
# Bind on IPv6 "::" too, so private networks that use IPv6 (Railway) can reach it.
CMD ["sh", "-c", "exec uvicorn app.main:app --host :: --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
