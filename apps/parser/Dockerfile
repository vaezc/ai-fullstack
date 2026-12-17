FROM python:3.12-slim
WORKDIR /parser
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --create-home --uid 10001 parser
RUN mkdir -p /home/parser/.paddlex && chown -R parser:parser /home/parser/.paddlex
COPY server.py .
ENV HOME=/home/parser \
    PADDLE_PDX_CACHE_HOME=/home/parser/.paddlex
USER parser
EXPOSE 8010
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8010", "--workers", "1", "--limit-concurrency", "4"]
