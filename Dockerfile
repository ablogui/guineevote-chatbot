FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/models HF_HOME=/models MODEL_CACHE=/models PORT=8000

WORKDIR /srv
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir ".[local]"

RUN useradd -r -u 1000 ia && mkdir -p /models && chown ia /models
USER ia

EXPOSE 8000
# Le premier démarrage télécharge le modèle d'embeddings (~2,2 Go) : délai de grâce long.
# Le port suit PORT : si le conteneur écoute sur un autre port que 8000, régler PORT en conséquence.
HEALTHCHECK --interval=30s --timeout=5s --start-period=600s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${PORT}/health')"
# Un seul worker : le modèle d'embeddings (~2,5 Go en mémoire) n'est chargé qu'une fois.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
