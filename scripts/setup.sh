#!/bin/bash
set -e

echo "🚀 Setting up DeepTech Outreach Platform..."

# Create virtual environment
echo "Creating virtual environment..."
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
echo "Installing dependencies..."
pip install --upgrade pip
pip install -e ".[dev]"

# Install playwright browsers
echo "Installing Playwright browsers..."
playwright install chromium

# Create directories
mkdir -p data/raw data/processed data/output logs

# Copy environment file
if [ ! -f .env ]; then
    cp .env.example .env
    echo "✅ Created .env from example"
fi

echo "✅ Setup complete!"
echo ""
echo "Next steps:"
echo "1. Edit .env with your API keys"
echo "2. Start PostgreSQL and Redis"
echo "3. Run: deeptech dashboard"
