FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    KOMETA_LISTS_DATA=/data KOMETA_LISTS_STATE=/state
RUN mkdir /config /data /state /exports && chown 10001:10001 /data /state /exports
COPY kometa_lists/ ./kometa_lists/
COPY LICENSE ./
USER 10001:10001
ENTRYPOINT ["python", "-m", "kometa_lists"]
CMD ["demo"]
