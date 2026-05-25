FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

########################################
# SYSTEM DEPENDENCIES
########################################
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    libpq-dev \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

########################################
# INSTALL PYTHON DEPENDENCIES
########################################
COPY requirements.txt .

RUN pip install --upgrade pip
RUN pip install --no-cache-dir -r requirements.txt

########################################
# COPY APPLICATION
########################################
COPY voltrack ./voltrack

WORKDIR /app/voltrack

########################################
# CREATE STATIC/MEDIA DIRS
########################################
RUN mkdir -p /app/voltrack/staticfiles
RUN mkdir -p /app/voltrack/media

########################################
# EXPOSE PORT
########################################
EXPOSE 8003

########################################
# START APPLICATION
########################################
CMD ["gunicorn", "voltrack.wsgi:application", "--bind", "0.0.0.0:8003", "--workers", "2", "--threads", "2", "--timeout", "120", "--max-requests", "500", "--max-requests-jitter", "50"]