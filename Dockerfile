FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Real bug found post-migration: on-prem host OS was set to IST, so the
# app's 130+ call sites using naive datetime.now()/date.today() (not
# Django's tz-aware timezone.now()) silently got correct IST wall-clock
# time. python:3.12-slim defaults to UTC with no TZ set - same code then
# returns UTC time, showing "yesterday" for roughly the first 5.5 hours of
# every IST day. Fixing at the container level instead of hunting down
# every call site.
ENV TZ=Asia/Kolkata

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
    tzdata \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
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