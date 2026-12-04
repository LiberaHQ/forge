# Teams and access
Members, roles, sign-in and provisioning.

## Signing in

An API key is required to sign in, to the console and to everything else. People without one click **Request an API key** on the sign-in page (email, name, what they'll use Ancore for). An owner or admin of the main org approves or rejects it on the **Organization** page (or `ancore org requests`, `ancore org approve <id>`, `ancore org reject <id>`), choosing:

| Approve as | The person gets |
|---|---|
| Their own workspace (default) | A new org they own, with none of your projects in it |
| Join this org | An account in your org as admin, member or viewer |

The requester comes back to the sign-in page in the same browser (or uses the claim code they were shown) and collects their key once. Everything they do afterwards is done as them, within their workspace and role. `ANCORE_ACCESS_REQUESTS=false` turns requests off (keys then only come from admins). Google and SSO buttons appear only with `ANCORE_LOGIN_SSO=true`.

## Roles

| Role | Can |
|---|---|
| owner | Everything, including making owners |
| admin | Manage members, invites, org settings, org secrets and GPU machines |
| member | Everything in projects: data, runs, deployments, workflows |
| viewer | Look at everything and call models; change nothing |

```bash
ancore org members
ancore org invite ana@example.com --role viewer
ancore org role ana@example.com member
ancore org deactivate ana@example.com
```

Invited people sign in with Google or SSO (when `ANCORE_LOGIN_SSO=true`) and join with their role; otherwise give them a key from **API keys → Generate key**. Deactivated members' keys stop working; their runs stay.

## API keys

Owners and admins of the main org manage every key on the **Organization** page, under **API keys**:

- **Requests**: approve (their own workspace, or your org with a role) or reject. Tick "give me the key to send" to get the key yourself instead of the person collecting it.
- **All keys**: every key of your members and of people who got keys through requests, with who it belongs to, what it can see, last use and expiry. **Edit** renames it, changes what it sees or its expiry; **Remove** stops it working; **New key** makes another for the same person.
- **Generate key**: for someone who already has an account, or a new person by email.

CLI: `ancore org all-keys`, `ancore org give-key a@b.com`, `ancore org edit-key ancore_ab12 --scope all --no-expiry`, `ancore org remove-key ancore_ab12`.

Your own keys:

```bash
ancore org new-key laptop --days 90
ancore org keys
ancore org revoke-key <id>
```

A key you make while signed in with a limited key shares that key's projects. A new key made from a full key sees only the projects created with it (`--all-projects`, or the checkbox on the Organization page, gives it everything your account can see). Keys made before this existed, and console sessions, see all of your projects.

## Single sign-on

Any OpenID Connect provider (Okta, Entra ID, Auth0, Keycloak, Google Workspace):

```bash
ANCORE_OIDC_ISSUER=https://your-idp.example.com
ANCORE_OIDC_CLIENT_ID=...
ANCORE_OIDC_CLIENT_SECRET=...
ANCORE_OIDC_NAME=Okta
```

Register `<api>/v1/auth/oidc/callback` as the redirect URI. The login page shows **Continue with Okta**. People your provider vouches for join the default org as members.

## SCIM provisioning

Set `ANCORE_SCIM_TOKEN` and point your provider at `<api>/scim/v2`. It can create, update (name, role, active) and deactivate users.
