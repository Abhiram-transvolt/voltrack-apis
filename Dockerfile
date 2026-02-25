FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Install system deps (numpy, psycopg2, etc.)
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    libpq-dev \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --upgrade pip
RUN pip install --no-cache-dir -r requirements.txt

COPY voltrack ./voltrack

WORKDIR /app/voltrack

# Collect static
RUN python manage.py collectstatic --noinput

# Container will run on 8003 internally
EXPOSE 8003

CMD ["gunicorn", "voltrack.wsgi:application", "--bind", "0.0.0.0:8003", "--workers", "3"]
