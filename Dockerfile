FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --create-home dj && mkdir /data && chown dj /data
USER dj
ENV DJ_LIBRARY_DATA=/data
VOLUME /data
CMD ["dj-library-mcp", "--web", "--host", "0.0.0.0"]
