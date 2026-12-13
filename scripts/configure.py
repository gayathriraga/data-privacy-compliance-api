"""Generate local-only credentials. Do not overwrite an existing environment."""

import json
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
if (root / ".env").exists():
    raise SystemExit(".env exists; refusing to replace credentials")
password = secrets.token_urlsafe(24)
client_secret = secrets.token_urlsafe(32)
database_password = secrets.token_urlsafe(24)
config = (root / ".env.example").read_text()
config = config.replace(
    "SECRET_KEY=replace-with-at-least-32-random-characters",
    "SECRET_KEY=" + secrets.token_urlsafe(48),
)
config = config.replace("POSTGRES_PASSWORD=replace-me", "POSTGRES_PASSWORD=" + database_password)
config = config.replace("compliance:replace-me@", "compliance:" + database_password + "@")
config = config.replace("OIDC_CLIENT_SECRET=replace-me", "OIDC_CLIENT_SECRET=" + client_secret)
config = config.replace("DEMO_PASSWORD=replace-me", "DEMO_PASSWORD=" + password)
(root / ".env").write_text(config)
realm = {
    "realm": "compliance",
    "enabled": True,
    "sslRequired": "none",
    "registrationAllowed": False,
    "accessTokenLifespan": 300,
    "clients": [
        {
            "clientId": "compliance-web",
            "enabled": True,
            "publicClient": False,
            "secret": client_secret,
            "standardFlowEnabled": True,
            "directAccessGrantsEnabled": True,
            "redirectUris": ["http://localhost:8000/auth/callback"],
            "webOrigins": ["http://localhost:8000"],
            "attributes": {
                "post.logout.redirect.uris": "http://localhost:8000/",
                "pkce.code.challenge.method": "S256",
            },
            "protocolMappers": [
                {
                    "name": "api-audience",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-audience-mapper",
                    "config": {
                        "included.custom.audience": "compliance-api",
                        "access.token.claim": "true",
                        "id.token.claim": "false",
                    },
                }
            ],
        }
    ],
    "users": [
        {
            "id": f"00000000-0000-0000-0000-00000000000{i}",
            "username": username,
            "enabled": True,
            "firstName": username.capitalize(),
            "lastName": "Demo",
            "email": username + "@example.invalid",
            "emailVerified": True,
            "credentials": [{"type": "password", "value": password, "temporary": False}],
        }
        for i, username in enumerate(["analyst", "reviewer", "admin", "outsider"], start=1)
    ],
}
local = root / ".local"
local.mkdir(exist_ok=True)
(local / "realm.json").write_text(json.dumps(realm, indent=2))
print("Created .env and .local/realm.json. Credentials are local; do not commit either file.")
