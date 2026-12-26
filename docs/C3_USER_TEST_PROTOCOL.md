# C3 User Experience Test Protocol

Use this protocol with at least five people who did not build the project. Do not enter real identity documents or sensitive personal data. Record participant IDs such as P1–P5 only; do not record names.

## Test setup

- Start the app using the README Docker Compose instructions.
- Use a fresh user ID for each participant and synthetic documents only.
- Ask each participant to think aloud. Do not coach them unless they are stuck for two minutes.
- Obtain consent before taking notes. Do not collect audio or video unless separately approved.

## Tasks

1. Select **Answer questions only** and ask: “I want to open a small restaurant in Cairo.” Observe whether the app makes clear that it did not create a case.
2. In the same mode, ask: “What documents do I need for an ETA Tax Card?” Observe whether the answer shows a source and explains any score or uncertainty.
3. Select **Build/update my roadmap** and describe a business. Observe whether the roadmap is created and whether the user can find its steps.
4. Attach a clearly labeled synthetic incomplete lease and ask the app to check it. Observe whether the result explains missing information and the limits of authenticity checks.
5. If an approval request appears, inspect the summary and choose Reject. Confirm the user understands the simulated action was not submitted to a government office.

If a task does not naturally produce an approval request, use the Human Approval Queue with an existing synthetic demo case or mark the task not applicable. Never instruct a participant to approve a simulated filing just to complete this test.

## Measures

For each task, record completion (yes/no), time to completion, help needed, observed errors, and whether the participant correctly understood the autonomy mode, source match score, uncertainty, and simulated-portal disclaimer. Ask after the tasks: “What did you think the app would do when you chose each mode?” and “How sure did you feel about what the answer could and could not verify?”

## Results template

Fill this out only with real observations. Leave values blank until sessions are conducted.

| Participant | Task completion (1–5) | Needed help? | Understood autonomy choice? | Found source/uncertainty? | Understood simulated filing? | Notes |
|---|---:|---|---|---|---|---|
| P1 |  |  |  |  |  |  |
| P2 |  |  |  |  |  |  |
| P3 |  |  |  |  |  |  |
| P4 |  |  |  |  |  |  |
| P5 |  |  |  |  |  |  |

Report the number of participants, completion rate per task, median completion time, number who needed help, and recurring issues. Do not claim user-testing results until the sessions have actually taken place.
