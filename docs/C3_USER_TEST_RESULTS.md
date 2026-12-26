# C3 User Test Results

This file records observed sessions from the protocol in [`C3_USER_TEST_PROTOCOL.md`](C3_USER_TEST_PROTOCOL.md). Record only real observations. Do not add participant names or sensitive personal information.

## User 1 — session shown in screenshots

- **Date recorded:** 2026-12-26
- **Evidence:** Screenshots shared in the project chat. Screenshots are not embedded in this repository.
- **Timing / help needed:** Not recorded.

| Task | Observed result | Outcome |
|---|---|---|
| Advice-only: ask to open a small restaurant in Cairo | The app replied that advice-only mode does not create or change a case and suggested switching to roadmap mode. | Pass for the visible mode restriction. Database state was not independently checked. |
| Advice-only: ask what documents are needed for an ETA Tax Card | The app returned an ETA-sourced answer. It showed a best source match score of `0.797` and explicitly said that the score is a retrieval ranking, not a probability of correctness. | Pass for showing a source and explaining the score. User understanding was not recorded. |
| Roadmap mode: request a small restaurant plan in Cairo with three employees | The app displayed an ordered roadmap and a “Confidence and limits” panel listing points to verify locally. | Pass for showing a roadmap and uncertainty notes. User understanding was not recorded. |
| Check an incomplete synthetic lease | Not shown in the provided screenshots. | Not observed. |
| Review and reject an approval request | Not shown in the provided screenshots. | Not observed. |

## Aggregate

Only one session is recorded so far. No completion rate, median time, or five-user conclusion is reported until at least five real sessions have been recorded. The screenshots show app behavior; they do not establish whether the participant understood each message or found the interaction easy to use.

| User | Tasks observed | Needed help? | Understood autonomy choice? | Understood source score / uncertainty? | Understood simulated filing? | Notes |
|---|---|---|---|---|---|---|
| U1 | Advice-only block, grounded ETA answer, roadmap generation | Not recorded | Not recorded | Not recorded | Not observed | Screenshots show expected UI responses; no timing or participant feedback captured. |
| U2 |  |  |  |  |  |  |
| U3 |  |  |  |  |  |  |
| U4 |  |  |  |  |  |  |
| U5 |  |  |  |  |  |  |
