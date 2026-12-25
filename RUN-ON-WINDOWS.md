# Run HIN on Windows

Synthetic data only. Do not record or enter real patients.

## One-time setup
1. Install **Docker Desktop**: https://www.docker.com/products/docker-desktop/ (accept the WSL 2 option if asked, then restart).
2. Open Docker Desktop and wait until it says **Engine running**.
3. Unzip `hin-mvp.zip` somewhere simple, for example `C:\hin-mvp`.

## Start
Double-click **start-windows.bat**.
- The first start builds everything and downloads the speech model, so it takes 10 to 20 minutes. Later starts take under a minute.
- It picks a free web port (8080 if it can, else 8090, 8180 ...), saves it as `HIN_PORT` in `.env`, and opens http://localhost:<that port> when it is ready. If the page doesn't load yet, wait a minute and refresh.

## Sign in
| Account | Use it to |
|---|---|
| clinician@hin.test | Record or upload consults, review reports, patients, add readings, see alerts |
| reviewer@hin.test | Approve reports, monitoring rules and alert pathways |
| admin@hin.test | Users, audit log, write alert pathways |

Password for all: `synthetic-demo-only`. Use the **Sample consult** button on a new session to try transcription without a microphone.

The public emergency guidance page is at /emergency on the same address.

## Stop
Double-click **stop-windows.bat**. Your demo data is kept. To start fresh, run `docker compose down -v` in this folder.

## Optional: Claude for extraction and reports
Without a key, the app uses its built-in rules. To use Claude, open the `.env` file in this folder (created on first start) in Notepad, put your key after `ANTHROPIC_API_KEY=`, save, then run start-windows.bat again. New consults then use Claude for extraction and reports. Keep that file private and never paste the key in chat.

## If something goes wrong
- "Docker Desktop is not running": open Docker Desktop, wait for Engine running, try again.
- "Port is already allocated": open `.env`, change `HIN_PORT=` to another number such as 8090, save, and run start-windows.bat again.
- To see logs: open a terminal in this folder and run `docker compose logs -f backend`.
