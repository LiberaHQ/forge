# Teams and access
Members, roles, sign-in and provisioning.

## Roles

| Role | Can |
|---|---|
| owner | Everything, including making owners |
| admin | Manage members, invites, org settings, org secrets and GPU machines |
| member | Everything in projects: data, runs, deployments, workflows |
| viewer | Look at everything and call models; change nothing |

```bash
forge org members
forge org invite ana@example.com --role viewer
forge org role ana@example.com member
forge org deactivate ana@example.com
```

Invited people sign in with Google or SSO and join with their role. Deactivated members' keys stop working; their runs stay.

## API keys

```bash
forge org new-key laptop --days 90
forge org keys
forge org revoke-key <id>
```

Console sessions are short-lived keys of their own.

## Single sign-on

Any OpenID Connect provider (Okta, Entra ID, Auth0, Keycloak, Google Workspace):

```bash
FORGE_OIDC_ISSUER=https://your-idp.example.com
FORGE_OIDC_CLIENT_ID=...
FORGE_OIDC_CLIENT_SECRET=...
FORGE_OIDC_NAME=Okta
```

Register `<api>/v1/auth/oidc/callback` as the redirect URI. The login page shows **Continue with Okta**. People your provider vouches for join the default org as members.

## SCIM provisioning

Set `FORGE_SCIM_TOKEN` and point your provider at `<api>/scim/v2`. It can create, update (name, role, active) and deactivate users.
