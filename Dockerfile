FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 FASTEMBED_CACHE=/app/modelli UNIA_DATA=/data TZ=Europe/Rome
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# scarica una volta sola il modello di embedding multilingue (circa 220 MB)
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', cache_dir='/app/modelli')"
COPY app/ .
CMD ["python", "bot.py"]
