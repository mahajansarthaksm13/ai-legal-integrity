FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/opt/fastembed \
    HOME=/home/user \
    OMP_NUM_THREADS=1

# Hugging Face Spaces runs the container as uid 1000.
RUN useradd -m -u 1000 user && mkdir -p /opt/fastembed && chown user /opt/fastembed

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

USER user
# Bake the embedding model into the image so the first request does not download it.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"

COPY --chown=user . .

# Render (and most PaaS) inject PORT; Hugging Face Spaces use 7860.
EXPOSE 7860
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]
