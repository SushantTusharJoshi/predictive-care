# Card: care-team scope and field redaction on every patient route

Code: `authorize_patient` and the redaction helpers in [backend/app/services/visibility.py](../../backend/app/services/visibility.py);
permissions in `ROLE_PERMISSIONS` in [backend/app/services/auth.py](../../backend/app/services/auth.py).
Data: `care_team` and `patient_accounts` filled by `python -m app.data.assign_care_teams`; `patients.mrn` by
`python -m app.data.assign_mrn` (also run at API startup). Both only arrange existing rows.
Tests: [backend/tests/test_visibility.py](../../backend/tests/test_visibility.py) (route, scope and field matrix),
[backend/tests/test_assign_care_teams.py](../../backend/tests/test_assign_care_teams.py) (idempotent commands).

## The question

"Your nurse can type any patient ID into the URL. How do you stop her reading a stranger's chart?"

## How to catch it in an interview

Listen for: IDOR, broken object-level authorization, minimum necessary, care team, de-identification. A role check
says what kind of user someone is; it does not say which patients they may open. The object check runs on the
server for every patient route, before any patient row is read, and a second, field-level allowlist decides what
leaves the server for that role.

## Flowchart

```mermaid
flowchart TD
    A[STEP: resolve the reference<br/>MRN to internal id; the admin may use MRNs only] --> B{DECISION: role has a view?}
    B -->|no| X[403]
    B -->|yes| C{DECISION: patient login?<br/>only its own patient_accounts row}
    C -->|other patient| X
    C -->|not a patient| D{DECISION: care-team role?<br/>care_team row for this account}
    D -->|no row| X
    D -->|row, or shared scope| R[RETURN: patient_id<br/>then redact_record on the way out]
```

## Slips (what this change fixed)

- Before: any physician, nurse or coordinator could open any patient in the database by ID.
- Before: the admin saw names on the list and could approve recommendations and override predictions.
- Before: the coordinator saw the model risk in the approval queue.
- Similar-patient results carried other patients' names; they now carry cohort fields only.
- An unknown patient and an out-of-team patient get the same 403, so a caller cannot probe which IDs exist.
- Fields are an allowlist: a new column is hidden from every limited view until it is put in a `FIELD_GROUPS` group.

## Interviewer questions and how the code answers

| Question | Answer in the code |
|---|---|
| Where is the check? | `authorize_patient` at the top of every `/patients/{id}` route and `/predict`; `authorize_recommendation` for approvals; `scope_filter` for lists. |
| Why 403 and not 404? | Same answer for missing and forbidden, so existence does not leak; the audit middleware logs it as `access_denied`. |
| What does the admin see? | MRN, age, gender, insurance, race, ethnicity, BMI, smoker, SDOH count and factors, archetype, risk probabilities. No UUID, name, DOB, address, phone, email or SHAP values (HIPAA-aligned de-identification, a design control, not a compliance claim). |
| Why can the pharmacist see everyone? | Pharmacy is shared in this model; the view is MRN, name, date of birth, age, gender, insurance, archetype, medications, adherence and refills. Nothing clinical: no diagnoses, labs, vitals, encounters, notes, contact or predictions. |
| A real clinician from `AUTH_USERS`? | Sees nobody until a `care_team` row names them; `POST /patients` adds the creator. |

## Twists

- Break-glass access with a reason, logged and reviewed.
- Team membership with start and end dates, so access ends when the care episode does.
- Row-level security in Postgres as a second line behind the API check.
