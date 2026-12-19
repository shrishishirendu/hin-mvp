# Healthcare Intelligence Network (HIN) MVP

Consented recording, medical transcription, clinical term extraction and source-linked interaction reports for hospital conversations.

> **Synthetic data only.** Do not record or upload real patients. Real audio needs consent, privacy and clinical-safety
> sign-off first, as the vision blueprint requires.

- Stories and acceptance criteria: [HIN MVP: scope, epics and user stories](https://claude.ai/artifact/H5kbnUuJ94DRfBE9doV2fF)
- Progress and links per story: [HIN workbench](https://claude.ai/artifact/Q2hbjbmQc6ZANGEFBfpKoS)

## What works now (Sprint 1)

| Story | What you can do |
| --- | --- |
| PLT-01 | Sign in as a clinician, reviewer or admin. Clinicians see their own sessions and ones they were added to; reviewers see sessions assigned to them; admins manage users and read the audit log but never open sessions or audio. |
| PLT-02 | Every sign-in, create, view, play, edit and delete writes one audit event. The table rejects UPDATE and DELETE at the database level. |
| PLT-03 | Five synthetic scenarios with ground truth, plus an offline text-to-speech generator (`synthetic/`). |
| REC-01 | Create a session with department, interaction type, encounter reference and two or more participants with roles. |
| REC-02 | Record each participant's consent (who, how, when). Recording stays locked until everyone consents; a decline keeps the session with no audio. |
| REC-03 | Record in the browser with pause and resume, a timer and a level meter. Audio uploads in 2-second chunks that retry on a dropped connection, and is encrypted at rest. |
| REC-04 | Upload WAV, MP3 or M4A up to 60 minutes, with a progress bar. A failed upload resumes from the chunks already received. |
| RPT-06 | List your sessions newest first, filter by status, open any of them. |

## Run it

**With Docker** (Postgres, API, web):

```bash
cp .env.example .env     # fill in the two keys as the comments show
docker compose up --build
# open http://localhost:8080
```

**Without Docker** (SQLite):

```bash
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
uvicorn app.main:app --reload            # API on :8000, docs at /docs
cd ../frontend && npm install && npm run dev   # web on :5173
```

Demo accounts (seeded): `clinician@hin.test`, `clinician2@hin.test`, `reviewer@hin.test`, `admin@hin.test`,
all with password `synthetic-demo-only`. Turn seeding off with `HIN_SEED_DEMO_USERS=0`.

## Environments

| Environment | Deploys from | Who moves code there |
| --- | --- | --- |
| Staging (Railway) | `develop` | Claude pushes finished, tested work to `develop`; staging redeploys on every push |
| Production (Railway) | `main` | You, by merging the `develop` → `main` release pull request when staging looks right |

Each environment has its own Postgres, audio volume, keys and URL. Staging seeds the demo accounts; production does
not, and creates one admin from `HIN_BOOTSTRAP_ADMIN_EMAIL` and `HIN_BOOTSTRAP_ADMIN_PASSWORD` (set in Railway).

## Tests

```bash
cd backend && pytest -q                                   # SQLite
HIN_TEST_DATABASE_URL=postgresql+psycopg://user@host/db pytest -q   # Postgres (drops and recreates the public schema)
python3 synthetic/validate.py
```

CI runs the backend tests on SQLite and Postgres, builds the frontend and validates the synthetic pack.

## Layout

```
backend/    FastAPI, SQLAlchemy. app/routers: auth, users, sessions, audio, audit_log
frontend/   React + Vite. pages/ and components/Recorder, Uploader
synthetic/  scenario scripts, ground truth, audio generator
```

## Design notes

- **Audio** goes up in numbered chunks (`PUT /api/sessions/{id}/audio/chunks/{n}`). A chunk sent twice replaces itself, so
  retries are safe. Each chunk is encrypted with Fernet before it is written. Set `HIN_AUDIO_KEY` in any shared
  environment; without it a development key is generated beside the audio.
- **Patients are participants, not users.** No one signs in as a patient in the MVP.
- **Session status** runs: awaiting consent → ready to record → recording → processing → ready for review → approved,
  or ends at consent declined. Sprint 2 picks up sessions in *processing* for transcription.
- **Not production-ready:** no Australian-region hosting, key management service, SSO, rate limiting or migrations yet
  (PLT-L1 and later stories).
