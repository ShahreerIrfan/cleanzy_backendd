# Cleenzy Security & API Architecture

This guide applies to Django/DRF endpoints and future Django apps. Use a dedicated Django app under `backend/app/` for each business module. The shared User model in `app.accounts` owns identity and roles.

## API rules

- Explicitly allow supported methods. Return 405 with Allow for unsupported methods. State-changing API routes accept application/json and return 415 for unsupported media types. JSON bodies must be smaller than 10 KiB. Enforce this limit in DRF and configure the public ingress to reject oversized requests before buffering them.
- Use strict DRF input serializers and explicitly select values for model writes. IDs, roles, staff flags, approval states, and timestamps are server-controlled. Keep these fields out of user input serializers.
- Derive identity from a verified JWT. Scope queries to the authenticated customer or cleaner before reading or mutating objects. Add operation-specific permissions for Super Admin, Operations and Support. Portal membership alone does not grant access to every operation.
- Apply shared sliding-window rate limits to sensitive routes in production. Local development with CLEENZY_DEBUG=true skips these limits. Return 429 and Retry-After when a limit is reached. Authentication windows are stored in the database and locked across workers. Configure the trusted ingress so REMOTE_ADDR represents the client IP before relying on IP-based limits. Do not trust a client-provided forwarding header.
- Hash passwords with Argon2id using m=19456 KiB, t=2 and p=1. Sign JWTs with a separate random key of at least 256 bits. Accept HS256 only. Access tokens last 15 minutes. Refresh tokens rotate, and logout revokes the presented refresh token. An access token issued before logout can remain usable until its expiry.
- Django accepts JWTs as Bearer tokens. The Next.js shared sign-in keeps JWTs in HttpOnly, SameSite=Strict cookies and forwards Bearer tokens to Django server-side. Validate supplied Origin and Referer against APP_ORIGIN on mutations. Admin login completion, refresh and logout require a trusted Origin or Referer. Mobile requests may omit those headers. Serve the browser API through its same-origin Next.js auth handlers under /api/auth/. They reject missing or untrusted browser origins before forwarding the canonical Origin. Never enable wildcard CORS. The browser auth cookies use Secure and the __Host- prefix on HTTPS.
- Send sanitized error objects and Cache-Control: no-store, no-cache, must-revalidate for authentication responses. Keep DEBUG disabled in production. Do not log passwords, JWTs, OTPs, TOTP secrets, or authorization headers.

## Authentication endpoints

| Method and path | Request and result |
| --- | --- |
| POST /api/login/ | Customer sends phone_number and receives a challenge_id. Cleaner sends email or phone_number with password and receives JWTs after approval. Admin sends email with password and receives JWTs, or a TOTP challenge_id when OTP is enabled. |
| POST /api/verify/ | Send challenge_id and six-digit code. On success, returns access, refresh and user with the server-assigned role. |
| POST /api/refresh/ | Send refresh. Returns a new token pair and user. |
| POST /api/logout/ | Send refresh. Revokes it and returns 204. |
| GET /api/me/ | Send Authorization: Bearer <access>. Returns the signed-in user's identity and role. |
| GET /api/admin/session/ | Verifies the JWT and portal role server-side. |

Customer phone numbers are normalized to +1. Successful first OTP verification creates the account and profile. OTP challenges last five minutes. In production, the resend cooldown is 60 seconds and each challenge allows up to five failed verifications. Console OTP delivery is for development. Cleaner approval is checked for login, token refresh and authenticated requests. OTP is currently disabled by default. Set CLEENZY_OTP_ENABLED=true to enable customer SMS and require TOTP for portal roles. Admin login outcomes are recorded for audit.

## Deployment

Set the same canonical APP_ORIGIN in Next.js and Django. Set Next.js DJANGO_API_URL to the private Django base URL. Local defaults are http://localhost:3000 and http://127.0.0.1:8000 respectively.

From backend, install requirements and use .env.example to configure environment variables. Set CLEENZY_DEBUG=false, use explicit allowed hosts, a canonical HTTPS APP_ORIGIN, production PostgreSQL and Twilio SMS credentials if OTP is enabled. Generate secrets independently, for example with `python -c "import secrets; print(secrets.token_hex(32))"` for the JWT key and `python -c "import pyotp; print(pyotp.random_base32())"` for TOTP. Keep secret values in the deployment secret store. If OTP is enabled, enroll the TOTP seed in the authorized admin's authenticator. Configure Operations and Support seeds in ADMIN_TOTP_SECRETS, a JSON object keyed by normalized email, and provision those accounts through trusted operations access.

Run these commands as a release step pointed at the production database:

```sh
python manage.py migrate
python manage.py bootstrap_admin
```

The bootstrap command creates the configured Super Admin once. It refuses to elevate an existing account and leaves existing passwords intact. Keep the TOTP seed available for future logins. The bootstrap password can be removed from the running service after provisioning. Configure periodic `python manage.py prune_auth` and `python manage.py flushexpiredtokens` for expired records.

## Verification

Run `python manage.py test app.accounts` from backend before merging changes to authentication. Cover methods, body limits, strict inputs, role boundaries, JWT rotation, OTP and MFA replay, and environment-based admin provisioning.

References: [PortSwigger API Testing](https://portswigger.net/web-security/api-testing) and [OWASP API Security Project](https://owasp.org/www-project-api-security/).
