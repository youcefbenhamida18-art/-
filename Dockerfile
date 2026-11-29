FROM python:3.11-slim

# ffmpeg for editorial; fonts for Arabic title cards
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg fonts-dejavu-core && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY studio ./studio
COPY scripts ./scripts
COPY tests ./tests
COPY README.md .

ENV ANIFORGE_HOME=/data HOST=0.0.0.0 PORT=8000 PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["python", "-m", "studio.server"]
