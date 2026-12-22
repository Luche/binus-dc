# binus-dc

Approves BINUS CMS digital content as Head of Department
(acadservices → CMS → Course Development → Digital Content → Entry Digital Content Approval).

For every course in the chosen period and department, each item with status **Approved by Reviewer** gets
every component ticked, `OK` in every comment and in the note, then **Approve**.

Sign-in reuses binus-ae: `BINUS_EMAIL` / `BINUS_AE_BROWSER` from `~/.binus-ae/config.env`, password from the
keychain (`binus-ae`, `fs:<email>`). Browser session and logs live in `~/.binus-dc/`.

```sh
uv tool install https://github.com/Luche/binus-dc/archive/refs/heads/main.zip
binus-dc --dry-run                      # fill forms, never click Approve
binus-dc                                # 2026, Even Semester / Data Science
binus-dc --period "2027, odd" --course DTSC6007001 --limit 1
```
