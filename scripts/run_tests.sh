#!/bin/bash
set -e

echo "🧪 Running tests..."

# Run unit tests
pytest tests/unit -v --cov=src --cov-report=term-missing

# Run integration tests (requires services)
if [ "$RUN_INTEGRATION" = "true" ]; then
    echo "Running integration tests..."
    pytest tests/integration -v -m "not slow"
fi

echo "✅ Tests complete!"
