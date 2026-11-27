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
