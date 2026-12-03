FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MOAON_ENV=production \
    MOAON_COOKIE_SECURE=1 \
    MOAON_TRUST_PROXY=1 \
    MOAON_DEV_OTP=0 \
    MOAON_AUTO_SEED=0 \
    MOAON_DATABASE=/data/moaon.sqlite3

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /data /app/instance
VOLUME ["/data", "/app/instance"]
EXPOSE 8000

CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:8000", "--timeout", "60", "app:app"]
