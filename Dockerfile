FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt ./
# 运行时不需要测试依赖
RUN grep -v -E '^pytest' requirements.txt > /tmp/requirements.runtime.txt \
    && pip install --no-cache-dir -r /tmp/requirements.runtime.txt \
    && rm /tmp/requirements.runtime.txt

COPY src ./src
COPY prompts ./prompts
COPY resources ./resources
COPY preferences ./preferences
COPY docker ./docker

RUN chmod +x docker/entrypoint.sh \
    && useradd --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/news-data \
    && chown -R app:app /app

USER app

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["fetch"]
