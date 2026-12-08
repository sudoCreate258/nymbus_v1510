# SPDX-License-Identifier: AGPL-3.0-or-later
# Runtime for the read-only MCP server (modules/mcp). Only the SDK is installed; the code and the export are
# mounted read-only by scripts/mcp-server.sh, which runs this with --network none.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir --default-timeout=300 --retries 10 mcp==2.3.0
WORKDIR /app
USER 65534:65534
CMD ["python", "-m", "modules.mcp"]
