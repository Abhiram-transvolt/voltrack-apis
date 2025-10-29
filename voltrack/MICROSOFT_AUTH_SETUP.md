# Microsoft Authentication Setup Guide

## Overview
This guide explains how to set up Microsoft Azure AD authentication for your VolTrack application using MSAL (Microsoft Authentication Library).

## Prerequisites
- Azure AD tenant (can be personal or organizational)
- Admin access to register applications in Azure AD

## Step 1: Azure AD App Registration

1. **Go to Azure Portal**
   - Visit https://portal.azure.com
   - Sign in with your Microsoft account

2. **Navigate to App Registrations**
   - Go to "Azure Active Directory" > "App registrations"
   - Click "New registration"

3. **Register Your Application**
   - **Name**: `VolTrack Web App`
   - **Supported account types**: Choose based on your needs:
     - "Accounts in this organizational directory only" (Single tenant)
     - "Accounts in any organizational directory" (Multi-tenant)
     - "Accounts in any organizational directory and personal Microsoft accounts" (Multi-tenant + personal)
   - **Redirect URI**: 
     - Platform: Web
     - URI: `http://localhost:8000/microsoft/callback/`
   - Click "Register"

4. **Note Down Application Details**
   After registration, note these values:
   - **Application (client) ID**: Found on the Overview page
   - **Directory (tenant) ID**: Found on the Overview page

5. **Create Client Secret**
   - Go to "Certificates & secrets" > "Client secrets"
   - Click "New client secret"
   - Add description: "VolTrack Web Secret"
   - Choose expiration (24 months recommended)
   - Click "Add"
   - **Copy the secret value immediately** (you won't see it again)

6. **Configure API Permissions**
   - Go to "API permissions"
   - Click "Add a permission" > "Microsoft Graph" > "Delegated permissions"
   - Add: `User.Read` (should be added by default)
   - Click "Add permissions"

## Step 2: Environment Configuration

1. **Copy the example environment file**:
   ```bash
   cp .env.example .env
   ```

2. **Update your `.env` file** with the Azure AD values:
   ```env
   DJANGO_SECRET_KEY=your-django-secret-key-here
   PROJECT_ENVIRONMENT=dev
   
   # Microsoft Azure AD Configuration
   MICROSOFT_CLIENT_ID=your-application-client-id
   MICROSOFT_CLIENT_SECRET=your-client-secret-value
   MICROSOFT_TENANT_ID=your-tenant-id
   ```

## Step 3: Install Dependencies

```bash
pip install -r requirements.txt
```

## Authentication Flow Explanation

### 1. **Login Process**
```
User clicks "Sign in with Microsoft" 
    ↓
Django redirects to Microsoft OAuth endpoint
    ↓
User authenticates with Microsoft
    ↓
Microsoft redirects back to /microsoft/callback/ with auth code
    ↓
Django exchanges auth code for access token
    ↓
Django fetches user info from Microsoft Graph API
    ↓
Django creates/updates local user account
    ↓
User is logged into Django application
```

### 2. **Code Flow Details**

**microsoft_login() view**:
- Creates MSAL application instance
- Generates authorization URL with required scopes
- Redirects user to Microsoft login

**microsoft_callback() view**:
- Receives authorization code from Microsoft
- Exchanges code for access token using MSAL
- Uses access token to fetch user profile from Microsoft Graph
- Creates or updates Django user account
- Logs user into Django session

### 3. **User Account Handling**
- **New Users**: Created automatically with Microsoft account info
- **Existing Users**: Profile updated with latest Microsoft info
- **Username**: Uses email address as Django username
- **User Info**: First name, last name, and email populated from Microsoft

### 4. **Security Features**
- CSRF protection on all forms
- Secure token handling via MSAL
- Proper error handling and user feedback
- Session management with Django auth system

## Configuration Options

### Tenant Configuration
- **Single Tenant**: Use your specific tenant ID
- **Multi-tenant**: Use `organizations` as tenant ID
- **Personal + Org**: Use `common` as tenant ID

### Scopes
Currently configured scopes:
- `User.Read`: Basic profile information

Additional scopes you can add:
- `User.ReadBasic.All`: Read basic info of all users
- `Mail.Read`: Read user's mail
- `Calendars.Read`: Read user's calendars

### Production Considerations

1. **Redirect URI**: Update for production domain
2. **HTTPS**: Ensure SSL certificate for production
3. **Environment Variables**: Use proper secret management
4. **Logging**: Enable proper logging for auth events
5. **Error Handling**: Implement comprehensive error pages

## Testing the Integration

1. **Start the development server**:
   ```bash
   python manage.py runserver
   ```

2. **Navigate to login page**: http://localhost:8000/login/

3. **Click "Sign in with Microsoft"**

4. **Authenticate** with your Microsoft account

5. **Verify** you're redirected back and logged in

## Troubleshooting

### Common Issues:

1. **Invalid Redirect URI**
   - Ensure the redirect URI in Azure matches exactly: `http://localhost:8000/microsoft/callback/`

2. **Client Secret Expired**
   - Generate new client secret in Azure AD
   - Update `.env` file

3. **Tenant ID Issues**
   - Verify tenant ID is correct
   - Use `common` for multi-tenant apps

4. **Scope Permissions**
   - Ensure `User.Read` permission is granted
   - Admin consent may be required for some scopes

### Debug Mode
Set `DEBUG=True` in settings for detailed error messages during development.

## Security Best Practices

1. **Never commit secrets** to version control
2. **Use environment variables** for all sensitive data
3. **Regularly rotate** client secrets
4. **Implement proper logging** for security events
5. **Use HTTPS** in production
6. **Validate user data** from Microsoft Graph API