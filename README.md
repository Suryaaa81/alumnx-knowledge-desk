# Alumnx Knowledge Desk

Local FDE Talent Hunt prototype. It includes Knowledge Base chat, résumé-to-job matching, and a workspace dashboard for question types, usage, ratings, and sentiment. All three workflows have local tests with synthetic data and mocked external services. See [the audit](AUDIT.md) for validation status and remaining inputs.

## Run locally

Requires Python 3.11 or newer. From this folder in PowerShell:

```powershell
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt
New-Item -ItemType Directory -Force data
# Save the official document export as data/knowledge.md
# Set GEMINI_FDE_TALENT_HUNT_KEY in this shell using your usual secret manager.
# Set ALUMNX_MCP_URL in this shell using your usual secret manager.
./.venv/Scripts/python.exe -m streamlit run app.py
```

Export the official Google Doc as Markdown. A UTF-8 plain-text export also works with `ALUMNX_KB_PATH`, though Markdown headings produce clearer citations. The app intentionally ships without the restricted document. Leave both the source export and conversational data outside version control. [Official Knowledge Base](https://docs.google.com/document/d/12lz4L7rbOod86ouZ_ir5pd_uwySbnuw6uUKwNaZcd84/edit)

On Windows, run `./Set-GeminiKey.ps1` from this folder to enter the Talent Hunt key at a masked prompt, then run `./Start-App.ps1`. PowerShell encrypts it for your Windows user. The launcher sets `GEMINI_FDE_TALENT_HUNT_KEY` for the app, which sends requests to Alumnx’s gateway. The approved design uses `gemini-3.1-flash-lite`, which the guide lists as supported. For a direct Google API key, run the setup script with `-DirectGoogle`. The gateway logs model requests and replies, so use made-up résumés and avoid personal or confidential text. [Alumnx credential guide](https://github.com/alumnx-ai-labs/fde-talent-hunt-key-instructions)

For the personal MCP URL, sign in to [Alumnx Jobs](https://alumnx.com/jobs), select **Connect through MCP**, and copy your URL. Run `./Set-AlumnxMcp.ps1` and paste it at the masked prompt. The script verifies the save and prints the encrypted file path. Run `./Start-App.ps1 -CheckConfiguration` to check that the launcher can load it without showing the URL or starting Streamlit. The launcher sets `ALUMNX_MCP_URL` for the app process. With the URL configured, try `/jobs Python engineer` in the local chat, even before Gemini is configured.

### Local demo

1. Stop an older launcher with Ctrl+C in its PowerShell window. Start the updated launcher with `./Start-App.ps1` and open [the local app](http://127.0.0.1:8501/) once the terminal prints the URL. If that port is already in use, run `./Start-App.ps1 -Port 8502` and open the printed address. The launcher uses Streamlit’s bundled frontend and binds only to loopback.
2. Verify the chat, conversation sidebar, usage tab, and dashboard before submitting any message. Opening the app does not call Gemini.
3. When ready to use credits, submit one question in a new conversation: **What is the AI FDE Accelerator at Alumnx?** Open **View supporting excerpts** and **Query usage**, then compare with **Conversation usage**. This turn can make two Gemini calls, one for the answer and one for inferred sentiment. Click **Happy**, **Neutral**, or **Not happy** to check that the dashboard changes to human feedback without another model call. Stop after that one turn for the minimal smoke test.
4. Save a live follow-up, abstention spot check, and résumé-to-jobs test for the full acceptance run. Job search needs the separate personal MCP URL.

| Environment variable | Purpose |
|---|---|
| `GEMINI_FDE_TALENT_HUNT_KEY` | Contest credential for the Alumnx gateway. Takes precedence when set. |
| `GEMINI_API_KEY` | Required for Knowledge Base answers, résumé analysis, and inferred sentiment |
| `ALUMNX_MCP_URL` | Personal HTTPS Alumnx Jobs MCP URL. Required for keyword and résumé searches. |
| `ALUMNX_KB_PATH` | Override the default `data/knowledge.md` |
| `CHAT_DB_PATH` | Override the default `data/chat.sqlite3` |
| `GEMINI_MODEL` | Override `gemini-3.1-flash-lite` with an available Gemini model |
| `GEMINI_INPUT_USD_PER_M`, `GEMINI_OUTPUT_USD_PER_M` | Set paid text rates per million tokens for the configured model |
| `APP_ACCESS_CODE` | Optional shared demo access gate. Set it when hosting and give it to reviewers. |

The default Gemini 3.1 Flash-Lite estimate uses $0.25 per million input tokens and $1.50 per million output tokens, including thinking. Alternate models need explicit rates to show costs. Estimates exclude discounts, credits and taxes. Missing provider metadata is shown as unavailable. [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)

## How it works

1. Search heading-aware passages locally. Short follow-ups can reuse terms from the previous question.
2. Send the retrieved passages and recent conversation turns to Gemini. Each claim must include an exact excerpt from a retrieved passage to appear in the response. This verifies the excerpt exists. Review factual entailment against the official source during acceptance testing.
3. Save each completed turn, citations and usage together in SQLite. Conversation queries are scoped to a workspace. Save the private workspace key in the sidebar and use it to restore history in a fresh browser session.
4. Attach a text-based PDF or DOCX (up to 5 MB) to extract a profile or type `/jobs Python engineer` for keyword search. Send the extracted job profile to the résumé search tool, rerank the results by skill and seniority, and show the links returned by the portal. Use your own or a made-up résumé for testing. Legacy binary `.doc` and scanned PDFs need conversion.
5. Rate a response as Happy, Neutral, or Not happy. The workspace dashboard shows explicit ratings separately from inferred sentiment. When there is a rating, the conversation table shows the latest human rating.

For deployment, use a **single Streamlit instance with a persistent volume** for the database. Set `CHAT_DB_PATH` to a path on that volume and provision the Knowledge Base file privately. Start with `python -m streamlit run app.py --server.address 0.0.0.0 --server.port "$PORT"` on a Linux host that supplies `PORT`. Keep the app access code, Gemini key, and MCP URL in host secrets. The app allows only `search_jobs_by_resume` and `search_jobs_by_keyword`.

The Railway configuration builds the Dockerfile and checks `/_stcore/health`. For a Railway deployment, mount the volume at `/data`, provision the official export privately at `/data/knowledge.md`, and set `ALUMNX_KB_PATH=/data/knowledge.md` and `CHAT_DB_PATH=/data/chat.sqlite3`. Set `GEMINI_FDE_TALENT_HUNT_KEY`, `ALUMNX_MCP_URL`, and a private `APP_ACCESS_CODE` in the service variables. A Railway instance without a reviewer access code blocks the chat. Verify all three workflows with reviewer access before using the app URL for the challenge.

On Streamlit Community Cloud, choose `app.py` as the entry point and Python 3.12. In Advanced settings → Secrets, enter the following as top-level string values. Keep the actual values out of GitHub and the demo video.

```toml
ALUMNX_REQUIRE_ACCESS_CODE = "1"
APP_ACCESS_CODE = "<private reviewer access code>"
GEMINI_FDE_TALENT_HUNT_KEY = "<contest key>"
ALUMNX_MCP_URL = "<personal Alumnx Jobs MCP URL>"
ALUMNX_KB_MARKDOWN = '''
<official Markdown export>
'''
```

Community Cloud’s local disk should be treated as ephemeral. This app’s SQLite file can restore a workspace across browser sessions while the same server instance is running. Persistence across host restarts requires durable storage.

## Acceptance checks

Run `python -m unittest -v` from this directory for local checks. The Streamlit test uploads synthetic files and uses mocked Gemini and MCP responses. With the official source, Gemini key and personal MCP URL, repeat the chat cases with actual Alumnx questions, confirm portal links from both search tools, and reconcile reported token counts with the conversation totals. Open a separate workspace and verify it starts empty.

## Rubric priorities through Jan 3

| Weight | Reviewer evidence |
|---|---|
| 30 · Working product | Exercise all three required workflows on the deployed URL after live validation and deployment approval. |
| 25 · Answer and job-match quality | Prepare a short ground-truth sheet from the official KB. Check known answers, follow-ups, and abstentions. For jobs, compare the portal order with a skill- and seniority-based rerank on synthetic résumés. |
| 20 · Technical decisions | Explain local retrieval, bounded context, server-side MCP search, and persistent conversation storage. |
| 15 · Architecture and explanation | Show the three live workflows in the 2–3 minute video and explain one trade-off for each. |
| 10 · Cost and security | Show query and conversation estimates, workspace isolation, server-side credentials and transient résumé handling. |

Submit the architecture by Jan 2. Submit the repo URL, live app URL, and video by Jan 3 at 23:59:59 IST.
