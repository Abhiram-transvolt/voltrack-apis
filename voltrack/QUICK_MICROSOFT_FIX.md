# Quick Microsoft Authentication Setup

## Your Current Configuration Issue

The error indicates that either:
1. Your tenant ID is not properly set up in Azure AD
2. Your client secret is invalid
3. Your Azure AD app is not properly configured

## Step-by-Step Fix

### 1. **Verify Azure AD App Registration**

Go to https://portal.azure.com and check your app registration:

**Your Current Values:**
- Client ID: `8a6cb047-3664-493c-b175-15368ef01283`
- Tenant ID: `a3f9db0e-719f-4652-81c6-7caf631f82e7`
- Client Secret: `parth9784` ⚠️ **This looks like a placeholder**

### 2. **Generate Proper Client Secret**

1. Go to Azure Portal > Azure Active Directory > App registrations
2. Find your app with Client ID: `8a6cb047-3664-493c-b175-15368ef01283`
3. Go to "Certificates & secrets"
4. Click "New client secret"
5. Add description: "VolTrack Secret"
6. Set expiration: 24 months
7. Click "Add"
8. **COPY THE SECRET VALUE IMMEDIATELY** (it won't be shown again)

### 3. **Update Redirect URI**

In your Azure AD app:
1. Go to "Authentication"
2. Under "Platform configurations" > "Web"
3. Ensure redirect URI is exactly: `http://localhost:8000/microsoft/callback/`
4. Save changes

### 4. **Update Your .env File**

Replace the `MICROSOFT_CLIENT_SECRET` with the real secret from Azure:

```env
DJANGO_SECRET_KEY=your-real-django-secret-key-make-it-longer-and-random
PROJECT_ENVIRONMENT=dev
MICROSOFT_CLIENT_ID=8a6cb047-3664-493c-b175-15368ef01283
MICROSOFT_CLIENT_SECRET=your-real-client-secret-from-azure
MICROSOFT_TENANT_ID=a3f9db0e-719f-4652-81c6-7caf631f82e7
```

### 5. **Alternative: Use Common Tenant**

If you want to support any Microsoft account (personal + organizational), update your .env:

```env
MICROSOFT_TENANT_ID=common
```

This allows sign-in with any Microsoft account type.

### 6. **Test the Setup**

1. Restart your Django server
2. Go to http://localhost:8000/login/
3. Click "Sign in with Microsoft"
4. You should be redirected to Microsoft login

## Quick Fix Commands

```bash
# 1. Stop the server (Ctrl+C if running)

# 2. Update your .env file with the real client secret

# 3. Restart the server
cd d:\transvolt\new_volt\voltrack
python manage.py runserver

# 4. Test at http://localhost:8000/login/
```

## If Still Having Issues

Try using the "common" tenant for testing:

1. Update your `.env`:
   ```
   MICROSOFT_TENANT_ID=common
   ```

2. This allows any Microsoft account (personal or work) to sign in

3. Restart server and test

The "common" tenant is often easier for initial testing and supports both personal Microsoft accounts and work/school accounts.