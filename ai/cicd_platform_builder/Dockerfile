# Build context is set to ai/ (not ./cicd_platform_builder) in
# docker-compose.yml, so this can reach the shared clients/ package: the HTTP
# clients for ai-layer, retrieval, pim_agent, serialization_agent, psm_agent and
# the journal, every capability cicd_platform_builder's own stages call out for.
# Together with cicd_platform_builder/ itself (the pipeline state machine, run
# history, stage agents, own REST API) they're one deployed container/process.
FROM python:3.12-slim
WORKDIR /app
COPY cicd_platform_builder/requirements.txt ./cicd_platform_builder/requirements.txt
RUN pip install --no-cache-dir -r cicd_platform_builder/requirements.txt
COPY cicd_platform_builder/ ./cicd_platform_builder/
COPY clients/ ./clients/
WORKDIR /app/cicd_platform_builder
ENV PYTHONPATH=/app/cicd_platform_builder:/app
EXPOSE 8050
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8050/health', timeout=5)" || exit 1
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8050"]
