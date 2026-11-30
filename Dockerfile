FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple

# 单镜像：所有模式共用 torch + sentence-transformers/chromadb。
# 代价是镜像从 ~600MB 涨到 ~2.2GB；换来 APP_MODE=all 时 warm() 不会缺依赖。
COPY requirements-core.txt requirements-knowledge.txt ./
RUN (pip install --no-cache-dir torch \
        -f https://mirrors.aliyun.com/pytorch-wheels/cpu/ \
        --timeout 180 --retries 8 \
     || pip install --no-cache-dir torch --timeout 180 --retries 5) && \
    (pip install --no-cache-dir -r requirements-knowledge.txt \
        -i "$PIP_INDEX_URL" --timeout 120 --retries 10 \
     || pip install --no-cache-dir -r requirements-knowledge.txt \
        --timeout 120 --retries 10)

COPY shared ./shared
COPY services ./services
COPY worker ./worker
COPY scripts ./scripts
COPY db ./db
COPY data ./data
COPY alembic.ini run.py ./

ENV APP_MODE=all
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "run:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "25"]
