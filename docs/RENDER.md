# Public demo on Render

This profile runs a temporary sales workspace, not a production CRM. The normal [local workflow](../README.md) still supports custom enquiries. Never expose the local or live API entry points as the public service.

## Run and check locally

Use Python 3.12 with the existing development dependencies, or a separate environment with [demo dependencies](../requirements-demo.txt). From the repository root in PowerShell:

```powershell
$env:PORT = "10000"
.\.venv\Scripts\python.exe start_demo.py
```

Open http://127.0.0.1:10000. The public profile listens on all interfaces, so use a trusted network. Check http://127.0.0.1:10000/_stcore/health and the loopback-only http://127.0.0.1:18081/ready. Stop with Ctrl+C. Do not supply a model key. For offline tests use the full development dependencies and `python -m pytest -m "not live_gemini" -q`.

With Docker available, test the real image before release:

```sh
docker build -t leadpilot-demo .
docker run --rm --memory=512m --memory-swap=512m -p 127.0.0.1:10000:10000 --name leadpilot-demo leadpilot-demo
```

In another terminal run `docker stats leadpilot-demo`. Exercise all four presets, slot confirmation, review resolution, and the Evaluation view. Open another browser profile and confirm that its CRM and queues are empty. Check peak memory under overlapping sessions, not only the idle process.

## Deploy after approval

1. Make the reviewed files available in the linked GitHub branch. In Render, create a Blueprint from [render.yaml](../render.yaml) at repository root. Confirm **one Free Docker web service**, no disk, no database, no secret groups and no paid resources. Creating the Blueprint can start the initial deployment; automatic updates are off.
2. Leave the Docker command unchanged. Render provides `PORT`; only Streamlit binds to `0.0.0.0`. The supervisor waits for FastAPI on loopback before starting Streamlit and exits if either process dies. Do not publish port 18081 or add workers. Render checks `/_stcore/health`; this is UI liveness, not a full workflow probe.
3. After the build, open the assigned HTTPS URL. Repeat the two-browser check above and verify that public paths such as `/leads` do not return API data. Inspect Render memory and restart logs. If the process runs out of memory, stop the demo and reassess concurrency before considering another plan.

[Free instances](https://render.com/docs/free) can sleep after 15 minutes without traffic. Expect cold starts and loss of session data on restart. See [port binding](https://render.com/docs/web-services#port-binding) and the [Blueprint specification](https://render.com/docs/blueprint-spec).

## Isolation and limits

- Streamlit generates a random server-side token per session and passes it per request, not through URL parameters, browser input or shared client defaults. Each token gets a separate in-memory SQLite engine. Reloading starts a new workspace. There are no accounts or persistent recovery.
- Idle workspaces are discarded on the next database request after 10 minutes. The API admits 12 workspaces, 16 attempted actions each and 240 database requests per workspace per minute. One dashboard interaction can use multiple reads. Database work is serialized, and the server limits concurrent connections. When full, wait for idle expiry. These are not per-person quotas or denial-of-service protection.
- Only server-generated scenarios, fixed slot identifiers and a fixed review note can affect stored data. CRM search is local to the view and limited to 64 characters. No custom intake, arbitrary replies, reprocessing, retries or deletion routes are registered. The Streamlit agent API and static file serving are disabled. Upload and message limits are 1 MB each.
- No live model SDK is requested by the demo dependencies. Extraction is scripted; messages and bookings are simulated. The image uses a file allowlist and a non-root account. Only historical aggregate and paired metrics are copied from evaluation. Do not mount private files or attach production credentials.
- The session limit bounds CRM state, not all Streamlit connections or memory. A browser reload can leave a workspace allocated until expiry. This is a single-instance preview, not authenticated SaaS isolation.
