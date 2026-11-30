FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 服务类型必须在依赖安装前声明，否则所有镜像都会装 torch
ARG SERVICE=all
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple

COPY requirements-core.txt requirements-knowledge.txt ./
RUN if [ "$SERVICE" = "knowledge" ]; then \
        (pip install --no-cache-dir torch \
            -f https://mirrors.aliyun.com/pytorch-wheels/cpu/ \
            --timeout 180 --retries 8 \
         || pip install --no-cache-dir torch --timeout 180 --retries 5) && \
        (pip install --no-cache-dir -r requirements-knowledge.txt \
            -i "$PIP_INDEX_URL" --timeout 120 --retries 10 \
         || pip install --no-cache-dir -r requirements-knowledge.txt \
            --timeout 120 --retries 10); \
    else \
        (pip install --no-cache-dir -r requirements-core.txt \
            -i "$PIP_INDEX_URL" --timeout 120 --retries 10 \
         || pip install --no-cache-dir -r requirements-core.txt \
            --timeout 120 --retries 10); \
    fi

COPY shared ./shared
COPY services /src/services
COPY worker /src/worker
COPY scripts ./scripts
COPY db ./db
COPY data /src/data
COPY alembic.ini run.py ./

# 按服务裁剪代码：单服务镜像只包含自己的 package
RUN mkdir -p services && \
    if [ "$SERVICE" = "all" ]; then \
        cp -r /src/services/* services/ && cp -r /src/worker ./worker; \
    elif [ "$SERVICE" = "worker" ]; then \
        cp -r /src/worker ./worker && cp -r /src/services/. ./services/; \
    elif [ "$SERVICE" = "migrate" ]; then \
        : ; \
    else \
        cp -r /src/services/$SERVICE services/; \
    fi && \
    if [ "$SERVICE" = "gateway" ] || [ "$SERVICE" = "all" ]; then \
        cp -r /src/data ./data; \
    fi && rm -rf /src

ENV APP_MODE=all
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "run:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "25"]
