#!/bin/bash

# SmartFastAPI Integration Verification Script
# Run this script to verify your configuration

echo "🔍 Verifying SmartFastAPI Integration Configuration"
echo "=================================================="
echo ""

# Check if .env file exists
if [ ! -f ".env" ]; then
    echo "❌ .env file not found!"
    echo "   Create a .env file in the project root"
    exit 1
fi

echo "✅ .env file found"
echo ""

# Check for required environment variables
echo "📋 Checking environment variables:"
echo ""

check_env_var() {
    var_name=$1
    var_value=$(grep "^${var_name}=" .env | cut -d'=' -f2-)
    
    if [ -z "$var_value" ]; then
        echo "❌ $var_name - NOT SET"
        return 1
    else
        # Mask the value for security (show first 10 chars + ...)
        masked_value="${var_value:0:10}..."
        echo "✅ $var_name - SET ($masked_value)"
        return 0
    fi
}

all_good=true

check_env_var "SMARTFASTAPI_DOMAIN" || all_good=false
check_env_var "SMARTFASTAPI_ACCESS_KEY" || all_good=false

echo ""

if [ "$all_good" = true ]; then
    echo "✅ All required environment variables are set!"
    echo ""
    echo "📝 Next steps:"
    echo "   1. Restart Django server: python manage.py runserver"
    echo "   2. Open browser console and check: window.ENV"
    echo "   3. Check Network tab for x-api-key header in requests"
    echo ""
    echo "🎉 Configuration looks good!"
else
    echo "❌ Some environment variables are missing!"
    echo ""
    echo "📝 Add these to your .env file:"
    echo ""
    echo "SMARTFASTAPI_DOMAIN=http://your-fastapi-server:8000"
    echo "SMARTFASTAPI_ACCESS_KEY=your-api-key-here"
    echo ""
    exit 1
fi
