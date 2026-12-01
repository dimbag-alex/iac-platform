# АИС УЖЦ ВВИ (IaC Platform) — серверная часть и веб-интерфейс
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Зависимости — отдельным слоем для кеша сборки
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY examples ./examples

# Конфигурация — только через переменные окружения (12-factor):
#   ZVIRT_URL, ZVIRT_USERNAME, ZVIRT_PASSWORD, ZVIRT_VERIFY_TLS,
#   DATABASE_URL (по умолчанию sqlite:////data/iac.db),
#   IAC_ADMIN_PASSWORD, IAC_SESSION_TTL_HOURS, IAC_LOCKOUT_THRESHOLD
ENV DATABASE_URL=sqlite:////data/iac.db
VOLUME /data

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')" || exit 1

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
