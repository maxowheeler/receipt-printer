FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends tzdata fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
# Unprivileged account that runs Editor scripts
RUN useradd --system --no-create-home --shell /usr/sbin/nologin runner
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ .
EXPOSE 8366
# Keep ONE worker: the scheduler, print lock, and printer monitor live in
# a single process. More workers would fire schedules more than once.
CMD ["gunicorn", "-w", "1", "--threads", "4", "--timeout", "90", "-b", "0.0.0.0:8366", "main:app"]
