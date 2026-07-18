# Contributing

Thank you for your interest in contributing to this project. Please read this guide before opening a pull request.

## Project Overview

This is a **read-only, non-intrusive** predictive-maintenance monitoring stack for pipeline assets. Changes must not introduce any write-back or control path toward SCADA or PLC systems.

---

## Prerequisites

- **Docker Engine** (or Docker Desktop) with Swarm mode
- **Python 3.10+** (for local ML service development and benchmarking)
- **Git LFS** — required to pull binary model files (`.joblib`, `.pkl`, `.ipynb`, `.xlsx`)

Install Git LFS once:

```bash
git lfs install
```

---

## Local Development Setup

1. Clone the repository:

```bash
git clone https://github.com/<your-username>/pipeline-monitoring.git
cd pipeline-monitoring
```

2. Copy the environment file and fill in your local values:

```bash
cp .env.example .env
```

3. Initialize Docker Swarm (if not already done):

```bash
docker swarm init
```

4. Build and deploy:

```bash
./run.sh
```

5. Open Grafana at `http://localhost/` and sign in with the credentials from `.env`.

---

## Running Tests

From the repository root:

```bash
# ML service unit tests
python -m pytest ml-service/test_notebook_model.py
python -m pytest ml-service/test_benchmark_utils.py

# Server (adaptor) OT read-only tests
python -m pytest server/test_ot_read_only.py
```

---

## Running the Benchmark

```bash
python ml-service/benchmark_inference.py --runs 30 --batch-size 1000
```

Artifacts are written to `ml-service/benchmark_artifacts/<timestamp>/`. These are excluded from git via `.gitignore`.

---

## Code Style

- **Python**: Follow [PEP 8](https://peps.python.org/pep-0008/). Use 4-space indentation.
- **Docstrings**: NumPy-style for functions and classes.
- **Type hints**: Encouraged for new code.

---

## OT Safety Constraints

Any contribution must preserve the following guarantees:

- No service may publish to control or command MQTT topics.
- No dashboard panel may send commands, setpoints, or acknowledgements.
- The ML service must not participate in any actuation or control loop.
- The system must degrade safely if any individual service fails.

See [docs/OT_READ_ONLY_ARCHITECTURE.md](./docs/OT_READ_ONLY_ARCHITECTURE.md) for the full architecture constraints.

---

## Pull Request Process

1. Fork the repository and create a feature branch: `git checkout -b feat/your-feature`
2. Make your changes with clear, descriptive commit messages.
3. Ensure all existing tests pass.
4. Open a pull request with a clear description of what changed and why.
5. A reviewer will check for OT-safety compliance before merging.

---

## Deployment Review

Any change that touches network configuration, service permissions, or MQTT topic access rules requires review against [docs/OT_CHANGE_MANAGEMENT_TEMPLATE.md](./docs/OT_CHANGE_MANAGEMENT_TEMPLATE.md) before deployment into any OT-adjacent environment.
