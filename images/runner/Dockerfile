# patchpilot runner image: Python + pytest, non-root user.
# Build (needs network):  docker build -t patchpilot-runner images/runner
# Run time needs NO network: containers start with --network none.
FROM python:3.12-slim

RUN pip install --no-cache-dir pytest==8.* \
    && useradd --create-home --uid 1000 runner

USER runner
WORKDIR /work
CMD ["python", "-m", "pytest", "-q"]
