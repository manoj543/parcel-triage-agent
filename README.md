# Parcel Triage

A support engineer enters the ID of an overdue parcel. The service investigates where it stalled and returns the next action, the team that owns it and the observations behind the finding. It runs as a stateless FastAPI web service with a LangGraph investigation loop and a LangChain ChatGroq planner.

## Try an investigation

From the extracted repository root on Windows with Python 3.12 installed, run in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

On macOS or Linux use `python3.12 -m venv .venv` and replace the Python executable in the remaining commands with `.venv/bin/python`. Open http://localhost:8000/docs, expand **POST /v1/investigations**, select **Try it out**, enter an order ID and click **Execute**. Demo mode runs the same graph with a deterministic planner and requires no credentials.

| Order | Demo observations in lookup order | Expected finding |
|---|---|---|
| HYD-1001 | Dispatched → carrier weather hold | carrier_delay |
| HYD-1002 | Processing → warehouse stock shortage | warehouse_delay |
| HYD-1003 | Dispatched → carrier delivery scan | delivery_recorded |
| HYD-1004 | Processing → warehouse handover → carrier has no scan | needs_review |

Example request from a second PowerShell terminal:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/investigations -ContentType application/json -Body '{"order_id":"HYD-1001"}'
```

Example response:

```json
{
  "order_id": "HYD-1001",
  "mode": "demo",
  "finding": "carrier_delay",
  "owner": "Carrier operations",
  "next_action": "Request a revised delivery estimate from the carrier.",
  "evidence": [
    {"source": "order", "status": "dispatched"},
    {"source": "carrier", "status": "weather_hold"}
  ]
}
```

## How the agent decides

1. The order node reads the order snapshot. Each request gets its own graph state.
2. The planner sees observations and allowed actions. In Groq mode LangChain requests a JSON object containing the next action. The graph validates the choice and runs the selected lookup against the current order.
3. The lookup appends its observation and returns control to the planner. Each source can be queried once. If only one action remains, the graph takes it directly. A request can use up to two model calls and two source lookups.
4. A documented carrier exception, delivery scan, or stock shortage enables the finish action. After both sources have been checked, inconclusive evidence yields human review. Python maps evidence to a finding and recommendation. The evidence array records the actual lookup order, which can vary with the model.

The four cases are synthetic snapshots. No external warehouse or carrier account is required. The service returns recommendations synchronously and retains no case history. To connect your own data, replace the lookups in the order and lookup nodes with scoped reads from your order, warehouse and carrier services and map their statuses in `app/records.py`.

## Enable Groq locally

Create a key in the [Groq console](https://console.groq.com/keys). Copy `.env.example` to `.env`, set `PLANNER_MODE=groq`, paste the key into `GROQ_API_KEY`, and set `SERVICE_API_KEY` to a separate random secret. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. The model defaults to `llama-3.3-70b-versatile`; an alternative must support JSON object mode. Restart Uvicorn with the environment file:

```powershell
.\.venv\Scripts\python -m uvicorn app.main:app --env-file .env --port 8000
```

In Swagger UI select **Authorize** and enter your service key. API clients send it in the `X-Service-Key` header. Only the backend uses the Groq credential. Both keys stay outside version control.

To run the container locally:

```sh
docker build -t parcel-triage .
docker run --rm --env-file .env -p 8000:8000 parcel-triage
```

## Deploy to Render from GitHub

1. Extract this ZIP. Create an empty GitHub repository and run the following inside the folder containing `render.yaml`. Replace the example remote URL with yours. This keeps the Dockerfile, Blueprint and hidden workflow directory at the repository root.

   ```sh
   git init -b main
   git add .
   git commit -m "Add parcel investigation service"
   git remote add origin https://github.com/YOUR-ACCOUNT/parcel-triage.git
   git push -u origin main
   ```

2. In Render select **New → Blueprint**, connect GitHub, pick the repository and the `main` branch, and review the proposed web service. The Blueprint selects the Docker runtime and free instance plan. Set the requested `GROQ_API_KEY` and apply the Blueprint. Render generates a separate `SERVICE_API_KEY` for callers. For a keyless demo deployment, change the Blueprint mode to `demo` and remove its `GROQ_API_KEY` entry before the first push. The generated service key still protects the demo endpoint.
3. Wait for the first deploy to become **Live**. Render builds the Dockerfile and its command starts Uvicorn on `0.0.0.0` using Render's `PORT`. The health path is `/healthz`. Open the service URL shown in Render and visit `/healthz`; expect `{"status":"ok","planner":"groq"}` for the default deployment.
4. In the Render service's **Environment** section, reveal the generated `SERVICE_API_KEY`. Open the deployed `/docs`, authorize with that key and run `HYD-1001`. A successful response with `mode: groq` and `finding: carrier_delay` verifies the live model and data path. The health endpoint alone checks application startup.
5. For subsequent GitHub deployments, copy the service's **Settings → Deploy Hook** URL. In GitHub go to **Settings → Secrets and variables → Actions → New repository secret**. Save the full URL as `RENDER_DEPLOY_HOOK_URL`. GitHub needs only that hook. Render keeps the model and service keys.
6. Push to `main` or run **Actions → Test and deploy → Run workflow** on `main`. The workflow runs the tests, builds the Docker image, calls its health and investigation endpoints, then sends the tested SHA to Render. Pull requests run verification only. The Blueprint turns off Render's automatic deploy-on-push to avoid duplicate builds. The first push can run before the hook exists and skips the deployment request with a notice.
7. Check the Render **Events** page for the matching commit and **Live** status. A successful hook call acknowledges the request. It does not wait for the Render build.

## Troubleshooting

| Symptom | Check |
|---|---|
| Startup fails in Groq mode | Ensure both keys have nonempty values in Render Environment, then redeploy. |
| Investigation returns 401 | Supply the service key in Swagger Authorize or the X-Service-Key header. |
| Investigation returns 404 or 422 | Use one of the four seeded IDs and the JSON request shape above. |
| Investigation returns 503 | Read the detail field for the upstream Groq HTTP status or failure category. In Render Logs, search for “Planner failure”. An invalid model action also returns 503; retry that request. |
| Workflow passes but no deploy appears | Inspect the hook step for its first-setup notice. Verify the hook secret belongs to this service and run the workflow on main. |

## Source map

| File | Responsibility |
|---|---|
| app/main.py | API, authentication, request validation and startup |
| app/agent.py | Graph state, planner selection, structured model call and routing |
| app/records.py | Synthetic source records, evidence checks and recommendation policy |
| tests/test_service.py | All four cases, HTTP errors and Groq integration with simulated provider replies |
| Dockerfile / render.yaml | Service process and Render configuration |
| .github/workflows/service.yml | Test, image smoke check and deployment request |

Platform references: [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) · [LangChain ChatGroq](https://docs.langchain.com/oss/python/integrations/chat/groq) · [Render Blueprints](https://render.com/docs/blueprint-spec) · [Render deploy hooks](https://render.com/docs/deploy-hooks).
