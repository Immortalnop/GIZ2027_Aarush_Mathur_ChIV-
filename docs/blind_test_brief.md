# Blind test: write 1–3 IT technician notes (15 minutes)

We are testing a tool that turns German IT technicians' notes into service reports and removes every
password before anything is stored. To test it fairly, we need notes written by **people who have not seen
how it works**. Please do not look at the project code or ask how the password filter works.

## What to write

Imagine you are an IT technician who has just fixed something at a small German business (a doctor's
practice, a bakery, a law office, a school …). Write the quick note you would type afterwards.

- **German**, in your own style: short bullet points, one long sentence, typos, abbreviations, mixed in
  English IT words – whatever feels natural. Messy is good.
- 4–15 lines. Say what you did, what you changed, and what is still open.
- In **some** of your notes, include a password, PIN, Wi-Fi key, API key or token **you make up on the spot**.
  Write it the way a hurried person would – your choice of words and position. At least one note should
  contain no secret at all.

## Rules

1. **Everything is invented.** No real company, person, address, phone number, domain – and **never a real
   password**, not even an old one.
2. Use the template `blind_test_template.txt`: one note per file, file name anything you like.
3. Copy every made-up secret into the `GEHEIMNISSE` section exactly as you wrote it, so we can check that it
   was removed.
4. Optional: list IP addresses, serial numbers or hostnames in `BEHALTEN` – they must *not* be removed.

## What happens with your note

Your notes are imported without your name, frozen (a checksum proves we did not change them afterwards) and
run through the tool once. The result goes into our report as "notes written by people outside the team".
The notes stay in the project repository as test data.

Thank you!
