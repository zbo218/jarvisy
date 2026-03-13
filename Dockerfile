FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/data

EXPOSE 8000

# On Railway, the PEM key comes from env var KALSHI_PRIVATE_KEY_CONTENT
# This script writes it to a file before starting
CMD ["sh", "-c", "if [ -n \"$KALSHI_PRIVATE_KEY_CONTENT\" ]; then echo \"$KALSHI_PRIVATE_KEY_CONTENT\" > /app/kalshi_private_key.pem && chmod 600 /app/kalshi_private_key.pem; fi && uvicorn prophet.dashboard.app:app --host 0.0.0.0 --port ${PORT:-8000} & python -m prophet.main"]
