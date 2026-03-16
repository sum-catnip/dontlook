FROM python:3.12-slim

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    pip install --no-cache-dir streamlink && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY recorder.py .

ENV STREAMERS=""
ENV OUTPUT_DIR="/recordings"
ENV DELAY="30"

VOLUME ["/recordings"]

STOPSIGNAL SIGTERM
CMD ["python", "-u", "recorder.py"]
