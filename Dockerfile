FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SITEGUARDS_DATA=/var/lib/siteguards
RUN useradd --create-home --uid 10001 siteguards && mkdir -p /var/lib/siteguards && chown siteguards:siteguards /var/lib/siteguards
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend backend
COPY frontend frontend
USER siteguards
EXPOSE 8080
HEALTHCHECK --interval=25s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/api/health',timeout=2)"
CMD ["python","-m","uvicorn","backend.app:app","--host","0.0.0.0","--port","8080","--workers","1","--lifespan","on"]
