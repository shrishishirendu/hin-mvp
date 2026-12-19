# Synthetic data pack (PLT-03)

Every name, MRN, date and result here is invented. **No real patient data belongs in this folder.**

| Scenario | Department | Type | Speakers | Checks |
| --- | --- | --- | --- | --- |
| `01-gp-visit` | General practice | Doctor-patient consultation | 2 | negation, uncertainty, history, vitals with units, allergy |
| `02-cardiology-review` | Cardiology | Specialist appointment | 3 | dose change, carer speaking, historical result |
| `03-nurse-handover` | Nursing (ward) | Nurse handover | 2 | many vitals, timed actions, conditional instruction |
| `04-pathology-call` | Pathology | Pathology communication | 2 | critical value, read-back, add-on test |
| `05-radiology-discussion` | Radiology | Radiology discussion | 2 | negated findings, incidental finding, follow-up owner |

Each `scenarios/*.json` holds the script (`turns`), the speakers and their voice slot, and the ground truth the
evaluation run (PLT-05) scores against: `expected.entities` (with `negated`, `uncertain`, `temporality`, units)
and `expected.actions` (owner and due date, or `not stated`).

## Making the audio

```bash
pip install piper-tts
mkdir voices   # download the four .onnx voices named in generate_audio.py (and their .onnx.json) from the Piper voices repo
python generate_audio.py
```

This writes `audio/<id>.wav` and `audio/<id>.transcript.json` with exact turn timings. Upload the WAV through
the app's **Upload a file** tab. Audio files are not committed; regenerate them locally.

## Known gaps

- Scripts run 1 to 2 minutes when spoken. The story asks for 2 to 8 minutes, so longer versions are still to come.
- Text-to-speech voices are cleaner than real rooms. Add background noise and overlapping speech before trusting error rates.
