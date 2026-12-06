# Writing guide for flow skills

Apply this to every prompt, `when` and `SKILL.md` you write or review.

1. One state does one job.
2. A prompt says what to do, which input it uses (a file, a command's output, a value from an earlier step) and what must be true for the step to be done. Every branch of the prompt must be able to get its input. If the step asks the user, say whether it ends at the answer or after acting on it. Keep a reason or background only if the reader needs it to decide something.
3. A `when` is a condition that can be judged from the result of the step. Do not use a subjective word: write "`ruff check` exited with 0", not "The linter output looks fine". The same goes for a condition inside a prompt: instead of "a small change", say what makes it small.
4. Say each thing in one place: in `SKILL.md` or in the flow, not both.
5. When converting a skill, keep what each step does. Rewording and shortening are fine.
