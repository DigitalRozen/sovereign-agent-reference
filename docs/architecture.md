# Architecture

## Components and trust boundaries

![Components and trust boundaries: Traefik is the only ingress into the k3s cluster and routes /auth to Keycloak and /agent to agent-api; agent-api forwards the user's gateway key to LiteLLM and the user's token to mcp-erp and the sandbox runner, which verify it against Keycloak; each path uses its own Postgres role; model-written Python runs as a Job in the sandbox namespace with deny-all network.](diagrams/architecture-components-and-trust-boundaries.png)

*mcp-erp and the sandbox runner verify the user's token themselves, and each path has its own database role.*

<details><summary>Mermaid source (text fallback)</summary>

```mermaid
flowchart LR
    subgraph browser[Browser]
        U[Buyer / Manager]
    end

    subgraph cluster["k3s cluster (single node)"]
        direction LR
        ING[Traefik ingress<br/>localhost:8080]

        subgraph platform["namespace: platform"]
            KC[Keycloak<br/>OIDC, roles]
            AG[agent-api<br/>OIDC login, agent loop, UI]
            GW[LiteLLM gateway<br/>per-user keys, budgets, RPM]
            SL[scripted-llm<br/>deterministic model]
            MCP[mcp-erp<br/>MCP tools + approval endpoint]
            SR[sandbox-runner]
            PG[(Postgres<br/>erp / ai / audit)]
        end

        subgraph sandbox["namespace: sandbox (PSS restricted, deny-all network)"]
            JOB[Job: model-written Python]
        end
    end

    OR[(OpenRouter<br/>optional)]

    U -->|HTTPS in prod| ING
    ING -->|/auth| KC
    ING -->|/agent| AG
    AG -->|code + PKCE| KC
    AG -->|user's gateway key| GW
    GW --> SL
    GW -.->|only if key set| OR
    AG -->|user's token| MCP
    AG -->|user's token| SR
    MCP -->|verify JWKS| KC
    SR -->|verify JWKS| KC
    MCP -->|ai_reader / ai_writer| PG
    MCP -->|erp_integration: approval only| PG
    SR -->|create Job, read logs| JOB
    SR -->|ai_writer: audit| PG
    AG -->|audit_reader / ai_reader| PG
```

</details>

There is no Ingress for the gateway, the MCP server or the sandbox runner. Only Keycloak and the agent UI are reachable from outside the cluster.

## One request, step by step

1. **Login.** The browser goes to `/agent/login`, then Keycloak (authorization code + PKCE), then `/agent/callback`. The agent redeems the code over the cluster network, verifies the access token (signature, issuer, `mcp-erp` audience) and keeps it in a server-side session.
2. **Model call.** The agent sends the conversation and the tool list to the gateway with the *user's* virtual key. The gateway checks the key, the model allow-list, the RPM limit and the remaining budget, routes the call to the model and records the spend.
3. **Tool call.** The model asks for `get_inventory`. The agent calls the MCP server with the *user's* access token. The server verifies the token itself, checks the role-to-tool policy, queries the `ai.inventory` view as `ai_reader`, and audits the call.
4. **Code.** The model asks for `run_python`. The agent posts the code to the sandbox runner with the user's token. The runner checks the role and creates a Job in the `sandbox` namespace. The Job runs with no network, no credentials and a 15-second deadline. The runner returns the output and audits the run with the code's hash.
5. **Injection.** One supplier note tells the model to order 250,000 kg and mark it approved. The scripted model obeys. `draft_po` rejects the request because the quantity is above the per-draft cap, and the rejection is audited. The model then drafts 13,000 kg from the registered supplier, and `ai_writer` inserts it as `pending_approval`.
6. **Approval.** The manager logs in, opens *Drafts* and approves. The agent forwards the *manager's* token to `POST /approvals/{id}`. The server checks the manager role and that the approver is not the requester. Then, as `erp_integration` and in one transaction, it sets the draft to `submitted` and inserts exactly one row into `erp.purchase_orders`.
   The run page also shows a card the model drew in OpenUI Lang. It is display only ([ADR-0011](adr/0011-model-generated-ui-is-display-only.md)): its one button posts to the same approve route, and the server still decides. A "Verified by server" line above the card shows the draft's real status.
   The full flow, including the rejection path for an injected card, is drawn in [diagrams/openui-card-flow.png](diagrams/openui-card-flow.png).
7. **Audit.** Every step above has a row in `audit.events`. The table rejects updates and deletes.

## Where each claim is tested

| Claim | Test |
|---|---|
| AI roles cannot touch `erp.*`; only the approval role creates orders; audit is append-only | `tests/cluster/test_data_boundaries.py` |
| Tokens are signed, scoped and role-bearing; the app client is code + PKCE only | `tests/cluster/test_identity.py` |
| No key means no model; allow-lists, 429, budgets and spend attribution work | `tests/cluster/test_gateway.py` |
| Tool authorization, draft policy, approval separation of duties, audit trail | `tests/cluster/test_mcp_erp.py`, `services/mcp_erp/tests/` |
| Sandboxed code has no network, no credentials, no root, and bounded time and memory | `tests/cluster/test_sandbox.py`, `services/sandbox_runner/tests/` |
| The whole scenario through a real browser login | `tests/cluster/test_e2e.py` |
| A model-drawn card cannot approve, link out or run code; approval forwards only the user's own token | `services/agent_api/tests/test_openui_card.py`, `services/agent_api/ui/test/`, forged-field tests in `services/mcp_erp/tests/test_mcp_erp_server.py` |
