# Streamlit app image. Host-neutral: port 8501, health check /_stcore/health, no assumptions
# about who runs it. Deployed to Amazon ECS Express Mode or Google Cloud Run - see DEPLOY.md,
# which also explains why App Runner is no longer the target (closed to new customers on
# 30 April 2026) and what that costs.
#
# On the default CLAUDE_PLATFORM=api path the API key is supplied at runtime from the host's
# secret store. Only CLAUDE_PLATFORM=aws avoids a long-lived key, by taking SigV4 credentials
# from a task role; that path exists but is not the default. See SECURITY.md.
FROM python:3.13-slim

WORKDIR /app
# poppler-utils provides pdftotext, which agents/corpus.py uses to read the framework PDFs.
RUN apt-get update && apt-get install -y --no-install-recommends curl poppler-utils && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Set BEFORE the vector store is built, not with the runtime ENV block below. The store is
# only rebuilt when its directory is empty, and the directory name carries the exclusion
# (agents/config.py), so setting this after the build would ship an index containing SSAE 18
# and then rebuild a second one inside the container on the first request.
#
# SSAE 18 is dropped from the indexed corpus here, and only here. Running locally is reading
# documents you hold; serving retrieved text from a public URL is distribution, and SSAE 18 is
# AICPA copyright. The NIST publications that remain are US government works. The vendor SOC 2
# reliance verdict is unaffected - it comes from a deterministic check over an evidence file,
# not from retrieved standard text. See agents/corpus.py.
ENV CORPUS_EXCLUDE="SSAE No. 18"

COPY . .
# Everything that can be computed at build time is: synthetic data, trained models, vector store.
# A cold container then only has to import Python and construct the graph.
RUN python data/build_findings_db.py
RUN python data/build_remediated_evidence.py
RUN python -c "from agents.controls_framework_expert import get_vectorstore; get_vectorstore()"  # embeds ~6,900 chunks from the framework PDFs at build time (local ONNX embedder)

ENV PYTHONUNBUFFERED=1 \
    CLAUDE_PLATFORM=api \
    CLAUDE_MODEL=claude-sonnet-5 \
    CLAUDE_EFFORT=medium \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
# Provide at runtime: ANTHROPIC_API_KEY (from AWS Secrets Manager), APP_PASSCODE,
# AGENT_ENV=prod, and the SPEND_CAP_* guards. For Claude Platform on AWS instead,
# set CLAUDE_PLATFORM=aws with AWS_REGION and ANTHROPIC_AWS_WORKSPACE_ID.

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD curl -f http://localhost:8501/_stcore/health || exit 1
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
