#!/bin/bash
set -e

echo "🚀 Deploying DeepTech Outreach Platform..."

# Build Docker images
docker-compose -f docker/docker-compose.yml build

# Run migrations
docker-compose -f docker/docker-compose.yml run --rm api alembic upgrade head

# Start services
docker-compose -f docker/docker-compose.yml up -d

echo "✅ Deployment complete!"
echo "API: http://localhost:8000"
echo "Flower: http://localhost:5555"
