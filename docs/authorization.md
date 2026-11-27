# Authentication and Authorization in the MCP gRPC Gateway

---

## How Authentication Works Today

Authentication answers: **"Who is this caller?"**

Every MCP request goes through the following path before any tool is invoked:

```
MCP Client
   │
   │  POST /mcp
   │  Authorization: Bearer <token>   ← or X-Api-Key: <key>
   ▼
gateway/mcp/router.py
   │  auth.validate(request)          ← first thing called, before any MCP processing
   ▼
gateway/auth/middleware.py — AuthMiddleware.validate()
   │
   ├── mode: none     → passes through (use only in private internal networks)
   │
   ├── mode: api_key  → extracts key from Authorization: Bearer <key> or X-Api-Key header
   │                    checks key exists in configured api_keys set
   │                    if not found → HTTP 401, gRPC is never called
   │
   └── mode: jwt      → extracts Bearer token
                        validates signature and expiry using python-jose
                        if invalid or expired → HTTP 401, gRPC is never called
                        if valid → returns claims dict: {"sub": "user-1", "roles": [...]}
   │
   ▼
MCP dispatch continues (tools/list, tools/call, etc.)
```

**What authentication guarantees:**
- The caller is who they claim to be
- Their token has not expired
- Their token was signed by a trusted authority (JWT mode)

**What authentication does NOT guarantee:**
- That the caller is permitted to invoke a specific tool
- That the caller is permitted to see all fields in the response
- That the arguments they are passing are within permitted bounds

Authentication is a gate. It is not a policy.

---

## The Authorization Gap

Once a caller is authenticated, the current gateway grants full access to every registered tool. Any valid API key or JWT can:

- Call any tool, with any arguments
- Receive the complete, unfiltered gRPC response

This is appropriate for internal services where every caller has equal trust. It is not appropriate where:

- Different callers have different roles (analyst vs admin vs service account)
- Backend services return data that not every caller should see (PII, financials, restricted records)
- Agents act on behalf of end users whose permissions must be enforced at every call

Authorization answers: **"Is this caller permitted to do this, right now?"**

---

## Two Approaches to Authorization

### Option A — Authorization Inside the Gateway

The gateway owns the authorization policy. It evaluates permissions before forwarding to gRPC and filters responses before returning to the caller.

**When to use:**
- No existing enterprise authorization layer
- Simple, stable permission model (roles map cleanly to tools)
- Small number of services and callers

**How it works:**

```
Authenticated request
   │
   ▼
Gateway — Authorization Layer
   │  Checks: is role "analyst" in allowed_roles for tool "get_invoice"?
   │  Checks: does argument "limit" exceed the max permitted for this role?
   │  → if not permitted: return JSON-RPC error, gRPC is never called
   ▼
gRPC call
   ▼
Gateway — Response Filter
   │  Strips fields the caller's role is not permitted to see
   ▼
Filtered response returned to MCP client
```

**Configuration approach** (extends `gateway.yaml`):

```yaml
services:
  - name: billing
    tools:
      - grpc_method: "billing.BillingService/GetInvoice"
        tool_name: "get_invoice"
        description: "Retrieve an invoice by ID"
        # Tool-level: which JWT roles may call this tool
        allowed_roles: ["finance", "admin"]
        # Parameter constraints per role
        param_constraints:
          finance:
            customer_id:
              match_claim: "sub"   # finance users can only fetch their own customer's invoices
        # Response field filtering per role
        response_filter:
          finance:
            exclude_fields: ["bank_account", "tax_id", "internal_cost"]
          admin:
            exclude_fields: []     # admin sees everything
```

**Tradeoffs:**

| Pro | Con |
|---|---|
| Self-contained — no external dependency | Policy lives in gateway config — harder to manage at scale |
| Fast — no network hop for auth decision | Duplicates policy if you already have an enterprise auth system |
| Visible — policy is readable in one file | Policy changes require gateway config update and redeploy |

---

### Option B — Delegated Authorization (Integrate with Existing Auth Layer)

The gateway does not own the policy. It delegates the authorization decision to an external system — your existing enterprise IAM or an OPA (Open Policy Agent) instance.

**When to use:**
- An enterprise authorization system already exists (Okta, Azure AD, OPA, PingAccess)
- Policy is complex, dynamic, or shared across many services
- You want a single policy store across MCP, REST, gRPC, and other access patterns
- You need attribute-based access control (ABAC) or relationship-based access control (ReBAC)


**How it works:**

```
Authenticated request + JWT claims
   │
   ▼
Gateway — Authorization Check (delegated)
   │  Sends authorization query to external policy engine:
   │    { "subject": "user-456", "action": "tools/call", "resource": "get_invoice",
   │      "context": { "roles": ["analyst"], "time": "2026-11-27T09:00:00Z" } }
   │
   ▼
Policy Engine (OPA / Enterprise IAM)
   │  Evaluates policy rules
   │  Returns: { "allow": true/false, "filtered_fields": [...] }
   │
   ▼
Gateway
   │  If deny → return JSON-RPC error, gRPC never called
   │  If allow → call gRPC, apply any field filters from policy response
   ▼
MCP client receives permitted, filtered response
```

**Example: OPA policy rule**

```rego
# OPA Rego policy
allow {
    input.action == "tools/call"
    input.resource == "get_invoice"
    "finance" in input.subject.roles
}

filtered_fields["get_invoice"]["finance"] = ["bank_account", "tax_id"]
```

**Tradeoffs:**

| Pro | Con |
|---|---|
| Single policy store across all systems | External dependency — adds latency per request |
| Policy changes without gateway redeploy | More operational complexity |
| Supports dynamic, contextual, and relationship-based rules | Requires policy engine to be highly available |
| Reuses existing enterprise IAM investment | Gateway needs to implement the policy engine client |

---

## Three Levels of Authorization

Regardless of which approach (A or B) is chosen, authorization can be applied at three levels:

### Level 1 — Tool-Level ACL
**Question:** Is this caller allowed to invoke this tool at all?

Coarsest but most common. A role or scope check before the gRPC call is made.

```
Caller role: "analyst"
Tool: "list_all_invoices"  →  allowed_roles: ["admin"]
Decision: DENY — gRPC call never made
```

### Level 2 — Parameter Constraints
**Question:** Are the arguments within what this caller is permitted to request?

Prevents privilege escalation through the tool's own parameters.

```
Caller role: "analyst"
Tool: "search_documents"
Argument: { "limit": 500 }  →  analyst max_limit: 50
Decision: DENY — or clamp limit to 50 before forwarding
```

Also supports binding parameters to identity claims:
```
Caller JWT: { "sub": "user-456", "tenant_id": "acme-corp" }
Argument: { "tenant_id": "other-corp" }  →  must match JWT claim
Decision: DENY — user cannot query another tenant's data
```

### Level 3 — Response Field Filtering
**Question:** Should the caller see all fields in this response?

The gRPC service returns its full response. The gateway strips fields before returning to the MCP client. The service does not need to know who the caller is.

```
gRPC response: { "invoice_id": "INV-99", "amount": 5000, "bank_account": "GB29...", "tax_id": "..." }
Caller role: "analyst"
Filtered response: { "invoice_id": "INV-99", "amount": 5000 }
                   bank_account and tax_id removed before reaching MCP client
```

---

## Decision Guide

```
Do you have an existing enterprise authorization system?
   │
   ├── YES → Option B (delegated). Integrate with it.
   │          The gateway becomes a policy enforcement point,
   │          not a policy definition point.
   │
   └── NO  → Start with Option A (gateway-native).
              Implement Level 1 (tool ACLs) first.
              Add Level 2 and 3 as needed.
              Migrate to Option B when the policy model grows complex.
```

---

## What the Gateway Should Always Own

Regardless of which authorization approach is chosen, two things always belong in the gateway:

1. **Authentication** — validate who the caller is. The external auth system should not be trusted to do this; the gateway validates the token signature and expiry before anything else.

2. **Enforcement** — even if the policy decision comes from an external system, the gateway is the enforcement point. It is the one that blocks or allows the gRPC call and applies response filters. The external system advises; the gateway acts.

Policy definition can live elsewhere. Policy enforcement must live at the boundary.

---

## Integrating with Third-Party IAM and OPA

There are two practical integration patterns depending on what your authorization system provides.

---

### Pattern 1 — JWT from IAM (Okta, Azure AD, Auth0, Keycloak)

The IAM issues a signed JWT to the MCP client at login time. The gateway validates it locally on every request — no runtime call to the IAM is needed per request.

```
MCP Client
   │  gets JWT from IAM (login / client_credentials flow)
   │  POST /mcp  Authorization: Bearer <JWT>
   ▼
Gateway
   │  1. Fetches IAM's public keys from JWKS endpoint (cached, refreshed periodically)
   │     e.g. https://your-org.okta.com/oauth2/v1/keys
   │  2. Validates JWT signature using those keys
   │  3. Checks expiry, issuer, audience
   │  4. Extracts claims: roles, scopes, sub, tenant_id
   │  5. Uses claims to make local tool-level authorization decision
   ▼
gRPC call (if permitted)
```

**What changes in the gateway — JWKS-based JWT validation:**

```python
# middleware.py — validate JWT using IAM's public keys
import httpx
from jose import jwt

class AuthMiddleware:
    def __init__(self, config):
        self._jwks_uri = config.jwt_jwks_uri   # e.g. https://your-org.okta.com/oauth2/v1/keys
        self._jwks_cache = None

    def _get_public_keys(self):
        if not self._jwks_cache:
            resp = httpx.get(self._jwks_uri)
            self._jwks_cache = resp.json()["keys"]
        return self._jwks_cache

    def _validate_jwt(self, request):
        token = self._get_bearer_token(request)
        keys = self._get_public_keys()
        # jose validates signature, expiry, issuer, and audience
        claims = jwt.decode(
            token, keys,
            algorithms=["RS256"],
            audience=self.config.jwt_audience,
        )
        return claims   # {"sub": "user-456", "roles": ["analyst"], "tenant_id": "acme"}
```

The returned claims dict is then available for tool-level authorization checks on every `tools/call`.

**Gateway config additions:**

```yaml
auth:
  mode: jwt
  jwt_jwks_uri: "https://your-org.okta.com/oauth2/v1/keys"
  jwt_audience: "mcp-gateway"
  jwt_algorithm: "RS256"
```

---

### Pattern 1a — AWS IAM (Machine-to-Machine)

AWS IAM is used when the MCP client is an AWS service — a Lambda function, an ECS task, or a Bedrock agent — rather than a human user or external application. Instead of issuing a JWT, the calling service signs the HTTP request using **SigV4** (AWS's request signing standard). The gateway verifies the signature by calling AWS STS.

```
Lambda / ECS Task / Bedrock Agent
   │  Signs POST /mcp request using SigV4
   │  (boto3 / AWS SDK handles signing automatically)
   ▼
Gateway
   │  1. Receives SigV4-signed request
   │  2. Calls AWS STS — GetCallerIdentity
   │  3. STS returns:
   │     { "Arn": "arn:aws:iam::123456789:role/my-agent-role",
   │       "Account": "123456789", "UserId": "AROAXXXXX" }
   │  4. Uses IAM role ARN for authorization decision
   ▼
gRPC call (if permitted)
```

**What changes in gateway code — SigV4 verification:**

```python
import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

class AWSIAMAuthMiddleware:
    def __init__(self):
        self.sts = boto3.client("sts")

    def validate(self, request: Request) -> dict:
        # Verify identity by calling STS with the caller's signed credentials
        # In practice, use aws-request-signer or API Gateway IAM auth to handle this
        identity = self.sts.get_caller_identity()
        return {
            "sub":  identity["UserId"],
            "arn":  identity["Arn"],
            "account": identity["Account"],
        }
```

> **Note:** Full SigV4 request verification in a custom HTTP server is complex. The recommended approach on AWS is to place **API Gateway with IAM authorization** in front of the MCP gateway — API Gateway handles SigV4 verification and forwards a verified identity header to the gateway.

**When to use AWS IAM vs Cognito:**

| Caller | Authentication |
|---|---|
| Human users, external apps, IDEs | Cognito (JWT — Pattern 1) |
| Lambda, ECS tasks, Bedrock agents | AWS IAM SigV4 (Pattern 1a) |
| On-premise or non-AWS services | Cognito machine `client_credentials` flow |

On AWS deployments, you will typically need both — Cognito for human/external callers and IAM for internal AWS service callers.

---

### Pattern 2 — OPA (Open Policy Agent)

OPA is a dedicated policy engine. The gateway sends it a JSON query on each request. OPA evaluates rules written in its Rego language and returns a decision. Policy lives in OPA — not in the gateway config — so it can be updated without restarting the gateway.

```
MCP Client
   │  POST /mcp  Authorization: Bearer <JWT>
   ▼
Gateway
   │  1. Validates JWT (confirms identity — same as Pattern 1)
   │  2. Sends authorization query to OPA:
   │
   │     POST http://opa:8181/v1/data/mcp/authz
   │     {
   │       "input": {
   │         "subject": { "sub": "user-456", "roles": ["analyst"] },
   │         "action":   "tools/call",
   │         "resource": "get_invoice",
   │         "arguments": { "invoice_id": "INV-99" }
   │       }
   │     }
   │
   │  3. OPA returns:
   │     { "result": { "allow": true, "exclude_fields": ["bank_account"] } }
   │
   │  4. allow=false → return error to MCP client, gRPC never called
   │  5. allow=true  → call gRPC, strip exclude_fields from response
   ▼
Filtered response returned to MCP client
```

**OPA policy (Rego):**

```rego
package mcp.authz

default allow = false

# Analysts can call get_invoice
allow {
    input.action == "tools/call"
    input.resource == "get_invoice"
    "analyst" in input.subject.roles
}

# Admins can call any tool
allow {
    "admin" in input.subject.roles
}

# Fields analysts are not permitted to see in get_invoice response
exclude_fields["get_invoice"]["analyst"] = ["bank_account", "tax_id", "internal_cost"]
```

**What changes in gateway code — OPA client:**

```python
# A new authz client called after authentication, before gRPC invocation
import httpx

class OPAClient:
    def __init__(self, opa_url: str):
        self.url = f"{opa_url}/v1/data/mcp/authz"

    def evaluate(self, subject: dict, action: str,
                 resource: str, arguments: dict) -> dict:
        payload = {
            "input": {
                "subject":   subject,
                "action":    action,
                "resource":  resource,
                "arguments": arguments,
            }
        }
        resp = httpx.post(self.url, json=payload, timeout=2.0)
        resp.raise_for_status()
        return resp.json().get("result", {})


# In router.py — tools/call handler, after authentication
opa_result = opa_client.evaluate(
    subject=claims,           # extracted from JWT
    action="tools/call",
    resource=tool_name,
    arguments=arguments,
)

if not opa_result.get("allow"):
    return _error(rpc.id, -32001, f"Not permitted to call '{tool_name}'")

# Call gRPC
result_dict = entry.client.invoke(...)

# Strip fields OPA said to exclude
for field in opa_result.get("exclude_fields", []):
    result_dict.pop(field, None)
```

---

---

### Pattern 2a — AWS Verified Permissions (OPA equivalent on AWS)

If your infrastructure runs on AWS, **AWS Verified Permissions** is the managed equivalent of OPA. It uses the **Cedar** policy language instead of Rego, and is fully managed — no OPA cluster to run or maintain.

```
MCP Client
   │  POST /mcp  Authorization: Bearer <Cognito JWT>
   ▼
Gateway
   │  1. Validates Cognito JWT using Cognito JWKS endpoint
   │  2. Sends authorization query to AWS Verified Permissions:
   │
   │     IsAuthorized API call:
   │     {
   │       "policyStoreId": "PSEXAMPLEabcdefg",
   │       "principal":  { "entityType": "MCP::User", "entityId": "user-456" },
   │       "action":     { "actionType": "MCP::Action", "actionId": "tools/call" },
   │       "resource":   { "entityType": "MCP::Tool", "entityId": "get_invoice" },
   │       "context":    { "contextMap": { "roles": { "set": [{"string": "analyst"}] } } }
   │     }
   │
   │  3. Verified Permissions returns: { "decision": "ALLOW" / "DENY" }
   │  4. DENY → return error, gRPC never called
   │  5. ALLOW → call gRPC, return response
   ▼
gRPC call
```

**Cedar policy (AWS Verified Permissions):**

```cedar
// Analysts can call get_invoice
permit (
    principal in MCP::Role::"analyst",
    action == MCP::Action::"tools/call",
    resource == MCP::Tool::"get_invoice"
);

// Admins can call any tool
permit (
    principal in MCP::Role::"admin",
    action == MCP::Action::"tools/call",
    resource
);
```

**What changes in gateway code — AWS Verified Permissions client:**

```python
import boto3

class VerifiedPermissionsClient:
    def __init__(self, policy_store_id: str, region: str = "us-east-1"):
        self.client = boto3.client("verifiedpermissions", region_name=region)
        self.policy_store_id = policy_store_id

    def evaluate(self, subject: dict, action: str, resource: str) -> bool:
        response = self.client.is_authorized(
            policyStoreId=self.policy_store_id,
            principal={
                "entityType": "MCP::User",
                "entityId": subject["sub"],
            },
            action={
                "actionType": "MCP::Action",
                "actionId": action,
            },
            resource={
                "entityType": "MCP::Tool",
                "entityId": resource,
            },
        )
        return response["decision"] == "ALLOW"


# In router.py
if not avp_client.evaluate(claims, "tools/call", tool_name):
    return _error(rpc.id, -32001, f"Not permitted to call '{tool_name}'")
```

**Gateway config additions:**

```yaml
auth:
  mode: jwt
  jwt_jwks_uri: "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_abc123/.well-known/jwks.json"
  jwt_audience: "your-app-client-id"
  jwt_algorithm: "RS256"
  avp_policy_store_id: "PSEXAMPLEabcdefg"
  avp_region: "us-east-1"
```

---

### Comparison

| | Pattern 1 — JWT + IAM Claims | Pattern 1a — AWS IAM (SigV4) | Pattern 2 — OPA | Pattern 2a — AWS Verified Permissions |
|---|---|---|---|---|
| **Caller type** | Human users / external apps | AWS services (Lambda, ECS, Bedrock) | Any | Any |
| **Where policy lives** | Gateway config | IAM policies | OPA policy store | AVP (Cedar) |
| **Runtime call per request** | No — local JWT validation | Yes — STS / API Gateway | Yes — HTTP to OPA (~1–5ms) | Yes — AWS API (~5–15ms) |
| **Policy changes** | Gateway config + redeploy | IAM policy update | OPA policy update only | AVP policy update only |
| **Infrastructure to manage** | None | None (managed by AWS) | OPA cluster | None — fully managed |
| **Complexity** | Low | Medium | Medium | Medium |
| **Best for** | Simple role-based rules | Machine-to-machine on AWS | Self-hosted / on-premise | AWS-native deployments |

---

### Practical Recommendation

Start with **Pattern 1 (JWT + IAM claims)**. It is simpler, adds no latency, and handles most enterprise role-based scenarios. The gateway already validates JWTs — the claims are already available. Tool-level ACLs can be defined in `gateway.yaml` using those claims.

Move to **Pattern 2 (OPA)** when:
- Policy needs to change without redeploying the gateway
- The same policy governs multiple systems (REST APIs, gRPC, MCP)
- Rules involve dynamic context — time of day, data classification, tenant isolation, or relationship-based access
- You are running self-hosted or on-premise

Use **Pattern 1a (AWS IAM)** when:
- The MCP client is an AWS service — Lambda, ECS task, or Bedrock agent
- You want machine-to-machine authentication without issuing long-lived credentials
- Combine with Pattern 1 (Cognito) when both human and machine callers exist

Move to **Pattern 2a (AWS Verified Permissions)** when:
- Your infrastructure is on AWS
- You want a fully managed policy engine with no cluster to operate
- You are already using Amazon Cognito for identity
